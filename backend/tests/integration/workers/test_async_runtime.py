"""The async worker runtime against PostgreSQL and RabbitMQ.

* A coroutine interrupted by the soft time limit (Celery's signal, or the
  runtime's own budget) leaves no pending task and no checked-out or
  idle-in-transaction connection behind.
* A forked child replaces the inherited resources without closing them: the
  parent's pooled connection survives the child.
* The outbox tasks run through the runtime (``relay`` eagerly, the cleanup
  handler awaited directly).

The tests are synchronous (``run_async`` refuses a running event loop) and
own the process-wide ``db``/``redis_manager``/``object_storage`` while they run.
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import select
import signal
import threading
import uuid
import warnings
from collections.abc import Iterator
from datetime import timedelta
from types import FrameType

import pytest
import sqlalchemy as sa
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.redis import redis_manager
from app.core.storage import object_storage
from app.events.consumer import claim_event
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.outbox import record_event
from app.events.publisher import dispatch_task_id
from app.workers import runtime
from app.workers.outbox import cleanup_outbox, relay
from app.workers.runtime import WORKER_APPLICATION_NAME, run_async, shutdown_runtime
from tests.integration.events.helpers import purged_queue, submitted, take_messages

_CHILD_TIMEOUT_SECONDS = 30
_PARENT_TIMEOUT_SECONDS = 15


@pytest.fixture
def worker_runtime(clean_database: None) -> Iterator[None]:
    """No runtime before the test, none after it."""
    assert runtime._runtime is None
    assert not (db.is_initialized or redis_manager.is_initialized or object_storage.is_initialized)
    try:
        yield
    finally:
        shutdown_runtime()


@pytest.fixture
def soft_limit_signal() -> Iterator[None]:
    """Make SIGUSR1 raise ``SoftTimeLimitExceeded`` like billiard's pool child does."""

    def raise_soft_limit(signum: int, frame: FrameType | None) -> None:
        raise SoftTimeLimitExceeded

    previous = signal.signal(signal.SIGUSR1, raise_soft_limit)
    try:
        yield
    finally:
        signal.signal(signal.SIGUSR1, previous)


def _signal_when(started: threading.Event) -> None:
    def fire() -> None:
        if started.wait(10):
            os.kill(os.getpid(), signal.SIGUSR1)

    threading.Thread(target=fire, daemon=True).start()


async def _backend_pid() -> int:
    async with db.session() as session:
        pid = await session.scalar(sa.text("SELECT pg_backend_pid()"))
    assert isinstance(pid, int)
    return pid


async def _idle_in_transaction_worker_connections() -> int:
    async with db.session() as session:
        count = await session.scalar(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = :name"
                " AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
            ),
            {"name": WORKER_APPLICATION_NAME},
        )
    return int(count or 0)


async def _hold_a_transaction(started: threading.Event) -> None:
    async with db.session() as session, session.begin():
        await session.execute(sa.text("SELECT pg_advisory_xact_lock(4242)"))
        started.set()
        await asyncio.sleep(30)


def _assert_clean(loop: asyncio.AbstractEventLoop) -> None:
    assert not asyncio.all_tasks(loop)
    assert db.engine.pool.checkedout() == 0
    assert run_async(_idle_in_transaction_worker_connections()) == 0
    # The advisory lock died with the rolled back transaction.
    assert run_async(_try_advisory_lock()) is True


async def _try_advisory_lock() -> bool:
    async with db.session() as session, session.begin():
        return bool(await session.scalar(sa.text("SELECT pg_try_advisory_xact_lock(4242)")))


@pytest.mark.usefixtures("worker_runtime", "soft_limit_signal")
def test_the_soft_limit_signal_returns_every_connection_clean() -> None:
    run_async(_backend_pid())
    assert runtime._runtime is not None
    loop = runtime._runtime.loop
    started = threading.Event()
    _signal_when(started)

    with pytest.raises(SoftTimeLimitExceeded):
        run_async(_hold_a_transaction(started))

    _assert_clean(loop)


@pytest.mark.usefixtures("worker_runtime")
def test_the_budget_returns_every_connection_clean() -> None:
    started = threading.Event()

    with pytest.raises(SoftTimeLimitExceeded, match="time budget"):
        run_async(_hold_a_transaction(started), timeout=0.5)

    assert started.is_set()
    assert runtime._runtime is not None
    _assert_clean(runtime._runtime.loop)


@pytest.mark.usefixtures("worker_runtime")
def test_a_forked_child_never_closes_the_parents_connections() -> None:
    parent_backend = run_async(_backend_pid())
    parent_engine = db.engine
    read_end, write_end = os.pipe()

    with warnings.catch_warnings():
        # The pytest process has helper threads; the child only uses fresh
        # resources and leaves with os._exit, like a pool child does.
        warnings.simplefilter("ignore", DeprecationWarning)
        child = os.fork()
    if child == 0:  # pragma: no cover - runs in the child process
        status = 1
        try:
            os.close(read_end)
            child_backend = run_async(_backend_pid())
            # A pool child may collect garbage at any moment; collecting right
            # after the runtime dropped the inherited holders makes it certain
            # that nothing unreferenced (the replaced pool, say) still owns
            # the parent's connections.
            gc.collect()
            report = {"backend": child_backend, "new_engine": db.engine is not parent_engine}
            # A pool child disposes its own resources at shutdown.
            shutdown_runtime()
            os.write(write_end, json.dumps(report).encode())
            status = 0
        finally:
            os._exit(status)

    os.close(write_end)
    # Never hang the suite on a stuck child (closing inherited asyncpg
    # connections from another event loop, say, blocks forever).
    ready, _, _ = select.select([read_end], [], [], _CHILD_TIMEOUT_SECONDS)
    if not ready:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        os.close(read_end)
        pytest.fail(f"the forked child did not finish within {_CHILD_TIMEOUT_SECONDS} s")
    with os.fdopen(read_end, "rb") as pipe:
        payload = pipe.read()
    _, wait_status = os.waitpid(child, 0)

    assert os.waitstatus_to_exitcode(wait_status) == 0
    report = json.loads(payload)
    assert report["new_engine"] is True
    assert report["backend"] != parent_backend
    # The parent's pooled connection is still the same live server session
    # (bounded: a connection the child broke would otherwise hang forever).
    assert run_async(_backend_pid(), timeout=_PARENT_TIMEOUT_SECONDS) == parent_backend


async def _add_event() -> uuid.UUID:
    async with db.session() as session:
        event_id = record_event(session, submitted())
        await session.commit()
    return event_id


async def _status(event_id: uuid.UUID) -> OutboxStatus:
    async with db.session() as session:
        status = await session.scalar(
            sa.select(OutboxEvent.status).where(OutboxEvent.id == event_id)
        )
    assert status is not None
    return status


@pytest.mark.usefixtures("worker_runtime")
def test_the_relay_task_publishes_through_the_runtime(test_broker_url: str) -> None:
    with purged_queue(test_broker_url, "verification") as connection:
        event_id = run_async(_add_event())

        published = relay.apply().get()

        assert published == 1
        assert run_async(_status(event_id)) is OutboxStatus.PUBLISHED
        (message,) = take_messages(connection, "verification", 1)
        assert message.headers["id"] == dispatch_task_id(event_id, "verification")


async def test_the_cleanup_handler_deletes_old_rows(
    worker_resources: Settings, session: AsyncSession
) -> None:
    old_event = record_event(session, submitted())
    fresh_event = record_event(session, submitted())
    old_marker, fresh_marker = uuid.uuid4(), uuid.uuid4()
    await claim_event(session, "verification", old_marker)
    await claim_event(session, "verification", fresh_marker)
    await session.flush()
    retention = worker_resources.outbox
    await session.execute(
        sa.update(OutboxEvent)
        .values(status=OutboxStatus.PUBLISHED, published_at=sa.func.now())
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        sa.update(OutboxEvent)
        .where(OutboxEvent.id == old_event)
        .values(published_at=sa.func.now() - timedelta(days=retention.published_retention_days + 1))
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        sa.update(ProcessedEvent)
        .where(ProcessedEvent.event_id == old_marker)
        .values(processed_at=sa.func.now() - timedelta(days=retention.processed_retention_days + 1))
        .execution_options(synchronize_session=False)
    )
    await session.commit()

    result = await cleanup_outbox()

    assert result == {"published_deleted": 1, "processed_deleted": 1}
    assert set((await session.scalars(sa.select(OutboxEvent.id))).all()) == {fresh_event}
    assert set((await session.scalars(sa.select(ProcessedEvent.event_id))).all()) == {fresh_marker}
