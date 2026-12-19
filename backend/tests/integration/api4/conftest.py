"""Fixtures of the client API addition tests (contract 16).

Accounts use cheap Argon2 parameters (``api_settings``); ``account`` creates
a user with its bearer header; ``map_deps`` runs the ``map`` consumer against
the process-wide database.
"""

from __future__ import annotations

from typing import Any, Final

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.modules.auth.enums import UserStatus
from app.modules.map.consumers import MapDeps
from tests.factories.auth import auth_headers, create_user
from tests.integration.api4.helpers import Account, AccountFactory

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
def account(session: AsyncSession, api_settings: Settings) -> AccountFactory:
    async def make(
        *,
        role: UserRole = UserRole.USER,
        status: UserStatus = UserStatus.ACTIVE,
        specialties: tuple[str, ...] = (),
        **values: Any,
    ) -> Account:
        user = await create_user(
            session,
            role=role,
            status=status,
            specialties=specialties,
            settings=api_settings.security,
            **values,
        )
        return Account(user=user, headers=auth_headers(api_settings, user))

    return make


@pytest.fixture
def map_deps(worker_resources: Settings) -> MapDeps:
    return MapDeps(session_factory=db.sessionmaker, settings=worker_resources)
