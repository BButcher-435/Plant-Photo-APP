"""Redis access: connection management, key namespacing, rate limiting, caching.

Redis holds only reconstructible or short-lived state (cache entries, rate
limit windows, revoked token ids, worker heartbeats); PostgreSQL remains the
source of truth. Every key is namespaced with ``settings.redis.key_prefix`` so
several environments can share one Redis instance safely.
"""

from __future__ import annotations

import asyncio
import math
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar, cast

import orjson
from redis.asyncio import BlockingConnectionPool, Redis

from app.core.config import RedisSettings

T = TypeVar("T")

KeyPart = str | int | uuid.UUID


def build_key(prefix: str, *parts: KeyPart) -> str:
    """Join ``prefix`` and ``parts`` into a ``prefix:part:part`` Redis key."""
    segments = [prefix, *(str(part) for part in parts)]
    if any(not segment for segment in segments):
        msg = "redis key segments must not be empty"
        raise ValueError(msg)
    return ":".join(segments)


class RedisNotInitializedError(RuntimeError):
    """Raised when Redis is used before ``RedisManager.init`` was called."""


class RedisManager:
    """Per-process owner of the asyncio Redis client (and its connection pool)."""

    def __init__(self) -> None:
        self._client: Redis | None = None
        self._key_prefix: str | None = None
        # Clients inherited across fork(), kept referenced so that their
        # finalizers never close connections the parent still uses.
        self._abandoned: list[Redis] = []

    @property
    def is_initialized(self) -> bool:
        return self._client is not None

    def reset_after_fork(self) -> None:
        """Forget the client without closing its connections (forked child).

        The pooled connections are shared with the parent and bound to its
        event loop; :meth:`init` then creates a fresh client.
        """
        if self._client is not None:
            self._abandoned.append(self._client)
        self._client = None
        self._key_prefix = None

    def init(self, settings: RedisSettings) -> None:
        if self._client is not None:
            return
        # A blocking pool: when every connection is busy (a burst, or Redis
        # stalling on fsync) a command waits up to pool_timeout_seconds for a
        # free connection instead of failing at once with MaxConnectionsError.
        # Connections are opened lazily by the pool: init never blocks.
        pool = BlockingConnectionPool.from_url(
            settings.url,
            max_connections=settings.max_connections,
            timeout=settings.pool_timeout_seconds,
            socket_timeout=settings.socket_timeout_seconds,
            socket_connect_timeout=settings.socket_timeout_seconds,
            health_check_interval=30,
        )
        # from_pool hands the pool to the client, so close() disconnects it.
        self._client = Redis.from_pool(pool)
        self._key_prefix = settings.key_prefix

    @property
    def client(self) -> Redis:
        if self._client is None:
            msg = "RedisManager.init() has not been called"
            raise RedisNotInitializedError(msg)
        return self._client

    @property
    def key_prefix(self) -> str:
        if self._key_prefix is None:
            msg = "RedisManager.init() has not been called"
            raise RedisNotInitializedError(msg)
        return self._key_prefix

    def key(self, *parts: KeyPart) -> str:
        """Namespaced key built with the configured prefix."""
        return build_key(self.key_prefix, *parts)

    async def ping(self) -> bool:
        return bool(await self.client.ping())

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        self._client = None
        self._key_prefix = None


redis_manager = RedisManager()


async def get_redis() -> Redis:
    """FastAPI dependency returning the shared Redis client."""
    return redis_manager.client


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    # Whole seconds until a request would be admitted (0 when allowed); the
    # value for an HTTP ``Retry-After`` header.
    retry_after_seconds: int


# Sliding window log over a sorted set (score = admission time in µs).
# Everything happens inside one script, so concurrent callers can never admit
# more than ``limit`` requests, and Redis server TIME is used so that clock
# skew between API replicas cannot widen or shrink the window. Rejected
# requests are not recorded: a client hammering the endpoint regains access
# as soon as its oldest admitted request leaves the window.
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window_us = tonumber(ARGV[2])
local now_parts = redis.call('TIME')
local now_us = tonumber(now_parts[1]) * 1000000 + tonumber(now_parts[2])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_us - window_us)
local count = redis.call('ZCARD', key)
if count < limit then
    redis.call('ZADD', key, now_us, now_parts[1] .. '.' .. now_parts[2] .. ':' .. ARGV[3])
    redis.call('PEXPIRE', key, math.ceil(window_us / 1000))
    return {1, limit - count - 1, 0}
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
return {0, 0, math.ceil((tonumber(oldest[2]) + window_us - now_us) / 1000)}
"""


class SlidingWindowRateLimiter:
    """Allow at most ``limit`` requests per ``window_seconds`` per identifier."""

    def __init__(
        self,
        redis: Redis,
        *,
        key_prefix: str,
        name: str,
        limit: int,
        window_seconds: float,
    ) -> None:
        if limit < 1:
            msg = "limit must be >= 1"
            raise ValueError(msg)
        if window_seconds <= 0:
            msg = "window_seconds must be > 0"
            raise ValueError(msg)
        self._redis = redis
        self._key_prefix = key_prefix
        self._name = name
        self._limit = limit
        self._window_us = math.ceil(window_seconds * 1_000_000)
        self._script = redis.register_script(_SLIDING_WINDOW_LUA)

    def _key(self, identifier: str) -> str:
        return build_key(self._key_prefix, "ratelimit", self._name, identifier)

    async def hit(self, identifier: str) -> RateLimitResult:
        """Record one request for ``identifier`` if the window has room."""
        allowed, remaining, retry_after_ms = await self._script(
            keys=[self._key(identifier)],
            args=[self._limit, self._window_us, secrets.token_hex(8)],
        )
        if allowed:
            return RateLimitResult(True, self._limit, int(remaining), 0)
        return RateLimitResult(False, self._limit, 0, max(1, math.ceil(int(retry_after_ms) / 1000)))

    async def reset(self, identifier: str) -> None:
        """Forget the window of ``identifier`` (e.g. after a successful login)."""
        await self._redis.delete(self._key(identifier))


# Several sliding windows of one request in one round trip: the windows are checked in
# order exactly like consecutive single-window scripts (one Redis TIME for all): a window
# with room records the request; the first full window stops the run and later windows are
# neither checked nor charged. Returns {0, 0} when every window admitted the request, else
# {index of the refusing window (1-based), milliseconds until it has room}.
_SLIDING_WINDOWS_LUA = """
local now_parts = redis.call('TIME')
local now_us = tonumber(now_parts[1]) * 1000000 + tonumber(now_parts[2])
local member = now_parts[1] .. '.' .. now_parts[2] .. ':' .. ARGV[#ARGV]
for i = 1, #KEYS do
    local key = KEYS[i]
    local limit = tonumber(ARGV[2 * i - 1])
    local window_us = tonumber(ARGV[2 * i])
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now_us - window_us)
    if redis.call('ZCARD', key) >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        return {i, math.ceil((tonumber(oldest[2]) + window_us - now_us) / 1000)}
    end
    redis.call('ZADD', key, now_us, member)
    redis.call('PEXPIRE', key, math.ceil(window_us / 1000))
end
return {0, 0}
"""


@dataclass(frozen=True, slots=True)
class SlidingWindow:
    """One limiter of :func:`hit_sliding_windows`, named like a sliding window limiter."""

    name: str
    limit: int
    window_seconds: float


@dataclass(frozen=True, slots=True)
class WindowsResult:
    """``refused`` is the first window without room (``None``: every window admitted)."""

    refused: SlidingWindow | None
    retry_after_seconds: int


async def hit_sliding_windows(
    redis: Redis, *, key_prefix: str, windows: Sequence[SlidingWindow], identifier: str
) -> WindowsResult:
    """Count one request of ``identifier`` against several limiters in one round trip.

    Equivalent to calling :meth:`SlidingWindowRateLimiter.hit` for each window
    in order and stopping at the first refusal: the request is recorded in the
    windows before the refusing one only.
    """
    if not windows:
        msg = "hit_sliding_windows needs at least one window"
        raise ValueError(msg)
    arguments: list[int | str] = []
    for window in windows:
        if window.limit < 1 or window.window_seconds <= 0:
            msg = "every window needs limit >= 1 and window_seconds > 0"
            raise ValueError(msg)
        arguments.extend((window.limit, math.ceil(window.window_seconds * 1_000_000)))
    arguments.append(secrets.token_hex(8))
    script = redis.register_script(_SLIDING_WINDOWS_LUA)
    refused_index, retry_after_ms = await script(
        keys=[build_key(key_prefix, "ratelimit", window.name, identifier) for window in windows],
        args=arguments,
    )
    if not refused_index:
        return WindowsResult(None, 0)
    return WindowsResult(
        windows[int(refused_index) - 1], max(1, math.ceil(int(retry_after_ms) / 1000))
    )


# Deletes the lock only if it still holds our token, so a loader that outlived
# its lock TTL cannot release a lock that another process acquired since.
_RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


class JsonCache:
    """JSON (orjson) cache with single-flight recomputation.

    ``get_or_set`` lets exactly one caller per key recompute an expired entry
    (guarded by a ``SET NX PX`` lock) while concurrent callers poll for the
    fresh value. This prevents a cache stampede on hot keys such as the public
    feed and map tiles, which must answer within 500 ms (FOG-1).
    """

    def __init__(
        self,
        redis: Redis,
        *,
        key_prefix: str,
        namespace: str,
        lock_ttl_seconds: float = 10.0,
        lock_wait_seconds: float = 2.0,
        poll_interval_seconds: float = 0.025,
    ) -> None:
        self._redis = redis
        self._key_prefix = key_prefix
        self._namespace = namespace
        self._lock_ttl_ms = math.ceil(lock_ttl_seconds * 1000)
        self._lock_wait_seconds = lock_wait_seconds
        self._poll_interval_seconds = poll_interval_seconds
        self._release_script = redis.register_script(_RELEASE_LOCK_LUA)

    def key(self, key: str) -> str:
        return build_key(self._key_prefix, "cache", self._namespace, key)

    async def get(self, key: str) -> Any | None:
        """Cached value, or ``None`` on a miss (a cached JSON ``null`` also reads as ``None``)."""
        raw = await self._redis.get(self.key(key))
        return None if raw is None else orjson.loads(raw)

    async def set(self, key: str, value: Any, *, ttl_seconds: float) -> None:
        await self._redis.set(
            self.key(key),
            orjson.dumps(value, option=orjson.OPT_NON_STR_KEYS),
            px=math.ceil(ttl_seconds * 1000),
        )

    async def delete(self, *keys: str) -> int:
        if not keys:
            return 0
        return int(await self._redis.delete(*(self.key(key) for key in keys)))

    async def get_or_set(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        *,
        ttl_seconds: float,
    ) -> T:
        """Return the cached value or compute it once with ``loader``.

        ``loader`` must return JSON-serialisable data; callers receive the
        decoded JSON on later hits. If the lock holder does not publish a value
        within ``lock_wait_seconds`` the caller computes the value itself, so a
        crashed holder can delay but never block readers.
        """
        full_key = self.key(key)
        raw = await self._redis.get(full_key)
        if raw is not None:
            return cast("T", orjson.loads(raw))

        lock_key = f"{full_key}:lock"
        token = secrets.token_hex(16)
        deadline = time.monotonic() + self._lock_wait_seconds
        while True:
            if await self._redis.set(lock_key, token, nx=True, px=self._lock_ttl_ms):
                try:
                    # Another caller may have filled the entry between our
                    # miss and acquiring the lock.
                    raw = await self._redis.get(full_key)
                    if raw is not None:
                        return cast("T", orjson.loads(raw))
                    value = await loader()
                    await self.set(key, value, ttl_seconds=ttl_seconds)
                    return value
                finally:
                    await self._release_script(keys=[lock_key], args=[token])

            await asyncio.sleep(self._poll_interval_seconds)
            raw = await self._redis.get(full_key)
            if raw is not None:
                return cast("T", orjson.loads(raw))
            if time.monotonic() >= deadline:
                value = await loader()
                await self.set(key, value, ttl_seconds=ttl_seconds)
                return value
