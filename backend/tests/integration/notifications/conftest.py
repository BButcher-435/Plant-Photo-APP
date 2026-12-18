"""Fixtures of the notifications integration tests.

``deps`` runs the ``notifications`` consumer against the test database
through its own unpooled engine (like the worker's session factory), with
``notifications.contest_batch_size`` 2 so that a handful of participants
spans several batches. ``recipient`` is an ordinary active user.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.modules.auth.models import User
from app.modules.notifications.consumers import NotificationDeps
from tests.factories.auth import create_user

CONTEST_BATCH_SIZE = 2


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


@pytest.fixture
def deps(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> NotificationDeps:
    notifications = settings.notifications.model_copy(
        update={"contest_batch_size": CONTEST_BATCH_SIZE}
    )
    return NotificationDeps(
        session_factory=session_factory,
        settings=settings.model_copy(update={"notifications": notifications}),
    )


@pytest.fixture
async def recipient(session: AsyncSession) -> User:
    return await create_user(session)
