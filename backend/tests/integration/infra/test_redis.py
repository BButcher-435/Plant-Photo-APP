"""Redis manager, sliding-window rate limiter, JSON cache and token denylist."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import redis.exceptions
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.redis import (
    JsonCache,
    RedisManager,
    RedisNotInitializedError,
    SlidingWindow,
    SlidingWindowRateLimiter,
    WindowsResult,
    build_key,
    get_redis,
    hit_sliding_windows,
    redis_manager,
)
from app.core.security import JWT_LEEWAY_SECONDS, AccessTokenDenylist

pytestmark = pytest.mark.integration

_SMALL_POOL = 4


# --- manager --------------------------------------------------------------------


async def test_manager_lifecycle(settings: Settings) -> None:
    manager = RedisManager()
    with pytest.raises(RedisNotInitializedError):
        _ = manager.client

    manager.init(settings.redis)
    try:
        assert manager.is_initialized
        assert await manager.ping() is True
        assert manager.key("feed", 42) == f"{settings.redis.key_prefix}:feed:42"
    finally:
        await manager.close()
    assert not manager.is_initialized


async def test_get_redis_dependency_returns_shared_client(settings: Settings) -> None:
    redis_manager.init(settings.redis)
    try:
        assert await get_redis() is redis_manager.client
    finally:
        await redis_manager.close()


@pytest.fixture
async def small_pool(settings: Settings, key_prefix: str) -> AsyncIterator[RedisManager]:
    """A manager whose pool holds only a few connections."""
    manager = RedisManager()
    manager.init(
        settings.redis.model_copy(
            update={"max_connections": _SMALL_POOL, "pool_timeout_seconds": 5.0}
        )
    )
    try:
        yield manager
    finally:
        client = manager.client
        keys = [key async for key in client.scan_iter(match=f"{key_prefix}:*")]
        if keys:
            await client.delete(*keys)
        await manager.close()


async def test_commands_beyond_the_pool_size_wait_for_a_connection(
    small_pool: RedisManager, key_prefix: str
) -> None:
    client = small_pool.client
    empty_list = build_key(key_prefix, "never-filled")
    started = time.perf_counter()

    # Each BLPOP holds its connection for 0.1 s without blocking the server.
    results = await asyncio.gather(
        *(client.blpop([empty_list], timeout=0.1) for _ in range(3 * _SMALL_POOL))
    )

    assert results == [None] * (3 * _SMALL_POOL)
    # Three waves of 0.1 s: proof that the pool queued instead of opening more.
    assert time.perf_counter() - started >= 0.29


async def test_cache_stampede_larger_than_the_pool_succeeds(
    small_pool: RedisManager, key_prefix: str
) -> None:
    cache = JsonCache(small_pool.client, key_prefix=key_prefix, namespace="feed")
    calls = 0

    async def slow_loader() -> dict[str, int]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)
        return {"computed": calls}

    results = await asyncio.gather(
        *(cache.get_or_set("hot", slow_loader, ttl_seconds=30) for _ in range(3 * _SMALL_POOL))
    )

    assert calls == 1
    assert results == [{"computed": 1}] * (3 * _SMALL_POOL)


async def test_saturated_pool_fails_after_the_pool_timeout(
    settings: Settings, key_prefix: str
) -> None:
    manager = RedisManager()
    manager.init(
        settings.redis.model_copy(update={"max_connections": 1, "pool_timeout_seconds": 0.1})
    )
    client = manager.client
    try:

        async def hold_the_only_connection() -> object:
            return await client.blpop([build_key(key_prefix, "empty")], timeout=1)

        holder = asyncio.create_task(hold_the_only_connection())
        await asyncio.sleep(0.05)
        started = time.perf_counter()
        with pytest.raises(redis.exceptions.ConnectionError):
            await client.get(build_key(key_prefix, "anything"))
        assert time.perf_counter() - started < 0.5
        assert await holder is None
    finally:
        await manager.close()


def test_build_key_rejects_empty_segments() -> None:
    assert build_key("p", "a", 1, uuid.UUID(int=0)).startswith("p:a:1:00000000-")
    with pytest.raises(ValueError, match="empty"):
        build_key("p", "a", "")


# --- rate limiter ---------------------------------------------------------------


def _limiter(
    redis: Redis, key_prefix: str, *, limit: int, window_seconds: float
) -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(
        redis, key_prefix=key_prefix, name="login", limit=limit, window_seconds=window_seconds
    )


async def test_rate_limiter_admits_up_to_limit(redis_client: Redis, key_prefix: str) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=3, window_seconds=10)

    results = [await limiter.hit("user-1") for _ in range(4)]

    assert [r.allowed for r in results] == [True, True, True, False]
    assert [r.remaining for r in results] == [2, 1, 0, 0]
    assert [r.retry_after_seconds for r in results[:3]] == [0, 0, 0]
    assert 9 <= results[3].retry_after_seconds <= 10
    assert all(r.limit == 3 for r in results)


async def test_rate_limiter_window_slides(redis_client: Redis, key_prefix: str) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=2, window_seconds=0.5)

    assert (await limiter.hit("ip-1")).allowed
    assert (await limiter.hit("ip-1")).allowed
    denied = await limiter.hit("ip-1")
    assert not denied.allowed
    assert denied.retry_after_seconds == 1

    await asyncio.sleep(0.6)

    assert (await limiter.hit("ip-1")).allowed


async def test_rate_limiter_rejections_do_not_extend_the_window(
    redis_client: Redis, key_prefix: str
) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=1, window_seconds=0.5)
    assert (await limiter.hit("ip-2")).allowed

    for _ in range(5):
        assert not (await limiter.hit("ip-2")).allowed
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)

    assert (await limiter.hit("ip-2")).allowed


async def test_rate_limiter_is_atomic_under_concurrency(
    redis_client: Redis, key_prefix: str
) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=5, window_seconds=10)

    results = await asyncio.gather(*(limiter.hit("burst") for _ in range(40)))

    assert sum(r.allowed for r in results) == 5
    assert sorted(r.remaining for r in results if r.allowed) == [0, 1, 2, 3, 4]


async def test_rate_limiter_identifiers_are_independent(
    redis_client: Redis, key_prefix: str
) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=1, window_seconds=10)

    assert (await limiter.hit("alice")).allowed
    assert (await limiter.hit("bob")).allowed
    assert not (await limiter.hit("alice")).allowed


async def test_rate_limiter_key_expires_with_window(redis_client: Redis, key_prefix: str) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=3, window_seconds=2)
    await limiter.hit("ttl")

    ttl_ms = await redis_client.pttl(build_key(key_prefix, "ratelimit", "login", "ttl"))

    assert 0 < ttl_ms <= 2000


async def test_rate_limiter_reset(redis_client: Redis, key_prefix: str) -> None:
    limiter = _limiter(redis_client, key_prefix, limit=1, window_seconds=10)
    await limiter.hit("reset-me")

    await limiter.reset("reset-me")

    assert (await limiter.hit("reset-me")).allowed


@pytest.mark.parametrize(("limit", "window"), [(0, 1.0), (1, 0.0)])
async def test_rate_limiter_rejects_invalid_configuration(
    redis_client: Redis, key_prefix: str, limit: int, window: float
) -> None:
    with pytest.raises(ValueError, match="must be"):
        _limiter(redis_client, key_prefix, limit=limit, window_seconds=window)


# --- JSON cache -----------------------------------------------------------------


def _cache(redis: Redis, key_prefix: str, **kwargs: float) -> JsonCache:
    return JsonCache(redis, key_prefix=key_prefix, namespace="feed", **kwargs)


async def test_cache_round_trip(redis_client: Redis, key_prefix: str) -> None:
    cache = _cache(redis_client, key_prefix)
    value = {"items": [{"id": str(uuid.uuid4()), "likes": 3}], "next": None, "page": 1}

    assert await cache.get("home") is None
    await cache.set("home", value, ttl_seconds=30)

    assert await cache.get("home") == value
    assert 0 < await redis_client.pttl(cache.key("home")) <= 30_000
    assert await cache.delete("home", "absent") == 1
    assert await cache.get("home") is None
    assert await cache.delete() == 0


async def test_cache_entries_expire(redis_client: Redis, key_prefix: str) -> None:
    cache = _cache(redis_client, key_prefix)
    await cache.set("short", [1, 2, 3], ttl_seconds=0.1)

    await asyncio.sleep(0.2)

    assert await cache.get("short") is None


async def test_get_or_set_uses_cached_value(redis_client: Redis, key_prefix: str) -> None:
    cache = _cache(redis_client, key_prefix)
    await cache.set("map", {"cells": 7}, ttl_seconds=30)

    async def loader() -> dict[str, int]:
        pytest.fail("loader must not run on a cache hit")

    assert await cache.get_or_set("map", loader, ttl_seconds=30) == {"cells": 7}


async def test_get_or_set_is_single_flight(redis_client: Redis, key_prefix: str) -> None:
    cache = _cache(redis_client, key_prefix)
    calls = 0

    async def slow_loader() -> dict[str, int]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.2)
        return {"computed": calls}

    results = await asyncio.gather(
        *(cache.get_or_set("hot", slow_loader, ttl_seconds=30) for _ in range(25))
    )

    assert calls == 1
    assert all(result == {"computed": 1} for result in results)
    assert await redis_client.exists(f"{cache.key('hot')}:lock") == 0


async def test_get_or_set_releases_lock_when_loader_fails(
    redis_client: Redis, key_prefix: str
) -> None:
    cache = _cache(redis_client, key_prefix)

    async def failing_loader() -> int:
        raise RuntimeError("database unavailable")

    with pytest.raises(RuntimeError, match="database unavailable"):
        await cache.get_or_set("fragile", failing_loader, ttl_seconds=30)

    assert await redis_client.exists(f"{cache.key('fragile')}:lock") == 0

    async def loader() -> int:
        return 5

    assert await cache.get_or_set("fragile", loader, ttl_seconds=30) == 5


async def test_get_or_set_survives_a_stuck_lock_holder(
    redis_client: Redis, key_prefix: str
) -> None:
    cache = _cache(redis_client, key_prefix, lock_wait_seconds=0.2)
    lock_key = f"{cache.key('orphan')}:lock"
    await redis_client.set(lock_key, "someone-else", px=60_000)

    async def loader() -> str:
        return "fresh"

    assert await cache.get_or_set("orphan", loader, ttl_seconds=30) == "fresh"
    # The foreign lock is left alone: only its owner may release it.
    assert await redis_client.get(lock_key) == b"someone-else"
    assert await cache.get("orphan") == "fresh"


# --- access token denylist ------------------------------------------------------


async def test_denylist_revokes_until_expiry(redis_client: Redis, key_prefix: str) -> None:
    denylist = AccessTokenDenylist(redis_client, key_prefix=key_prefix)
    revoked, other = uuid.uuid4(), uuid.uuid4()

    await denylist.revoke(revoked, datetime.now(UTC) + timedelta(seconds=60))

    assert await denylist.is_revoked(revoked)
    assert not await denylist.is_revoked(other)
    ttl = await redis_client.ttl(build_key(key_prefix, "auth", "revoked-jti", revoked))
    assert 60 < ttl <= 60 + JWT_LEEWAY_SECONDS + 1


async def test_denylist_ignores_long_expired_tokens(redis_client: Redis, key_prefix: str) -> None:
    denylist = AccessTokenDenylist(redis_client, key_prefix=key_prefix)
    jti = uuid.uuid4()

    await denylist.revoke(jti, datetime.now(UTC) - timedelta(hours=1))

    assert not await denylist.is_revoked(jti)


async def test_several_windows_count_like_consecutive_limiters(
    redis_client: Redis, key_prefix: str
) -> None:
    """One round trip for several limiters (the DM send's per-minute and daily windows):
    each window with room records the request; the first full one refuses it and the
    windows after it are neither checked nor charged."""
    short = SlidingWindow(name="burst", limit=2, window_seconds=10)
    long = SlidingWindow(name="daily", limit=3, window_seconds=60)
    windows = [short, long]

    async def hit() -> WindowsResult:
        return await hit_sliding_windows(
            redis_client, key_prefix=key_prefix, windows=windows, identifier="user:1"
        )

    async def recorded(window: SlidingWindow) -> int:
        return int(
            await redis_client.zcard(build_key(key_prefix, "ratelimit", window.name, "user:1"))
        )

    assert (await hit()).refused is None
    assert (await hit()).refused is None
    refused = await hit()
    assert refused.refused == short
    assert 9 <= refused.retry_after_seconds <= 10
    # The refusal stopped the run: the daily window kept the two admitted requests.
    assert (await recorded(short), await recorded(long)) == (2, 2)

    # A window that admits records the request; the full one after it refuses.
    windows = [SlidingWindow(name="other", limit=5, window_seconds=10), long]
    assert (await hit()).refused is None
    daily_full = await hit()
    assert daily_full.refused == long
    assert 59 <= daily_full.retry_after_seconds <= 60
    assert await recorded(windows[0]) == 2
    assert await recorded(long) == 3
    # The single-window limiter reads the same keys.
    single = SlidingWindowRateLimiter(
        redis_client, key_prefix=key_prefix, name="daily", limit=3, window_seconds=60
    )
    assert not (await single.hit("user:1")).allowed
    with pytest.raises(ValueError, match="at least one window"):
        await hit_sliding_windows(
            redis_client, key_prefix=key_prefix, windows=[], identifier="user:1"
        )
