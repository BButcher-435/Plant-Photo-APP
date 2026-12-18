"""The follow graph, blocks and profile visibility (internal module of ``social``).

Follows
-------
``public`` and ``followers`` profiles accept a follow at once; a ``private``
profile turns it into a ``pending`` request (decision D15). Pending requests
grant nothing: every follow-based read considers ACCEPTED follows only.
``accepted_at`` is set exactly for accepted edges (CHECK). The profile
counters ``follower_count`` and ``following_count`` change in the same
transaction as every accepted edge (``auth.adjust_profile_counters``,
ascending user id, clamped at 0).

Pair lock
---------
Follow, unfollow, accept, decline, follower removal, block and unblock take
``pg_advisory_xact_lock(hashtextextended('social:pair:' || least(a, b) || ':'
|| greatest(a, b), 0))`` before reading the block state, so a follow never
commits after a block of the same pair. The bulk accept of a profile leaving
``private`` (:func:`accept_pending_requests`) takes no pair lock: the follows
row locks serialise it with a block's ``DELETE ... RETURNING status``.

Lock order (contract 15.6): ``users`` -> pair advisory lock ->
``user_settings`` -> follow edges -> ``user_blocks`` -> comments -> posts ->
``user_profiles`` (sorted) -> ``moderation_reports``.

Visibility
----------
:func:`can_view_profile` (one user) and :func:`viewable_authors` (a batch)
are the single rule for user-scoped content: the viewer, or an active
account in no block relation with the viewer whose profile is public or
followed by the viewer.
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

from app.core import viewer as core_viewer
from app.core.orm import uuid_array_param, uuid_in
from app.events.events import FollowAccepted, FollowCreated
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.settings import service as settings_service
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import FollowStatus
from app.modules.social.errors import (
    BlockLimitReachedError,
    CannotBlockSelfError,
    CannotFollowSelfError,
    FollowRequestNotFoundError,
)
from app.modules.social.models import Follow, UserBlock
from app.modules.social.paging import Key, ScanResult, scan_page

FOLLOWERS_CURSOR_SCOPE: Final = "social.followers"
FOLLOWING_CURSOR_SCOPE: Final = "social.following"
FOLLOW_REQUESTS_CURSOR_SCOPE: Final = "social.follow_requests"
BLOCKS_CURSOR_SCOPE: Final = "social.blocks"
# Pending requests accepted per statement by accept_pending_requests.
ACCEPT_BATCH_SIZE: Final = 1000

_PAIR_LOCK = sa.text(
    "SELECT pg_advisory_xact_lock(hashtextextended("
    "'social:pair:' || least(CAST(:a AS uuid), CAST(:b AS uuid))::text || ':' || "
    "greatest(CAST(:a AS uuid), CAST(:b AS uuid))::text, 0))"
)
# Serialises the block-limit check of one blocker (taken after the pair lock).
_BLOCKER_LOCK = sa.text(
    "SELECT pg_advisory_xact_lock(hashtextextended('social:blocks:' || CAST(:u AS uuid)::text, 0))"
)


def _accepted() -> sa.ColumnElement[bool]:
    return Follow.status == FollowStatus.ACCEPTED


# --- Follow graph reads (Phase 3) -----------------------------------------------------------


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


_IS_ACCEPTED_FOLLOWER: Final = sa.select(sa.literal(True)).where(
    Follow.follower_id == sa.bindparam("follower_id"),
    Follow.followee_id == sa.bindparam("followee_id"),
    _accepted(),
)


async def is_accepted_follower(
    session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> bool:
    """Whether ``follower_id`` follows ``followee_id`` (accepted)."""
    found = await session.scalar(
        _IS_ACCEPTED_FOLLOWER, {"follower_id": follower_id, "followee_id": followee_id}
    )
    return bool(found)


async def accepted_follower_count_capped(
    session: AsyncSession, author_ids: Iterable[uuid.UUID], *, cap: int
) -> dict[uuid.UUID, int]:
    """Accepted follower count of every author, counting at most ``cap`` per author.

    ``min(count, cap)`` for each id in ``author_ids`` (0 for authors without
    followers): a ``LATERAL`` subquery reads at most ``cap`` index entries
    of ``ix_follows_followee_status_follower`` per author, so a celebrity
    with a million followers costs the same as one with ``cap``.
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


async def load_viewer(
    session: AsyncSession, viewer_id: uuid.UUID | None
) -> core_viewer.ViewerRelations:
    """Who is looking: the viewer's accepted followees and block relations (both directions).

    One query (:func:`viewer_relations`); none for an anonymous viewer.
    """
    if viewer_id is None:
        return core_viewer.ANONYMOUS_VIEWER
    relations = await viewer_relations(session, viewer_id)
    return core_viewer.ViewerRelations(
        user_id=viewer_id,
        followee_ids=relations.followee_ids,
        blocked_ids=relations.blocked_ids - {viewer_id},
    )


# --- Blocks (Phase 3 reads) -----------------------------------------------------------------


async def block_relations(session: AsyncSession, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Users the user blocked and users who blocked the user."""
    blocked = sa.select(UserBlock.blocked_id.label("other")).where(UserBlock.blocker_id == user_id)
    blocking = sa.select(UserBlock.blocker_id.label("other")).where(UserBlock.blocked_id == user_id)
    rows = await session.scalars(sa.union(blocked, blocking))
    return set(rows)


def _build_is_blocked_between() -> sa.Select[bool]:
    a = sa.bindparam("a", type_=UserBlock.blocker_id.type)
    b = sa.bindparam("b", type_=UserBlock.blocker_id.type)
    return sa.select(sa.literal(True)).where(
        sa.or_(
            sa.and_(UserBlock.blocker_id == a, UserBlock.blocked_id == b),
            sa.and_(UserBlock.blocker_id == b, UserBlock.blocked_id == a),
        )
    )


# Built once: the messaging, profile and post paths ask this for nearly every request.
_IS_BLOCKED_BETWEEN: Final = _build_is_blocked_between()


async def is_blocked_between(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> bool:
    """Whether either user blocked the other."""
    found = await session.scalar(_IS_BLOCKED_BETWEEN, {"a": a, "b": b})
    return bool(found)


# --- Profile visibility ---------------------------------------------------------------------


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


def author_is_viewable(
    viewer: core_viewer.ViewerRelations,
    author_id: uuid.UUID,
    *,
    active: bool,
    profile_restricted: bool,
) -> bool:
    """The :func:`can_view_profile` rule over known facts (pure).

    The viewer always; otherwise an ``active`` account in no block relation
    with the viewer whose profile is public (not ``profile_restricted``) or
    followed by the viewer (accepted).
    """
    if viewer.is_self(author_id):
        return True
    if not active or viewer.blocks(author_id):
        return False
    return not profile_restricted or viewer.follows(author_id)


async def viewable_authors(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    author_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, auth_service.UserBrief]:
    """The briefs of the authors among ``author_ids`` whose profile the viewer may see.

    Batch :func:`can_view_profile` (:func:`author_is_viewable`): two queries
    (briefs, restricted profiles), the second only for active authors the
    viewer neither is nor follows.
    """
    authors = set(author_ids)
    if not authors:
        return {}
    briefs = await auth_service.get_user_briefs(session, authors)
    active = {author for author, brief in briefs.items() if brief.is_active}
    undecided = {
        author
        for author in active
        if not viewer.is_self(author) and not viewer.follows(author) and not viewer.blocks(author)
    }
    restricted = await settings_service.restricted_profile_ids(session, undecided)
    return {
        author: brief
        for author, brief in briefs.items()
        if author_is_viewable(
            viewer, author, active=author in active, profile_restricted=author in restricted
        )
    }


async def profile_visible_to(
    session: AsyncSession, viewer: core_viewer.ViewerRelations, user_id: uuid.UUID
) -> bool:
    """:func:`can_view_profile` with the viewer's relations already loaded (at most
    two queries: the account state and the profile privacy)."""
    if viewer.is_self(user_id):
        return True
    if viewer.blocks(user_id) or not await auth_service.active_user_ids(session, [user_id]):
        return False
    if viewer.follows(user_id):
        return True
    return not await settings_service.restricted_profile_ids(session, [user_id])


async def follow_statuses(
    session: AsyncSession, viewer_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, FollowStatus]:
    """The viewer's follow edge towards each of ``user_ids`` (absent: no edge). One query."""
    if not user_ids:
        return {}
    rows = await session.execute(
        sa.select(Follow.followee_id, Follow.status).where(
            Follow.follower_id == viewer_id, uuid_in(Follow.followee_id, set(user_ids))
        )
    )
    return {row.followee_id: FollowStatus(row.status) for row in rows}


@dataclass(frozen=True, slots=True)
class PairEdges:
    """The follow edges between a viewer and another user (either may be absent)."""

    outgoing: FollowStatus | None  # viewer -> user
    incoming: FollowStatus | None  # user -> viewer


async def pair_edges(session: AsyncSession, viewer_id: uuid.UUID, user_id: uuid.UUID) -> PairEdges:
    """Both follow edges between ``viewer_id`` and ``user_id`` in one query."""
    rows = await session.execute(
        sa.select(Follow.follower_id, Follow.status).where(
            sa.or_(
                sa.and_(Follow.follower_id == viewer_id, Follow.followee_id == user_id),
                sa.and_(Follow.follower_id == user_id, Follow.followee_id == viewer_id),
            )
        )
    )
    outgoing: FollowStatus | None = None
    incoming: FollowStatus | None = None
    for row in rows:
        if row.follower_id == viewer_id:
            outgoing = FollowStatus(row.status)
        else:
            incoming = FollowStatus(row.status)
    return PairEdges(outgoing=outgoing, incoming=incoming)


# --- Profile header -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProfileView:
    """What ``GET /users/{user_id}`` renders (``content_visible``: :func:`can_view_profile`)."""

    card: auth_service.ProfileCard
    profile_visibility: ProfileVisibility
    content_visible: bool
    is_self: bool
    viewer_follow_status: FollowStatus | None
    follows_viewer: bool


async def get_profile(
    session: AsyncSession, viewer: core_viewer.ViewerRelations, user_id: uuid.UUID
) -> ProfileView | None:
    """The profile header of ``user_id`` for ``viewer``, or ``None`` (404).

    ``None`` for unknown, non-active or anonymised accounts and for block
    relations in either direction. A private profile's header is visible
    (decision D16); ``content_visible`` tells whether its content is.
    """
    if viewer.blocks(user_id):
        return None
    card = (await auth_service.get_profile_cards(session, [user_id])).get(user_id)
    if card is None:
        return None
    preferences = (await settings_service.privacy_preferences(session, [user_id]))[user_id]
    visibility = preferences.profile_visibility
    content_visible = author_is_viewable(
        viewer, user_id, active=True, profile_restricted=visibility is not ProfileVisibility.PUBLIC
    )
    is_self = viewer.is_self(user_id)
    outgoing: FollowStatus | None = None
    follows_viewer = False
    if viewer.user_id is not None and not is_self:
        edges = await pair_edges(session, viewer.user_id, user_id)
        outgoing = edges.outgoing
        follows_viewer = edges.incoming is FollowStatus.ACCEPTED
    return ProfileView(
        card=card,
        profile_visibility=visibility,
        content_visible=content_visible,
        is_self=is_self,
        viewer_follow_status=outgoing,
        follows_viewer=follows_viewer,
    )


# --- Follow use cases -----------------------------------------------------------------------


async def lock_pair(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> None:
    """Take the pair's advisory lock until the transaction ends (module docstring)."""
    await session.execute(_PAIR_LOCK, {"a": a, "b": b})


async def adjust_follow_counters(
    session: AsyncSession, edges: Iterable[tuple[uuid.UUID, uuid.UUID]], *, sign: int
) -> None:
    """``following`` of each follower and ``followers`` of each followee by ``sign``."""
    followers: dict[uuid.UUID, int] = {}
    following: dict[uuid.UUID, int] = {}
    for follower_id, followee_id in edges:
        following[follower_id] = following.get(follower_id, 0) + sign
        followers[followee_id] = followers.get(followee_id, 0) + sign
    deltas = {
        user_id: auth_service.ProfileCounterDelta(
            followers=followers.get(user_id, 0), following=following.get(user_id, 0)
        )
        for user_id in followers.keys() | following.keys()
    }
    await auth_service.adjust_profile_counters(session, deltas)


async def _accept_pending(
    session: AsyncSession, *, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> bool:
    """``pending`` -> ``accepted`` with counters and ``follow.accepted``.

    False (and nothing changed) without a pending request.
    """
    accepted = await session.scalar(
        sa.update(Follow)
        .where(
            Follow.follower_id == follower_id,
            Follow.followee_id == followee_id,
            Follow.status == FollowStatus.PENDING,
        )
        .values(status=FollowStatus.ACCEPTED, accepted_at=sa.func.now())
        .returning(Follow.follower_id)
        .execution_options(synchronize_session=False)
    )
    if accepted is None:
        return False
    await adjust_follow_counters(session, [(follower_id, followee_id)], sign=1)
    record_event(session, FollowAccepted(follower_id=follower_id, followee_id=followee_id))
    return True


async def _is_private(session: AsyncSession, user_id: uuid.UUID) -> bool:
    preferences = (await settings_service.privacy_preferences(session, [user_id]))[user_id]
    return preferences.profile_visibility is ProfileVisibility.PRIVATE


async def follow_user(
    session: AsyncSession, *, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> FollowStatus:
    """``PUT /users/{user_id}/follow``: the resulting edge status.

    422 ``cannot_follow_self``; 404 ``user_not_found`` for unknown,
    non-active or block-related users. An existing edge answers its status
    without an event, except a ``pending`` edge whose followee is no longer
    ``private``: it is accepted now (a request left behind by a race with a
    profile leaving ``private``, contract 15.6). Otherwise inserts the edge
    (``accepted`` at once, ``pending`` for a private profile), adjusts the
    counters of an accepted edge and records ``follow.created``. Runs under
    the pair lock; the caller commits.
    """
    if follower_id == followee_id:
        raise CannotFollowSelfError
    if not await auth_service.is_active_user(session, followee_id):
        raise auth_service.UserNotFoundError
    await lock_pair(session, follower_id, followee_id)
    if await is_blocked_between(session, follower_id, followee_id):
        raise auth_service.UserNotFoundError
    existing = await session.scalar(
        sa.select(Follow.status)
        .where(Follow.follower_id == follower_id, Follow.followee_id == followee_id)
        .with_for_update()
    )
    private = await _is_private(session, followee_id)
    if existing is not None:
        status = FollowStatus(existing)
        if status is FollowStatus.PENDING and not private:
            await _accept_pending(session, follower_id=follower_id, followee_id=followee_id)
            return FollowStatus.ACCEPTED
        return status
    status = FollowStatus.PENDING if private else FollowStatus.ACCEPTED
    inserted = await session.scalar(
        pg_insert(Follow)
        .values(
            follower_id=follower_id,
            followee_id=followee_id,
            status=status,
            accepted_at=sa.func.now() if status is FollowStatus.ACCEPTED else None,
        )
        .on_conflict_do_nothing(index_elements=[Follow.follower_id, Follow.followee_id])
        .returning(Follow.follower_id)
    )
    if inserted is None:
        # Unreachable under the pair lock; answer the stored edge all the same.
        stored = await session.scalar(
            sa.select(Follow.status).where(
                Follow.follower_id == follower_id, Follow.followee_id == followee_id
            )
        )
        return FollowStatus(stored) if stored is not None else status
    if status is FollowStatus.ACCEPTED:
        await adjust_follow_counters(session, [(follower_id, followee_id)], sign=1)
    record_event(
        session,
        FollowCreated(follower_id=follower_id, followee_id=followee_id, status=status.value),
    )
    return status


async def _delete_edge(
    session: AsyncSession,
    *,
    follower_id: uuid.UUID,
    followee_id: uuid.UUID,
    status: FollowStatus | None = None,
) -> FollowStatus | None:
    """Delete the edge (of ``status`` if given); its former status, ``None`` if none."""
    statement = sa.delete(Follow).where(
        Follow.follower_id == follower_id, Follow.followee_id == followee_id
    )
    if status is not None:
        statement = statement.where(Follow.status == status)
    deleted = await session.scalar(
        statement.returning(Follow.status).execution_options(synchronize_session=False)
    )
    if deleted is None:
        return None
    former = FollowStatus(deleted)
    if former is FollowStatus.ACCEPTED:
        await adjust_follow_counters(session, [(follower_id, followee_id)], sign=-1)
    return former


async def unfollow_user(
    session: AsyncSession, *, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> bool:
    """``DELETE /users/{user_id}/follow``: unfollow or cancel a request (no event).

    Idempotent; counters change only for an accepted edge. 422
    ``cannot_follow_self``.
    """
    if follower_id == followee_id:
        raise CannotFollowSelfError
    await lock_pair(session, follower_id, followee_id)
    return await _delete_edge(session, follower_id=follower_id, followee_id=followee_id) is not None


async def accept_follow_request(
    session: AsyncSession, *, followee_id: uuid.UUID, follower_id: uuid.UUID
) -> None:
    """Accept ``follower_id``'s pending request; 404 ``follow_request_not_found`` without one."""
    await lock_pair(session, follower_id, followee_id)
    if not await _accept_pending(session, follower_id=follower_id, followee_id=followee_id):
        raise FollowRequestNotFoundError


async def decline_follow_request(
    session: AsyncSession, *, followee_id: uuid.UUID, follower_id: uuid.UUID
) -> None:
    """Delete ``follower_id``'s pending request; 404 ``follow_request_not_found`` without one."""
    await lock_pair(session, follower_id, followee_id)
    deleted = await _delete_edge(
        session, follower_id=follower_id, followee_id=followee_id, status=FollowStatus.PENDING
    )
    if deleted is None:
        raise FollowRequestNotFoundError


async def remove_follower(
    session: AsyncSession, *, followee_id: uuid.UUID, follower_id: uuid.UUID
) -> bool:
    """``DELETE /me/followers/{user_id}``: remove an accepted follower (idempotent)."""
    await lock_pair(session, follower_id, followee_id)
    deleted = await _delete_edge(
        session, follower_id=follower_id, followee_id=followee_id, status=FollowStatus.ACCEPTED
    )
    return deleted is not None


async def accept_pending_requests(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Accept every pending request of ``user_id`` (a profile leaving ``private``).

    Batches of :data:`ACCEPT_BATCH_SIZE` in follower id order, each locked
    ``FOR UPDATE`` and accepted in one statement (no pair locks, contract
    15.6), until a batch is short. Then one counter adjustment (followee
    ``followers + n``, each follower ``following + 1``) and one
    ``follow.accepted`` per accepted follower. Returns ``n``; the caller
    commits (and kicks the relay when ``n > 0``).
    """
    accepted: list[uuid.UUID] = []
    while True:
        batch = (
            sa.select(Follow.follower_id)
            .where(Follow.followee_id == user_id, Follow.status == FollowStatus.PENDING)
            .order_by(Follow.follower_id)
            .limit(ACCEPT_BATCH_SIZE)
            .with_for_update()
            .cte("batch")
        )
        rows = await session.scalars(
            sa.update(Follow)
            .where(Follow.followee_id == user_id, Follow.follower_id == batch.c.follower_id)
            .values(status=FollowStatus.ACCEPTED, accepted_at=sa.func.now())
            .returning(Follow.follower_id)
            .execution_options(synchronize_session=False)
        )
        followers = list(rows)
        accepted.extend(followers)
        if len(followers) < ACCEPT_BATCH_SIZE:
            break
    if not accepted:
        return 0
    await adjust_follow_counters(session, ((follower, user_id) for follower in accepted), sign=1)
    for follower in accepted:
        record_event(session, FollowAccepted(follower_id=follower, followee_id=user_id))
    return len(accepted)


# --- Blocks ---------------------------------------------------------------------------------


async def block_user(
    session: AsyncSession, *, blocker_id: uuid.UUID, blocked_id: uuid.UUID, max_blocks: int
) -> bool:
    """``PUT /users/{user_id}/block``: True when the block is new (idempotent).

    422 ``cannot_block_self``; 404 ``user_not_found`` only for unknown or
    anonymised users (frozen and banned users can be blocked); 409
    ``block_limit_reached`` when the blocker already has ``max_blocks``
    blocks. Under the pair lock: deletes both follow edges (counters for
    accepted ones), then inserts the block. The caller commits.
    """
    if blocker_id == blocked_id:
        raise CannotBlockSelfError
    status = await auth_service.account_status(session, blocked_id)
    if status is None or status is UserStatus.DELETED:
        raise auth_service.UserNotFoundError
    await lock_pair(session, blocker_id, blocked_id)
    exists = await session.scalar(
        sa.select(sa.literal(True)).where(
            UserBlock.blocker_id == blocker_id, UserBlock.blocked_id == blocked_id
        )
    )
    if exists:
        return False
    await session.execute(_BLOCKER_LOCK, {"u": blocker_id})
    count = await session.scalar(
        sa.select(sa.func.count()).select_from(UserBlock).where(UserBlock.blocker_id == blocker_id)
    )
    if (count or 0) >= max_blocks:
        raise BlockLimitReachedError
    removed = await session.execute(
        sa.delete(Follow)
        .where(
            sa.or_(
                sa.and_(Follow.follower_id == blocker_id, Follow.followee_id == blocked_id),
                sa.and_(Follow.follower_id == blocked_id, Follow.followee_id == blocker_id),
            )
        )
        .returning(Follow.follower_id, Follow.followee_id, Follow.status)
        .execution_options(synchronize_session=False)
    )
    accepted = [
        (row.follower_id, row.followee_id)
        for row in removed
        if FollowStatus(row.status) is FollowStatus.ACCEPTED
    ]
    await session.execute(
        pg_insert(UserBlock)
        .values(blocker_id=blocker_id, blocked_id=blocked_id)
        .on_conflict_do_nothing(index_elements=[UserBlock.blocker_id, UserBlock.blocked_id])
    )
    if accepted:
        await adjust_follow_counters(session, accepted, sign=-1)
    return True


async def unblock_user(
    session: AsyncSession, *, blocker_id: uuid.UUID, blocked_id: uuid.UUID
) -> bool:
    """``DELETE /users/{user_id}/block`` (idempotent); True when a block was removed."""
    if blocker_id == blocked_id:
        raise CannotBlockSelfError
    await lock_pair(session, blocker_id, blocked_id)
    removed = await session.scalar(
        sa.delete(UserBlock)
        .where(UserBlock.blocker_id == blocker_id, UserBlock.blocked_id == blocked_id)
        .returning(UserBlock.blocked_id)
        .execution_options(synchronize_session=False)
    )
    return removed is not None


# --- Lists ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EdgeRow:
    """One entry of a follower, following, request or block list."""

    user_id: uuid.UUID  # the other user
    since: datetime  # accepted_at, request or block time


async def _active_unrelated(
    session: AsyncSession, viewer: core_viewer.ViewerRelations, rows: list[EdgeRow]
) -> list[EdgeRow]:
    """The rows whose user is active and in no block relation with the viewer."""
    if not rows:
        return []
    active = await auth_service.active_user_ids(session, {row.user_id for row in rows})
    return [
        row
        for row in rows
        if row.user_id in active and (viewer.is_self(row.user_id) or not viewer.blocks(row.user_id))
    ]


def edge_key(row: EdgeRow) -> Key:
    return (row.since, row.user_id)


_FOLLOWERS_PAGE: Final = (
    sa.select(Follow.follower_id.label("user_id"), Follow.accepted_at.label("since"))
    .where(Follow.followee_id == sa.bindparam("owner", type_=sa.Uuid()), _accepted())
    .order_by(Follow.accepted_at.desc(), Follow.follower_id.desc())
)
_FOLLOWING_PAGE: Final = (
    sa.select(Follow.followee_id.label("user_id"), Follow.accepted_at.label("since"))
    .where(Follow.follower_id == sa.bindparam("owner", type_=sa.Uuid()), _accepted())
    .order_by(Follow.accepted_at.desc(), Follow.followee_id.desc())
)
_REQUESTS_PAGE: Final = (
    sa.select(Follow.follower_id.label("user_id"), Follow.created_at.label("since"))
    .where(
        Follow.followee_id == sa.bindparam("owner", type_=sa.Uuid()),
        Follow.status == FollowStatus.PENDING,
    )
    .order_by(Follow.created_at.desc(), Follow.follower_id.desc())
)
_BLOCKS_PAGE: Final = (
    sa.select(UserBlock.blocked_id.label("user_id"), UserBlock.created_at.label("since"))
    .where(UserBlock.blocker_id == sa.bindparam("owner", type_=sa.Uuid()))
    .order_by(UserBlock.created_at.desc(), UserBlock.blocked_id.desc())
)


def _edge_fetch(
    session: AsyncSession,
    base: Any,
    owner: uuid.UUID,
    since: Any,
    other: Any,
) -> Any:
    async def fetch(after: Key | None, count: int) -> list[EdgeRow]:
        query = base
        if after is not None:
            query = query.where(
                sa.tuple_(since, other)
                < sa.tuple_(
                    sa.literal(after[0], type_=since.type), sa.literal(after[1], type_=sa.Uuid())
                )
            )
        rows = await session.execute(query.limit(count), {"owner": owner})
        return [EdgeRow(user_id=row.user_id, since=row.since) for row in rows]

    return fetch


async def list_followers(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    user_id: uuid.UUID,
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[EdgeRow]:
    """Accepted followers of ``user_id``, newest acceptance first; users that are
    not active or block-related to the viewer are skipped (``ix_follows_followers_page``)."""

    async def keep(rows: list[EdgeRow]) -> list[EdgeRow]:
        return await _active_unrelated(session, viewer, rows)

    return await scan_page(
        after=after,
        limit=limit,
        max_rounds=max_rounds,
        fetch=_edge_fetch(
            session, _FOLLOWERS_PAGE, user_id, Follow.accepted_at, Follow.follower_id
        ),
        key=edge_key,
        keep=keep,
    )


async def list_following(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    user_id: uuid.UUID,
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[EdgeRow]:
    """Users ``user_id`` follows (accepted), newest first (``ix_follows_following_page``)."""

    async def keep(rows: list[EdgeRow]) -> list[EdgeRow]:
        return await _active_unrelated(session, viewer, rows)

    return await scan_page(
        after=after,
        limit=limit,
        max_rounds=max_rounds,
        fetch=_edge_fetch(
            session, _FOLLOWING_PAGE, user_id, Follow.accepted_at, Follow.followee_id
        ),
        key=edge_key,
        keep=keep,
    )


async def list_follow_requests(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    *,
    after: Key | None,
    limit: int,
    max_rounds: int,
) -> ScanResult[EdgeRow]:
    """The viewer's pending requests, newest first; non-active or block-related
    requesters are skipped (``ix_follows_requests_page``)."""
    owner = viewer.user_id
    if owner is None:
        msg = "follow requests belong to an authenticated viewer"
        raise ValueError(msg)

    async def keep(rows: list[EdgeRow]) -> list[EdgeRow]:
        return await _active_unrelated(session, viewer, rows)

    return await scan_page(
        after=after,
        limit=limit,
        max_rounds=max_rounds,
        fetch=_edge_fetch(session, _REQUESTS_PAGE, owner, Follow.created_at, Follow.follower_id),
        key=edge_key,
        keep=keep,
    )


async def list_blocks(
    session: AsyncSession, blocker_id: uuid.UUID, *, after: Key | None, limit: int
) -> ScanResult[EdgeRow]:
    """The blocker's blocks, newest first (``ix_user_blocks_blocker_page``); nothing skipped."""

    async def keep(rows: list[EdgeRow]) -> list[EdgeRow]:
        return rows

    return await scan_page(
        after=after,
        limit=limit,
        max_rounds=1,
        fetch=_edge_fetch(
            session, _BLOCKS_PAGE, blocker_id, UserBlock.created_at, UserBlock.blocked_id
        ),
        key=edge_key,
        keep=keep,
    )


async def blocked_by(
    session: AsyncSession, user_id: uuid.UUID, blocker_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The users among ``blocker_ids`` who blocked ``user_id``."""
    if not blocker_ids:
        return set()
    rows = await session.scalars(
        sa.select(UserBlock.blocker_id).where(
            UserBlock.blocked_id == user_id,
            UserBlock.blocker_id == sa.any_(uuid_array_param("blockers")),
        ),
        {"blockers": list(set(blocker_ids))},
    )
    return set(rows)
