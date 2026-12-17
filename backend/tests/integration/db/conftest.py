"""Fixtures for the database integration tests.

The schema of the test database is rebuilt once per session with the real
migrations by ``migrated_database`` (``tests/integration/conftest.py``), so
the tests exercise the schema production gets, not ``metadata.create_all``.

Every test runs inside one outer transaction that is rolled back afterwards.
The session joins it with ``join_transaction_mode="create_savepoint"``: a
``commit()`` or ``begin_nested()`` in a test only works with SAVEPOINTs, so no
row ever outlives its test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.db import create_engine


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
