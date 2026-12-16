"""Outbox relay: publish pending ``outbox_events`` rows to their consumer tasks.

Delivery is at-least-once. :func:`relay_once` claims due rows with
``FOR UPDATE SKIP LOCKED`` (so any number of relays can run side by side),
sends one Celery task per subscription of each row
(:mod:`app.events.subscriptions`) and marks the rows ``published`` in the
same transaction. A crash between the publish and the commit re-publishes
the batch later: the task id is derived from the event id and the consumer
(:func:`dispatch_task_id`), and consumers are idempotent
(:func:`app.events.consumer.claim_event`).

Failures
--------
* A row-specific failure (the broker refused the message, the payload could
  not be serialised, ...) increments ``attempts``, stores a fixed,
  redacted ``last_error`` and postpones the row with full-jitter exponential
  backoff (``retry_base_seconds * 2**(attempts - 1)``, capped at
  ``retry_max_seconds``). After ``max_attempts`` the row is ``dead``: kept
  for inspection, no longer retried (``python -m app.cli outbox-requeue
  --dead`` revives dead rows). The other rows of the batch continue, and a
  row that failed is not claimed again in the same run.
* A broker connection failure (:class:`BrokerUnavailableError`) is not the
  row's fault: the run stops at once, the rows not yet sent stay pending with
  their attempt counts unchanged, and the next run (beat tick or kick)
  retries them. A publish the broker does not confirm within
  :data:`PUBLISH_TIMEOUT_SECONDS` (e.g. a connection blocked by a resource
  alarm) counts as such a failure: without the bound, the sending thread and
  the batch's row locks would wait for the confirm forever.

Kicks
-----
The beat schedule runs the relay every ``outbox.relay_interval_seconds``.
After a commit that recorded events, the API additionally asks for an
immediate run (:func:`schedule_relay`, executed after the response by
FastAPI ``BackgroundTasks``); workers call :func:`request_relay_sync`. Kicks
are best effort: failures are logged at warning level and never reach the
client, the beat tick is the safety net.
"""

from __future__ import annotations

import asyncio
import math
import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final, Protocol

import anyio
import sqlalchemy as sa
import structlog
from celery import Celery
from kombu.exceptions import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.background import BackgroundTasks

from app.core.config import OutboxSettings, Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.events.enums import OutboxStatus
from app.events.events import EventEnvelope
from app.events.models import OutboxEvent
from app.events.subscriptions import Subscription, subscriptions_for

if TYPE_CHECKING:
    from app.workers.base import CircuifTask

logger = structlog.get_logger(__name__)

# Namespace of the deterministic Celery task ids of dispatched events:
# uuid5(EVENT_NAMESPACE, f"{event_id}:{consumer}") (= uuid5(NAMESPACE_URL,
# "urn:circuif:domain-events")). Never change it: re-published events must
# keep their task ids.
EVENT_NAMESPACE: Final = uuid.UUID("fc5bfc43-c8c2-5e1a-83cb-d964f8f94652")
# Upper bound of batches per relay run, so one run cannot monopolise a worker
# while producers keep adding rows; the next tick continues.
MAX_BATCHES_PER_RUN: Final = 20
LAST_ERROR_MAX_LENGTH: Final = 1000
# Publishing retries inside one send: enough to ride over a stale pooled
# connection (kombu reconnects), short enough to give up quickly when the
# broker is down (the row then simply stays pending).
PUBLISH_RETRY_POLICY: Final = {
    "max_retries": 2,
    "interval_start": 0,
    "interval_step": 0.2,
    "interval_max": 0.5,
}
# Upper bound of one publish and of waiting for its confirm (publisher
# confirms are on). A timeout is a connection error, i.e. "broker unavailable".
PUBLISH_TIMEOUT_SECONDS: Final = 10.0
# The same bound for relay kicks, which are best effort.
KICK_TIMEOUT_SECONDS: Final = 5.0
# Exponent cap of the backoff (2**60 already exceeds any sane maximum).
_MAX_BACKOFF_EXPONENT = 60

_random = secrets.SystemRandom()


class BrokerUnavailableError(Exception):
    """The broker could not be reached; the relay run stops without blaming rows."""


class Dispatcher(Protocol):
    """Sends one event row to one subscriber."""

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        """Publish the row to ``subscription``; raise :class:`BrokerUnavailableError`
        for connection failures and any other exception for row-specific ones."""
        ...


def dispatch_task_id(event_id: uuid.UUID, consumer: str) -> str:
    """Deterministic Celery task id of ``event_id`` delivered to ``consumer``."""
    return str(uuid.uuid5(EVENT_NAMESPACE, f"{event_id}:{consumer}"))


def build_envelope(row: OutboxEvent) -> dict[str, Any]:
    """The JSON-safe envelope of an outbox row (see :class:`EventEnvelope`)."""
    envelope = EventEnvelope(
        event_id=row.id,
        event_type=row.event_type,
        event_version=row.event_version,
        aggregate_type=row.aggregate_type,
        aggregate_id=row.aggregate_id,
        payload=dict(row.payload),
        headers=dict(row.headers or {}),
        occurred_at=row.occurred_at,
    )
    return envelope.model_dump(mode="json")


def _default_celery_app() -> Celery[CircuifTask]:
    # Imported lazily: the Celery app reads the settings when it is created.
    from app.workers.celery_app import celery_app  # noqa: PLC0415

    return celery_app


def broker_connection_errors(app: Celery[Any]) -> tuple[type[BaseException], ...]:
    """Exceptions that mean "the broker is unreachable" for ``app``'s transport."""
    connection = app.connection_for_write()
    try:
        transport_errors = tuple(connection.connection_errors)
    finally:
        connection.release()
    return (OperationalError, *transport_errors)


class CeleryDispatcher:
    """Publishes events as Celery tasks (publisher confirms are on).

    ``send_task`` blocks until the broker confirms, so it runs in a worker
    thread and the event loop stays responsive (timeouts, cancellation).
    """

    def __init__(self, app: Celery[Any] | None = None) -> None:
        self._app = app or _default_celery_app()
        self._connection_errors: tuple[type[BaseException], ...] | None = None

    @property
    def connection_errors(self) -> tuple[type[BaseException], ...]:
        if self._connection_errors is None:
            self._connection_errors = broker_connection_errors(self._app)
        return self._connection_errors

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        envelope = build_envelope(row)
        task_id = dispatch_task_id(row.id, subscription.consumer)
        connection_errors = self.connection_errors
        try:
            await asyncio.to_thread(self._send, subscription.task_name, envelope, task_id)
        except connection_errors as exc:
            msg = f"{type(exc).__name__}: the broker is unreachable"
            raise BrokerUnavailableError(msg) from exc

    def _send(self, task_name: str, envelope: dict[str, Any], task_id: str) -> None:
        self._app.send_task(
            task_name,
            kwargs={"envelope": envelope},
            task_id=task_id,
            # Consumers ignore their results; without this the Redis result
            # backend would subscribe to every task id sent.
            ignore_result=True,
            retry=True,
            retry_policy=PUBLISH_RETRY_POLICY,
            timeout=PUBLISH_TIMEOUT_SECONDS,
            confirm_timeout=PUBLISH_TIMEOUT_SECONDS,
        )


def backoff_delay(
    attempts: int,
    *,
    base_seconds: float,
    max_seconds: float,
    uniform: Callable[[float, float], float] = _random.uniform,
) -> float:
    """Full-jitter delay before the next attempt after ``attempts`` failures.

    ``uniform(0, min(max_seconds, base_seconds * 2**(attempts - 1)))``.
    """
    exponent = min(max(attempts - 1, 0), _MAX_BACKOFF_EXPONENT)
    cap = min(max_seconds, base_seconds * math.ldexp(1.0, exponent))
    return float(uniform(0.0, cap))


def failure_text(exc: BaseException, subscription: Subscription) -> str:
    """The persisted ``last_error``: exception type and a fixed message, redacted.

    Never ``str(exc)``: driver and broker messages may quote data.
    """
    text = f"{type(exc).__name__}: publishing to {subscription.consumer} failed"
    return redact_sensitive_text(text)[:LAST_ERROR_MAX_LENGTH]


@dataclass(slots=True)
class _BatchResult:
    claimed: int = 0
    published: int = 0
    broker_down: bool = False


async def _relay_batch(
    session: AsyncSession,
    dispatcher: Dispatcher,
    *,
    batch_size: int,
    settings: OutboxSettings,
    failed_ids: set[uuid.UUID],
) -> _BatchResult:
    claim = (
        sa.select(OutboxEvent)
        .where(
            OutboxEvent.status == OutboxStatus.PENDING,
            OutboxEvent.available_at <= sa.func.now(),
        )
        .order_by(OutboxEvent.available_at, OutboxEvent.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    if failed_ids:
        claim = claim.where(OutboxEvent.id.not_in(list(failed_ids)))
    rows = (await session.scalars(claim)).all()
    result = _BatchResult(claimed=len(rows))
    published: list[uuid.UUID] = []
    for row in rows:
        failure = await _dispatch_row(row, dispatcher)
        if failure is None:
            published.append(row.id)
        elif isinstance(failure.error, BrokerUnavailableError):
            # Not the row's fault: leave it (and every later row) untouched.
            result.broker_down = True
            logger.warning("outbox_relay_broker_unavailable", event_id=str(row.id))
            break
        else:
            failed_ids.add(row.id)
            await _record_failure(session, row, failure, settings)
    if published:
        await session.execute(
            sa.update(OutboxEvent)
            .where(OutboxEvent.id.in_(published))
            .values(status=OutboxStatus.PUBLISHED, published_at=sa.func.now())
            .execution_options(synchronize_session=False)
        )
    result.published = len(published)
    return result


@dataclass(frozen=True, slots=True)
class _DispatchFailure:
    subscription: Subscription
    error: Exception


async def _dispatch_row(row: OutboxEvent, dispatcher: Dispatcher) -> _DispatchFailure | None:
    """Send ``row`` to every subscriber; the first failure stops it."""
    for subscription in subscriptions_for(row.event_type):
        try:
            await dispatcher.dispatch(row, subscription)
        except Exception as exc:
            return _DispatchFailure(subscription, exc)
    return None


async def _record_failure(
    session: AsyncSession,
    row: OutboxEvent,
    failure: _DispatchFailure,
    settings: OutboxSettings,
) -> None:
    exc, subscription = failure.error, failure.subscription
    attempts = row.attempts + 1
    dead = attempts >= settings.max_attempts
    delay = backoff_delay(
        attempts, base_seconds=settings.retry_base_seconds, max_seconds=settings.retry_max_seconds
    )
    await session.execute(
        sa.update(OutboxEvent)
        .where(OutboxEvent.id == row.id)
        .values(
            attempts=attempts,
            last_error=failure_text(exc, subscription),
            status=OutboxStatus.DEAD if dead else OutboxStatus.PENDING,
            available_at=sa.func.now() + timedelta(seconds=delay),
        )
        .execution_options(synchronize_session=False)
    )
    log = logger.error if dead else logger.warning
    log(
        "outbox_event_dead" if dead else "outbox_event_dispatch_failed",
        event_id=str(row.id),
        event_type=row.event_type,
        consumer=subscription.consumer,
        attempts=attempts,
        error_type=type(exc).__name__,
    )


async def relay_once(
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: Dispatcher,
    *,
    batch_size: int,
    settings: OutboxSettings,
) -> int:
    """Publish due outbox rows in batches; return the number of rows published.

    Each batch is one transaction: claim up to ``batch_size`` due rows
    (``ORDER BY available_at, id ... FOR UPDATE SKIP LOCKED``), dispatch
    every subscription of every row, mark the rows published, commit. Batches
    repeat until one claims fewer than ``batch_size`` rows, the broker is
    unreachable, or :data:`MAX_BATCHES_PER_RUN` batches ran.
    """
    if batch_size < 1:
        msg = "batch_size must be >= 1"
        raise ValueError(msg)
    failed_ids: set[uuid.UUID] = set()
    published = 0
    for _ in range(MAX_BATCHES_PER_RUN):
        async with session_factory() as session, session.begin():
            batch = await _relay_batch(
                session,
                dispatcher,
                batch_size=batch_size,
                settings=settings,
                failed_ids=failed_ids,
            )
        published += batch.published
        if batch.broker_down or batch.claimed < batch_size:
            break
    return published


# --- Relay kicks ------------------------------------------------------------


def _relay_task_name() -> str:
    from app.workers.celery_app import RELAY_TASK_NAME  # noqa: PLC0415

    return RELAY_TASK_NAME


def _send_relay_kick(app: Celery[Any]) -> None:
    app.send_task(
        _relay_task_name(),
        ignore_result=True,
        retry=False,
        timeout=KICK_TIMEOUT_SECONDS,
        confirm_timeout=KICK_TIMEOUT_SECONDS,
    )


@dataclass(slots=True)
class _KickGuard:
    loop: asyncio.AbstractEventLoop
    limiter: anyio.CapacityLimiter


_kick_guard: _KickGuard | None = None


def _kick_limiter() -> anyio.CapacityLimiter:
    """The single-slot limiter of the running event loop (one kick in flight)."""
    global _kick_guard  # noqa: PLW0603 - per event loop singleton
    loop = asyncio.get_running_loop()
    if _kick_guard is None or _kick_guard.loop is not loop:
        _kick_guard = _KickGuard(loop, anyio.CapacityLimiter(1))
    return _kick_guard.limiter


async def request_relay(
    settings: Settings | None = None, *, app: Celery[Any] | None = None
) -> bool:
    """Ask for an immediate relay run (API side); return whether a kick was sent.

    Does nothing when ``outbox.kick_on_commit`` is off. At most one kick is in
    flight per event loop: while one is being sent, further requests are
    skipped (the pending kick, or the beat tick, covers them). Never raises.
    """
    settings = settings or get_settings()
    if not settings.outbox.kick_on_commit:
        return False
    limiter = _kick_limiter()
    try:
        limiter.acquire_nowait()
    except anyio.WouldBlock:
        logger.debug("outbox_relay_kick_skipped", reason="a kick is already in flight")
        return False
    try:
        await anyio.to_thread.run_sync(_send_relay_kick, app or _default_celery_app())
    except Exception as exc:
        logger.warning("outbox_relay_kick_failed", error_type=type(exc).__name__)
        return False
    finally:
        limiter.release()
    return True


def request_relay_sync(settings: Settings | None = None, *, app: Celery[Any] | None = None) -> bool:
    """Blocking variant of :func:`request_relay` for workers (call after commit)."""
    settings = settings or get_settings()
    if not settings.outbox.kick_on_commit:
        return False
    try:
        _send_relay_kick(app or _default_celery_app())
    except Exception as exc:
        logger.warning("outbox_relay_kick_failed", error_type=type(exc).__name__)
        return False
    return True


def schedule_relay(background_tasks: BackgroundTasks, settings: Settings) -> None:
    """Schedule :func:`request_relay` to run after the response is sent.

    Call it from a route handler after the commit that recorded events.
    """
    if settings.outbox.kick_on_commit:
        kick: Callable[[Settings], Awaitable[bool]] = request_relay
        background_tasks.add_task(kick, settings)
