"""Erasure of a deleted account's data (contract 9.10.2; amends ADR-04, decision D48).

Account deletion has two phases. The request's transaction tombstones the
``users`` row, ends every session, deletes the profile and the settings,
stops unfinished observations and records ``user.deleted``
(``POST /account/delete``). This module is the second phase: the ``account``
consumer (:mod:`app.modules.settings.consumers`) and the hourly sweep run
:func:`run_erasure`, which works through :data:`ERASURE_STEPS` in order.

Every database step calls its module's erasure function repeatedly, one
transaction and commit per call with ``limit = account.erasure_batch_size``,
until it returns 0 (done) or the context's deadline passes (incomplete).
Every function selects only what remains, so a run cut by its deadline or a
crash simply continues where it stopped; the next run repeats nothing that
was committed.

==  ===============  =====================================================
#   step             effect
==  ===============  =====================================================
E1  feed             tombstones of the user's posts in Redis, the user's
                     timelines and celebrity flag deleted (before E3)
E2  messages         the user's messages wiped, participant rows deleted,
                     counterparts notified through their sync logs
E3  social           likes, bookmarks, comments, posts, follows, blocks
E4  notifications    the user's own notifications
E5  journal          every journal entry
E6  badges           every award
E7  contests         every participation (entries cascade)
E8  observations     everything but verified, live, content-public
                     observations deleted (heatmap contributions removed
                     first, photos discarded); the retained ones lose
                     their note and last verification error (D49)
E9  media            every media of the user that no observation
                     references is discarded; retained photos lose their
                     original (only EXIF-free derivatives stay)
E10 support          the user's support tickets
E11 auth             refresh token rows; ``erased_at`` is set by the caller
                     (:func:`app.modules.auth.service.mark_erased`)
==  ===============  =====================================================

What remains is listed in contract 9.10.3: the ``users`` tombstone, retained
observations, audit and actor columns, moderation reports, other users'
notifications whose actor was the user, the counterparts' side of
conversations, outbox bookkeeping and media rows without content-derived
data (their objects are deleted by the media garbage collection).

One runner per user: :class:`ErasureLock` (Redis ``SET NX PX`` with a token,
released by compare-and-delete) guards every run of the consumer and the
sweep. :func:`sweep_pending_erasures` finishes erasures whose events were
dead-lettered or never processed; it never claims events.
"""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Final

import sqlalchemy as sa
import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.redis import build_key
from app.modules.agenda import service as agenda_service
from app.modules.auth import service as auth_service
from app.modules.badges import service as badges_service
from app.modules.contests import service as contests_service
from app.modules.feed import service as feed_service
from app.modules.feed.timeline import TimelineStore
from app.modules.map import service as map_service
from app.modules.media import service as media_service
from app.modules.messages import realtime
from app.modules.messages import service as messages_service
from app.modules.notifications import service as notifications_service
from app.modules.observations import service as observations_service
from app.modules.settings.models import SupportTicket
from app.modules.social import service as social_service

__all__ = [
    "ERASURE_STEPS",
    "LOCK_TTL_MARGIN_SECONDS",
    "ErasureContext",
    "ErasureLock",
    "ErasureStep",
    "SweepReport",
    "erasure_lock_key",
    "run_erasure",
    "sweep_pending_erasures",
]

logger = structlog.get_logger(__name__)

# The runner lock outlives the run's time budget by this much (contract: budget + 30 s).
LOCK_TTL_MARGIN_SECONDS: Final = 30.0
# Lua: delete the lock key only while it still holds this runner's token.
_RELEASE_SCRIPT: Final = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


@dataclass(frozen=True, slots=True)
class ErasureContext:
    """What one erasure run works with.

    ``deadline`` is a :func:`time.monotonic` value: a step starts no new
    batch after it and reports itself incomplete.
    """

    user_id: uuid.UUID
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    feed_store: TimelineStore
    redis: Redis
    deadline: float

    @property
    def batch_size(self) -> int:
        return self.settings.account.erasure_batch_size

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline


# A step returns True when nothing of its kind is left, False when the
# deadline stopped it.
ErasureStep = Callable[[ErasureContext], Awaitable[bool]]
BatchWork = Callable[[AsyncSession], Awaitable[int]]


async def _repeat(ctx: ErasureContext, work: BatchWork) -> bool:
    """Run ``work`` in a transaction of its own until it returns 0 or the deadline passes."""
    while True:
        if ctx.expired():
            return False
        async with ctx.session_factory() as session:
            count = await work(session)
            await session.commit()
        if count == 0:
            return True


async def erase_feed(ctx: ErasureContext) -> bool:
    """E1: tombstone the user's posts in Redis and delete the user's feed keys."""
    if ctx.expired():
        return False
    await feed_service.erase_author_cache(
        ctx.session_factory, ctx.feed_store, ctx.user_id, batch_size=ctx.batch_size
    )
    return True


async def erase_messages(ctx: ErasureContext) -> bool:
    """E2: one conversation per transaction; the counterparts' notices after each commit."""
    while True:
        if ctx.expired():
            return False
        async with ctx.session_factory() as session:
            result = await messages_service.erase_user_messages(
                session,
                ctx.user_id,
                now=datetime.now(UTC),
                limit=ctx.batch_size,
                messages_settings=ctx.settings.messages,
            )
            await session.commit()
        await realtime.announce(
            result.notices, redis=ctx.redis, key_prefix=ctx.settings.redis.key_prefix
        )
        if result.processed == 0:
            return True


async def erase_social(ctx: ErasureContext) -> bool:
    """E3: likes, bookmarks, comments, posts, follows and blocks."""
    return await _repeat(
        ctx,
        lambda session: social_service.erase_user_social(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


async def erase_notifications(ctx: ErasureContext) -> bool:
    """E4: the user's own notifications."""
    return await _repeat(
        ctx,
        lambda session: notifications_service.erase_user_notifications(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


async def erase_journal(ctx: ErasureContext) -> bool:
    """E5: every journal entry."""
    return await _repeat(
        ctx,
        lambda session: agenda_service.erase_user_journal(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


async def erase_badges(ctx: ErasureContext) -> bool:
    """E6: every award."""
    return await _repeat(
        ctx,
        lambda session: badges_service.erase_user_badges(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


async def erase_contests(ctx: ErasureContext) -> bool:
    """E7: every participation (finalised contests keep the others' ranks)."""
    return await _repeat(
        ctx,
        lambda session: contests_service.erase_user_participation(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


async def erase_observations(ctx: ErasureContext) -> bool:
    """E8: delete what is not retained, then anonymise the retained observations."""
    resolutions = ctx.settings.geo.heatmap_h3_resolutions

    async def purge(session: AsyncSession) -> int:
        ids = await observations_service.purgeable_observation_ids(
            session, ctx.user_id, limit=ctx.batch_size
        )
        if not ids:
            return 0
        await map_service.remove_contributions(session, ids, resolutions=resolutions)
        media_ids = await observations_service.hard_delete_observations(session, ctx.user_id, ids)
        await media_service.discard_media(session, media_ids)
        return len(ids)

    async def anonymise(session: AsyncSession) -> int:
        media_ids = await observations_service.anonymize_retained_observations(
            session, ctx.user_id, limit=ctx.batch_size
        )
        return len(media_ids)

    return await _repeat(ctx, purge) and await _repeat(ctx, anonymise)


async def erase_media(ctx: ErasureContext) -> bool:
    """E9: discard unreferenced media; purge the originals of retained observation photos."""
    after: uuid.UUID | None = None
    while True:
        if ctx.expired():
            return False
        async with ctx.session_factory() as session:
            media_ids = await media_service.owner_media_ids(
                session, ctx.user_id, after=after, limit=ctx.batch_size
            )
            retained = await observations_service.observation_media_ids(session, media_ids)
            await media_service.discard_media(
                session, [media_id for media_id in media_ids if media_id not in retained]
            )
            await session.commit()
        for media_id in sorted(retained):
            if ctx.expired():
                return False
            await media_service.purge_original(ctx.session_factory, media_id)
        if len(media_ids) < ctx.batch_size:
            return True
        after = media_ids[-1]


async def _delete_tickets(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    victims = (
        sa.select(SupportTicket.id)
        .where(SupportTicket.user_id == user_id)
        .order_by(SupportTicket.id)
        .limit(limit)
        .scalar_subquery()
    )
    deleted = await session.execute(
        sa.delete(SupportTicket)
        .where(SupportTicket.id.in_(victims))
        .returning(SupportTicket.id)
        .execution_options(synchronize_session=False)
    )
    return len(deleted.all())


async def erase_support(ctx: ErasureContext) -> bool:
    """E10: the user's support tickets (tickets the user handled as a moderator stay)."""
    return await _repeat(ctx, lambda session: _delete_tickets(session, ctx.user_id, ctx.batch_size))


async def erase_auth(ctx: ErasureContext) -> bool:
    """E11: the user's refresh token rows (``erased_at`` is set by the caller)."""
    return await _repeat(
        ctx,
        lambda session: auth_service.erase_refresh_tokens(
            session, ctx.user_id, limit=ctx.batch_size
        ),
    )


# The erasure steps in their binding order (a unit test pins it).
ERASURE_STEPS: Final[tuple[tuple[str, ErasureStep], ...]] = (
    ("feed", erase_feed),
    ("messages", erase_messages),
    ("social", erase_social),
    ("notifications", erase_notifications),
    ("journal", erase_journal),
    ("badges", erase_badges),
    ("contests", erase_contests),
    ("observations", erase_observations),
    ("media", erase_media),
    ("support", erase_support),
    ("auth", erase_auth),
)


async def run_erasure(ctx: ErasureContext) -> bool:
    """Run :data:`ERASURE_STEPS` in order; True when every step completed.

    Stops at the first step its deadline cut short (False): the next run
    starts from the first step again, and the completed steps find nothing
    left.
    """
    for name, step in ERASURE_STEPS:
        if not await step(ctx):
            logger.info("account_erasure_incomplete", user_id=str(ctx.user_id), step=name)
            return False
    return True


# --- The runner lock ----------------------------------------------------------------------------


def erasure_lock_key(key_prefix: str, user_id: uuid.UUID) -> str:
    """The Redis key of the user's erasure runner lock (``account:erasure:{u}``)."""
    return build_key(key_prefix, "account", "erasure", user_id)


@dataclass(slots=True)
class ErasureLock:
    """One erasure runner per user: ``SET NX PX`` with a random token.

    :meth:`acquire` returns False while another runner holds the key;
    :meth:`release` deletes it only if it still holds this runner's token
    (an expired lock taken over by another runner is left alone).
    """

    redis: Redis
    key: str
    ttl_seconds: float
    token: str = field(default_factory=lambda: secrets.token_hex(16))

    async def acquire(self) -> bool:
        acquired = await self.redis.set(
            self.key, self.token, nx=True, px=max(1, int(self.ttl_seconds * 1000))
        )
        return bool(acquired)

    async def release(self) -> None:
        release = self.redis.register_script(_RELEASE_SCRIPT)
        await release(keys=[self.key], args=[self.token])


# --- The sweep ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SweepReport:
    """What one sweep did: accounts erased, left incomplete, skipped (lock held)."""

    erased: int = 0
    incomplete: int = 0
    skipped: int = 0

    def as_dict(self) -> dict[str, int]:
        return {"erased": self.erased, "incomplete": self.incomplete, "skipped": self.skipped}


async def sweep_pending_erasures(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    feed_store: TimelineStore,
    redis: Redis,
    budget_seconds: float,
    now: datetime | None = None,
) -> SweepReport:
    """Finish the erasures of accounts deleted more than the grace period ago.

    For at most ``account.erasure_sweep_max_users`` such accounts, oldest
    first: take the runner lock (skip the account while another runner holds
    it), :func:`run_erasure`, and when it completes set ``erased_at``. Events
    are never claimed: a later delivery of ``user.deleted`` finds
    ``erased_at`` set and claims at once. Bounded by ``budget_seconds``.
    """
    account = settings.account
    deadline = time.monotonic() + budget_seconds
    moment = now or datetime.now(UTC)
    async with session_factory() as session:
        pending = await auth_service.users_pending_erasure(
            session,
            deleted_before=moment - timedelta(minutes=account.erasure_sweep_grace_minutes),
            limit=account.erasure_sweep_max_users,
        )
        await session.rollback()
    erased = incomplete = skipped = 0
    for user_id in pending:
        if time.monotonic() >= deadline:
            break
        lock = ErasureLock(
            redis,
            erasure_lock_key(settings.redis.key_prefix, user_id),
            ttl_seconds=budget_seconds + LOCK_TTL_MARGIN_SECONDS,
        )
        if not await lock.acquire():
            skipped += 1
            continue
        try:
            context = ErasureContext(
                user_id=user_id,
                session_factory=session_factory,
                settings=settings,
                feed_store=feed_store,
                redis=redis,
                deadline=deadline,
            )
            if await run_erasure(context):
                async with session_factory() as session:
                    await auth_service.mark_erased(session, user_id)
                    await session.commit()
                erased += 1
                logger.info("account_erased", user_id=str(user_id), by="sweep")
            else:
                incomplete += 1
        finally:
            await lock.release()
    return SweepReport(erased=erased, incomplete=incomplete, skipped=skipped)
