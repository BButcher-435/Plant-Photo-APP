"""Fixtures of the media integration tests.

``api_settings`` is narrowed by ``media_overrides`` (``MediaSettings`` fields;
parametrise it to change one) and cheap Argon2 parameters, so the ``app``,
``client`` and ``worker_resources`` fixtures all see the same settings::

    @pytest.mark.parametrize("media_overrides", [{"uploads_per_window": 2}])

Service tests use ``worker_resources`` (process-wide db/redis/storage in the
test loop) and the committed ``session``; API tests use ``client``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, StorageSettings
from app.core.storage import ObjectStorage
from app.modules.auth.models import User
from tests.factories.auth import create_user
from tests.integration.conftest import S3Backend, drop_buckets

_FAST_ARGON2: dict[str, Any] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def media_overrides() -> dict[str, Any]:
    """``MediaSettings`` fields to change for one test (parametrise to set)."""
    return {}


@pytest.fixture
def api_settings(api_settings: Settings, media_overrides: dict[str, Any]) -> Settings:
    return api_settings.model_copy(
        update={
            "media": api_settings.media.model_validate(
                {**api_settings.media.model_dump(), **media_overrides}
            ),
            "security": api_settings.security.model_copy(update=_FAST_ARGON2),
        }
    )


@pytest.fixture
async def owner(session: AsyncSession, api_settings: Settings) -> User:
    return await create_user(session, settings=api_settings.security)


@pytest.fixture
async def other_user(session: AsyncSession, api_settings: Settings) -> User:
    return await create_user(session, settings=api_settings.security)


@pytest.fixture
def storage_settings(s3_backend: S3Backend) -> StorageSettings:
    """Fresh buckets on every configured S3 backend (moto, plus a real server)."""
    return s3_backend.settings()


@pytest.fixture
async def storage(storage_settings: StorageSettings) -> AsyncIterator[ObjectStorage]:
    """A private ``ObjectStorage`` with its own buckets (storage helper tests)."""
    instance = ObjectStorage()
    await instance.init(storage_settings)
    try:
        await instance.ensure_buckets()
        yield instance
    finally:
        try:
            await drop_buckets(instance)
        finally:
            await instance.close()
