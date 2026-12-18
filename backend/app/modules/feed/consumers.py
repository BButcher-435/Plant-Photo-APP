"""The ``feed`` event consumer: posts in the Redis timelines, guarded by revisions.

Subscribed events (task ``circuif.fanout.feed``, :mod:`app.workers.fanout`):

* ``observation.verified``: one transaction reads the observation's facts
  (``FOR SHARE``); not verified, deleted, content ``private`` or an owner
  whose account is deleted: claim only. Otherwise
  :func:`~app.modules.social.service.ensure_observation_post` (``None`` when
  only a deleted share exists: claim only) and commit; then the post is
  synchronised (:func:`sync_post`) and the event claimed.
* ``observation.deleted`` / ``observation.verification_revoked`` (whatever
  ``was_verified`` says): :func:`~app.modules.social.service.remove_observation_post`
  (commit; it returns the latest share even when an earlier delivery already
  deleted it), then the post is withdrawn: a complete minimal tombstone of
  ``feed:post:{id}`` (sticky ``deleted=1``) and its id removed from the
  explore, author and author's home timelines and, below the celebrity
  threshold, from the followers' home timelines; then claim.
* ``post.state_changed`` (Phase 4): :func:`sync_post`, then claim.
* ``observation.visibility_changed`` (Phase 4): one transaction reads the
  facts (``FOR SHARE``); owner deleted: claim only; shareable (verified, live,
  public or followers-only): ``ensure_observation_post`` (``None``: claim
  only) then ``touch_observation_post`` (the share's revision + 1 and its
  visibility the observation's); not shareable: ``touch_observation_post``
  (no live share: claim only); commit; then :func:`sync_post`; claim. A share
  post is therefore hidden while its observation is private and back when it
  is public or followers-only (decision D20).
* ``follow.created`` (accepted) and ``follow.accepted`` (Phase 4): unless the
  follow is still accepted and the followee is no celebrity, claim only;
  else the followee's newest publishable posts (``feed.follow_backfill_limit``,
  ``feed.rebuild_lookback_days``) are added to the follower's EXISTING home
  timeline (decision D21); claim. A pending ``follow.created`` is claimed only.

:func:`sync_post` (at most :data:`MAX_SYNC_ROUNDS` rounds, then
``RetryRequested``) reads the post and its observation from PostgreSQL and
classifies it (:func:`~app.modules.feed.service.post_state`): PERMANENT ->
withdraw (tombstone and removal everywhere); PUBLISHABLE -> publish (``live``
to the author's timeline, the author's home and, when the effective
visibility is public, explore; ``drop`` from explore when it is not; then
``push`` to the followers' existing homes below the celebrity threshold);
TRANSIENT (held, removed, observation private) -> retract (``live`` with the
current fields, ``drop`` from explore, the author's timeline and home and the
followers' homes). Every Redis write carries ``posts.revision``: a write
refused because Redis holds a newer revision, or a post whose revision
changed while it was written, starts the next round with a fresh read, so
out-of-order deliveries converge to PostgreSQL. A write refused because the
hash is a tombstone is final (tombstones are sticky; for example the posts of
an account being erased stay in PostgreSQL until the erasure deletes them):
the post is withdrawn again and the event claimed, never retried.

A crash between the Redis writes and the claim only repeats idempotent
work. Redis and database outages are re-raised as
:func:`~app.events.consumer.retry_request` (the task retries); envelopes of
events this consumer does not handle are a
:class:`~app.events.consumer.PermanentEventError` (dead-lettered).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.db import db
from app.core.enums import ContentVisibility
from app.core.redis import redis_manager
from app.events.consumer import (
    PermanentEventError,
    claim_event,
    is_event_claimed,
    is_transient,
    parse_envelope,
    retry_request,
)
from app.events.events import (
    DomainEvent,
    FollowAccepted,
    FollowCreated,
    ObservationDeleted,
    ObservationVerificationRevoked,
    ObservationVerified,
    ObservationVisibilityChanged,
    PostStateChanged,
)
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.feed.service import (
    PostState,
    build_post_metas,
    post_meta,
    post_state,
    tombstone_of,
)
from app.modules.feed.timeline import (
    PostMeta,
    Timeline,
    TimelineStore,
    WriteResult,
    created_ms,
    tombstone_fields,
)
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.social import service as social_service
from app.modules.species import service as species_service
from app.workers.runtime import RetryRequested

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
FEED_CONSUMER: Final = "feed"
# Fresh reads of a post before a delivery gives up and retries later.
MAX_SYNC_ROUNDS: Final = 3


class FeedOutcome(StrEnum):
    """What one delivery did."""

    # The post was written to Redis (and fanned out unless its author is a celebrity).
    PUBLISHED = "published"
    # The post is not shown now (held, removed, observation private): retracted.
    RETRACTED = "retracted"
    # A post was removed from Redis (tombstoned).
    REMOVED = "removed"
    # The event was claimed without a feed change (not shareable, nothing to remove,
    # or the post was deleted before it could be published).
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class FeedDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    store: TimelineStore


def build_deps(settings: Settings) -> FeedDeps:
    """The process-wide database and Redis with ``settings`` (worker runtime, inline delivery)."""
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )
    return FeedDeps(session_factory=db.sessionmaker, settings=settings, store=store)


def default_deps() -> FeedDeps:
    """The process-wide database, Redis and settings (worker runtime)."""
    return build_deps(get_settings())


def _shareable(facts: observations_service.ProjectionFacts | None) -> bool:
    return (
        facts is not None
        and not facts.is_deleted
        and facts.status is ObservationStatus.VERIFIED
        and facts.visibility in social_service.SHAREABLE_VISIBILITIES
    )


async def _claim(deps: FeedDeps, event_id: uuid.UUID) -> bool:
    async with deps.session_factory() as session:
        claimed = await claim_event(session, FEED_CONSUMER, event_id)
        await session.commit()
    return claimed


async def refresh_celebrity_flag(
    session: AsyncSession, deps: FeedDeps, author_id: uuid.UUID
) -> bool:
    """Recompute and store the author's ``feed:celeb`` flag; True for a celebrity."""
    threshold = deps.settings.feed.celebrity_follower_threshold
    counts = await social_service.accepted_follower_count_capped(
        session, [author_id], cap=threshold
    )
    celebrity = counts.get(author_id, 0) >= threshold
    await deps.store.set_celebrity_flags({author_id: celebrity})
    return celebrity


async def publish(deps: FeedDeps, meta: PostMeta) -> WriteResult:
    """Write a publishable post's hash and timeline entries (see the module docstring).

    Stops at the first refused write: :attr:`WriteResult.TOMBSTONED` (the post
    is gone for good) or :attr:`WriteResult.STALE` (Redis holds a newer
    revision).
    """
    store = deps.store
    author = meta.author_id
    timelines: list[Timeline] = [store.author(author), store.home(author)]
    public = meta.visibility is ContentVisibility.PUBLIC
    if public:
        timelines.append(store.explore())
    result = await store.write_live(meta, timelines)
    if result is not WriteResult.WRITTEN:
        return result
    if not public:
        dropped = await store.drop(meta.post_id, meta.revision, [store.explore().key])
        if dropped is not WriteResult.WRITTEN:
            return dropped
    async with deps.session_factory() as session:
        if await refresh_celebrity_flag(session, deps, author):
            return WriteResult.WRITTEN
        batches = social_service.iter_accepted_follower_ids(
            session, author, batch_size=deps.settings.feed.fanout_batch_size
        )
        async for followers in batches:
            pushed = await store.push(
                meta.post_id,
                meta.created_ms,
                [store.home(follower) for follower in followers],
                revision=meta.revision,
            )
            if pushed is not WriteResult.WRITTEN:
                return pushed
    return WriteResult.WRITTEN


async def retract(deps: FeedDeps, meta: PostMeta) -> WriteResult:
    """Rewrite a transiently hidden post's hash and drop it from every timeline.

    The hash keeps its current fields (``eligible = 0`` or an effective
    visibility private) with its revision; the id leaves explore, the
    author's timeline and home and (below the celebrity threshold) the
    followers' homes. A newer revision brings it back.
    """
    store = deps.store
    author = meta.author_id
    result = await store.write_live(meta, [])
    if result is not WriteResult.WRITTEN:
        return result
    keys = [store.explore().key, store.author(author).key, store.home(author).key]
    dropped = await store.drop(meta.post_id, meta.revision, keys)
    if dropped is not WriteResult.WRITTEN:
        return dropped
    async with deps.session_factory() as session:
        if await refresh_celebrity_flag(session, deps, author):
            return WriteResult.WRITTEN
        batches = social_service.iter_accepted_follower_ids(
            session, author, batch_size=deps.settings.feed.fanout_batch_size
        )
        async for followers in batches:
            homes = [store.home(follower).key for follower in followers]
            dropped = await store.drop(meta.post_id, meta.revision, homes)
            if dropped is not WriteResult.WRITTEN:
                return dropped
    return WriteResult.WRITTEN


async def _withdraw_everywhere(
    deps: FeedDeps, post_id: uuid.UUID, author: uuid.UUID | None, fields: Mapping[str, str]
) -> None:
    store = deps.store
    keys = [store.explore().key]
    if author is not None:
        keys.extend([store.author(author).key, store.home(author).key])
    await store.tombstone(post_id, fields=fields, remove_from=keys)
    if author is None:
        return
    async with deps.session_factory() as session:
        if await refresh_celebrity_flag(session, deps, author):
            return
        batches = social_service.iter_accepted_follower_ids(
            session, author, batch_size=deps.settings.feed.fanout_batch_size
        )
        async for followers in batches:
            await store.remove(post_id, [store.home(follower).key for follower in followers])


async def withdraw(deps: FeedDeps, post: social_service.PostRow) -> None:
    """Tombstone the post (minimal fields) and remove it from every timeline it was pushed to."""
    await _withdraw_everywhere(deps, post.id, post.author_id, tombstone_of(post))


class _Sync(StrEnum):
    PUBLISHED = "published"
    RETRACTED = "retracted"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class _PostFacts:
    post: social_service.PostRow | None
    meta: PostMeta | None
    state: PostState


async def _read_post(deps: FeedDeps, post_id: uuid.UUID) -> _PostFacts:
    async with deps.session_factory() as session:
        post = (await social_service.get_posts(session, [post_id])).get(post_id)
        if post is None:
            return _PostFacts(post=None, meta=None, state=PostState.PERMANENT)
        facts = (
            await observations_service.get_projection_facts(session, [post.observation_id])
            if post.observation_id is not None
            else {}
        )
        fact = facts.get(post.observation_id) if post.observation_id is not None else None
        rarities = (
            await species_service.rarity_facts(session, [fact.species_id])
            if fact is not None and fact.species_id is not None
            else {}
        )
        rarity = rarities.get(fact.species_id) if fact is not None and fact.species_id else None
        await session.rollback()
    return _PostFacts(post=post, meta=post_meta(post, fact, rarity), state=post_state(post, fact))


async def sync_post(
    deps: FeedDeps, post_id: uuid.UUID, *, author_id: uuid.UUID | None = None
) -> _Sync:
    """Make Redis say what PostgreSQL says about one post (module docstring).

    ``author_id`` is used when the post row no longer exists (hard-deleted
    with its author's account). Raises ``RetryRequested`` when the post
    changed during every one of :data:`MAX_SYNC_ROUNDS` rounds.
    """
    for _ in range(MAX_SYNC_ROUNDS):
        read = await _read_post(deps, post_id)
        post, meta = read.post, read.meta
        if post is None or meta is None:
            fields = tombstone_fields(author_id=author_id, created=None, visibility=None)
            await _withdraw_everywhere(deps, post_id, author_id, fields)
            return _Sync.REMOVED
        if read.state is PostState.PERMANENT:
            await withdraw(deps, post)
            return _Sync.REMOVED
        if read.state is PostState.PUBLISHABLE:
            result = await publish(deps, meta)
        else:
            result = await retract(deps, meta)
        if result is WriteResult.TOMBSTONED:
            # Tombstones are sticky (decision D19): the post left the feeds for
            # good (deleted, or its author's account is being erased) whatever
            # PostgreSQL still holds. Make sure no timeline keeps it.
            await withdraw(deps, post)
            return _Sync.REMOVED
        if result is WriteResult.STALE:
            continue
        async with deps.session_factory() as session:
            current = (await social_service.get_posts(session, [post_id])).get(post_id)
            await session.rollback()
        if current is None or current.is_deleted:
            await withdraw(deps, current if current is not None else post)
            return _Sync.REMOVED
        if current.revision != post.revision:
            continue
        return _Sync.PUBLISHED if read.state is PostState.PUBLISHABLE else _Sync.RETRACTED
    raise RetryRequested(
        countdown=deps.settings.outbox.retry_base_seconds,
        reason="PostChanged: the post changed during every feed write",
    )


async def _owner_deleted(session: AsyncSession, user_id: uuid.UUID) -> bool:
    return await auth_service.account_status(session, user_id) is UserStatus.DELETED


async def _on_verified(deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent) -> FeedOutcome:
    if not isinstance(event, ObservationVerified):
        msg = f"the {FEED_CONSUMER} verified handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, FEED_CONSUMER, event_id):
            return FeedOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        reference = None
        if (
            facts is not None
            and _shareable(facts)
            and not await _owner_deleted(session, facts.user_id)
        ):
            reference = await social_service.ensure_observation_post(
                session,
                observation_id=facts.observation_id,
                author_id=facts.user_id,
                visibility=facts.visibility,
            )
        if facts is None or reference is None:
            claimed = await claim_event(session, FEED_CONSUMER, event_id)
            await session.commit()
            return FeedOutcome.SKIPPED if claimed else FeedOutcome.DUPLICATE
        await session.commit()

    synced = await sync_post(deps, reference.post_id, author_id=facts.user_id)
    await _claim(deps, event_id)
    outcome = FeedOutcome.SKIPPED if synced is _Sync.REMOVED else FeedOutcome.PUBLISHED
    logger.info(
        "feed_post_published",
        observation_id=str(event.observation_id),
        post_id=str(reference.post_id),
        outcome=outcome.value,
    )
    return outcome


async def _on_removed(deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent) -> FeedOutcome:
    if not isinstance(event, ObservationDeleted | ObservationVerificationRevoked):
        msg = f"the {FEED_CONSUMER} removal handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, FEED_CONSUMER, event_id):
            return FeedOutcome.DUPLICATE
        post = await social_service.remove_observation_post(session, event.observation_id)
        await session.commit()
    if post is not None:
        await withdraw(deps, post)
    await _claim(deps, event_id)
    outcome = FeedOutcome.REMOVED if post is not None else FeedOutcome.SKIPPED
    logger.info(
        "feed_post_removed",
        observation_id=str(event.observation_id),
        event_type=event.event_type,
        outcome=outcome.value,
    )
    return outcome


_SYNC_OUTCOMES: Final[Mapping[_Sync, FeedOutcome]] = {
    _Sync.PUBLISHED: FeedOutcome.PUBLISHED,
    _Sync.RETRACTED: FeedOutcome.RETRACTED,
    _Sync.REMOVED: FeedOutcome.REMOVED,
}


async def _on_post_state(deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent) -> FeedOutcome:
    if not isinstance(event, PostStateChanged):
        msg = f"the {FEED_CONSUMER} post state handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        claimed = await is_event_claimed(session, FEED_CONSUMER, event_id)
        await session.rollback()
    if claimed:
        return FeedOutcome.DUPLICATE
    synced = await sync_post(deps, event.post_id, author_id=event.author_id)
    await _claim(deps, event_id)
    outcome = _SYNC_OUTCOMES[synced]
    logger.info(
        "feed_post_state_synced",
        post_id=str(event.post_id),
        change=event.change,
        outcome=outcome.value,
    )
    return outcome


async def _on_observation_visibility(
    deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent
) -> FeedOutcome:
    if not isinstance(event, ObservationVisibilityChanged):
        msg = f"the {FEED_CONSUMER} visibility handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, FEED_CONSUMER, event_id):
            return FeedOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        post: social_service.PostRow | None = None
        if facts is not None and not await _owner_deleted(session, facts.user_id):
            reference: social_service.PostRef | None = None
            if _shareable(facts):
                reference = await social_service.ensure_observation_post(
                    session,
                    observation_id=facts.observation_id,
                    author_id=facts.user_id,
                    visibility=facts.visibility,
                )
            if reference is not None or not _shareable(facts):
                post = await social_service.touch_observation_post(
                    session, facts.observation_id, visibility=facts.visibility
                )
        if post is None:
            claimed = await claim_event(session, FEED_CONSUMER, event_id)
            await session.commit()
            return FeedOutcome.SKIPPED if claimed else FeedOutcome.DUPLICATE
        await session.commit()
    synced = await sync_post(deps, post.id, author_id=post.author_id)
    await _claim(deps, event_id)
    outcome = _SYNC_OUTCOMES[synced]
    logger.info(
        "feed_observation_visibility_synced",
        observation_id=str(event.observation_id),
        post_id=str(post.id),
        outcome=outcome.value,
    )
    return outcome


async def _on_follow(deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent) -> FeedOutcome:
    if not isinstance(event, FollowCreated | FollowAccepted):
        msg = f"the {FEED_CONSUMER} follow handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    feed = deps.settings.feed
    entries: list[tuple[uuid.UUID, int]] = []
    async with deps.session_factory() as session:
        if await is_event_claimed(session, FEED_CONSUMER, event_id):
            return FeedOutcome.DUPLICATE
        accepted = not (isinstance(event, FollowCreated) and event.status != "accepted")
        following = accepted and await social_service.is_accepted_follower(
            session, event.follower_id, event.followee_id
        )
        celebrity = (
            following
            and (
                await social_service.accepted_follower_count_capped(
                    session, [event.followee_id], cap=feed.celebrity_follower_threshold
                )
            ).get(event.followee_id, 0)
            >= feed.celebrity_follower_threshold
        )
        if following and not celebrity:
            since = datetime.now(UTC) - timedelta(days=feed.rebuild_lookback_days)
            posts = await social_service.recent_posts_of_authors(
                session, [event.followee_id], since=since, limit=feed.follow_backfill_limit
            )
            built = await build_post_metas(session, posts)
            entries = [
                (post.id, created_ms(post.created_at))
                for post in posts
                if built[post.id][1] is PostState.PUBLISHABLE
            ]
        await session.rollback()
    added = 0
    if entries:
        added = await deps.store.backfill(deps.store.home(event.follower_id), entries)
    await _claim(deps, event_id)
    outcome = FeedOutcome.PUBLISHED if added else FeedOutcome.SKIPPED
    logger.info(
        "feed_follow_backfilled",
        follower_id=str(event.follower_id),
        followee_id=str(event.followee_id),
        posts=added,
        outcome=outcome.value,
    )
    return outcome


Handler = Callable[[FeedDeps, uuid.UUID, DomainEvent], Awaitable[FeedOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ObservationDeleted.event_type: _on_removed,
    ObservationVerificationRevoked.event_type: _on_removed,
    PostStateChanged.event_type: _on_post_state,
    ObservationVisibilityChanged.event_type: _on_observation_visibility,
    FollowCreated.event_type: _on_follow,
    FollowAccepted.event_type: _on_follow,
}


async def handle(envelope: Mapping[str, Any], *, deps: FeedDeps | None = None) -> FeedOutcome:
    """Apply one delivered event to the feed (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors (database or Redis).
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {FEED_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "feed_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
