"""The ``account`` event consumer: erases a deleted account's data (contract 9.10.2).

Subscribed event (task ``circuif.default.account_erasure``,
:mod:`app.workers.account`, ``max_retries = account.erasure_max_runs``):
``user.deleted``, recorded by ``POST /account/delete`` in the transaction
that tombstones the account.

One delivery:

1. A delivery that finds the event already claimed stops at once.
2. The account is re-read (never the payload): not deleted (a defect: the
   event is only recorded together with the tombstone) -> warning, claim,
   skip; ``erased_at`` already set (the sweep finished it) -> claim.
3. Settle delay: before ``deleted_at + account.erasure_settle_seconds`` the
   delivery asks for a retry after the remaining time, so requests that were
   authenticated before the tombstone committed finish first.
4. Runner lock (:class:`~app.modules.settings.erasure.ErasureLock`, Redis
   ``account:erasure:{u}``, the run's budget + 30 s): held elsewhere -> retry
   after 30 s.
5. :func:`~app.modules.settings.erasure.run_erasure` with a deadline 10 s
   before the run's time budget ends; incomplete -> retry after 1 s (the
   next run continues where this one stopped).
6. Complete: ``erased_at`` and the claim are committed in one transaction;
   ``account_erased`` is logged with the user id only.

A run whose retries are exhausted is dead-lettered; the hourly sweep
(:func:`~app.modules.settings.erasure.sweep_pending_erasures`) finishes it.
Transient infrastructure errors are re-raised as
:func:`~app.events.consumer.retry_request`; other event types are a
:class:`~app.events.consumer.PermanentEventError` (dead-lettered).
"""

from __future__ import annotations

import math
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

import structlog
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.db import db
from app.core.redis import redis_manager
from app.events.consumer import (
    PermanentEventError,
    claim_event,
    is_event_claimed,
    is_transient,
    parse_envelope,
    retry_request,
)
from app.events.events import DomainEvent, UserDeleted
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.feed.timeline import TimelineStore
from app.modules.observations.consumers import run_budget_seconds
from app.modules.settings.erasure import (
    LOCK_TTL_MARGIN_SECONDS,
    ErasureContext,
    ErasureLock,
    erasure_lock_key,
    run_erasure,
)
from app.workers.runtime import RetryRequested

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
ACCOUNT_CONSUMER: Final = "account"
# Retry countdowns: another runner holds the lock; a run cut by its deadline continues.
LOCK_BUSY_COUNTDOWN_SECONDS: Final = 30.0
CONTINUE_COUNTDOWN_SECONDS: Final = 1.0
# The erasure stops starting batches this long before the run's time budget ends.
DEADLINE_MARGIN_SECONDS: Final = 10.0


class ErasureOutcome(StrEnum):
    """What one delivery did."""

    # Every erasure step completed; ``erased_at`` set and the event claimed.
    ERASED = "erased"
    # The account had already been erased (by the sweep): claimed only.
    ALREADY_ERASED = "already_erased"
    # The account is not deleted (unknown or live): claimed without a change.
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class AccountDeps:
    """What the handler runs against (tests pass their own).

    ``budget_seconds`` bounds one run (``None``: unbounded, inline delivery);
    the erasure deadline is 10 s before it ends and the runner lock lives
    30 s longer.
    """

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    feed_store: TimelineStore
    redis: Redis
    budget_seconds: float | None


def build_deps(settings: Settings) -> AccountDeps:
    """The process-wide database and Redis with ``settings`` (worker runtime, inline delivery)."""
    redis = redis_manager.client
    return AccountDeps(
        session_factory=db.sessionmaker,
        settings=settings,
        feed_store=TimelineStore(
            redis, key_prefix=redis_manager.key_prefix, settings=settings.feed
        ),
        redis=redis,
        budget_seconds=run_budget_seconds(settings),
    )


def default_deps() -> AccountDeps:
    """The process-wide database, Redis and settings (worker runtime)."""
    return build_deps(get_settings())


def erasure_deadline(budget_seconds: float | None, *, started: float) -> float:
    """The :func:`time.monotonic` deadline of a run that started at ``started``.

    ``DEADLINE_MARGIN_SECONDS`` before the budget ends (at least half of the
    budget remains usable); an unbounded run has no deadline.
    """
    if budget_seconds is None:
        return math.inf
    usable = max(budget_seconds - DEADLINE_MARGIN_SECONDS, budget_seconds / 2)
    return started + usable


def lock_ttl_seconds(budget_seconds: float | None, settings: Settings) -> float:
    """The runner lock's lifetime: the run's budget plus the margin.

    An unbounded run (inline delivery) holds it for the task time limit.
    """
    budget = (
        budget_seconds
        if budget_seconds is not None
        else float(settings.broker.task_time_limit_seconds)
    )
    return budget + LOCK_TTL_MARGIN_SECONDS


async def _claim(deps: AccountDeps, event_id: uuid.UUID) -> bool:
    async with deps.session_factory() as session:
        if not await claim_event(session, ACCOUNT_CONSUMER, event_id):
            await session.rollback()
            return False
        await session.commit()
    return True


async def _finish(deps: AccountDeps, event_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """``erased_at`` and the claim in one transaction; False when another delivery claimed."""
    async with deps.session_factory() as session:
        if not await claim_event(session, ACCOUNT_CONSUMER, event_id):
            await session.rollback()
            return False
        await auth_service.mark_erased(session, user_id)
        await session.commit()
    return True


async def _on_deleted(deps: AccountDeps, event_id: uuid.UUID, event: DomainEvent) -> ErasureOutcome:
    if not isinstance(event, UserDeleted):
        msg = f"the {ACCOUNT_CONSUMER} handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    started = time.monotonic()
    user_id = event.user_id
    async with deps.session_factory() as session:
        if await is_event_claimed(session, ACCOUNT_CONSUMER, event_id):
            return ErasureOutcome.DUPLICATE
        state = await auth_service.deletion_state(session, user_id)
        await session.rollback()
    if state is None or state.status is not UserStatus.DELETED or state.deleted_at is None:
        logger.warning("account_erasure_of_live_account", user_id=str(user_id))
        claimed = await _claim(deps, event_id)
        return ErasureOutcome.SKIPPED if claimed else ErasureOutcome.DUPLICATE
    if state.erased_at is not None:
        claimed = await _claim(deps, event_id)
        return ErasureOutcome.ALREADY_ERASED if claimed else ErasureOutcome.DUPLICATE
    settle = timedelta(seconds=deps.settings.account.erasure_settle_seconds)
    remaining = (state.deleted_at + settle - datetime.now(UTC)).total_seconds()
    if remaining > 0:
        raise RetryRequested(
            countdown=math.ceil(remaining), reason="account erasure: waiting for the settle delay"
        )
    lock = ErasureLock(
        deps.redis,
        erasure_lock_key(deps.settings.redis.key_prefix, user_id),
        ttl_seconds=lock_ttl_seconds(deps.budget_seconds, deps.settings),
    )
    if not await lock.acquire():
        raise RetryRequested(
            countdown=LOCK_BUSY_COUNTDOWN_SECONDS,
            reason="account erasure: another runner holds the lock",
        )
    try:
        context = ErasureContext(
            user_id=user_id,
            session_factory=deps.session_factory,
            settings=deps.settings,
            feed_store=deps.feed_store,
            redis=deps.redis,
            deadline=erasure_deadline(deps.budget_seconds, started=started),
        )
        if not await run_erasure(context):
            raise RetryRequested(
                countdown=CONTINUE_COUNTDOWN_SECONDS,
                reason="account erasure: time budget used, continuing",
            )
        claimed = await _finish(deps, event_id, user_id)
    finally:
        await lock.release()
    if not claimed:
        return ErasureOutcome.DUPLICATE
    logger.info("account_erased", user_id=str(user_id))
    return ErasureOutcome.ERASED


Handler = Callable[[AccountDeps, uuid.UUID, DomainEvent], Awaitable[ErasureOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    UserDeleted.event_type: _on_deleted,
}


async def handle(envelope: Mapping[str, Any], *, deps: AccountDeps | None = None) -> ErasureOutcome:
    """Erase the data of one deleted account (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for the settle delay, a held
    lock, an incomplete run and transient infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {ACCOUNT_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except RetryRequested:
        raise
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "account_erasure_retry",
            event_id=str(parsed.event_id),
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
