"""Fixtures of the moderation integration tests (reports, the queue, help and support).

``api_settings`` uses cheap Argon2 parameters and, by default, the built-in
moderation rules (the ``ModerationSettings`` defaults since Phase 4 W3); a
test replaces them with ``@pytest.mark.parametrize("text_rules", [[...]])``
(``image_rules`` likewise). ``support_overrides`` replaces
``SupportSettings`` fields. ``actors`` creates users with a bearer header;
``counters_consistent`` checks the counter invariants of :mod:`tests.invariants`
when a test that writes social content ends (contract 15.13).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, SupportSettings
from app.core.db import db
from app.workers.inline import consumer_handlers, drain_outbox
from tests import moderation_doubles
from tests.factories.moderation import with_moderation
from tests.integration.moderation.helpers import FAST_ARGON2, Actor, ActorFactory, make_actor
from tests.invariants import assert_post_counters_consistent, assert_profile_counters_consistent


@pytest.fixture
def text_rules() -> Sequence[str] | None:
    """Text moderation rules of the app (``None``: the built-in defaults)."""
    return None


@pytest.fixture
def image_rules() -> Sequence[str] | None:
    """Image moderation rules of the app (``None``: the built-in defaults)."""
    return None


@pytest.fixture
def support_overrides() -> dict[str, Any]:
    """``SupportSettings`` fields to replace (none by default)."""
    return {}


@pytest.fixture
def api_settings(
    api_settings: Settings,
    text_rules: Sequence[str] | None,
    image_rules: Sequence[str] | None,
    support_overrides: dict[str, Any],
) -> Settings:
    support = SupportSettings.model_validate(
        {**api_settings.support.model_dump(), **support_overrides}
    )
    settings = api_settings.model_copy(
        update={
            "security": api_settings.security.model_copy(update=FAST_ARGON2),
            "support": support,
        }
    )
    if text_rules is None and image_rules is None:
        return settings
    return with_moderation(
        settings,
        text_rules=settings.moderation.text_rules if text_rules is None else text_rules,
        image_rules=settings.moderation.image_rules if image_rules is None else image_rules,
    )


@pytest.fixture(autouse=True)
def _reset_doubles() -> Iterator[None]:
    moderation_doubles.reset()
    yield
    moderation_doubles.reset()


@pytest.fixture
def actors(session: AsyncSession, api_settings: Settings) -> ActorFactory:
    """``await actors(**create_user_options)`` -> an :class:`Actor` with a bearer header."""

    async def make(**options: Any) -> Actor:
        return await make_actor(session, api_settings, **options)

    return make


@pytest.fixture
async def counters_consistent(session: AsyncSession) -> AsyncIterator[None]:
    """Assert the profile and post counter invariants when the test ends."""
    yield
    await session.rollback()
    await assert_profile_counters_consistent(session)
    await assert_post_counters_consistent(session)


@pytest.fixture
def drain(api_settings: Settings) -> Callable[[], Awaitable[int]]:
    """Relay the outbox with every real consumer in process; returns rows published."""

    async def run() -> int:
        report = await drain_outbox(
            db.sessionmaker, settings=api_settings, handlers=consumer_handlers(api_settings)
        )
        return report.published

    return run
