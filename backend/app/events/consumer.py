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
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.events import EVENT_TYPES, DomainEvent, EventEnvelope
from app.events.models import ProcessedEvent
from app.workers.runtime import PermanentTaskError


class PermanentEventError(PermanentTaskError):
    """The envelope can never be processed; reject it without retrying."""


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
