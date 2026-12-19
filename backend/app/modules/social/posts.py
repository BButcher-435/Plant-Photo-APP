"""Posts, likes, bookmarks and saved items (internal module of ``social``).

States (contract 7.3.2)
-----------------------
A post is ``published``, ``held`` (waiting for a moderator) or ``removed``
(taken down by a moderator); ``is_feed_eligible`` is true exactly when it is
``published`` (CHECK) and every write sets both. Every transition runs under
``SELECT ... FOR UPDATE`` on the post, and ``revision`` grows in the same
UPDATE as every change of ``status``, ``visibility`` or ``deleted_at`` (never
for counters or body edits): the feed's Redis writes are guarded by it.
"Counted" means live and ``published``; the author's ``post_count`` follows
in the same transaction (``auth.adjust_profile_counters``). A deleted post is
final. :func:`post_transition` is the table of the transitions after creation
(target state, ``post_count`` delta, event).

Visibility (contract 7.2)
-------------------------
:func:`post_visible`: the post is live, and either the viewer is its author
(any status), or it is ``published``, its author is viewable
(:func:`~app.modules.social.graph.viewable_authors`), its EFFECTIVE visibility
(the stricter of the post's and its observation's) is public, or
followers-only with the viewer an accepted follower, and an observation
post's observation is visible to the viewer
(``observations.cards_visible_to``). Interactions (like, comment, bookmark)
additionally need ``published``, also for the author.

Counters
--------
``like_count`` and ``bookmark_count`` change with one guarded ``UPDATE ...
RETURNING`` per new row (a like on a post that is no longer live and
published changes nothing) and ``GREATEST(count - 1, 0)`` per removed row.
They never touch ``revision``: the feed reads them from PostgreSQL.

Photos
------
Post photos live in the private bucket and are served as presigned links
after the request's visibility check (decision D71). A media asset belongs
to at most one post (``uq_post_media_media_id``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Literal

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import viewer as core_viewer
from app.core.enums import ContentVisibility
from app.core.moderation import RuleFinding
from app.core.orm import uuid7, uuid_array_param, uuid_in
from app.events.events import PostLiked, PostStateChanged
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.social.enums import ContentStatus, PostKind, ReportTargetType
from app.modules.social.errors import (
    BookmarkNotFoundError,
    InvalidPostError,
    MediaAlreadyUsedError,
    PostNotFoundError,
    PostRemovedError,
    VisibilityNotEditableError,
)
from app.modules.social.graph import viewable_authors
from app.modules.social.holds import (
    MODERATOR_REASON,
    has_open_report,
    held_reason,
    hold_for_review,
)
from app.modules.social.models import Bookmark, Like, Post, PostMedia
from app.modules.social.paging import Key, ScanResult, scan_page
from app.modules.social.records import (
    POST_COLUMNS,
    SHAREABLE_VISIBILITIES,
    PostRef,
    PostRow,
    ViewedPost,
    post_row,
)

logger = structlog.get_logger(__name__)

USER_POSTS_CURSOR_SCOPE: Final = "social.user_posts"
SAVED_CURSOR_SCOPE: Final = "social.saved"
# The partial unique index of live observation shares (``uq_posts_observation_share``).
_LIVE_SHARE_PREDICATE: Final = sa.text("kind = 'observation' AND deleted_at IS NULL")
_POST_BOOKMARK_PREDICATE: Final = sa.text("post_id IS NOT NULL")
_SPECIES_BOOKMARK_PREDICATE: Final = sa.text("species_id IS NOT NULL")
# Strictness of a content visibility (the effective visibility is the strictest).
_STRICTNESS: Final[Mapping[ContentVisibility, int]] = {
    ContentVisibility.PUBLIC: 0,
    ContentVisibility.FOLLOWERS: 1,
    ContentVisibility.PRIVATE: 2,
}

SavedKind = Literal["all", "post", "species"]
StateChange = Literal["published", "held", "removed", "restored", "deleted", "visibility_changed"]


class _Unset:
    """Marker: a field the caller did not send."""


UNSET: Final = _Unset()


def _post_delta(
    author_id: uuid.UUID, change: int
) -> dict[uuid.UUID, auth_service.ProfileCounterDelta]:
    return {author_id: auth_service.ProfileCounterDelta(posts=change)}


def _state_changed(post: PostRow, change: StateChange) -> PostStateChanged:
    return PostStateChanged.model_validate(
        {"post_id": post.id, "author_id": post.author_id, "change": change}
    )


# --- Observation share posts (Phase 3, with counters and revisions) ------------------------


def _observation_shares(observation_id: uuid.UUID) -> sa.Select[Any]:
    """The observation's share posts, the live one first, then newest first."""
    return (
        sa.select(*POST_COLUMNS)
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
    A new share is ``published`` and adds 1 to its author's ``post_count``.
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
        await auth_service.adjust_profile_counters(session, _post_delta(author_id, 1))
        return PostRef(post_id=inserted, created=True)
    existing = (await session.execute(_observation_shares(observation_id).limit(1))).first()
    if existing is None or existing.deleted_at is not None:
        return None
    return PostRef(post_id=existing.id, created=False)


async def remove_observation_post(
    session: AsyncSession, observation_id: uuid.UUID
) -> PostRow | None:
    """Soft-delete the observation's live share post, if any.

    Bumps its ``revision`` and subtracts 1 from the author's ``post_count``
    when the deleted post was published (no event: the feed consumer calling
    it withdraws the post itself). Returns the observation's latest share
    post (now deleted, or deleted by an earlier call), so a retried delete
    still knows its ``id``, ``author_id`` and ``visibility``; ``None`` if it
    never had one.
    """
    removed = (
        await session.execute(
            sa.update(Post)
            .where(
                Post.observation_id == observation_id,
                Post.kind == PostKind.OBSERVATION,
                Post.deleted_at.is_(None),
            )
            .values(deleted_at=sa.func.now(), revision=Post.revision + 1)
            .returning(Post.author_id, Post.status)
            .execution_options(synchronize_session=False)
        )
    ).first()
    if removed is not None and ContentStatus(removed.status) is ContentStatus.PUBLISHED:
        await auth_service.adjust_profile_counters(session, _post_delta(removed.author_id, -1))
    latest = (await session.execute(_observation_shares(observation_id).limit(1))).first()
    return post_row(latest) if latest is not None else None


async def touch_observation_post(
    session: AsyncSession, observation_id: uuid.UUID, *, visibility: ContentVisibility
) -> PostRow | None:
    """Bump the live share post's ``revision`` after its observation's visibility changed.

    The post's visibility becomes the observation's when that is public or
    followers-only (left as it is when private: the feed hides the post by
    its effective visibility). ``None`` when the observation has no live
    share. Used by the feed consumer of ``observation.visibility_changed``.
    """
    target = ContentVisibility(visibility)
    values: dict[str, Any] = {"revision": Post.revision + 1}
    if target in SHAREABLE_VISIBILITIES:
        values["visibility"] = target
    row = (
        await session.execute(
            sa.update(Post)
            .where(
                Post.observation_id == observation_id,
                Post.kind == PostKind.OBSERVATION,
                Post.deleted_at.is_(None),
            )
            .values(**values)
            .returning(*POST_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).first()
    return post_row(row) if row is not None else None


# --- Reads ----------------------------------------------------------------------------------

# Built once (anonymous explore pages run it on every request).
_POSTS: Final = sa.select(*POST_COLUMNS).where(Post.id == sa.any_(uuid_array_param("post_ids")))


async def get_posts(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, PostRow]:
    """:class:`PostRow` of the existing posts among ``ids`` (deleted ones included)."""
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_POSTS, {"post_ids": wanted})
    return {row.id: post_row(row) for row in rows}


def _posts_for_viewer_statement() -> sa.Select[Any]:
    viewer = sa.bindparam("viewer_id", type_=Like.user_id.type)
    liked = sa.exists().where(Like.post_id == Post.id, Like.user_id == viewer)
    bookmarked = sa.exists().where(Bookmark.post_id == Post.id, Bookmark.user_id == viewer)
    return sa.select(*POST_COLUMNS, liked.label("liked"), bookmarked.label("bookmarked")).where(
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
        row.id: ViewedPost(post=post_row(row), liked=row.liked, bookmarked=row.bookmarked)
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


_RECENT_POSTS_OF_AUTHORS: Final = _recent_posts_of_authors_statement(POST_COLUMNS)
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
    return [post_row(row) for row in rows]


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
    rows = await session.execute(_recent_public_posts_query(POST_COLUMNS, since=since, limit=limit))
    return [post_row(row) for row in rows]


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


async def viewer_post_states(
    session: AsyncSession, user_id: uuid.UUID, post_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[bool, bool]]:
    """``(liked, bookmarked)`` of the user for each of ``post_ids`` (one query)."""
    wanted = list(set(post_ids))
    if not wanted:
        return {}
    likes = sa.select(Like.post_id.label("post_id"), sa.literal(1).label("what")).where(
        Like.user_id == user_id, uuid_in(Like.post_id, wanted)
    )
    bookmarks = sa.select(Bookmark.post_id, sa.literal(2)).where(
        Bookmark.user_id == user_id, uuid_in(Bookmark.post_id, wanted)
    )
    states = dict.fromkeys(wanted, (False, False))
    result: Any = await session.execute(sa.union_all(likes, bookmarks))
    for row in result:
        post_id: uuid.UUID = row[0]
        liked, bookmarked = states[post_id]
        states[post_id] = (liked or row[1] == 1, bookmarked or row[1] == 2)
    return states


async def find_posts_by_media(
    session: AsyncSession, media_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PostRow]:
    """Media id -> the post whose ``post_media`` references it (deleted posts included);
    unreferenced ids are absent."""
    if not media_ids:
        return {}
    rows = await session.execute(
        sa.select(PostMedia.media_id, *POST_COLUMNS)
        .join(Post, Post.id == PostMedia.post_id)
        .where(uuid_in(PostMedia.media_id, set(media_ids)))
    )
    return {row.media_id: post_row(row) for row in rows}


async def post_media_ids(
    session: AsyncSession, post_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, ...]]:
    """Post id -> its media ids in position order (posts without photos are absent)."""
    if not post_ids:
        return {}
    rows = await session.execute(
        sa.select(PostMedia.post_id, PostMedia.media_id)
        .where(uuid_in(PostMedia.post_id, set(post_ids)))
        .order_by(PostMedia.post_id, PostMedia.position)
    )
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {}
    for post_id, media_id in rows:
        grouped.setdefault(post_id, []).append(media_id)
    return {post_id: tuple(items) for post_id, items in grouped.items()}


@dataclass(frozen=True, slots=True)
class PostCounters:
    """The engagement counters of a post (feed ranking reads them from PostgreSQL)."""

    likes: int
    comments: int
    bookmarks: int


_POST_COUNTERS: Final = sa.select(
    Post.id, Post.like_count, Post.comment_count, Post.bookmark_count
).where(Post.id == sa.any_(uuid_array_param("post_ids")))


async def post_counters(
    session: AsyncSession, post_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PostCounters]:
    """The counters of the existing posts among ``post_ids`` (one query)."""
    if not post_ids:
        return {}
    rows = await session.execute(_POST_COUNTERS, {"post_ids": list(set(post_ids))})
    return {
        row.id: PostCounters(
            likes=row.like_count, comments=row.comment_count, bookmarks=row.bookmark_count
        )
        for row in rows
    }


async def author_post_rows(
    session: AsyncSession, author_id: uuid.UUID, *, after: uuid.UUID | None, limit: int
) -> list[PostRow]:
    """Every post of the author (deleted ones included), in id order after ``after``."""
    query = sa.select(*POST_COLUMNS).where(Post.author_id == author_id)
    if after is not None:
        query = query.where(Post.id > after)
    rows = await session.execute(query.order_by(Post.id).limit(limit))
    return [post_row(row) for row in rows]


# --- Visibility -----------------------------------------------------------------------------


def effective_visibility(
    post: PostRow, card: observations_service.ObservationCard | None
) -> ContentVisibility:
    """The stricter of the post's and (for an observation post) its observation's visibility."""
    if card is None or _STRICTNESS[card.visibility] <= _STRICTNESS[post.visibility]:
        return post.visibility
    return card.visibility


def post_visible(
    viewer: core_viewer.ViewerRelations,
    post: PostRow,
    *,
    author_viewable: bool,
    card: observations_service.ObservationCard | None,
    interact: bool = False,
) -> bool:
    """The post visibility rule over known facts (pure; module docstring).

    ``author_viewable`` is :func:`~app.modules.social.graph.author_is_viewable`
    for the post's author; ``card`` is the observation's card when the
    observation is visible to the viewer (``None`` otherwise, and for posts
    without an observation). ``interact`` adds the ``published`` requirement
    for the author too.
    """
    published = post.status is ContentStatus.PUBLISHED
    if post.is_deleted or (interact and not published):
        return False
    if viewer.is_self(post.author_id):
        return True
    if not published or not author_viewable:
        return False
    if post.observation_id is not None and card is None:
        return False
    visibility = effective_visibility(post, card)
    return visibility is ContentVisibility.PUBLIC or (
        visibility is ContentVisibility.FOLLOWERS and viewer.follows(post.author_id)
    )


async def visible_posts(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    post_ids: Collection[uuid.UUID],
    *,
    interact: bool = False,
) -> dict[uuid.UUID, PostRow]:
    """The posts among ``post_ids`` the viewer may see (``interact``: and interact with).

    A fixed number of queries: posts, author briefs and profile privacy,
    observation cards (with the owners' state for followers-only ones).
    """
    posts = await get_posts(session, post_ids)
    candidates = [
        post
        for post in posts.values()
        if not post.is_deleted and (not interact or post.status is ContentStatus.PUBLISHED)
    ]
    others = [post for post in candidates if not viewer.is_self(post.author_id)]
    authors = await viewable_authors(session, viewer, {post.author_id for post in others})
    cards = await observations_service.cards_visible_to(
        session, viewer, {post.observation_id for post in others if post.observation_id}
    )
    return {
        post.id: post
        for post in candidates
        if post_visible(
            viewer,
            post,
            author_viewable=post.author_id in authors,
            card=cards.get(post.observation_id) if post.observation_id is not None else None,
            interact=interact,
        )
    }


async def visible_post(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    post_id: uuid.UUID,
    *,
    interact: bool = False,
) -> PostRow:
    """The post if the viewer may see it (``interact``: and interact with); else 404."""
    post = (await visible_posts(session, viewer, [post_id], interact=interact)).get(post_id)
    if post is None:
        raise PostNotFoundError
    return post


# --- State transitions (contract 7.3.2) ------------------------------------------------------


class PostTrigger(StrEnum):
    """What changes a stored post's state."""

    HOLD = "hold"  # a body edit that moderation holds (REVIEW or unavailable)
    REMOVE = "remove"  # a moderator removes it
    RESTORE = "restore"  # a moderator restores it
    DELETE = "delete"  # its author deletes it


@dataclass(frozen=True, slots=True)
class PostTransition:
    """The result of a transition: the new state, the author's ``post_count``
    delta and the ``post.state_changed`` change it records."""

    status: ContentStatus
    deleted: bool
    post_count: int
    change: StateChange


def post_transition(post: PostRow, trigger: PostTrigger) -> PostTransition | None:
    """The transition of ``post`` on ``trigger``; ``None`` when nothing changes (pure).

    A deleted post is final. Hold: ``published`` -> ``held`` (-1, ``held``);
    a held or removed post stays as it is. Remove: ``published`` or ``held``
    -> ``removed`` (-1 when it was published, ``removed``). Restore: ``held``
    or ``removed`` -> ``published`` (+1, ``restored``). Delete: any live post
    -> deleted (-1 when it was counted, ``deleted``).
    """
    if post.is_deleted:
        return None
    published = post.status is ContentStatus.PUBLISHED
    lost = -1 if post.is_counted else 0
    match trigger:
        case PostTrigger.HOLD if published:
            return PostTransition(ContentStatus.HELD, False, -1, "held")
        case PostTrigger.REMOVE if post.status is not ContentStatus.REMOVED:
            return PostTransition(ContentStatus.REMOVED, False, lost, "removed")
        case PostTrigger.RESTORE if not published:
            return PostTransition(ContentStatus.PUBLISHED, False, 1, "restored")
        case PostTrigger.DELETE:
            return PostTransition(post.status, True, lost, "deleted")
        case _:
            return None


# --- Creating, editing and deleting ---------------------------------------------------------


def check_post_draft(
    *,
    kind: PostKind,
    body: str | None,
    visibility: ContentVisibility,
    media_ids: Sequence[uuid.UUID],
    max_photos: int,
) -> None:
    """422 ``invalid_post`` unless the fields fit the kind (contract 7.3.3, decision D3).

    A photo post has 1..``max_photos`` distinct photos and an optional
    caption; a note has text and no photos; both are public or followers-only.
    """
    if kind not in (PostKind.PHOTO, PostKind.NOTE):
        raise InvalidPostError
    if visibility not in SHAREABLE_VISIBILITIES:
        raise InvalidPostError
    if len(set(media_ids)) != len(media_ids):
        raise InvalidPostError
    if kind is PostKind.PHOTO and not 1 <= len(media_ids) <= max_photos:
        raise InvalidPostError
    if kind is PostKind.NOTE and (media_ids or body is None):
        raise InvalidPostError


async def reused_photo_post(
    session: AsyncSession, *, author_id: uuid.UUID, media_ids: Sequence[uuid.UUID]
) -> PostRow | None:
    """The reuse check of a photo post (contract 15.5 step 1; read only, discards nothing).

    ``None`` when no media of the request is referenced. The caller's live
    post referencing exactly these media in this order is returned (an
    idempotent re-submit). Otherwise 404 ``media_not_found`` when another
    user's post references one of them, else 409 ``media_already_used``.
    """
    refs = await find_posts_by_media(session, media_ids)
    if not refs:
        return None
    posts = {post.id: post for post in refs.values()}
    if len(refs) == len(media_ids) and len(posts) == 1:
        (post,) = posts.values()
        if post.author_id == author_id and not post.is_deleted:
            stored = (await post_media_ids(session, [post.id])).get(post.id)
            if stored == tuple(media_ids):
                return post
    if any(post.author_id != author_id for post in posts.values()):
        raise media_service.MediaNotFoundError
    raise MediaAlreadyUsedError


async def create_post(
    session: AsyncSession,
    *,
    author_id: uuid.UUID,
    kind: PostKind,
    body: str | None,
    visibility: ContentVisibility,
    media_ids: Sequence[uuid.UUID] = (),
    hold: RuleFinding | None = None,
) -> PostRow:
    """Insert a photo or note post (contract 7.3.3 / 15.5 step 4); the caller commits.

    ``published`` (author's ``post_count`` + 1, ``post.state_changed``
    ``published``), or ``held`` with a system report when ``hold`` is given.
    Photo posts get their ``post_media`` rows (positions 0..n-1) and
    ``media.mark_attached``. A concurrent post that already took one of the
    media raises ``IntegrityError`` (``uq_post_media_media_id``) at the
    ``post_media`` insert; a discarded media raises ``MediaNotFoundError``:
    the caller rolls back.
    """
    status = ContentStatus.HELD if hold is not None else ContentStatus.PUBLISHED
    row = (
        await session.execute(
            pg_insert(Post)
            .values(
                id=uuid7(),
                author_id=author_id,
                kind=kind,
                body=body,
                visibility=visibility,
                status=status,
                is_feed_eligible=status is ContentStatus.PUBLISHED,
                moderation_reason=held_reason(hold) if hold is not None else None,
            )
            .returning(*POST_COLUMNS)
        )
    ).one()
    post = post_row(row)
    if media_ids:
        await session.execute(
            pg_insert(PostMedia),
            [
                {"post_id": post.id, "media_id": media_id, "position": position}
                for position, media_id in enumerate(media_ids)
            ],
        )
        await media_service.mark_attached(session, media_ids)
    if hold is None:
        await auth_service.adjust_profile_counters(session, _post_delta(author_id, 1))
        record_event(session, _state_changed(post, "published"))
    else:
        await hold_for_review(
            session,
            target_type=ReportTargetType.POST,
            target_id=post.id,
            owner_id=author_id,
            finding=hold,
        )
    logger.info("post_created", post_id=str(post.id), kind=kind.value, status=status.value)
    return post


async def lock_post(session: AsyncSession, post_id: uuid.UUID) -> PostRow | None:
    """The post, locked ``FOR UPDATE`` until the transaction ends; ``None`` if unknown."""
    row = (
        await session.execute(sa.select(*POST_COLUMNS).where(Post.id == post_id).with_for_update())
    ).first()
    return post_row(row) if row is not None else None


def check_post_edit(
    post: PostRow | None,
    *,
    author_id: uuid.UUID,
    body: str | _Unset | None,
    visibility: ContentVisibility | None,
) -> PostRow:
    """The checks of ``PATCH /posts/{post_id}`` (contract 7.3.5) over a read post.

    404 ``post_not_found`` unless it is the caller's live post; 409
    ``post_removed`` for a removed post; 422 ``visibility_not_editable`` for
    a visibility change of an observation post; 422 ``invalid_post`` for a
    private visibility or a null note body.
    """
    if post is None or post.author_id != author_id or post.is_deleted:
        raise PostNotFoundError
    if post.status is ContentStatus.REMOVED:
        raise PostRemovedError
    if visibility is not None:
        if post.kind is PostKind.OBSERVATION:
            raise VisibilityNotEditableError
        if visibility not in SHAREABLE_VISIBILITIES:
            raise InvalidPostError
    if post.kind is PostKind.NOTE and body is None:
        raise InvalidPostError
    return post


async def edit_post(
    session: AsyncSession,
    *,
    post_id: uuid.UUID,
    author_id: uuid.UUID,
    body: str | _Unset | None = UNSET,
    visibility: ContentVisibility | None = None,
    hold: RuleFinding | None = None,
) -> PostRow:
    """Apply a caption/body and/or visibility edit under the post lock; the caller commits.

    ``hold`` is the moderation finding of the new body (contract 7.1.3): a
    published post moves to ``held`` (``post_count`` - 1, ``post.state_changed``
    ``held``, system report); a held post stays held (a clean edit never
    publishes it). ``edited_at`` is set when the body changes. A visibility
    change records ``visibility_changed``. Status and visibility changes bump
    ``revision``.
    """
    post = check_post_edit(
        await lock_post(session, post_id), author_id=author_id, body=body, visibility=visibility
    )
    values: dict[str, Any] = {}
    events: list[StateChange] = []
    body_changed = not isinstance(body, _Unset) and body != post.body
    if body_changed:
        values["body"] = body
        values["edited_at"] = sa.func.now()
    transition = None
    if body_changed and hold is not None:
        transition = post_transition(post, PostTrigger.HOLD)
        if transition is not None:
            values.update(
                status=transition.status,
                is_feed_eligible=False,
                moderation_reason=held_reason(hold),
            )
            events.append(transition.change)
        await hold_for_review(
            session,
            target_type=ReportTargetType.POST,
            target_id=post.id,
            owner_id=author_id,
            finding=hold,
        )
    visibility_change = visibility is not None and visibility is not post.visibility
    if visibility_change:
        values["visibility"] = visibility
        if not events:
            events.append("visibility_changed")
    if transition is not None or visibility_change:
        values["revision"] = Post.revision + 1
    if not values:
        return post
    row = (
        await session.execute(
            sa.update(Post)
            .where(Post.id == post.id)
            .values(updated_at=sa.func.now(), **values)
            .returning(*POST_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    updated = post_row(row)
    if transition is not None and transition.post_count:
        await auth_service.adjust_profile_counters(
            session, _post_delta(author_id, transition.post_count)
        )
    for change in events:
        record_event(session, _state_changed(updated, change))
    return updated


def _wiped_body(post: PostRow) -> str | None:
    """The body of a wiped post: ``''`` for notes (CHECK ``note_has_body``), else NULL."""
    return "" if post.kind is PostKind.NOTE else None


async def _wipe_post(session: AsyncSession, post: PostRow) -> None:
    """Remove a deleted post's content: its body and its photos (discarded media)."""
    await session.execute(
        sa.update(Post)
        .where(Post.id == post.id)
        .values(body=_wiped_body(post))
        .execution_options(synchronize_session=False)
    )
    media = (await post_media_ids(session, [post.id])).get(post.id, ())
    if media:
        await media_service.discard_media(session, media)


async def delete_post(
    session: AsyncSession, *, post_id: uuid.UUID, author_id: uuid.UUID
) -> PostRow | None:
    """``DELETE /posts/{post_id}`` by its author; the deleted post, ``None`` if it already was.

    404 ``post_not_found`` unless the post is the caller's. Under the post
    lock: ``deleted_at``, ``revision`` + 1, ``post_count`` - 1 when it was
    counted; the content is wiped at once unless the post has an open report
    (decision D14: then on ``release``); records ``post.state_changed``
    ``deleted``. The caller commits.
    """
    post = await lock_post(session, post_id)
    if post is None or post.author_id != author_id:
        raise PostNotFoundError
    transition = post_transition(post, PostTrigger.DELETE)
    if transition is None:
        return None
    row = (
        await session.execute(
            sa.update(Post)
            .where(Post.id == post.id)
            .values(deleted_at=sa.func.now(), revision=Post.revision + 1)
            .returning(*POST_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    deleted = post_row(row)
    if transition.post_count:
        await auth_service.adjust_profile_counters(
            session, _post_delta(author_id, transition.post_count)
        )
    if not await has_open_report(session, ReportTargetType.POST, post.id):
        await _wipe_post(session, deleted)
    record_event(session, _state_changed(deleted, transition.change))
    logger.info("post_deleted", post_id=str(post.id))
    return deleted


async def set_post_status_by_moderator(
    session: AsyncSession, *, post_id: uuid.UUID, moderator_id: uuid.UUID, restore: bool
) -> PostRow:
    """Remove (``restore=False``) or restore a post as a moderator; the caller commits.

    Remove: ``published`` or ``held`` -> ``removed`` (reason ``moderator``,
    ``post_count`` - 1 when it was published, ``post.state_changed``
    ``removed``). Restore: ``held`` or ``removed`` -> ``published`` (reason
    cleared, ``post_count`` + 1, ``restored``). Both bump ``revision``; a
    deleted post or a post already in the target state is returned
    unchanged. 404 ``post_not_found`` for an unknown post.
    """
    post = await lock_post(session, post_id)
    if post is None:
        raise PostNotFoundError
    transition = post_transition(post, PostTrigger.RESTORE if restore else PostTrigger.REMOVE)
    if transition is None:
        return post
    row = (
        await session.execute(
            sa.update(Post)
            .where(Post.id == post.id)
            .values(
                revision=Post.revision + 1,
                updated_at=sa.func.now(),
                status=transition.status,
                is_feed_eligible=transition.status is ContentStatus.PUBLISHED,
                moderation_reason=None if restore else MODERATOR_REASON,
            )
            .returning(*POST_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    updated = post_row(row)
    if transition.post_count:
        await auth_service.adjust_profile_counters(
            session, _post_delta(post.author_id, transition.post_count)
        )
    record_event(session, _state_changed(updated, transition.change))
    logger.info(
        "post_moderated",
        post_id=str(post.id),
        moderator_id=str(moderator_id),
        change=transition.change,
    )
    return updated


async def release_deleted_post(session: AsyncSession, post_id: uuid.UUID) -> None:
    """Wipe a post its author deleted while it was reported (its last report is resolved).

    A live or unknown post is left as it is. Idempotent; the caller commits.
    """
    post = await lock_post(session, post_id)
    if post is None or not post.is_deleted:
        return
    await _wipe_post(session, post)


# --- Likes and bookmarks --------------------------------------------------------------------


async def _bump_counter(
    session: AsyncSession, post_id: uuid.UUID, column: Any, delta: int
) -> int | None:
    """``column + delta`` on a live published post (guarded); ``None`` when there is none."""
    value: int | None = await session.scalar(
        sa.update(Post)
        .where(
            Post.id == post_id,
            Post.deleted_at.is_(None),
            Post.status == ContentStatus.PUBLISHED,
        )
        .values({column: column + delta})
        .returning(column)
        .execution_options(synchronize_session=False)
    )
    return value


async def _decrement(session: AsyncSession, post_id: uuid.UUID, column: Any) -> None:
    await session.execute(
        sa.update(Post)
        .where(Post.id == post_id)
        .values({column: sa.func.greatest(column - 1, 0)})
        .execution_options(synchronize_session=False)
    )


async def _current_count(session: AsyncSession, post_id: uuid.UUID, column: Any) -> int:
    value = await session.scalar(sa.select(column).where(Post.id == post_id))
    return int(value or 0)


async def like_post(session: AsyncSession, *, user_id: uuid.UUID, post: PostRow) -> int:
    """Like an interactable post (idempotent); the resulting ``like_count``.

    A new like adds 1 with a guarded update and records ``post.liked``; a
    post that is no longer live and published raises 404 ``post_not_found``
    (the caller rolls back). A repeated like changes and records nothing.
    """
    inserted = await session.scalar(
        pg_insert(Like)
        .values(user_id=user_id, post_id=post.id)
        .on_conflict_do_nothing(index_elements=[Like.user_id, Like.post_id])
        .returning(Like.post_id)
    )
    if inserted is None:
        return await _current_count(session, post.id, Post.like_count)
    count = await _bump_counter(session, post.id, Post.like_count, 1)
    if count is None:
        raise PostNotFoundError
    record_event(session, PostLiked(post_id=post.id, author_id=post.author_id, user_id=user_id))
    return int(count)


async def unlike_post(session: AsyncSession, *, user_id: uuid.UUID, post_id: uuid.UUID) -> bool:
    """Remove the user's like if there is one (counter ``GREATEST(count - 1, 0)``)."""
    deleted = await session.scalar(
        sa.delete(Like)
        .where(Like.user_id == user_id, Like.post_id == post_id)
        .returning(Like.post_id)
        .execution_options(synchronize_session=False)
    )
    if deleted is None:
        return False
    await _decrement(session, post_id, Post.like_count)
    return True


async def bookmark_post(session: AsyncSession, *, user_id: uuid.UUID, post: PostRow) -> int:
    """Bookmark an interactable post (idempotent); the resulting ``bookmark_count``."""
    inserted = await session.scalar(
        pg_insert(Bookmark)
        .values(id=uuid7(), user_id=user_id, post_id=post.id)
        .on_conflict_do_nothing(
            index_elements=[Bookmark.user_id, Bookmark.post_id],
            index_where=_POST_BOOKMARK_PREDICATE,
        )
        .returning(Bookmark.id)
    )
    if inserted is None:
        return await _current_count(session, post.id, Post.bookmark_count)
    count = await _bump_counter(session, post.id, Post.bookmark_count, 1)
    if count is None:
        raise PostNotFoundError
    return int(count)


async def unbookmark_post(session: AsyncSession, *, user_id: uuid.UUID, post_id: uuid.UUID) -> bool:
    """Remove the user's bookmark of the post if there is one (counter clamped at 0)."""
    deleted = await session.scalar(
        sa.delete(Bookmark)
        .where(Bookmark.user_id == user_id, Bookmark.post_id == post_id)
        .returning(Bookmark.id)
        .execution_options(synchronize_session=False)
    )
    if deleted is None:
        return False
    await _decrement(session, post_id, Post.bookmark_count)
    return True


async def bookmark_species(
    session: AsyncSession, *, user_id: uuid.UUID, species_id: uuid.UUID
) -> bool:
    """Save a species card (idempotent; no counter, no event); True when new."""
    inserted = await session.scalar(
        pg_insert(Bookmark)
        .values(id=uuid7(), user_id=user_id, species_id=species_id)
        .on_conflict_do_nothing(
            index_elements=[Bookmark.user_id, Bookmark.species_id],
            index_where=_SPECIES_BOOKMARK_PREDICATE,
        )
        .returning(Bookmark.id)
    )
    return inserted is not None


async def unbookmark_species(
    session: AsyncSession, *, user_id: uuid.UUID, species_id: uuid.UUID
) -> bool:
    """Remove a saved species card if there is one."""
    deleted = await session.scalar(
        sa.delete(Bookmark)
        .where(Bookmark.user_id == user_id, Bookmark.species_id == species_id)
        .returning(Bookmark.id)
        .execution_options(synchronize_session=False)
    )
    return deleted is not None


async def bookmarked_species_ids(
    session: AsyncSession, user_id: uuid.UUID, species_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The species among ``species_ids`` the user saved."""
    if not species_ids:
        return set()
    rows = await session.scalars(
        sa.select(Bookmark.species_id).where(
            Bookmark.user_id == user_id, uuid_in(Bookmark.species_id, set(species_ids))
        )
    )
    return {species_id for species_id in rows if species_id is not None}


# --- Saved items ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SavedRow:
    """One saved item: a bookmark of a post or of a species card."""

    id: uuid.UUID
    post_id: uuid.UUID | None
    species_id: uuid.UUID | None
    saved_at: datetime


def saved_key(row: SavedRow) -> Key:
    return (row.saved_at, row.id)


async def list_saved(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    kind: SavedKind,
    after: Key | None,
    limit: int,
) -> ScanResult[SavedRow]:
    """The user's saved items, newest first (``ix_bookmarks_user_saved_page``)."""

    async def fetch(position: Key | None, count: int) -> list[SavedRow]:
        query = sa.select(
            Bookmark.id, Bookmark.post_id, Bookmark.species_id, Bookmark.created_at
        ).where(Bookmark.user_id == user_id)
        if kind == "post":
            query = query.where(Bookmark.post_id.is_not(None))
        elif kind == "species":
            query = query.where(Bookmark.species_id.is_not(None))
        if position is not None:
            query = query.where(
                sa.tuple_(Bookmark.created_at, Bookmark.id)
                < sa.tuple_(
                    sa.literal(position[0], type_=Bookmark.created_at.type),
                    sa.literal(position[1], type_=sa.Uuid()),
                )
            )
        rows = await session.execute(
            query.order_by(Bookmark.created_at.desc(), Bookmark.id.desc()).limit(count)
        )
        return [
            SavedRow(
                id=row.id, post_id=row.post_id, species_id=row.species_id, saved_at=row.created_at
            )
            for row in rows
        ]

    async def keep(rows: list[SavedRow]) -> list[SavedRow]:
        return rows

    return await scan_page(
        after=after, limit=limit, max_rounds=1, fetch=fetch, key=saved_key, keep=keep
    )


async def delete_saved(
    session: AsyncSession, *, user_id: uuid.UUID, bookmark_id: uuid.UUID
) -> None:
    """Remove one of the user's saved items (a post's counter is adjusted).

    404 ``bookmark_not_found`` for an unknown id or another user's item.
    """
    deleted = (
        await session.execute(
            sa.delete(Bookmark)
            .where(Bookmark.id == bookmark_id, Bookmark.user_id == user_id)
            .returning(Bookmark.post_id)
            .execution_options(synchronize_session=False)
        )
    ).first()
    if deleted is None:
        raise BookmarkNotFoundError
    if deleted.post_id is not None:
        await _decrement(session, deleted.post_id, Post.bookmark_count)


# --- A user's posts -------------------------------------------------------------------------


def post_key(row: PostRow) -> Key:
    return (row.created_at, row.id)


async def list_user_posts(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    author_id: uuid.UUID,
    *,
    kind: PostKind | None,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[PostRow]:
    """The author's posts the viewer may see, newest first (contract 7.3.4).

    The caller has checked ``can_view_profile``. SQL keeps live posts that
    are published (any status for the author) with an allowed visibility
    (public; followers-only for accepted followers and the author);
    observation posts are then filtered by their observation's visibility
    for the viewer, with top-up rounds.
    """
    owner = viewer.is_self(author_id)
    allowed = [ContentVisibility.PUBLIC]
    if owner or viewer.follows(author_id):
        allowed.append(ContentVisibility.FOLLOWERS)

    async def fetch(position: Key | None, count: int) -> list[PostRow]:
        query = sa.select(*POST_COLUMNS).where(
            Post.author_id == author_id,
            Post.deleted_at.is_(None),
            Post.visibility.in_(allowed),
        )
        if not owner:
            query = query.where(Post.status == ContentStatus.PUBLISHED)
        if kind is not None:
            query = query.where(Post.kind == kind)
        if position is not None:
            query = query.where(
                sa.tuple_(Post.created_at, Post.id)
                < sa.tuple_(
                    sa.literal(position[0], type_=Post.created_at.type),
                    sa.literal(position[1], type_=sa.Uuid()),
                )
            )
        rows = await session.execute(
            query.order_by(Post.created_at.desc(), Post.id.desc()).limit(count)
        )
        return [post_row(row) for row in rows]

    async def keep(rows: list[PostRow]) -> list[PostRow]:
        if owner:
            return rows
        cards = await observations_service.cards_visible_to(
            session, viewer, {row.observation_id for row in rows if row.observation_id}
        )
        return [
            row
            for row in rows
            if post_visible(
                viewer,
                row,
                author_viewable=True,
                card=cards.get(row.observation_id) if row.observation_id is not None else None,
            )
        ]

    return await scan_page(
        after=after, limit=limit, max_rounds=max_rounds, fetch=fetch, key=post_key, keep=keep
    )
