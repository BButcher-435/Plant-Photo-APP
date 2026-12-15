"""Transactional outbox and consumer idempotency models.

Tables: ``outbox_events``, ``processed_events``.

A use case writes its state change and the resulting domain events to
``outbox_events`` in the same database transaction, so an event exists if and
only if the change was committed (no dual write to the database and the
broker). A relay publishes pending rows afterwards, which makes delivery
at-least-once; every consumer therefore records the events it handled in
``processed_events`` within the transaction of its own side effect, turning a
redelivery into a no-op.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.orm import UUIDPrimaryKeyMixin, str_enum
from app.events.enums import OutboxStatus


class OutboxEvent(UUIDPrimaryKeyMixin, Base):
    """A domain event and its publication state; ``id`` is the event id.

    ``occurred_at`` and ``available_at`` default to the transaction time, so
    every event of one transaction shares them; ``id`` (a UUIDv7 that is
    strictly increasing within the writing process) keeps those events in
    the order they were added. A relay therefore publishes in
    ``ORDER BY available_at, id``. Events of different transactions carry no
    ordering guarantee beyond their timestamps.
    """

    __tablename__ = "outbox_events"
    __table_args__ = (
        sa.CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        # Relay polling of due events; stays small because published rows leave it.
        sa.Index(
            "ix_outbox_events_pending",
            "available_at",
            postgresql_where=sa.text("status = 'pending'"),
        ),
        sa.Index("ix_outbox_events_aggregate", "aggregate_type", "aggregate_id"),
    )

    aggregate_type: Mapped[str] = mapped_column(sa.String(64))
    # Text rather than UUID: not every aggregate has a UUID key (e.g. category codes).
    aggregate_id: Mapped[str] = mapped_column(sa.String(64))
    event_type: Mapped[str] = mapped_column(sa.String(128))
    event_version: Mapped[int] = mapped_column(
        sa.SmallInteger(), default=1, server_default=sa.text("1")
    )
    payload: Mapped[dict[str, Any]]
    # Tracing metadata (correlation_id, causation_id).
    headers: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    # Earliest time of the next publish attempt (retry backoff).
    available_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    published_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    last_error: Mapped[str | None] = mapped_column(sa.Text())
    status: Mapped[OutboxStatus] = mapped_column(
        str_enum(OutboxStatus, name="status"),
        default=OutboxStatus.PENDING,
        server_default=OutboxStatus.PENDING.value,
    )


class ProcessedEvent(Base):
    """Marks an event as handled by one consumer (idempotent at-least-once processing)."""

    __tablename__ = "processed_events"

    consumer: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # Indexed for the TTL cleanup of old markers.
    processed_at: Mapped[datetime] = mapped_column(server_default=sa.func.now(), index=True)
