"""``settings.service``: privacy preferences and notification switches."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.settings.enums import MessagePermission, ProfileVisibility
from app.modules.settings.service import (
    DEFAULT_PRIVACY,
    IN_APP_CHANNEL,
    PrivacyPreferences,
    notification_enabled,
    privacy_preferences,
)
from tests.factories.auth import create_user
from tests.factories.settings import set_user_settings


async def test_stored_preferences_and_defaults(session: AsyncSession) -> None:
    private = (await create_user(session)).id
    default = (await create_user(session)).id
    unknown = uuid.uuid4()
    await set_user_settings(
        session,
        private,
        profile_visibility=ProfileVisibility.PRIVATE,
        show_in_leaderboards=False,
        show_journal_publicly=False,
        messages_from=MessagePermission.NOBODY,
    )

    preferences = await privacy_preferences(session, [private, default, unknown])

    assert preferences == {
        private: PrivacyPreferences(
            ProfileVisibility.PRIVATE, False, False, MessagePermission.NOBODY
        ),
        default: DEFAULT_PRIVACY,
        unknown: DEFAULT_PRIVACY,
    }
    assert (
        PrivacyPreferences(ProfileVisibility.PUBLIC, True, True, MessagePermission.FOLLOWERS)
        == DEFAULT_PRIVACY
    )
    assert await privacy_preferences(session, []) == {}


async def test_a_settings_row_with_defaults_has_the_default_privacy(
    session: AsyncSession,
) -> None:
    user = (await create_user(session)).id
    await set_user_settings(session, user)

    assert (await privacy_preferences(session, [user]))[user] == DEFAULT_PRIVACY


@pytest.mark.parametrize(
    ("preferences", "kind", "channel", "expected"),
    [
        ({}, "badge_awarded", IN_APP_CHANNEL, True),
        ({"badge_awarded": False}, "badge_awarded", IN_APP_CHANNEL, False),
        ({"badge_awarded": False}, "badge_awarded", "push", False),
        ({"badge_awarded": True}, "badge_awarded", IN_APP_CHANNEL, True),
        ({"badge_awarded": {"in_app": False}}, "badge_awarded", IN_APP_CHANNEL, False),
        ({"badge_awarded": {"in_app": False}}, "badge_awarded", "push", True),
        ({"badge_awarded": {"push": False}}, "badge_awarded", IN_APP_CHANNEL, True),
        ({"badge_awarded": {"in_app": "no"}}, "badge_awarded", IN_APP_CHANNEL, True),
        ({"badge_awarded": None}, "badge_awarded", IN_APP_CHANNEL, True),
        ({"contest_result": False}, "badge_awarded", IN_APP_CHANNEL, True),
    ],
)
async def test_notification_switches_are_opt_out(
    session: AsyncSession,
    preferences: dict[str, object],
    kind: str,
    channel: str,
    expected: bool,
) -> None:
    user = (await create_user(session)).id
    await set_user_settings(session, user, notification_preferences=preferences)

    assert await notification_enabled(session, user, kind, channel) is expected


async def test_users_without_settings_get_every_notification(session: AsyncSession) -> None:
    user = (await create_user(session)).id

    assert await notification_enabled(session, user, "observation_verified") is True
    assert await notification_enabled(session, uuid.uuid4(), "observation_verified") is True
