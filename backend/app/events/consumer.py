"""Helpers for idempotent event consumers (Celery tasks receiving envelopes).

A consumer task receives ``kwargs={"envelope": {...}}``
(:class:`app.events.events.EventEnvelope`). It parses the envelope with
:func:`parse_envelope` and records that it handled the event with
:func:`claim_event` *in the same transaction* as its side effects: either
both are committed or neither is, so a redelivered event (at-least-once
delivery) is recognised and skipped.

An envelope that can never be processed (unknown event type or version,
payload not matching the schema) raises :class:`PermanentEventError`; the
task turns it into a rejection without retries, i.e. the message is
dead-lettered for inspection (:mod:`app.workers.runtime`).

An infrastructure outage (database, object storage or Redis connection
errors and timeouts, S3 server errors and throttling: :func:`is_transient`)
is not a defect: a consumer re-raises it as :func:`retry_request`, a
:class:`~app.workers.runtime.RetryRequested` whose reason names only the
exception class, and the task retries after ``outbox.retry_base_seconds``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Final

import sqlalchemy as sa
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import OutboxSettings
from app.core.logging import redact_sensitive_text
from app.events.events import EVENT_TYPES, DomainEvent, EventEnvelope
from app.events.models import ProcessedEvent
from app.workers.runtime import PermanentTaskError, RetryRequested

# Fixed reason text of a retry caused by an infrastructure outage.
TRANSIENT_ERROR_REASON: Final = "transient infrastructure error"
_HTTP_SERVER_ERROR: Final = 500
_S3_THROTTLING_CODES: Final = frozenset({"SlowDown", "Throttling", "RequestTimeout"})

# Connection-level failures of the database, object storage and Redis: an
# outage, not a defect, so consumers retry them.
TRANSIENT_ERRORS: Final[tuple[type[BaseException], ...]] = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    BotoCoreError,
    RedisConnectionError,
    RedisTimeoutError,
    ConnectionError,
    TimeoutError,
)


class PermanentEventError(PermanentTaskError):
    """The envelope can never be processed; reject it without retrying."""


def is_transient(exc: BaseException) -> bool:
    """Whether ``exc`` is an infrastructure outage worth retrying.

    Database, storage and Redis connection errors and timeouts, plus S3
    server errors (5xx) and throttling answers.
    """
    if isinstance(exc, TRANSIENT_ERRORS):
        return True
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return (isinstance(status, int) and status >= _HTTP_SERVER_ERROR) or (
            error.get("Code") in _S3_THROTTLING_CODES
        )
    return False


def retry_request(exc: BaseException, *, settings: OutboxSettings) -> RetryRequested:
    """The :class:`RetryRequested` a consumer raises for a transient ``exc``.

    Retried after ``settings.retry_base_seconds``; the reason names only the
    exception class (``"<Class>: transient infrastructure error"``), never
    its text, which may quote connection strings or parameters. Usage::

        except Exception as exc:
            if not is_transient(exc):
                raise
            raise retry_request(exc, settings=settings.outbox) from None
    """
    reason = redact_sensitive_text(f"{type(exc).__name__}: {TRANSIENT_ERROR_REASON}")
    return RetryRequested(countdown=settings.retry_base_seconds, reason=reason)


async def claim_event(session: AsyncSession, consumer: str, event_id: uuid.UUID) -> bool:
    """Record that ``consumer`` handled ``event_id``; False if it already had.

    ``INSERT ... ON CONFLICT DO NOTHING`` in the caller's transaction (not
    committed here). A concurrent claim of the same event waits for the other
    transaction and then returns False if that one committed.
    """
    statement = (
        insert(ProcessedEvent)
        .values(consumer=consumer, event_id=event_id)
        .on_conflict_do_nothing(index_elements=[ProcessedEvent.consumer, ProcessedEvent.event_id])
        .returning(ProcessedEvent.event_id)
    )
    result = await session.execute(statement)
    return result.scalar_one_or_none() is not None


async def is_event_claimed(session: AsyncSession, consumer: str, event_id: uuid.UUID) -> bool:
    """Whether ``consumer`` already recorded ``event_id`` (a cheap early exit)."""
    statement = sa.select(sa.literal(True)).where(
        ProcessedEvent.consumer == consumer, ProcessedEvent.event_id == event_id
    )
    return bool(await session.scalar(statement))


def parse_envelope(envelope: Mapping[str, Any]) -> tuple[EventEnvelope, DomainEvent]:
    """Validate ``envelope`` and its payload against the event catalog.

    Raises :class:`PermanentEventError` with a fixed message (never the
    payload or pydantic's error text, which quotes input values).
    """
    try:
        parsed = EventEnvelope.model_validate(dict(envelope))
    except (ValidationError, TypeError, ValueError):
        msg = "malformed event envelope"
        raise PermanentEventError(msg) from None
    event_class = EVENT_TYPES.get(parsed.event_type)
    if event_class is None:
        msg = f"unknown event type {parsed.event_type!r}"
        raise PermanentEventError(msg)
    if parsed.event_version != event_class.event_version:
        msg = (
            f"unsupported version {parsed.event_version} of {parsed.event_type!r} "
            f"(this consumer knows version {event_class.event_version})"
        )
        raise PermanentEventError(msg)
    if parsed.aggregate_type != event_class.aggregate_type:
        msg = f"aggregate type of {parsed.event_type!r} does not match the catalog"
        raise PermanentEventError(msg)
    try:
        event = event_class.model_validate(parsed.payload)
    except ValidationError:
        msg = f"invalid payload for {parsed.event_type!r} version {parsed.event_version}"
        raise PermanentEventError(msg) from None
    if event.aggregate_id() != parsed.aggregate_id:
        msg = f"aggregate id of {parsed.event_type!r} does not match its payload"
        raise PermanentEventError(msg)
    return parsed, event
