"""Sessions and pooled connections of ``app.core.db``.

* ``Database.read_session`` (read-only routes) runs every statement in
  autocommit mode: no BEGIN/ROLLBACK, each statement its own transaction.
* The pool pre-ping is one bare round trip (no transaction around it) and
  still replaces a connection whose server process went away.
* The default pool keeps the connections of a burst of 20 concurrent
  sessions: the next burst opens none and none is closed in between.
* Requests waiting for a connection are served in arrival order: a request
  that asks right after a connection was returned never takes it from one
  that already waits (``app.core.fair_pool``).
* ``release_read_connection`` gives a read session's connection back to the
  pool between two statements; it never touches a unit-of-work session.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
import sqlalchemy as sa
from asyncpg import transaction as asyncpg_transaction

from app.core.config import DatabaseSettings, Settings
from app.core.db import Database, release_read_connection
from app.core.fair_pool import FairAsyncAdaptedQueue, FairAsyncAdaptedQueuePool


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    """A database of its own with one pooled connection."""
    holder = Database()
    holder.init(settings.database.model_copy(update={"pool_size": 1, "max_overflow": 0}))
    try:
        yield holder
    finally:
        await holder.dispose()


async def _transaction_ids(database: Database, *, read: bool) -> tuple[int, int]:
    factory = database.read_session if read else database.session
    async with factory() as session:
        first = await session.scalar(sa.text("SELECT txid_current()"))
        second = await session.scalar(sa.text("SELECT txid_current()"))
    assert isinstance(first, int)
    assert isinstance(second, int)
    return first, second


async def test_a_read_session_runs_each_statement_in_its_own_transaction(
    database: Database,
) -> None:
    first, second = await _transaction_ids(database, read=False)
    assert first == second  # one unit of work: one transaction

    first, second = await _transaction_ids(database, read=True)
    assert first != second  # autocommit: every statement commits on its own

    # The pool's connection went back in transactional mode for normal sessions.
    first, second = await _transaction_ids(database, read=False)
    assert first == second


async def test_the_pre_ping_and_a_read_session_start_no_transaction(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database.read_session() as session:
        await session.execute(sa.text("SELECT 1"))  # the pooled connection exists now
    started: list[object] = []
    original = asyncpg_transaction.Transaction.start

    async def counting_start(self: asyncpg_transaction.Transaction) -> None:
        started.append(self)
        await original(self)

    monkeypatch.setattr(asyncpg_transaction.Transaction, "start", counting_start)
    async with database.read_session() as session:
        assert await session.scalar(sa.text("SELECT 1")) == 1
    assert started == []

    async with database.session() as session:
        assert await session.scalar(sa.text("SELECT 1")) == 1
    assert len(started) == 1  # the unit of work's own transaction, nothing for the ping


async def test_the_pre_ping_replaces_a_connection_whose_server_process_died(
    database: Database, settings: Settings
) -> None:
    async with database.read_session() as session:
        pid = await session.scalar(sa.text("SELECT pg_backend_pid()"))
    other = Database()
    other.init(settings.database)
    try:
        async with other.session() as session:
            assert await session.scalar(sa.text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
    finally:
        await other.dispose()

    async with database.read_session() as session:
        new_pid = await session.scalar(sa.text("SELECT pg_backend_pid()"))
    assert new_pid != pid


async def test_bursts_of_twenty_sessions_reuse_the_pooled_connections(settings: Settings) -> None:
    """The default pool keeps what a busy process holds at once (regression).

    With 10 pooled connections and 20 of overflow, every burst of 20 requests
    opened 10 overflow connections (handshake, session start-up, a PREPARE for
    every statement) and closed them again when they were returned: the
    requests of each burst paid for new connections. Now the second burst runs
    on the connections the first one opened, and none is closed.
    """
    defaults = DatabaseSettings()
    holder = Database()
    holder.init(
        settings.database.model_copy(
            update={"pool_size": defaults.pool_size, "max_overflow": defaults.max_overflow}
        )
    )
    opened: list[object] = []
    closed: list[object] = []
    sa.event.listen(holder.engine.sync_engine, "connect", lambda *_: opened.append(1))
    sa.event.listen(holder.engine.sync_engine.pool, "close", lambda *_: closed.append(1))

    async def burst(size: int) -> None:
        started = 0
        all_started = asyncio.Event()
        release = asyncio.Event()

        async def hold() -> None:
            nonlocal started
            async with holder.read_session() as session:
                assert await session.scalar(sa.text("SELECT 1")) == 1
                started += 1
                if started == size:
                    all_started.set()
                await release.wait()

        tasks = [asyncio.create_task(hold()) for _ in range(size)]
        await asyncio.wait_for(all_started.wait(), timeout=10)
        release.set()
        await asyncio.gather(*tasks)

    try:
        await burst(20)
        assert (len(opened), len(closed)) == (20, 0)
        await burst(20)
        assert (len(opened), len(closed)) == (20, 0)
    finally:
        await holder.dispose()


async def test_waiters_for_a_connection_are_served_in_arrival_order(database: Database) -> None:
    """Regression: with SQLAlchemy's asyncio queue a request asking right after a
    connection was returned took it, and the woken waiter queued again at the end;
    under a burst the oldest waiters were passed over until the pool timeout (503)."""
    pool = database.engine.sync_engine.pool
    assert isinstance(pool, FairAsyncAdaptedQueuePool)
    queue = pool._pool
    assert isinstance(queue, FairAsyncAdaptedQueue)
    served: list[str] = []

    async def wait_for_connection(name: str) -> None:
        async with database.engine.connect() as connection:
            served.append(name)
            await connection.execute(sa.text("SELECT 1"))

    async def until_waiting(count: int) -> None:
        for _ in range(1000):
            if queue.waiters() >= count:
                return
            await asyncio.sleep(0)
        raise AssertionError(f"{count} waiters expected, {queue.waiters()} wait")

    held = await database.engine.connect()
    await held.execute(sa.text("SELECT 1"))
    first = asyncio.create_task(wait_for_connection("first"))
    await until_waiting(1)
    second = asyncio.create_task(wait_for_connection("second"))
    await until_waiting(2)
    await held.close()
    # Asks at once, before the woken waiter ran: it queues behind both waiters.
    await wait_for_connection("late")
    await asyncio.gather(first, second)

    assert served == ["first", "second", "late"]
    assert pool.checkedout() == 0


async def test_a_released_read_session_gives_its_connection_back(database: Database) -> None:
    pool = database.engine.sync_engine.pool
    async with database.read_session() as session:
        rows = await session.execute(sa.text("SELECT g FROM generate_series(1, 300) AS g"))
        assert pool.checkedout() == 1
        await release_read_connection(session)
        assert pool.checkedout() == 0
        # The rows read before stay readable; the next statement checks out again.
        assert [row.g for row in rows][-1] == 300
        assert await session.scalar(sa.text("SELECT 2")) == 2
        assert pool.checkedout() == 1
    assert pool.checkedout() == 0


async def test_releasing_never_touches_a_unit_of_work(database: Database) -> None:
    pool = database.engine.sync_engine.pool
    async with database.session() as session:
        await session.execute(sa.text("CREATE TEMPORARY TABLE release_probe (n int)"))
        await session.execute(sa.text("INSERT INTO release_probe VALUES (1)"))
        await release_read_connection(session)
        # Still the same open transaction on the same connection.
        assert session.in_transaction()
        assert pool.checkedout() == 1
        assert await session.scalar(sa.text("SELECT count(*) FROM release_probe")) == 1
        await session.rollback()
    assert pool.checkedout() == 0
