"""The ``feed`` event consumer: shares verified observations as posts and fans them out.

Subscribed events (task ``circuif.fanout.feed``, :mod:`app.workers.fanout`):

* ``observation.verified``

  1. Early exit if the event was already claimed.
  2. Transaction A: :func:`~app.modules.observations.service.lock_projection_facts`
     (``FOR SHARE``). Not verified, deleted or content ``private``: claim,
     commit, done. Otherwise
     :func:`~app.modules.social.service.ensure_observation_post` (``None``
     when only a deleted share exists: claim, commit, done), read the post
     and the species rarity, commit WITHOUT claiming.
  3. Redis (idempotent, "claim last"): write ``feed:post:{id}`` and add the
     post to the author's timeline, to the explore timeline when public and
     to the author's own home timeline, each only if it exists; refresh the
     author's celebrity flag (follower count capped at
     ``celebrity_follower_threshold``); below the threshold push the post to
     the EXISTING home timelines of the accepted followers in batches of
     ``fanout_batch_size`` (followers-only posts reach followers and the
     author only, never explore). Every write is a no-op once the post is
     tombstoned.
  4. Re-read the post: if it was deleted meanwhile, run the removal below.
  5. Transaction B: claim, commit.

* ``observation.deleted`` / ``observation.verification_revoked`` (whatever
  ``was_verified`` says): :func:`~app.modules.social.service.remove_observation_post`
  (commit; it returns the latest share even when an earlier delivery already
  deleted it, so a retried delete still knows what to clean), then write the
  complete tombstone of ``feed:post:{id}`` (sticky ``deleted=1``) and remove
  the id from the explore, author and author's home timelines and, below the
  celebrity threshold, from the followers' home timelines; then claim.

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
    ObservationDeleted,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.modules.feed.service import post_meta, tombstone_of
from app.modules.feed.timeline import PostMeta, Timeline, TimelineStore
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.social import service as social_service
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
FEED_CONSUMER: Final = "feed"


class FeedOutcome(StrEnum):
    """What one delivery did."""

    # The post was written to Redis (and fanned out unless its author is a celebrity).
    PUBLISHED = "published"
    # A share post was removed from Redis (tombstoned).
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


def default_deps() -> FeedDeps:
    """The process-wide database, Redis and settings (worker runtime)."""
    settings = get_settings()
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )
    return FeedDeps(session_factory=db.sessionmaker, settings=settings, store=store)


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


async def publish(deps: FeedDeps, meta: PostMeta) -> bool:
    """Write the post's metadata and timeline entries (see the module docstring).

    Returns False when the post is tombstoned (nothing was written). A post
    that moderation took out of the feeds (``is_feed_eligible`` false; only a
    redelivery can meet one) gets its metadata but no timeline entry.
    """
    store = deps.store
    author = meta.author_id
    if not meta.eligible:
        return await store.write_live(meta, [])
    timelines: list[Timeline] = [store.author(author), store.home(author)]
    if meta.visibility is ContentVisibility.PUBLIC:
        timelines.append(store.explore())
    if not await store.write_live(meta, timelines):
        return False
    async with deps.session_factory() as session:
        if await refresh_celebrity_flag(session, deps, author):
            return True
        batches = social_service.iter_accepted_follower_ids(
            session, author, batch_size=deps.settings.feed.fanout_batch_size
        )
        async for followers in batches:
            pushed = await store.push(
                meta.post_id, meta.created_ms, [store.home(follower) for follower in followers]
            )
            if not pushed:
                return False
    return True


async def withdraw(deps: FeedDeps, post: social_service.PostRow) -> None:
    """Tombstone the post and remove it from every timeline it was pushed to."""
    store = deps.store
    author = post.author_id
    await store.tombstone(
        post.id,
        fields=tombstone_of(post),
        remove_from=[store.explore().key, store.author(author).key, store.home(author).key],
    )
    async with deps.session_factory() as session:
        if await refresh_celebrity_flag(session, deps, author):
            return
        batches = social_service.iter_accepted_follower_ids(
            session, author, batch_size=deps.settings.feed.fanout_batch_size
        )
        async for followers in batches:
            await store.remove(post.id, [store.home(follower).key for follower in followers])


async def _on_verified(deps: FeedDeps, event_id: uuid.UUID, event: DomainEvent) -> FeedOutcome:
    if not isinstance(event, ObservationVerified):
        msg = f"the {FEED_CONSUMER} verified handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, FEED_CONSUMER, event_id):
            return FeedOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        reference = None
        if facts is not None and _shareable(facts):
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
        post = (await social_service.get_posts(session, [reference.post_id]))[reference.post_id]
        rarity = (
            await species_service.rarity_facts(session, [facts.species_id])
            if facts.species_id is not None
            else {}
        )
        meta = post_meta(post, facts, rarity.get(facts.species_id) if facts.species_id else None)
        await session.commit()

    published = await publish(deps, meta)
    async with deps.session_factory() as session:
        current = (await social_service.get_posts(session, [meta.post_id])).get(meta.post_id)
    deleted_meanwhile = current is None or current.is_deleted
    if deleted_meanwhile:
        await withdraw(deps, current if current is not None else post)
    await _claim(deps, event_id)
    outcome = FeedOutcome.PUBLISHED if published and not deleted_meanwhile else FeedOutcome.SKIPPED
    logger.info(
        "feed_post_published",
        observation_id=str(event.observation_id),
        post_id=str(meta.post_id),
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


Handler = Callable[[FeedDeps, uuid.UUID, DomainEvent], Awaitable[FeedOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ObservationDeleted.event_type: _on_removed,
    ObservationVerificationRevoked.event_type: _on_removed,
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
