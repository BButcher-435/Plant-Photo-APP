"""Fixtures of the feed integration tests.

``feed_deps`` runs the ``feed`` consumer against the process-wide database
and Redis (``worker_resources`` initialises them unless the running ``app``
already did). ``feed_overrides`` (``map_overrides``) replaces ``FeedSettings``
(``MapSettings``) fields for the app and the consumer alike (override the
fixture, or parametrize it).
``redis`` is a plain client on the test Redis database for assertions.
``world`` bundles the session, the consumer dependencies, Redis and the
account settings. Accounts use cheap Argon2 parameters.
``counters_consistent`` checks the counter invariants of :mod:`tests.invariants`
when the test ends (contract 15.13): the share-post consumer tests request it
and arrange follows and posts with the counter-keeping helpers of
:mod:`tests.integration.feed.helpers`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Final

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import FeedSettings, MapSettings, SecuritySettings, Settings
from app.core.db import db
from app.core.redis import redis_manager
from app.modules.feed.consumers import FeedDeps
from app.modules.feed.timeline import TimelineStore
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def feed_overrides() -> dict[str, Any]:
    """``FeedSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def map_overrides() -> dict[str, Any]:
    """``MapSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def api_settings(
    api_settings: Settings, feed_overrides: dict[str, Any], map_overrides: dict[str, Any]
) -> Settings:
    feed = FeedSettings.model_validate({**api_settings.feed.model_dump(), **feed_overrides})
    map_settings = MapSettings.model_validate({**api_settings.map.model_dump(), **map_overrides})
    return api_settings.model_copy(
        update={
            "security": api_settings.security.model_copy(update=FAST_ARGON2),
            "feed": feed,
            "map": map_settings,
        }
    )


@pytest.fixture
def fast_security(api_settings: Settings) -> SecuritySettings:
    return api_settings.security


@pytest.fixture
def feed_deps(worker_resources: Settings) -> FeedDeps:
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=worker_resources.feed
    )
    return FeedDeps(session_factory=db.sessionmaker, settings=worker_resources, store=store)


@pytest.fixture
def store(feed_deps: FeedDeps) -> TimelineStore:
    return feed_deps.store


@pytest.fixture
async def counters_consistent(session: AsyncSession) -> AsyncIterator[None]:
    """Assert the profile and post counter invariants when the test ends."""
    yield
    await session.rollback()
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis.url)
    try:
        yield client
    finally:
        await client.aclose()


@dataclass(frozen=True, slots=True)
class FeedWorld:
    """What a feed integration test works with."""

    session: AsyncSession
    deps: FeedDeps
    redis: Redis
    security: SecuritySettings

    @property
    def store(self) -> TimelineStore:
        return self.deps.store


@pytest.fixture
def world(
    session: AsyncSession, feed_deps: FeedDeps, redis: Redis, fast_security: SecuritySettings
) -> FeedWorld:
    return FeedWorld(session=session, deps=feed_deps, redis=redis, security=fast_security)
