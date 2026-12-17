"""Writing domain events to the transactional outbox, and outbox maintenance.

:func:`record_event` adds an ``outbox_events`` row to the caller's unit of
work; the event exists if and only if the caller's transaction commits. The
relay (:mod:`app.events.publisher`) publishes it afterwards. This module
never commits: callers own their transaction boundary.

Maintenance helpers (used by the daily ``circuif.outbox.cleanup`` task and
the ``outbox-requeue`` CLI command) work in bounded batches, each in its own
short transaction, so they never hold long locks on the outbox.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_request_id
from app.core.orm import uuid7
from app.events.enums import OutboxStatus
from app.events.events import EVENT_TYPES, DomainEvent
from app.events.models import OutboxEvent, ProcessedEvent

CORRELATION_ID_HEADER = "correlation_id"
CAUSATION_ID_HEADER = "causation_id"

# Rows deleted per statement (and transaction) by the cleanup helpers, and an
# upper bound of statements per call so that one run cannot monopolise a
# worker; the next daily run continues where this one stopped.
DEFAULT_PURGE_BATCH_SIZE = 1000
DEFAULT_PURGE_MAX_BATCHES = 1000


def event_headers(
    *, correlation_id: str | None = None, causation_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Tracing headers of a new event.

    ``correlation_id`` defaults to the request id of the current HTTP request
    (``X-Request-ID``), so every event caused by one request shares it.
    Consumers that record follow-up events pass the incoming event's
    correlation id and its event id as ``causation_id``.
    """
    return {
        CORRELATION_ID_HEADER: correlation_id or get_request_id(),
        CAUSATION_ID_HEADER: str(causation_id) if causation_id is not None else None,
    }


def record_event(
    session: AsyncSession,
    event: DomainEvent,
    *,
    correlation_id: str | None = None,
    causation_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Add ``event`` to the outbox within the caller's transaction; return its event id.

    The row is pending and due at once; ``occurred_at`` and ``available_at``
    are the transaction time (server defaults), and the UUIDv7 id keeps the
    events of one transaction in the order they were recorded. Nothing is
    flushed or committed here.
    """
    registered = EVENT_TYPES.get(event.event_type)
    if registered is not type(event):
        msg = f"{type(event).__name__} is not a registered domain event (app.events.events)"
        raise TypeError(msg)
    event_id = uuid7()
    session.add(
        OutboxEvent(
            id=event_id,
            aggregate_type=event.aggregate_type,
            aggregate_id=event.aggregate_id(),
            event_type=event.event_type,
            event_version=event.event_version,
            payload=event.model_dump(mode="json"),
            headers=event_headers(correlation_id=correlation_id, causation_id=causation_id),
            status=OutboxStatus.PENDING,
            attempts=0,
        )
    )
    return event_id


async def _delete_in_batches(
    session_factory: async_sessionmaker[AsyncSession],
    statement_for_batch: Any,
    *,
    max_batches: int,
    batch_size: int,
) -> int:
    deleted = 0
    for _ in range(max_batches):
        async with session_factory() as session, session.begin():
            result = await session.execute(statement_for_batch)
            count = len(result.all())
        deleted += count
        if count < batch_size:
            break
    return deleted


async def purge_published_events(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    older_than: timedelta,
    batch_size: int = DEFAULT_PURGE_BATCH_SIZE,
    max_batches: int = DEFAULT_PURGE_MAX_BATCHES,
) -> int:
    """Delete ``published`` outbox rows published more than ``older_than`` ago.

    Pending and dead rows are never deleted. Returns the number of rows deleted.
    """
    victims = (
        sa.select(OutboxEvent.id)
        .where(
            OutboxEvent.status == OutboxStatus.PUBLISHED,
            OutboxEvent.published_at < sa.func.now() - older_than,
        )
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    statement = (
        sa.delete(OutboxEvent)
        .where(OutboxEvent.id.in_(victims.scalar_subquery()))
        .returning(OutboxEvent.id)
    )
    return await _delete_in_batches(
        session_factory, statement, max_batches=max_batches, batch_size=batch_size
    )


async def purge_processed_events(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    older_than: timedelta,
    batch_size: int = DEFAULT_PURGE_BATCH_SIZE,
    max_batches: int = DEFAULT_PURGE_MAX_BATCHES,
) -> int:
    """Delete consumer idempotency markers older than ``older_than``.

    A marker only has to outlive every possible redelivery of its event
    (relay retries, broker redelivery, reconcile re-sends), which happen
    within hours; the retention is days. Returns the number of rows deleted.
    """
    victims = (
        sa.select(ProcessedEvent.consumer, ProcessedEvent.event_id)
        .where(ProcessedEvent.processed_at < sa.func.now() - older_than)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    statement = (
        sa.delete(ProcessedEvent)
        .where(
            sa.tuple_(ProcessedEvent.consumer, ProcessedEvent.event_id).in_(
                victims.subquery().select()
            )
        )
        .returning(ProcessedEvent.event_id)
    )
    return await _delete_in_batches(
        session_factory, statement, max_batches=max_batches, batch_size=batch_size
    )


async def requeue_dead_events(
    session: AsyncSession,
    *,
    event_type: str | None = None,
    event_ids: Sequence[uuid.UUID] | None = None,
) -> int:
    """Reset ``dead`` outbox rows to ``pending`` with zero attempts, due at once.

    Optionally only rows of ``event_type`` and/or the given ids. ``last_error``
    is kept until the next attempt overwrites it. Runs in the caller's
    transaction (not committed here); returns the number of rows reset.
    """
    statement = (
        sa.update(OutboxEvent)
        .where(OutboxEvent.status == OutboxStatus.DEAD)
        .values(status=OutboxStatus.PENDING, attempts=0, available_at=sa.func.now())
        .returning(OutboxEvent.id)
        .execution_options(synchronize_session=False)
    )
    if event_type is not None:
        statement = statement.where(OutboxEvent.event_type == event_type)
    if event_ids is not None:
        statement = statement.where(OutboxEvent.id.in_(list(event_ids)))
    result = await session.execute(statement)
    return len(result.all())
