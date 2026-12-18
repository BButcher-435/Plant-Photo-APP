"""The seed's refusals and its inline delivery against real infrastructure.

* A live Celery worker (a heartbeat refreshed while the seed waits) makes it
  refuse with nothing written; a stale heartbeat or one of a worker that was
  just stopped does not.
* Missing buckets and a database that is not at the head revision refuse too.
* :func:`app.seed.runner.settle_outbox` waits for an event another relay took
  until that relay published it and the consumer claimed it, and fails with
  the event type when a row dies or nobody claims it in time.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.orm import uuid7
from app.events.consumer import claim_event
from app.events.enums import OutboxStatus
from app.events.events import SupportTicketAnswered
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope, relay_once
from app.events.subscriptions import Subscription
from app.seed.runner import (
    SeedRefusedError,
    SeedVerificationError,
    database_now,
    guard_workers,
    run_seed,
    settle_outbox,
)
from app.workers.celery_app import NOTIFICATIONS_TASK_NAME
from app.workers.heartbeat import heartbeat_key
from app.workers.runtime import PermanentTaskError
from tests.integration.seed.helpers import table_counts

HEARTBEAT_INTERVAL: Final = 0.5
RELAY_DELAY: Final = 1.0


def _heartbeat_settings(settings: Settings) -> Settings:
    broker = settings.broker.model_copy(update={"heartbeat_interval_seconds": HEARTBEAT_INTERVAL})
    return settings.model_copy(update={"broker": broker})


@asynccontextmanager
async def _beating(settings: Settings, *, every: float) -> AsyncIterator[None]:
    """A worker that records its heartbeat every ``every`` seconds while the block runs."""
    redis = Redis.from_url(settings.redis.url)
    key = heartbeat_key(settings.redis.key_prefix)

    async def beat() -> None:
        while True:
            await redis.hset(key, "celery@seed-test", datetime.now(UTC).isoformat())
            await asyncio.sleep(every)

    task = asyncio.create_task(beat())
    await asyncio.sleep(0.05)
    try:
        yield
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await redis.aclose()


async def _record_heartbeat(settings: Settings, moment: datetime) -> None:
    redis = Redis.from_url(settings.redis.url)
    try:
        await redis.hset(
            heartbeat_key(settings.redis.key_prefix), "celery@seed-test", moment.isoformat()
        )
    finally:
        await redis.aclose()


async def test_a_live_worker_makes_the_seed_refuse_with_nothing_written(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    settings = _heartbeat_settings(api_settings)
    before = await table_counts(session)
    lines: list[str] = []
    async with _beating(settings, every=0.2):
        with pytest.raises(SeedRefusedError, match="a Celery worker is processing events"):
            await run_seed(settings, echo=lines.append)
    assert lines == ["waiting for the heartbeat of a stopped worker to expire"]
    assert await table_counts(session) == before


async def test_a_stale_heartbeat_lets_the_seed_run_at_once(
    worker_resources: Settings, flush_redis: None
) -> None:
    settings = _heartbeat_settings(worker_resources)
    await _record_heartbeat(settings, datetime.now(UTC) - timedelta(seconds=10))
    lines: list[str] = []
    started = time.monotonic()
    await guard_workers(settings, echo=lines.append)
    assert time.monotonic() - started < HEARTBEAT_INTERVAL
    assert lines == []


async def test_the_last_heartbeat_of_a_stopped_worker_is_waited_out(
    worker_resources: Settings, flush_redis: None
) -> None:
    settings = _heartbeat_settings(worker_resources)
    await _record_heartbeat(settings, datetime.now(UTC))
    lines: list[str] = []
    started = time.monotonic()
    await guard_workers(settings, echo=lines.append)
    assert time.monotonic() - started >= HEARTBEAT_INTERVAL
    assert lines == ["waiting for the heartbeat of a stopped worker to expire"]


async def test_missing_buckets_refuse_with_nothing_written(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    storage = api_settings.storage.model_copy(
        update={"originals_bucket": "missing-originals", "public_bucket": "missing-public"}
    )
    before = await table_counts(session)
    with pytest.raises(SeedRefusedError, match="run make up"):
        await run_seed(api_settings.model_copy(update={"storage": storage}))
    assert await table_counts(session) == before


async def test_a_database_behind_the_head_revision_refuses(
    api_settings: Settings, session: AsyncSession, flush_redis: None
) -> None:
    head = await session.scalar(sa.text("SELECT version_num FROM alembic_version"))
    await session.execute(sa.text("UPDATE alembic_version SET version_num = '0004'"))
    await session.commit()
    try:
        before = await table_counts(session)
        with pytest.raises(SeedRefusedError, match="run make migrate"):
            await run_seed(api_settings)
        assert await table_counts(session) == before
    finally:
        await session.execute(
            sa.text("UPDATE alembic_version SET version_num = :head"), {"head": head}
        )
        await session.commit()


# --- Inline delivery -------------------------------------------------------------------------


async def _answered_event(session: AsyncSession) -> uuid.UUID:
    """Record one ``support.ticket_answered`` event (consumer: notifications)."""
    event_id = record_event(
        session,
        SupportTicketAnswered(
            ticket_id=uuid7(), user_id=uuid7(), status="resolved", answered_at=datetime.now(UTC)
        ),
    )
    await session.commit()
    return event_id


class _Claims:
    """A stand-in notifications consumer that only claims (and counts) what it gets."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def handle(self, envelope: dict[str, Any], *, source: str = "inline") -> None:
        self.calls.append(source)
        async with db.sessionmaker() as session:
            await claim_event(session, "notifications", uuid.UUID(envelope["event_id"]))
            await session.commit()


class _SlowRelayDispatcher:
    """Another relay's transport: holds its claimed row, then delivers it."""

    def __init__(self, claims: _Claims) -> None:
        self.claims = claims
        self.started = asyncio.Event()

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        self.started.set()
        await asyncio.sleep(RELAY_DELAY)
        await self.claims.handle(build_envelope(row), source="other relay")


async def test_the_seed_waits_for_a_row_another_relay_holds(
    worker_resources: Settings, session: AsyncSession
) -> None:
    since = await database_now(db.sessionmaker)
    event_id = await _answered_event(session)
    claims = _Claims()
    dispatcher = _SlowRelayDispatcher(claims)
    other_relay = asyncio.create_task(
        relay_once(db.sessionmaker, dispatcher, batch_size=10, settings=worker_resources.outbox)
    )
    await asyncio.wait_for(dispatcher.started.wait(), timeout=5)
    started = time.monotonic()
    await settle_outbox(
        db.sessionmaker,
        settings=worker_resources,
        handlers={NOTIFICATIONS_TASK_NAME: claims.handle},
        since=since,
        timeout_seconds=10,
        poll_seconds=0.05,
    )
    waited = time.monotonic() - started
    assert await other_relay == 1
    assert waited >= RELAY_DELAY * 0.5
    assert claims.calls == ["other relay"]
    status = await session.scalar(sa.select(OutboxEvent.status).where(OutboxEvent.id == event_id))
    claimed = await session.scalar(
        sa.select(ProcessedEvent.consumer).where(ProcessedEvent.event_id == event_id)
    )
    assert (status, claimed) == (OutboxStatus.PUBLISHED, "notifications")


async def test_a_row_that_dies_fails_the_step_with_its_event_type(
    worker_resources: Settings, session: AsyncSession
) -> None:
    settings = worker_resources.model_copy(
        update={"outbox": worker_resources.outbox.model_copy(update={"max_attempts": 1})}
    )
    since = await database_now(db.sessionmaker)
    await _answered_event(session)

    async def reject(envelope: dict[str, Any]) -> None:
        raise PermanentTaskError("rejected by the test consumer")

    with pytest.raises(SeedVerificationError, match=r"went dead: support\.ticket_answered"):
        await settle_outbox(
            db.sessionmaker,
            settings=settings,
            handlers={NOTIFICATIONS_TASK_NAME: reject},
            since=since,
            timeout_seconds=5,
        )


async def test_a_row_nobody_claims_fails_the_step_after_the_timeout(
    worker_resources: Settings, session: AsyncSession
) -> None:
    since = await database_now(db.sessionmaker)
    await _answered_event(session)

    async def ignore(envelope: dict[str, Any]) -> None:
        return None

    started = time.monotonic()
    with pytest.raises(SeedVerificationError, match=r"within 1 s: support\.ticket_answered"):
        await settle_outbox(
            db.sessionmaker,
            settings=worker_resources,
            handlers={NOTIFICATIONS_TASK_NAME: ignore},
            since=since,
            timeout_seconds=1,
            poll_seconds=0.05,
        )
    assert time.monotonic() - started >= 1
