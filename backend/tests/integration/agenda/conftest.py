"""Fixtures of the journal (agenda) integration tests.

``deps`` runs the ``agenda`` consumer against the test database through its
own unpooled engine (like the worker's session factory); tests that read the
committed state use ``session``. ``flower``/``tree`` are species of two
categories, ``observer`` the journal owner.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import create_engine, create_sessionmaker
from app.modules.agenda.consumers import AgendaDeps
from app.modules.auth.models import User
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.species import create_species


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
def deps(session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> AgendaDeps:
    return AgendaDeps(session_factory=session_factory, settings=settings)


@pytest.fixture
async def observer(session: AsyncSession) -> User:
    return await create_user(session)


@pytest.fixture
async def flower(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", common_name_tr="Çiğdem")


@pytest.fixture
async def tree(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="tree", is_endemic=True)
