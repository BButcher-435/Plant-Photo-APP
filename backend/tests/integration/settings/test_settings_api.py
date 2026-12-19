"""``/settings``: preferences, notification switches and the location-precision apply request."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.notifications.enums import NotificationKind
from app.modules.settings.models import UserSettings
from app.modules.settings.service import notification_enabled
from app.modules.social.enums import FollowStatus
from app.modules.social.models import Follow
from tests.factories.auth import create_user
from tests.factories.settings import set_user_settings
from tests.factories.social import follow
from tests.integration.settings.helpers import API, headers, outbox_payloads, outbox_types
from tests.invariants import assert_profile_counters_consistent

DEFAULTS = {
    "profile_visibility": "public",
    "location_precision": "exact",
    "messages_from": "followers",
    "show_in_leaderboards": True,
    "show_journal_publicly": True,
    "language": "tr",
    "theme": "system",
}


async def _stored(session: AsyncSession, user_id: Any) -> UserSettings | None:
    row: UserSettings | None = await session.scalar(
        sa.select(UserSettings)
        .where(UserSettings.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return row


async def test_settings_start_with_the_defaults_and_no_row(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.get(f"{API}/settings", headers=headers(api_settings, user))

    assert response.status_code == 200
    assert response.json() == DEFAULTS
    assert response.headers["Cache-Control"] == "no-store"
    assert await _stored(session, user.id) is None


async def test_patch_creates_the_row_and_changes_only_the_given_fields(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)

    first = await client.patch(
        f"{API}/settings", json={"theme": "dark", "language": "en"}, headers=auth
    )
    second = await client.patch(f"{API}/settings", json={"messages_from": "nobody"}, headers=auth)
    read = await client.get(f"{API}/settings", headers=auth)

    assert first.status_code == 200, first.text
    assert first.json() == {**DEFAULTS, "theme": "dark", "language": "en"}
    assert second.json() == {
        **DEFAULTS,
        "theme": "dark",
        "language": "en",
        "messages_from": "nobody",
    }
    assert read.json() == second.json()
    stored = await _stored(session, user.id)
    assert stored is not None
    assert stored.messages_from == "nobody"
    assert second.headers["Cache-Control"] == "no-store"


async def test_a_patch_without_fields_is_an_empty_update(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(f"{API}/settings", json={}, headers=headers(api_settings, user))

    assert response.status_code == 422
    assert response.json()["code"] == "empty_update"
    assert response.headers["Cache-Control"] == "no-store"
    assert await _stored(session, user.id) is None


@pytest.mark.parametrize("field", sorted(DEFAULTS))
async def test_no_setting_may_be_null(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, field: str
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(
        f"{API}/settings", json={field: None}, headers=headers(api_settings, user)
    )

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "body",
    [{"language": "de"}, {"theme": "sepia"}, {"profile_visibility": "secret"}, {"colour": "red"}],
)
async def test_unknown_values_and_fields_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, body: dict[str, Any]
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(f"{API}/settings", json=body, headers=headers(api_settings, user))

    assert response.status_code == 422
    assert await _stored(session, user.id) is None


async def test_settings_need_authentication(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"{API}/settings")).status_code == 401
    assert (await client.patch(f"{API}/settings", json={"theme": "dark"})).status_code == 401


async def test_leaving_private_accepts_every_pending_request(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    await set_user_settings(session, owner.id, profile_visibility="private")
    requesters = [await create_user(session, settings=api_settings.security) for _ in range(3)]
    for requester in requesters:
        await follow(session, requester.id, owner.id, status=FollowStatus.PENDING)

    response = await client.patch(
        f"{API}/settings",
        json={"profile_visibility": "followers"},
        headers=headers(api_settings, owner),
    )

    assert response.status_code == 200, response.text
    statuses = set(
        await session.scalars(sa.select(Follow.status).where(Follow.followee_id == owner.id))
    )
    assert statuses == {FollowStatus.ACCEPTED}
    accepted = await outbox_payloads(session, "follow.accepted")
    assert sorted(payload["follower_id"] for payload in accepted) == sorted(
        str(requester.id) for requester in requesters
    )
    await assert_profile_counters_consistent(session)


@pytest.mark.parametrize(
    ("before", "after"),
    [("private", "private"), ("public", "followers"), ("followers", "private")],
)
async def test_other_moves_accept_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    before: str,
    after: str,
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    await set_user_settings(session, owner.id, profile_visibility=before)
    requester = await create_user(session, settings=api_settings.security)
    await follow(session, requester.id, owner.id, status=FollowStatus.PENDING)

    response = await client.patch(
        f"{API}/settings", json={"profile_visibility": after}, headers=headers(api_settings, owner)
    )

    assert response.status_code == 200
    assert (
        await session.scalar(sa.select(Follow.status).where(Follow.followee_id == owner.id))
        is FollowStatus.PENDING
    )
    assert (await outbox_types(session))["follow.accepted"] == 0


@pytest.mark.parametrize(
    "account_overrides", [{"profile_limit": {"limit": 2, "window_seconds": 3600}}]
)
async def test_settings_writes_share_the_profile_limiter(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)

    assert (await client.patch(f"{API}/settings", json={"theme": "dark"}, headers=auth)).is_success
    notifications = await client.patch(
        f"{API}/settings/notifications",
        json={"items": [{"kind": "post_liked", "in_app": False}]},
        headers=auth,
    )
    assert notifications.status_code == 200
    limited = await client.patch(f"{API}/settings", json={"theme": "light"}, headers=auth)

    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.json()["code"] == "rate_limited"
    stored = await _stored(session, user.id)
    assert stored is not None
    assert stored.theme == "dark"


# --- Notification preferences -----------------------------------------------------------------


async def test_every_kind_is_listed_on_by_default(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.get(
        f"{API}/settings/notifications", headers=headers(api_settings, user)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["channels"] == ["in_app"]
    assert body["items"] == [{"kind": kind.value, "in_app": True} for kind in NotificationKind]
    assert response.headers["Cache-Control"] == "no-store"


async def test_switching_a_kind_off_disables_its_delivery_and_on_removes_the_key(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)

    off = await client.patch(
        f"{API}/settings/notifications",
        json={
            "items": [
                {"kind": "post_liked", "in_app": False},
                {"kind": "new_follower", "in_app": False},
            ]
        },
        headers=auth,
    )

    assert off.status_code == 200, off.text
    states = {item["kind"]: item["in_app"] for item in off.json()["items"]}
    assert states["post_liked"] is False
    assert states["new_follower"] is False
    assert sum(not enabled for enabled in states.values()) == 2
    assert not await notification_enabled(session, user.id, "post_liked")
    assert await notification_enabled(session, user.id, "comment_replied")
    stored = await _stored(session, user.id)
    assert stored is not None
    assert stored.notification_preferences == {
        "post_liked": {"in_app": False},
        "new_follower": {"in_app": False},
    }

    on = await client.patch(
        f"{API}/settings/notifications",
        json={"items": [{"kind": "post_liked", "in_app": True}]},
        headers=auth,
    )

    assert on.status_code == 200
    stored = await _stored(session, user.id)
    assert stored is not None
    assert stored.notification_preferences == {"new_follower": {"in_app": False}}
    assert await notification_enabled(session, user.id, "post_liked")


async def test_a_legacy_channel_document_is_rewritten_canonically(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    await set_user_settings(
        session, user.id, notification_preferences={"badge_awarded": False, "post_liked": False}
    )

    response = await client.patch(
        f"{API}/settings/notifications",
        json={"items": [{"kind": "badge_awarded", "in_app": False}]},
        headers=headers(api_settings, user),
    )

    assert response.status_code == 200
    stored = await _stored(session, user.id)
    assert stored is not None
    assert stored.notification_preferences == {
        "badge_awarded": {"in_app": False},
        "post_liked": False,
    }


@pytest.mark.parametrize(
    ("items", "code"),
    [
        ([{"kind": "weather_alert", "in_app": False}], "unknown_notification_kind"),
        ([{"kind": "post_liked", "in_app": False}] * 2, "request_validation_failed"),
        ([], "request_validation_failed"),
        ([{"kind": "post_liked", "in_app": None}], "request_validation_failed"),
    ],
)
async def test_invalid_notification_items_are_rejected(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    items: list[dict[str, Any]],
    code: str,
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(
        f"{API}/settings/notifications", json={"items": items}, headers=headers(api_settings, user)
    )

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert await _stored(session, user.id) is None


# --- Location precision apply -----------------------------------------------------------------


async def test_location_apply_records_one_event_and_is_limited(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)
    limit = api_settings.account.location_apply_limit.limit

    answers = [
        await client.post(f"{API}/settings/location-precision/apply", headers=auth)
        for _ in range(limit)
    ]
    limited = await client.post(f"{API}/settings/location-precision/apply", headers=auth)

    assert [answer.status_code for answer in answers] == [202] * limit
    assert answers[0].json() == {"status": "scheduled"}
    assert answers[0].headers["Cache-Control"] == "no-store"
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    payloads = await outbox_payloads(session, "user.location_preference_applied")
    assert len(payloads) == limit
    assert {payload["user_id"] for payload in payloads} == {str(user.id)}
