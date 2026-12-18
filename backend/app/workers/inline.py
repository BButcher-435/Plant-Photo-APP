"""Inline event delivery: the real outbox relay with the consumers called in process.

Tools and tests that must see every projection without a broker or a worker
(the seed, the end-to-end helpers, inline consumer tests) relay the outbox
with :func:`drain_outbox`. The real relay (:func:`app.events.publisher.relay_once`)
claims rows and marks them published exactly as in production; only the
transport differs: :class:`InlineDispatcher` calls the subscribed consumer's
handler directly instead of sending a Celery task.

:data:`CONSUMER_MODULES` maps every consumer task name of
``app.events.subscriptions.SUBSCRIPTIONS`` to a factory that builds its
handler from the settings (each consumer module exposes
``build_deps(settings)``); a unit test keeps its keys equal to the
subscribed task names. Whoever adds a consumer task adds its line here.
"""

from __future__ import annotations

import functools
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

import anyio
import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent
from app.events.publisher import build_envelope, relay_once
from app.events.subscriptions import Subscription
from app.modules.agenda import consumers as agenda_consumers
from app.modules.badges import consumers as badge_consumers
from app.modules.contests import consumers as contest_consumers
from app.modules.feed import consumers as feed_consumers
from app.modules.map import consumers as map_consumers
from app.modules.notifications import consumers as notification_consumers
from app.modules.observations import consumers as observation_consumers
from app.modules.observations.verification.pipeline import (
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.settings import consumers as account_consumers
from app.workers.celery_app import (
    ACCOUNT_ERASURE_TASK_NAME,
    AGENDA_TASK_NAME,
    BADGES_TASK_NAME,
    CONTESTS_TASK_NAME,
    FEED_TASK_NAME,
    MAP_TASK_NAME,
    NOTIFICATIONS_TASK_NAME,
    OBSERVATION_PRIVACY_TASK_NAME,
    VERIFY_TASK_NAME,
)
from app.workers.runtime import PermanentTaskError, RetryRequested

__all__ = [
    "CONSUMER_MODULES",
    "DrainReport",
    "Handler",
    "HandlerFactory",
    "InlineDispatchError",
    "InlineDispatcher",
    "OutboxNotDrainedError",
    "consumer_handlers",
    "drain_outbox",
]

logger = structlog.get_logger(__name__)

Handler = Callable[[dict[str, Any]], Awaitable[object]]
HandlerFactory = Callable[[Settings], Handler]


def _verification(settings: Settings) -> Handler:
    return functools.partial(handle_observation_submitted, deps=VerificationDeps.create(settings))


def _agenda(settings: Settings) -> Handler:
    return functools.partial(agenda_consumers.handle, deps=agenda_consumers.build_deps(settings))


def _notifications(settings: Settings) -> Handler:
    return functools.partial(
        notification_consumers.handle, deps=notification_consumers.build_deps(settings)
    )


def _map(settings: Settings) -> Handler:
    return functools.partial(map_consumers.handle, deps=map_consumers.build_deps(settings))


def _badges(settings: Settings) -> Handler:
    return functools.partial(badge_consumers.handle, deps=badge_consumers.build_deps(settings))


def _feed(settings: Settings) -> Handler:
    return functools.partial(feed_consumers.handle, deps=feed_consumers.build_deps(settings))


def _contests(settings: Settings) -> Handler:
    return functools.partial(contest_consumers.handle, deps=contest_consumers.build_deps(settings))


def _observation_privacy(settings: Settings) -> Handler:
    return functools.partial(
        observation_consumers.handle, deps=observation_consumers.build_deps(settings)
    )


def _account_erasure(settings: Settings) -> Handler:
    return functools.partial(account_consumers.handle, deps=account_consumers.build_deps(settings))


# Consumer task name -> handler factory (shared registry: one line per consumer task).
CONSUMER_MODULES: Final[Mapping[str, HandlerFactory]] = MappingProxyType(
    {
        VERIFY_TASK_NAME: _verification,
        AGENDA_TASK_NAME: _agenda,
        NOTIFICATIONS_TASK_NAME: _notifications,
        MAP_TASK_NAME: _map,
        BADGES_TASK_NAME: _badges,
        FEED_TASK_NAME: _feed,
        CONTESTS_TASK_NAME: _contests,
        OBSERVATION_PRIVACY_TASK_NAME: _observation_privacy,
        ACCOUNT_ERASURE_TASK_NAME: _account_erasure,
    }
)


def consumer_handlers(settings: Settings) -> dict[str, Handler]:
    """Every consumer's handler by task name, built once from ``settings``.

    The handlers run against the process-wide database, Redis and object
    storage (initialised by the caller, e.g. the application lifespan).
    """
    return {task_name: factory(settings) for task_name, factory in CONSUMER_MODULES.items()}


class InlineDispatchError(RuntimeError):
    """An inline delivery failed for good (the relay records it like a broker failure).

    The message names the task and the event type only.
    """


class OutboxNotDrainedError(RuntimeError):
    """Outbox rows stayed pending or went dead; the message lists event types and counts."""


class InlineDispatcher:
    """A :class:`~app.events.publisher.Dispatcher` that runs the consumer handler in process.

    ``RetryRequested`` sleeps ``min(countdown, max_countdown_seconds)`` and
    retries, at most ``max_attempts`` attempts in all; a permanent error, a
    missing handler or exhausted attempts raise :class:`InlineDispatchError`.
    """

    def __init__(
        self,
        handlers: Mapping[str, Handler],
        *,
        max_attempts: int = 5,
        max_countdown_seconds: float = 2.0,
    ) -> None:
        if max_attempts < 1:
            msg = "max_attempts must be >= 1"
            raise ValueError(msg)
        self._handlers = dict(handlers)
        self._max_attempts = max_attempts
        self._max_countdown = max(0.0, max_countdown_seconds)

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        handler = self._handlers.get(subscription.task_name)
        if handler is None:
            msg = f"no inline handler for {subscription.task_name} ({row.event_type})"
            raise InlineDispatchError(msg)
        envelope = build_envelope(row)
        for attempt in range(1, self._max_attempts + 1):
            try:
                await handler(envelope)
            except RetryRequested as request:
                if attempt == self._max_attempts:
                    msg = (
                        f"{subscription.task_name} still asked for a retry of "
                        f"{row.event_type} after {attempt} attempts"
                    )
                    raise InlineDispatchError(msg) from None
                await anyio.sleep(min(request.countdown, self._max_countdown))
            except PermanentTaskError:
                msg = f"{subscription.task_name} rejected {row.event_type}"
                raise InlineDispatchError(msg) from None
            else:
                return


@dataclass(frozen=True, slots=True)
class DrainReport:
    """What :func:`drain_outbox` did: rows published and relay rounds run."""

    published: int
    rounds: int


async def _undrained(session_factory: async_sessionmaker[AsyncSession]) -> Counter[str]:
    async with session_factory() as session:
        rows = await session.execute(
            sa.select(OutboxEvent.status, OutboxEvent.event_type).where(
                OutboxEvent.status.in_([OutboxStatus.PENDING, OutboxStatus.DEAD])
            )
        )
        return Counter(f"{event_type} ({status})" for status, event_type in rows)


async def drain_outbox(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    handlers: Mapping[str, Handler],
    max_rounds: int = 200,
) -> DrainReport:
    """Relay the outbox through :class:`InlineDispatcher` until a round publishes nothing.

    Events recorded by the consumers themselves are relayed by later rounds.
    Raises :class:`OutboxNotDrainedError` (event types and counts only) when a
    row is dead or still pending at the end (a failed delivery backs off) or
    after ``max_rounds`` rounds.
    """
    dispatcher = InlineDispatcher(handlers)
    published = rounds = 0
    while rounds < max_rounds:
        count = await relay_once(
            session_factory,
            dispatcher,
            batch_size=settings.outbox.relay_batch_size,
            settings=settings.outbox,
        )
        rounds += 1
        published += count
        if count == 0:
            break
    remaining = await _undrained(session_factory)
    if remaining:
        summary = ", ".join(f"{name}: {count}" for name, count in sorted(remaining.items()))
        msg = f"the outbox was not drained after {rounds} rounds: {summary}"
        raise OutboxNotDrainedError(msg)
    logger.info("outbox_drained_inline", published=published, rounds=rounds)
    return DrainReport(published=published, rounds=rounds)
