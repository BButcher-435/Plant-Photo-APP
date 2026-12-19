"""Fixtures of the settings, account and erasure integration tests.

``api_settings`` uses cheap Argon2 parameters, an erasure settle delay of 0,
small erasure batches (several transactions per step) and the moderation
rules of the ``text_rules`` / ``image_rules`` fixtures (none by default; a
test overrides them with ``@pytest.mark.parametrize("text_rules",
[[REJECT_ALL_TEXT]])``). ``account_overrides`` and ``observation_overrides``
replace ``AccountSettings`` and ``ObservationSettings`` fields. ``redis`` is a
plain client on the test Redis database. ``counters_consistent`` checks the
counter invariants of :mod:`tests.invariants` when a test that writes
follows, posts, likes, bookmarks or comments ends (contract 15.13).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any, Final

import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AccountSettings, ObservationSettings, Settings
from tests.factories.moderation import with_moderation
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent

FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}
# Tests run the erasure at once and in several batches per step.
TEST_ACCOUNT: Final[dict[str, Any]] = {"erasure_settle_seconds": 0, "erasure_batch_size": 50}


@pytest.fixture
def text_rules() -> Sequence[str]:
    """Text moderation rules of the app (none by default)."""
    return ()


@pytest.fixture
def image_rules() -> Sequence[str]:
    """Image moderation rules of the app (none by default)."""
    return ()


@pytest.fixture
def account_overrides() -> dict[str, Any]:
    """``AccountSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def observation_overrides() -> dict[str, Any]:
    """``ObservationSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def api_settings(
    api_settings: Settings,
    text_rules: Sequence[str],
    image_rules: Sequence[str],
    account_overrides: dict[str, Any],
    observation_overrides: dict[str, Any],
) -> Settings:
    account = AccountSettings.model_validate(
        {**api_settings.account.model_dump(), **TEST_ACCOUNT, **account_overrides}
    )
    observations = ObservationSettings.model_validate(
        {**api_settings.observations.model_dump(), **observation_overrides}
    )
    settings = api_settings.model_copy(
        update={
            "security": api_settings.security.model_copy(update=FAST_ARGON2),
            "account": account,
            "observations": observations,
        }
    )
    return with_moderation(settings, text_rules=text_rules, image_rules=image_rules)


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis.url)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
async def counters_consistent(session: AsyncSession) -> AsyncIterator[None]:
    """Assert the profile and post counter invariants when the test ends."""
    yield
    await session.rollback()
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)
