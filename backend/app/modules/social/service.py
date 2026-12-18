"""Social module public interface: posts, the follow graph, blocks and profile privacy.

Phase 4 adds the social endpoints; Phase 3 consumers (feed fan-out, journals,
leaderboards, notifications) use this service layer. Other modules never
import ``app.modules.social.models``.

Posts
-----
:func:`ensure_observation_post` creates the share post of a verified
observation at most once in its lifetime (``uq_posts_observation_share``
guards the live share; a deleted share is never revived and blocks a new
one), :func:`remove_observation_post` soft-deletes it and still answers with
the post afterwards, so a redelivered delete event knows what to clean up.
Neither ever catches an ``IntegrityError``: conflicts are resolved with
``ON CONFLICT``, so a consumer transaction is never left aborted.

Follow graph
------------
Every follow-based function considers only ACCEPTED follows (a pending
request of a private profile grants nothing). Follower counts are computed
from ``follows`` and capped (:func:`accepted_follower_count_capped`): the
feed needs "at least N followers", never an exact count of millions.
``user_profiles.follower_count`` belongs to Phase 4.

Privacy
-------
:func:`can_view_profile` is the single rule for every user-scoped resource
(journals, badge showcases, Phase 4 profiles); :func:`block_relations` and
:func:`is_blocked_between` apply blocks in both directions.

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the caller owns the transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.enums import ContentVisibility
from app.core.orm import uuid7, uuid_array_param, uuid_in
from app.modules.auth import service as auth_service
from app.modules.settings import service as settings_service
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus, PostKind
from app.modules.social.models import Bookmark, Follow, Like, Post, UserBlock

# Visibilities an observation share post may have (private content never
# becomes a post).
SHAREABLE_VISIBILITIES: Final = frozenset({ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS})
# The partial unique index of live observation shares (``uq_posts_observation_share``).
_LIVE_SHARE_PREDICATE: Final = sa.text("kind = 'observation' AND deleted_at IS NULL")


# --- Values ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PostRef:
    """The live share post of an observation; ``created`` when this call inserted it."""

    post_id: uuid.UUID
    created: bool


@dataclass(frozen=True, slots=True)
class PostRow:
    """A post as the feed sees it (``is_deleted`` for soft-deleted posts)."""

    id: uuid.UUID
    author_id: uuid.UUID
    kind: PostKind
    observation_id: uuid.UUID | None
    body: str | None
    visibility: ContentVisibility
    like_count: int
    comment_count: int
    bookmark_count: int
    is_feed_eligible: bool
    created_at: datetime
    is_deleted: bool


_POST_COLUMNS: Final[tuple[Any, ...]] = (
    Post.id,
    Post.author_id,
    Post.kind,
    Post.observation_id,
    Post.body,
    Post.visibility,
    Post.like_count,
    Post.comment_count,
    Post.bookmark_count,
    Post.is_feed_eligible,
    Post.created_at,
    Post.deleted_at,
)


def _post_row(row: Any) -> PostRow:
    return PostRow(
        id=row.id,
        author_id=row.author_id,
        kind=PostKind(row.kind),
        observation_id=row.observation_id,
        body=row.body,
        visibility=ContentVisibility(row.visibility),
        like_count=row.like_count,
        comment_count=row.comment_count,
        bookmark_count=row.bookmark_count,
        is_feed_eligible=row.is_feed_eligible,
        created_at=row.created_at,
        is_deleted=row.deleted_at is not None,
    )


# --- Observation share posts ----------------------------------------------------------------


def _observation_shares(observation_id: uuid.UUID) -> sa.Select[Any]:
    """The observation's share posts, the live one first, then newest first."""
    return (
        sa.select(*_POST_COLUMNS)
        .where(Post.observation_id == observation_id, Post.kind == PostKind.OBSERVATION)
        .order_by(Post.deleted_at.is_(None).desc(), Post.created_at.desc(), Post.id.desc())
    )


async def ensure_observation_post(
    session: AsyncSession,
    *,
    observation_id: uuid.UUID,
    author_id: uuid.UUID,
    visibility: ContentVisibility,
) -> PostRef | None:
    """The live share post of a verified observation, inserted if it has none.

    Inserts only when the observation has NO share post at all (``INSERT ...
    SELECT ... WHERE NOT EXISTS ... ON CONFLICT DO NOTHING``): a concurrent
    insert that wins the unique index makes this call return the winner's
    post with ``created=False``. If only a deleted share exists (the owner or
    a moderator removed it, or the observation was deleted), nothing is
    written and ``None`` is returned: a deleted post is never revived.
    ``visibility`` must be ``public`` or ``followers`` (:class:`ValueError`).
    """
    visibility = ContentVisibility(visibility)
    if visibility not in SHAREABLE_VISIBILITIES:
        msg = "only public and followers-only observations are shared as posts"
        raise ValueError(msg)
    any_share = sa.exists().where(
        Post.observation_id == observation_id, Post.kind == PostKind.OBSERVATION
    )
    new_post = sa.select(
        sa.literal(uuid7(), Post.id.type),
        sa.literal(author_id, Post.author_id.type),
        sa.literal(PostKind.OBSERVATION.value, Post.kind.type),
        sa.literal(observation_id, Post.observation_id.type),
        sa.literal(visibility.value, Post.visibility.type),
    ).where(~any_share)
    statement = (
        pg_insert(Post)
        .from_select(["id", "author_id", "kind", "observation_id", "visibility"], new_post)
        .on_conflict_do_nothing(
            index_elements=[Post.observation_id], index_where=_LIVE_SHARE_PREDICATE
        )
        .returning(Post.id)
    )
    inserted = (await session.execute(statement)).scalar_one_or_none()
    if inserted is not None:
        return PostRef(post_id=inserted, created=True)
    existing = (await session.execute(_observation_shares(observation_id).limit(1))).first()
    if existing is None or existing.deleted_at is not None:
        return None
    return PostRef(post_id=existing.id, created=False)


async def remove_observation_post(
    session: AsyncSession, observation_id: uuid.UUID
) -> PostRow | None:
    """Soft-delete the observation's live share post, if any.

    Returns the observation's latest share post (now deleted, or deleted by
    an earlier call), so a retried delete still knows its ``id``,
    ``author_id`` and ``visibility``; ``None`` if it never had one.
    """
    await session.execute(
        sa.update(Post)
        .where(
            Post.observation_id == observation_id,
            Post.kind == PostKind.OBSERVATION,
            Post.deleted_at.is_(None),
        )
        .values(deleted_at=sa.func.now())
        .execution_options(synchronize_session=False)
    )
    latest = (await session.execute(_observation_shares(observation_id).limit(1))).first()
    return _post_row(latest) if latest is not None else None


# Built once (anonymous explore pages run it on every request).
_POSTS: Final = sa.select(*_POST_COLUMNS).where(Post.id == sa.any_(uuid_array_param("post_ids")))


async def get_posts(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, PostRow]:
    """:class:`PostRow` of the existing posts among ``ids`` (deleted ones included)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_POSTS, {"post_ids": wanted})
    return {row.id: _post_row(row) for row in rows}


@dataclass(frozen=True, slots=True)
class ViewedPost:
    """A post with the viewer's own like and bookmark state."""

    post: PostRow
    liked: bool
    bookmarked: bool


def _posts_for_viewer_statement() -> sa.Select[Any]:
    viewer = sa.bindparam("viewer_id", type_=Like.user_id.type)
    liked = sa.exists().where(Like.post_id == Post.id, Like.user_id == viewer)
    bookmarked = sa.exists().where(Bookmark.post_id == Post.id, Bookmark.user_id == viewer)
    return sa.select(*_POST_COLUMNS, liked.label("liked"), bookmarked.label("bookmarked")).where(
        Post.id == sa.any_(uuid_array_param("post_ids"))
    )


# Built once: a feed page runs it on every request (see uuid_array_param).
_POSTS_FOR_VIEWER: Final = _posts_for_viewer_statement()


async def get_posts_for_viewer(
    session: AsyncSession, ids: Iterable[uuid.UUID], viewer_id: uuid.UUID
) -> dict[uuid.UUID, ViewedPost]:
    """:func:`get_posts` plus whether ``viewer_id`` liked and bookmarked each post,
    in one query (``uq_bookmarks_user_post`` and the likes primary key)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_POSTS_FOR_VIEWER, {"post_ids": wanted, "viewer_id": viewer_id})
    return {
        row.id: ViewedPost(post=_post_row(row), liked=row.liked, bookmarked=row.bookmarked)
        for row in rows
    }


def _feed_visible() -> list[sa.ColumnElement[bool]]:
    return [
        Post.deleted_at.is_(None),
        Post.is_feed_eligible.expression,
        Post.visibility.in_([ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS]),
    ]


def _recent_posts_of_authors_statement(columns: tuple[Any, ...]) -> sa.Select[Any]:
    """Built once, executed with ``author_ids`` (uuid[]), ``since`` and ``limit``.

    The authors are one array parameter unnested in SQL (not a VALUES list of
    one parameter per author): the statement is compiled, cached and prepared
    once whatever the number of authors.
    """
    authors = (
        sa.func.unnest(uuid_array_param("author_ids"))
        .table_valued(sa.column("author_id", sa.Uuid()))
        .render_derived(name="authors")
    )
    limit = sa.bindparam("limit", type_=sa.Integer())
    per_author = (
        sa.select(*columns)
        .where(
            Post.author_id == authors.c.author_id,
            Post.created_at >= sa.bindparam("since", type_=Post.created_at.type),
            *_feed_visible(),
        )
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(limit)
        .lateral("recent")
    )
    return (
        sa.select(per_author)
        .select_from(authors.join(per_author, sa.true()))
        .order_by(per_author.c.created_at.desc(), per_author.c.id.desc())
        .limit(limit)
    )


_RECENT_POSTS_OF_AUTHORS: Final = _recent_posts_of_authors_statement(_POST_COLUMNS)
_RECENT_POST_KEYS_OF_AUTHORS: Final = _recent_posts_of_authors_statement((Post.id, Post.created_at))


async def recent_posts_of_authors(
    session: AsyncSession, author_ids: Iterable[uuid.UUID], *, since: datetime, limit: int
) -> list[PostRow]:
    """The newest live, feed-eligible public and followers-only posts of the
    authors created at or after ``since``: at most ``limit``, newest first.

    One index range scan of ``ix_posts_author_id_created_at`` per author (a
    ``LATERAL`` subquery limited to ``limit`` rows each), merged and cut to
    ``limit``, so the cost does not grow with the authors' older posts.
    """
    authors = sorted(set(author_ids))
    if not authors or limit < 1:
        return []
    rows = await session.execute(
        _RECENT_POSTS_OF_AUTHORS, {"author_ids": authors, "since": since, "limit": limit}
    )
    return [_post_row(row) for row in rows]


async def recent_post_keys_of_authors(
    session: AsyncSession, author_ids: Iterable[uuid.UUID], *, since: datetime, limit: int
) -> list[tuple[uuid.UUID, datetime]]:
    """``(post_id, created_at)`` of exactly the posts :func:`recent_posts_of_authors`
    returns, in the same order: what rebuilding a timeline needs, at a fraction of
    the cost of whole rows (hundreds of rows per cold timeline)."""
    authors = sorted(set(author_ids))
    if not authors or limit < 1:
        return []
    rows = await session.execute(
        _RECENT_POST_KEYS_OF_AUTHORS, {"author_ids": authors, "since": since, "limit": limit}
    )
    return [(row.id, row.created_at) for row in rows]


def _recent_public_posts_query(
    columns: tuple[Any, ...], *, since: datetime, limit: int
) -> sa.Select[Any]:
    return (
        sa.select(*columns)
        .where(
            Post.deleted_at.is_(None),
            Post.visibility == ContentVisibility.PUBLIC,
            Post.is_feed_eligible,
            Post.created_at >= since,
        )
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(limit)
    )


async def recent_public_posts(
    session: AsyncSession, *, since: datetime, limit: int
) -> list[PostRow]:
    """The newest live, feed-eligible public posts created at or after ``since``
    (at most ``limit``, newest first; ``ix_posts_public_created_at``)."""
    if limit < 1:
        return []
    rows = await session.execute(
        _recent_public_posts_query(_POST_COLUMNS, since=since, limit=limit)
    )
    return [_post_row(row) for row in rows]


async def recent_public_post_keys(
    session: AsyncSession, *, since: datetime, limit: int
) -> list[tuple[uuid.UUID, datetime]]:
    """``(post_id, created_at)`` of exactly the posts :func:`recent_public_posts`
    returns, in the same order (timeline rebuilds)."""
    if limit < 1:
        return []
    rows = await session.execute(
        _recent_public_posts_query((Post.id, Post.created_at), since=since, limit=limit)
    )
    return [(row.id, row.created_at) for row in rows]


# --- Follow graph ---------------------------------------------------------------------------


def _accepted() -> sa.ColumnElement[bool]:
    return Follow.status == FollowStatus.ACCEPTED


async def iter_accepted_follower_ids(
    session: AsyncSession, author_id: uuid.UUID, *, batch_size: int
) -> AsyncIterator[list[uuid.UUID]]:
    """The author's accepted followers in batches of at most ``batch_size``,
    in follower id order (keyset: each batch starts after the last id of the
    previous one, so concurrent follows/unfollows never repeat or skip a
    follower that exists throughout)."""
    if batch_size < 1:
        msg = "batch_size must be >= 1"
        raise ValueError(msg)
    after: uuid.UUID | None = None
    while True:
        query = sa.select(Follow.follower_id).where(Follow.followee_id == author_id, _accepted())
        if after is not None:
            query = query.where(Follow.follower_id > after)
        batch = list(await session.scalars(query.order_by(Follow.follower_id).limit(batch_size)))
        if not batch:
            return
        yield batch
        if len(batch) < batch_size:
            return
        after = batch[-1]


async def accepted_followee_ids(session: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Users the user follows (accepted)."""
    rows = await session.scalars(
        sa.select(Follow.followee_id).where(Follow.follower_id == user_id, _accepted())
    )
    return set(rows)


async def mutual_followee_ids(session: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Users the user follows and who follow the user back (both accepted)."""
    back = aliased(Follow)
    rows = await session.scalars(
        sa.select(Follow.followee_id)
        .join(
            back,
            sa.and_(
                back.follower_id == Follow.followee_id,
                back.followee_id == Follow.follower_id,
                back.status == FollowStatus.ACCEPTED,
            ),
        )
        .where(Follow.follower_id == user_id, _accepted())
    )
    return set(rows)


@dataclass(frozen=True, slots=True)
class ViewerRelations:
    """A user's relations as a feed reader: accepted followees, the mutual ones
    among them (they follow back, accepted) and the users in a block relation
    with them (either direction)."""

    followee_ids: frozenset[uuid.UUID]
    mutual_ids: frozenset[uuid.UUID]
    blocked_ids: frozenset[uuid.UUID]


_FOLLOWEE: Final = 1
_MUTUAL: Final = 2
_BLOCKED: Final = 3


def _viewer_relations_statement() -> sa.CompoundSelect[Any]:
    user = sa.bindparam("user_id", type_=Follow.follower_id.type)
    back = aliased(Follow)
    follows_back = sa.exists().where(
        back.follower_id == Follow.followee_id,
        back.followee_id == Follow.follower_id,
        back.status == FollowStatus.ACCEPTED,
    )
    followees = sa.select(
        Follow.followee_id.label("other"),
        sa.case((follows_back, _MUTUAL), else_=_FOLLOWEE).label("relation"),
    ).where(Follow.follower_id == user, _accepted())
    blocked = sa.select(UserBlock.blocked_id, sa.literal(_BLOCKED)).where(
        UserBlock.blocker_id == user
    )
    blocking = sa.select(UserBlock.blocker_id, sa.literal(_BLOCKED)).where(
        UserBlock.blocked_id == user
    )
    return sa.union_all(followees, blocked, blocking)


# Built once: every feed request runs it (see app.core.orm.uuid_array_param).
_VIEWER_RELATIONS: Final = _viewer_relations_statement()


async def viewer_relations(session: AsyncSession, user_id: uuid.UUID) -> ViewerRelations:
    """:func:`accepted_followee_ids`, :func:`mutual_followee_ids` and
    :func:`block_relations` of the user in one query."""
    followees: set[uuid.UUID] = set()
    mutuals: set[uuid.UUID] = set()
    blocked: set[uuid.UUID] = set()
    for other, relation in await session.execute(_VIEWER_RELATIONS, {"user_id": user_id}):
        if relation == _BLOCKED:
            blocked.add(other)
            continue
        followees.add(other)
        if relation == _MUTUAL:
            mutuals.add(other)
    return ViewerRelations(
        followee_ids=frozenset(followees),
        mutual_ids=frozenset(mutuals),
        blocked_ids=frozenset(blocked),
    )


async def is_accepted_follower(
    session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> bool:
    """Whether ``follower_id`` follows ``followee_id`` (accepted)."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(
            Follow.follower_id == follower_id, Follow.followee_id == followee_id, _accepted()
        )
    )
    return bool(found)


async def accepted_follower_count_capped(
    session: AsyncSession, author_ids: Iterable[uuid.UUID], *, cap: int
) -> dict[uuid.UUID, int]:
    """Accepted follower count of every author, counting at most ``cap`` per author.

    ``min(count, cap)`` for each id in ``author_ids`` (0 for authors without
    followers): a ``LATERAL`` subquery reads at most ``cap`` index entries
    of ``ix_follows_followee_id_status`` per author, so a celebrity with a
    million followers costs the same as one with ``cap``.
    """
    if cap < 1:
        msg = "cap must be >= 1"
        raise ValueError(msg)
    authors = sorted(set(author_ids))
    if not authors:
        return {}
    author_list = sa.values(sa.column("author_id", sa.Uuid()), name="authors").data(
        [(author,) for author in authors]
    )
    capped = (
        sa.select(sa.literal(1).label("one"))
        .where(Follow.followee_id == author_list.c.author_id, _accepted())
        .limit(cap)
        .lateral("capped")
    )
    rows = await session.execute(
        sa.select(author_list.c.author_id, sa.func.count(capped.c.one))
        .select_from(author_list.outerjoin(capped, sa.true()))
        .group_by(author_list.c.author_id)
    )
    counts = {row[0]: int(row[1]) for row in rows}
    return {author: counts.get(author, 0) for author in authors}


# --- Blocks ---------------------------------------------------------------------------------


async def block_relations(session: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Users the user blocked and users who blocked the user."""
    blocked = sa.select(UserBlock.blocked_id.label("other")).where(UserBlock.blocker_id == user_id)
    blocking = sa.select(UserBlock.blocker_id.label("other")).where(UserBlock.blocked_id == user_id)
    rows = await session.scalars(sa.union(blocked, blocking))
    return set(rows)


async def is_blocked_between(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> bool:
    """Whether either user blocked the other."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(
            sa.or_(
                sa.and_(UserBlock.blocker_id == a, UserBlock.blocked_id == b),
                sa.and_(UserBlock.blocker_id == b, UserBlock.blocked_id == a),
            )
        )
    )
    return bool(found)


# --- Viewer state ---------------------------------------------------------------------------


async def liked_post_ids(
    session: AsyncSession, user_id: uuid.UUID, post_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The posts among ``post_ids`` the user liked."""
    if not post_ids:
        return set()
    rows = await session.scalars(
        sa.select(Like.post_id).where(Like.user_id == user_id, uuid_in(Like.post_id, set(post_ids)))
    )
    return set(rows)


async def bookmarked_post_ids(
    session: AsyncSession, user_id: uuid.UUID, post_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The posts among ``post_ids`` the user bookmarked."""
    if not post_ids:
        return set()
    rows = await session.scalars(
        sa.select(Bookmark.post_id).where(
            Bookmark.user_id == user_id, uuid_in(Bookmark.post_id, set(post_ids))
        )
    )
    return {post_id for post_id in rows if post_id is not None}


# --- Profile privacy ------------------------------------------------------------------------


async def can_view_profile(
    session: AsyncSession, viewer_id: uuid.UUID | None, owner_id: uuid.UUID
) -> bool:
    """Whether ``viewer_id`` (``None``: anonymous) may see ``owner_id``'s profile resources.

    The owner always may. Otherwise: never for a non-active or anonymised
    owner, never when either user blocked the other; a ``public`` profile is
    visible to everyone else, a ``followers`` or ``private`` profile only to
    accepted followers (a private profile accepts followers through follow
    requests, so a pending request grants nothing).
    """
    if viewer_id is not None and viewer_id == owner_id:
        return True
    if not await auth_service.is_active_user(session, owner_id):
        return False
    if viewer_id is not None and await is_blocked_between(session, viewer_id, owner_id):
        return False
    preferences = (await settings_service.privacy_preferences(session, [owner_id]))[owner_id]
    if preferences.profile_visibility is ProfileVisibility.PUBLIC:
        return True
    return viewer_id is not None and await is_accepted_follower(session, viewer_id, owner_id)
