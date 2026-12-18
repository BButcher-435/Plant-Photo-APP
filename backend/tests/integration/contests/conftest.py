"""Fixtures of the contests integration tests.

``deps`` runs the ``contests`` consumer against the test database through
its own unpooled engine (like the worker's session factory); tests read the
committed state with ``session``. ``api_settings`` uses cheap Argon2
parameters (``fast_security`` creates accounts with them) and turns relay
kicks off; ``kicks`` records the lifecycle's relay kicks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import SecuritySettings, Settings
from app.core.db import create_engine, create_sessionmaker
from app.modules.contests.consumers import ContestDeps
from tests.factories.events import RecordingKick

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    return api_settings.model_copy(
        update={"security": api_settings.security.model_copy(update=FAST_ARGON2)}
    )


@pytest.fixture
def fast_security(api_settings: Settings) -> SecuritySettings:
    return api_settings.security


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
def deps(session_factory: async_sessionmaker[AsyncSession], api_settings: Settings) -> ContestDeps:
    return ContestDeps(session_factory=session_factory, settings=api_settings)


@pytest.fixture
def kicks() -> RecordingKick:
    return RecordingKick()
