"""The outbox relay against PostgreSQL (and RabbitMQ for the Celery dispatcher).

``relay_once`` claims due rows with ``FOR UPDATE SKIP LOCKED``, dispatches
every subscription, and marks the rows published in the same transaction.
Row-specific failures back off and eventually die; a broker outage stops the
run without counting attempts.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
import sqlalchemy as sa
from celery import Celery
from kombu import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import OutboxSettings, Settings
from app.events.enums import OutboxStatus
from app.events.events import ObservationVerified
from app.events.models import OutboxEvent
from app.events.outbox import requeue_dead_events
from app.events.publisher import (
    MAX_BATCHES_PER_RUN,
    BrokerUnavailableError,
    CeleryDispatcher,
    build_envelope,
    dispatch_task_id,
    relay_once,
)
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.workers.celery_app import celery_app
from tests.integration.events.helpers import (
    RecordingDispatcher,
    database_now,
    load,
    purged_queue,
    record,
    submitted,
    take_messages,
)

VERIFY_TASK = "circuif.verification.verify_observation"
# Rows failing in a test become due again at once, so only the relay's
# "never twice in one run" rule keeps them from being claimed again.
_IMMEDIATE_RETRY = OutboxSettings(retry_base_seconds=1e-6, retry_max_seconds=1e-6)


async def _make_due(session: AsyncSession, ids: list[uuid.UUID]) -> None:
    await session.execute(
        sa.update(OutboxEvent).where(OutboxEvent.id.in_(ids)).values(available_at=sa.func.now())
    )
    await session.commit()


# --- Publishing ------------------------------------------------------------------


async def test_due_rows_are_published_in_order(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    (first,) = await record(session, [submitted()])
    second, third = await record(session, [submitted(), submitted()])
    (later,) = await record(session, [submitted()])
    await session.execute(
        sa.update(OutboxEvent)
        .where(OutboxEvent.id == later)
        .values(available_at=sa.func.now() + timedelta(hours=1))
    )
    await session.commit()
    dispatcher = RecordingDispatcher()

    published = await relay_once(
        session_factory, dispatcher, batch_size=100, settings=OutboxSettings()
    )

    assert published == 3
    assert dispatcher.dispatched == [
        (first, "verification"),
        (second, "verification"),
        (third, "verification"),
    ]
    rows = await load(session, [first, second, third, later])
    assert [row.status for row in rows] == [OutboxStatus.PUBLISHED] * 3 + [OutboxStatus.PENDING]
    assert all(row.published_at is not None for row in rows[:3])
    assert rows[3].published_at is None
    assert all(row.attempts == 0 and row.last_error is None for row in rows)


async def test_events_without_subscribers_are_simply_marked_published(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Every catalogued event has a consumer since Phase 3: take this one's away.
    monkeypatch.delitem(SUBSCRIPTIONS, ObservationVerified.event_type)
    now = await database_now(session)
    verified = ObservationVerified(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="flower",
        verification_method="automatic",
        confidence_score=0.91,
        is_location_sensitive=True,
        observed_at=now,
        verified_at=now,
    )
    (event_id,) = await record(session, [verified])
    dispatcher = RecordingDispatcher()

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())

    assert dispatcher.dispatched == []
    (row,) = await load(session, [event_id])
    assert row.status is OutboxStatus.PUBLISHED


async def test_batches_repeat_until_drained_but_a_run_is_bounded(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ids = await record(session, [submitted() for _ in range(MAX_BATCHES_PER_RUN + 5)])
    dispatcher = RecordingDispatcher()

    first_run = await relay_once(
        session_factory, dispatcher, batch_size=1, settings=OutboxSettings()
    )
    second_run = await relay_once(
        session_factory, dispatcher, batch_size=1, settings=OutboxSettings()
    )

    assert (first_run, second_run) == (MAX_BATCHES_PER_RUN, 5)
    assert dispatcher.event_ids == ids
    assert (
        await relay_once(session_factory, dispatcher, batch_size=1, settings=OutboxSettings()) == 0
    )


async def test_batch_size_must_be_positive(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        await relay_once(
            session_factory, RecordingDispatcher(), batch_size=0, settings=OutboxSettings()
        )


# --- Row failures: backoff and dead rows ---------------------------------------------------


async def test_a_failing_row_backs_off_while_the_others_are_published(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ok_before, failing, ok_after = await record(session, [submitted() for _ in range(3)])
    dispatcher = RecordingDispatcher(
        {failing: RuntimeError('DETAIL:  Failing row contains (POINT(27.4512 38.6101), "x")')}
    )
    settings = OutboxSettings(retry_base_seconds=2.0, retry_max_seconds=300.0)
    before = await database_now(session)

    published = await relay_once(session_factory, dispatcher, batch_size=10, settings=settings)

    after = await database_now(session)
    assert published == 2
    rows = await load(session, [ok_before, failing, ok_after])
    assert [row.status for row in rows] == [
        OutboxStatus.PUBLISHED,
        OutboxStatus.PENDING,
        OutboxStatus.PUBLISHED,
    ]
    failed = rows[1]
    assert failed.attempts == 1
    assert failed.published_at is None
    # A fixed text: neither the coordinates nor the driver's DETAIL.
    assert failed.last_error == "RuntimeError: publishing to verification failed"
    # Full jitter: somewhere within [now, now + base * 2**0].
    assert before <= failed.available_at <= after + timedelta(seconds=2.0)


async def test_a_failed_row_is_not_claimed_again_in_the_same_run(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ids = await record(session, [submitted() for _ in range(3)])
    dispatcher = RecordingDispatcher({ids[1]: ValueError("not serialisable")})

    published = await relay_once(
        session_factory, dispatcher, batch_size=1, settings=_IMMEDIATE_RETRY
    )

    assert published == 2
    assert dispatcher.event_ids == ids
    (failed,) = await load(session, [ids[1]])
    assert failed.attempts == 1
    assert failed.status is OutboxStatus.PENDING


async def test_attempts_accumulate_until_the_row_is_dead(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    (event_id,) = await record(session, [submitted()])
    settings = OutboxSettings(max_attempts=3, retry_base_seconds=1e-6, retry_max_seconds=1e-6)
    dispatcher = RecordingDispatcher({event_id: ValueError("rejected by the broker")})

    states = []
    for _ in range(4):
        await _make_due(session, [event_id])
        await relay_once(session_factory, dispatcher, batch_size=10, settings=settings)
        (row,) = await load(session, [event_id])
        states.append((row.attempts, row.status))

    assert states == [
        (1, OutboxStatus.PENDING),
        (2, OutboxStatus.PENDING),
        (3, OutboxStatus.DEAD),
        # A dead row is never claimed again.
        (3, OutboxStatus.DEAD),
    ]
    assert len(dispatcher.dispatched) == 3
    assert row.last_error == "ValueError: publishing to verification failed"

    # outbox-requeue revives it; the next run publishes it.
    assert await requeue_dead_events(session) == 1
    await session.commit()
    (row,) = await load(session, [event_id])
    assert (row.status, row.attempts) == (OutboxStatus.PENDING, 0)
    assert (
        await relay_once(session_factory, RecordingDispatcher(), batch_size=10, settings=settings)
        == 1
    )
    (row,) = await load(session, [event_id])
    assert row.status is OutboxStatus.PUBLISHED


async def test_the_backoff_doubles_up_to_the_maximum(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    (event_id,) = await record(session, [submitted()])
    await session.execute(
        sa.update(OutboxEvent).where(OutboxEvent.id == event_id).values(attempts=9)
    )
    await session.commit()
    settings = OutboxSettings(max_attempts=20, retry_base_seconds=1.0, retry_max_seconds=30.0)
    before = await database_now(session)

    await relay_once(
        session_factory,
        RecordingDispatcher({event_id: ValueError("x")}),
        batch_size=10,
        settings=settings,
    )

    after = await database_now(session)
    (row,) = await load(session, [event_id])
    assert row.attempts == 10
    # 1 * 2**9 = 512 s is capped at 30 s.
    assert before <= row.available_at <= after + timedelta(seconds=30)


# --- Broker outages --------------------------------------------------------------------


async def test_a_broker_outage_stops_the_run_without_counting_attempts(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ids = await record(session, [submitted() for _ in range(5)])
    before = await load(session, ids)
    dispatcher = RecordingDispatcher(
        {ids[1]: BrokerUnavailableError("OperationalError: the broker is unreachable")}
    )

    published = await relay_once(
        session_factory, dispatcher, batch_size=2, settings=OutboxSettings()
    )

    assert published == 1
    # The run stopped at the outage: no later row (or batch) was tried.
    assert dispatcher.event_ids == ids[:2]
    rows = await load(session, ids)
    assert rows[0].status is OutboxStatus.PUBLISHED
    for row, original in zip(rows[1:], before[1:], strict=True):
        assert row.status is OutboxStatus.PENDING
        assert row.attempts == 0
        assert row.last_error is None
        assert row.available_at == original.available_at


async def test_an_unreachable_broker_leaves_every_row_untouched(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ids = await record(session, [submitted() for _ in range(3)])
    unreachable = Celery(
        "unreachable-broker", broker="amqp://circuif:circuif@127.0.0.1:1//", set_as_current=False
    )
    unreachable.conf.broker_connection_timeout = 1

    published = await relay_once(
        session_factory, CeleryDispatcher(unreachable), batch_size=10, settings=OutboxSettings()
    )

    assert published == 0
    rows = await load(session, ids)
    assert all(row.status is OutboxStatus.PENDING for row in rows)
    assert all(row.attempts == 0 and row.last_error is None for row in rows)


# --- Concurrency -----------------------------------------------------------------------


class GatedDispatcher(RecordingDispatcher):
    """Blocks inside its first dispatch until released (holding the batch's row locks)."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        await super().dispatch(row, subscription)
        if not self.entered.is_set():
            self.entered.set()
            await self.release.wait()


async def test_two_relays_skip_each_others_locked_rows(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ids = await record(session, [submitted() for _ in range(10)])
    slow = GatedDispatcher()
    fast = RecordingDispatcher()

    slow_run = asyncio.create_task(
        relay_once(session_factory, slow, batch_size=5, settings=OutboxSettings())
    )
    await asyncio.wait_for(slow.entered.wait(), 10)
    # The slow relay holds the locks of the first five rows. The fast one
    # neither waits for them nor publishes them.
    fast_published = await asyncio.wait_for(
        relay_once(session_factory, fast, batch_size=100, settings=OutboxSettings()), 10
    )
    slow.release.set()
    slow_published = await asyncio.wait_for(slow_run, 10)

    assert (slow_published, fast_published) == (5, 5)
    assert fast.event_ids == ids[5:]
    assert slow.event_ids == ids[:5]
    rows = await load(session, ids)
    assert all(row.status is OutboxStatus.PUBLISHED for row in rows)


# --- RabbitMQ ------------------------------------------------------------------------


@pytest.fixture
def verification_queue(test_broker_url: str) -> Iterator[Connection]:
    """The ``verification`` queue of the test vhost, emptied around the test."""
    with purged_queue(test_broker_url, "verification") as connection:
        yield connection


async def test_the_celery_dispatcher_publishes_to_the_consumer_queue(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    verification_queue: Connection,
) -> None:
    (event_id,) = await record(session, [submitted()])
    (row,) = await load(session, [event_id])
    envelope = build_envelope(row)

    published = await relay_once(
        session_factory, CeleryDispatcher(celery_app), batch_size=10, settings=settings.outbox
    )
    # Re-publishing (e.g. after a crash before the commit) keeps the task id.
    await session.execute(
        sa.update(OutboxEvent)
        .where(OutboxEvent.id == event_id)
        .values(status=OutboxStatus.PENDING, published_at=None)
    )
    await session.commit()
    republished = await relay_once(
        session_factory, CeleryDispatcher(celery_app), batch_size=10, settings=settings.outbox
    )

    assert (published, republished) == (1, 1)
    messages = await asyncio.to_thread(take_messages, verification_queue, "verification", 2)
    assert len(messages) == 2
    task_id = dispatch_task_id(event_id, "verification")
    for message in messages:
        assert message.headers["id"] == task_id
        assert message.headers["task"] == VERIFY_TASK
        assert message.delivery_info["routing_key"] == "verification"
        assert message.properties["delivery_mode"] == 2  # persistent
        args, kwargs, _ = message.decode()
        assert args == []
        assert kwargs == {"envelope": envelope}
