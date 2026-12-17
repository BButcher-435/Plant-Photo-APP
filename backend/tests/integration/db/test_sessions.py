"""Sessions and pooled connections of ``app.core.db``.

* ``Database.read_session`` (read-only routes) runs every statement in
  autocommit mode: no BEGIN/ROLLBACK, each statement its own transaction.
* The pool pre-ping is one bare round trip (no transaction around it) and
  still replaces a connection whose server process went away.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import sqlalchemy as sa
from asyncpg import transaction as asyncpg_transaction

from app.core.config import Settings
from app.core.db import Database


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
