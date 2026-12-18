"""Fixtures of the social integration tests.

``api_settings`` uses cheap Argon2 parameters and the moderation rules of the
``text_rules`` / ``image_rules`` fixtures (none by default; a test overrides
them with ``@pytest.mark.parametrize("text_rules", [[REVIEW_ALL_TEXT]])``).
``counters_consistent`` checks the counter invariants of
:mod:`tests.invariants` when the test ends (contract 15.13): every test that
writes follows, posts, likes, bookmarks or comments through the API or the
social service requests it (``pytestmark``).
``redis`` is a plain client on the test Redis database for assertions.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any, Final

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, SocialSettings
from app.core.db import db
from app.core.redis import redis_manager
from app.modules.feed.consumers import FeedDeps
from app.modules.feed.timeline import TimelineStore
from tests.factories.moderation import with_moderation
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def text_rules() -> Sequence[str]:
    """Text moderation rules of the app (none by default)."""
    return ()


@pytest.fixture
def image_rules() -> Sequence[str]:
    """Image moderation rules of the app (none by default)."""
    return ()


@pytest.fixture
def social_overrides() -> dict[str, Any]:
    """``SocialSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def api_settings(
    api_settings: Settings,
    text_rules: Sequence[str],
    image_rules: Sequence[str],
    social_overrides: dict[str, Any],
) -> Settings:
    social = SocialSettings.model_validate({**api_settings.social.model_dump(), **social_overrides})
    settings = api_settings.model_copy(
        update={
            "security": api_settings.security.model_copy(update=FAST_ARGON2),
            "social": social,
        }
    )
    return with_moderation(settings, text_rules=text_rules, image_rules=image_rules)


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


@pytest.fixture
def feed_deps(worker_resources: Settings) -> FeedDeps:
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=worker_resources.feed
    )
    return FeedDeps(session_factory=db.sessionmaker, settings=worker_resources, store=store)
