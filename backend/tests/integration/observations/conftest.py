"""Fixtures of the observations integration tests.

``api_settings`` uses cheap Argon2 parameters (accounts are created with the
same ones). ``observer`` and ``stranger`` are two ordinary users with their
bearer headers; ``uploaded_media`` is a confirmed observation upload of the
observer (stored in the session's buckets, so it needs the running app).
Helpers for the observations tables live in ``helpers.py``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth.models import User
from tests.factories.auth import auth_headers, create_user, unique_username
from tests.factories.media import create_uploaded_media, image_bytes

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


@dataclass(frozen=True, slots=True)
class Account:
    """A user, their username and a valid bearer header for them."""

    user: User
    username: str
    headers: dict[str, str]

    @property
    def id(self) -> uuid.UUID:
        return self.user.id


async def make_account(session: AsyncSession, settings: Settings, **kwargs: Any) -> Account:
    username = kwargs.pop("username", None) or unique_username("obs")
    user = await create_user(session, settings=settings.security, username=username, **kwargs)
    return Account(user, username, auth_headers(settings, user))


@pytest.fixture
async def observer(session: AsyncSession, api_settings: Settings) -> Account:
    return await make_account(session, api_settings, display_name="Gözlemci")


@pytest.fixture
async def stranger(session: AsyncSession, api_settings: Settings) -> Account:
    return await make_account(session, api_settings)


@pytest.fixture
async def uploaded_media(app: FastAPI, session: AsyncSession, observer: Account) -> uuid.UUID:
    """An ``uploaded`` observation photo of the observer (EXIF GPS included)."""
    return await create_uploaded_media(
        session, owner_id=observer.id, data=image_bytes(7, gps=(38.6101, 27.4512, 1043.7))
    )
