"""The category list cache (Redis JsonCache, 10 minutes, database fallback)."""

from __future__ import annotations

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.redis import redis_manager
from app.modules.species import service
from tests.integration.species.helpers import add_category, remove_category
from tests.logs import capture_module_logs


def _cache_key(settings: Settings) -> str:
    return (
        f"{settings.redis.key_prefix}:cache:{service.CATEGORY_CACHE_NAMESPACE}:"
        f"{service.CATEGORY_CACHE_KEY}"
    )


async def test_categories_are_cached_for_ten_minutes(
    worker_resources: Settings, session: AsyncSession
) -> None:
    first = await service.cached_categories(session)
    ttl_ms = await redis_manager.client.pttl(_cache_key(worker_resources))

    assert first == await service.list_categories(session)
    assert 590_000 < ttl_ms <= service.CATEGORY_CACHE_TTL_SECONDS * 1000


async def test_cached_categories_are_served_until_invalidated(
    worker_resources: Settings, session: AsyncSession
) -> None:
    before = await service.cached_categories(session)
    await add_category(session, "zz_cached")
    try:
        stale = await service.cached_categories(session)
        await service.invalidate_category_cache()
        fresh = await service.cached_categories(session)
    finally:
        await remove_category(session, "zz_cached")
        await service.invalidate_category_cache()

    assert stale == before
    assert [category.code for category in fresh] == [
        *(category.code for category in before),
        "zz_cached",
    ]


async def test_the_cache_holds_plain_json(
    worker_resources: Settings, session: AsyncSession
) -> None:
    await service.cached_categories(session)
    raw = await redis_manager.client.get(_cache_key(worker_resources))

    assert raw is not None
    assert raw.startswith(
        b'[{"code":"plant","name_tr":"Bitki","name_en":"Plant","kind":"biological"'
    )


async def test_a_redis_outage_falls_back_to_the_database(
    worker_resources: Settings, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenCache:
        async def get_or_set(self, *args: object, **kwargs: object) -> object:
            raise RedisConnectionError("connection refused")

    monkeypatch.setattr(service, "_category_cache", BrokenCache)

    with capture_module_logs(service) as logs:
        categories = await service.cached_categories(session)

    assert categories == await service.list_categories(session)
    assert logs == [
        {
            "event": "species_category_cache_unavailable",
            "error": "ConnectionError",
            "log_level": "warning",
        }
    ]
