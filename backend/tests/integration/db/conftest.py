"""Fixtures for the database integration tests.

The schema of the test database is rebuilt once per session with the real
migrations (``downgrade base`` + ``upgrade head``), so the tests exercise the
schema production gets, not ``metadata.create_all``.

Every test runs inside one outer transaction that is rolled back afterwards.
The session joins it with ``join_transaction_mode="create_savepoint"``: a
``commit()`` or ``begin_nested()`` in a test only works with SAVEPOINTs, so no
row ever outlives its test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from alembic import command
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from tests.integration.db.helpers import run_alembic


@pytest.fixture(scope="session", autouse=True)
async def migrated_database(settings: Settings) -> None:
    database = make_url(settings.database.url).database or ""
    if not database.endswith("_test"):
        pytest.fail(f"refusing to rebuild {database!r}: the test database name must end in _test")
    await run_alembic(command.downgrade, "base")
    await run_alembic(command.upgrade, "head")


@pytest.fixture(scope="session")
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    # NullPool: the migration round-trip test recreates every table, which
    # would invalidate statements cached on pooled asyncpg connections.
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as connection:
        transaction = await connection.begin()
        # Same options as the application's session factory (app.core.db).
        session = AsyncSession(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
            autoflush=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()
