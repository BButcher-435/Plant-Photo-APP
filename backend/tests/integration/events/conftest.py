"""Fixtures for the outbox, relay and consumer integration tests.

They commit for real (``clean_database`` truncates afterwards) because the
relay's contract is about transactions: rows locked by one relay are skipped
by another, failures are recorded in the relay's own transaction, and so on.
Helpers live in ``helpers.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker


@pytest.fixture
async def session_factory(
    settings: Settings, clean_database: None
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory like the worker's, on its own unpooled engine."""
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()
