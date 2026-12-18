"""Writing events, consumer idempotency claims and outbox maintenance (PostgreSQL)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import REQUEST_ID_CONTEXT_KEY
from app.events.consumer import claim_event, is_event_claimed
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.outbox import (
    purge_processed_events,
    purge_published_events,
    record_event,
    requeue_dead_events,
)
from tests.integration.events.helpers import load, record, submitted
from tests.locks import backend_pid, wait_until_blocked

# --- record_event -----------------------------------------------------------------


async def test_an_event_exists_only_if_the_transaction_commits(session: AsyncSession) -> None:
    rolled_back = record_event(session, submitted())
    await session.rollback()
    structlog.contextvars.bind_contextvars(**{REQUEST_ID_CONTEXT_KEY: "req-abc"})
    try:
        event = submitted()
        committed = record_event(session, event)
        await session.commit()
    finally:
        structlog.contextvars.unbind_contextvars(REQUEST_ID_CONTEXT_KEY)

    ids = set((await session.scalars(sa.select(OutboxEvent.id))).all())
    assert ids == {committed}
    assert rolled_back not in ids
    (row,) = await load(session, [committed])
    assert row.status is OutboxStatus.PENDING
    assert row.attempts == 0
    assert row.payload == event.model_dump(mode="json")
    assert row.headers == {"correlation_id": "req-abc", "causation_id": None}
    assert row.aggregate_id == str(event.observation_id)


async def test_events_of_one_transaction_share_its_time_and_keep_their_order(
    session: AsyncSession,
) -> None:
    ids = await record(session, [submitted() for _ in range(5)])

    rows = await load(session, ids)
    transaction_time = await session.scalar(
        sa.select(sa.func.min(OutboxEvent.occurred_at)).where(OutboxEvent.id.in_(ids))
    )
    assert {row.occurred_at for row in rows} == {transaction_time}
    assert {row.available_at for row in rows} == {transaction_time}
    # UUIDv7 ids increase in recording order: the relay's tie-breaker.
    assert ids == sorted(ids)


# --- claim_event ------------------------------------------------------------------


async def test_a_consumer_claims_an_event_exactly_once(session: AsyncSession) -> None:
    event_id = uuid.uuid4()

    assert await claim_event(session, "verification", event_id) is True
    assert await claim_event(session, "verification", event_id) is False
    # Another consumer of the same event has its own claim.
    assert await claim_event(session, "badges", event_id) is True
    assert await is_event_claimed(session, "verification", event_id) is True
    await session.commit()

    assert await claim_event(session, "verification", event_id) is False
    assert await is_event_claimed(session, "fanout", event_id) is False


async def test_a_rolled_back_claim_is_forgotten(session: AsyncSession) -> None:
    event_id = uuid.uuid4()

    assert await claim_event(session, "verification", event_id) is True
    await session.rollback()

    assert await is_event_claimed(session, "verification", event_id) is False
    assert await claim_event(session, "verification", event_id) is True


async def test_concurrent_claims_admit_one_transaction(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event_id = uuid.uuid4()
    async with (
        session_factory() as first,
        session_factory() as second,
        session_factory() as observer,
    ):
        assert await claim_event(first, "verification", event_id) is True
        # The second claim waits for the first transaction's outcome.
        pending = asyncio.create_task(claim_event(second, "verification", event_id))
        await wait_until_blocked(observer, pending, holder_pid=await backend_pid(first))
        await first.commit()

        assert await asyncio.wait_for(pending, 10) is False
        await second.rollback()


# --- Maintenance -------------------------------------------------------------------


async def _age(session: AsyncSession, ids: list[uuid.UUID], **values: object) -> None:
    await session.execute(sa.update(OutboxEvent).where(OutboxEvent.id.in_(ids)).values(**values))
    await session.commit()


async def test_purge_deletes_only_old_published_rows(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    old_published = await record(session, [submitted() for _ in range(5)])
    recent_published, old_pending, old_dead = await record(session, [submitted() for _ in range(3)])
    eight_days_ago = sa.func.now() - timedelta(days=8)
    await _age(session, old_published, status=OutboxStatus.PUBLISHED, published_at=eight_days_ago)
    await _age(
        session,
        [recent_published],
        status=OutboxStatus.PUBLISHED,
        published_at=sa.func.now() - timedelta(days=1),
    )
    await _age(session, [old_pending], occurred_at=eight_days_ago)
    await _age(session, [old_dead], status=OutboxStatus.DEAD, occurred_at=eight_days_ago)

    # Bounded: at most max_batches statements of batch_size rows per call.
    first = await purge_published_events(
        session_factory, older_than=timedelta(days=7), batch_size=2, max_batches=1
    )
    rest = await purge_published_events(session_factory, older_than=timedelta(days=7), batch_size=2)

    assert (first, rest) == (2, 3)
    await session.rollback()
    remaining = set((await session.scalars(sa.select(OutboxEvent.id))).all())
    assert remaining == {recent_published, old_pending, old_dead}


async def test_purge_deletes_old_processed_markers(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    old = [uuid.uuid4() for _ in range(3)]
    recent = uuid.uuid4()
    for event_id in [*old, recent]:
        await claim_event(session, "verification", event_id)
    # The same event id under another consumer is a separate marker.
    await claim_event(session, "badges", old[0])
    await session.execute(
        sa.update(ProcessedEvent)
        .where(ProcessedEvent.event_id.in_(old))
        .values(processed_at=sa.func.now() - timedelta(days=31))
    )
    await session.commit()

    deleted = await purge_processed_events(
        session_factory, older_than=timedelta(days=30), batch_size=2
    )

    assert deleted == 4
    await session.rollback()
    remaining = (
        await session.execute(sa.select(ProcessedEvent.consumer, ProcessedEvent.event_id))
    ).all()
    assert [tuple(row) for row in remaining] == [("verification", recent)]


async def test_requeue_resets_dead_rows_by_type_or_id(session: AsyncSession) -> None:
    dead = await record(session, [submitted() for _ in range(3)])
    (published,) = await record(session, [submitted()])
    await _age(
        session,
        dead,
        status=OutboxStatus.DEAD,
        attempts=10,
        last_error="OperationalError: publishing to verification failed",
        available_at=sa.func.now() + timedelta(hours=1),
    )
    await _age(session, [published], status=OutboxStatus.PUBLISHED, published_at=sa.func.now())

    assert await requeue_dead_events(session, event_type="observation.verified") == 0
    assert await requeue_dead_events(session, event_ids=[dead[0], published]) == 1
    await session.commit()
    assert await requeue_dead_events(session, event_type="observation.submitted") == 2
    await session.commit()
    assert await requeue_dead_events(session) == 0

    rows = await load(session, [*dead, published])
    now = await session.scalar(sa.select(sa.func.now()))
    assert [row.status for row in rows] == [OutboxStatus.PENDING] * 3 + [OutboxStatus.PUBLISHED]
    for row in rows[:3]:
        assert row.attempts == 0
        assert row.available_at <= now
        # Kept for diagnosis until the next attempt overwrites it.
        assert row.last_error == "OperationalError: publishing to verification failed"


@pytest.mark.parametrize("batch_size", [1, 1000])
async def test_purge_of_an_empty_outbox_is_a_no_op(
    session_factory: async_sessionmaker[AsyncSession], batch_size: int
) -> None:
    assert (
        await purge_published_events(
            session_factory, older_than=timedelta(days=7), batch_size=batch_size
        )
        == 0
    )
    assert (
        await purge_processed_events(
            session_factory, older_than=timedelta(days=30), batch_size=batch_size
        )
        == 0
    )
