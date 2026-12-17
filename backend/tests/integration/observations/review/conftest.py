"""Fixtures of the expert review integration tests.

They extend ``tests/integration/observations/conftest.py`` (cheap Argon2
``api_settings``, ``Account``, ``observer``, ``stranger``). ``expert`` is an
expert with the ``flower`` specialty, ``other_expert`` a second one,
``generalist`` an expert without any specialty. ``make_expert`` creates
more (keywords go to :func:`tests.factories.review.create_expert`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from tests.factories.auth import auth_headers, unique_username
from tests.factories.review import create_expert
from tests.integration.observations.conftest import Account

MakeExpert = Callable[..., Awaitable[Account]]


@pytest.fixture
def make_expert(session: AsyncSession, api_settings: Settings) -> MakeExpert:
    async def make(**kwargs: Any) -> Account:
        username = kwargs.pop("username", None) or unique_username("expert")
        user = await create_expert(
            session, settings=api_settings.security, username=username, **kwargs
        )
        return Account(user, username, auth_headers(api_settings, user))

    return make


@pytest.fixture
async def expert(make_expert: MakeExpert) -> Account:
    return await make_expert(specialties=("flower",))


@pytest.fixture
async def other_expert(make_expert: MakeExpert) -> Account:
    return await make_expert(specialties=("flower",))


@pytest.fixture
async def generalist(make_expert: MakeExpert) -> Account:
    """An expert without any specialty: sees only uncategorised observations."""
    return await make_expert(specialties=())
