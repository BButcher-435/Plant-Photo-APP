"""Fixtures of the badges integration tests.

``deps`` runs the ``badges`` consumer against the test database through its
own unpooled engine (like the worker's session factory) with the built-in
rules and a recording relay kick (``kicks``); tests that read the committed
state use ``session``. ``observer`` is an ordinary active user.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.modules.auth.models import User
from app.modules.badges.consumers import BadgeDeps
from app.modules.badges.rules import BadgeRuleRegistry, builtin_rules
from tests.factories.auth import create_user
from tests.factories.events import RecordingKick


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
def kicks() -> RecordingKick:
    return RecordingKick()


@pytest.fixture
def deps(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, kicks: RecordingKick
) -> BadgeDeps:
    return BadgeDeps(
        session_factory=session_factory,
        settings=settings,
        rules=BadgeRuleRegistry(builtin_rules()),
        kick_relay=kicks,
    )


@pytest.fixture
async def observer(session: AsyncSession) -> User:
    return await create_user(session)
