"""Helpers for the outbox, relay and consumer integration tests."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime

import sqlalchemy as sa
from kombu import Connection
from kombu.message import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.events import DomainEvent, ObservationSubmitted
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.subscriptions import Subscription
from app.workers.celery_app import celery_app


def submitted() -> ObservationSubmitted:
    return ObservationSubmitted(
        observation_id=uuid.uuid4(), user_id=uuid.uuid4(), media_id=uuid.uuid4()
    )


async def record(session: AsyncSession, events: Iterable[DomainEvent]) -> list[uuid.UUID]:
    """Record ``events`` in one transaction and commit; return their event ids."""
    ids = [record_event(session, event) for event in events]
    await session.commit()
    return ids


async def load(session: AsyncSession, ids: Sequence[uuid.UUID]) -> list[OutboxEvent]:
    """Fresh copies of the outbox rows ``ids``, in that order."""
    await session.rollback()
    rows = (
        await session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.id.in_(ids))
            .execution_options(populate_existing=True)
        )
    ).all()
    by_id = {row.id: row for row in rows}
    return [by_id[event_id] for event_id in ids]


async def database_now(session: AsyncSession) -> datetime:
    await session.rollback()
    now = await session.scalar(sa.select(sa.func.clock_timestamp()))
    await session.rollback()
    assert now is not None
    return now


class RecordingDispatcher:
    """Records every dispatch; raises the exception mapped to an event id, if any."""

    def __init__(self, failures: dict[uuid.UUID, Exception] | None = None) -> None:
        self.dispatched: list[tuple[uuid.UUID, str]] = []
        self.failures = failures or {}

    @property
    def event_ids(self) -> list[uuid.UUID]:
        return [event_id for event_id, _ in self.dispatched]

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        self.dispatched.append((row.id, subscription.consumer))
        failure = self.failures.get(row.id)
        if failure is not None:
            raise failure


@contextmanager
def purged_queue(broker_url: str, name: str) -> Iterator[Connection]:
    """A connection to the test vhost with the task queue ``name`` emptied around the block."""
    with Connection(broker_url) as connection:
        connection.ensure_connection(max_retries=3)
        with connection.channel() as channel:
            queue = celery_app.amqp.queues[name](channel)
            queue.declare()
            queue.purge()
        try:
            yield connection
        finally:
            with connection.channel() as channel:
                celery_app.amqp.queues[name](channel).purge()


def take_messages(
    connection: Connection, name: str, count: int, timeout: float = 10
) -> list[Message]:
    """Up to ``count`` messages of the queue ``name`` (acknowledged); blocks up to ``timeout``."""
    messages: list[Message] = []
    deadline = time.monotonic() + timeout
    with connection.channel() as channel:
        queue = celery_app.amqp.queues[name](channel)
        while len(messages) < count and time.monotonic() < deadline:
            message = queue.get(no_ack=True)
            if message is None:
                time.sleep(0.05)
            else:
                messages.append(message)
    return messages
