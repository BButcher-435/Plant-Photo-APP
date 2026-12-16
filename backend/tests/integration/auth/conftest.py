"""Fixtures of the auth integration tests.

``api_settings`` is narrowed here to cheap Argon2 parameters (the production
ones cost ~60-90 ms per hash) plus ``security_overrides``, which a test
changes by parametrising it::

    @pytest.mark.parametrize("security_overrides", [{"login_attempts_per_window": 2}])

``make_user`` creates accounts with password hashes of the same parameters,
so logins do not rehash unless a test wants them to.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.modules.auth.models import User
from tests.factories.auth import create_user

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def security_overrides() -> dict[str, Any]:
    """``SecuritySettings`` fields to change for one test (parametrise to set)."""
    return {}


@pytest.fixture
def api_settings(api_settings: Settings, security_overrides: dict[str, Any]) -> Settings:
    security = api_settings.security.model_copy(update={**FAST_ARGON2, **security_overrides})
    return api_settings.model_copy(update={"security": security})


@pytest.fixture
def security(api_settings: Settings) -> SecuritySettings:
    return api_settings.security


MakeUser = Callable[..., Awaitable[User]]


@pytest.fixture
def make_user(session: AsyncSession, security: SecuritySettings) -> MakeUser:
    """``tests.factories.auth.create_user`` on the test session, hashed like the app."""

    async def make(**kwargs: Any) -> User:
        kwargs.setdefault("settings", security)
        return await create_user(session, **kwargs)

    return make


ClientFrom = Callable[[str], AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def client_from(app: FastAPI) -> ClientFrom:
    """A client of the app whose requests come from the given peer address."""

    @asynccontextmanager
    async def open_client(address: str) -> AsyncIterator[httpx.AsyncClient]:
        transport = httpx.ASGITransport(app=app, client=(address, 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield http

    return open_client
