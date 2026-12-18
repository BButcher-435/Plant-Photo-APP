"""``/account``: the account view, profile edits with moderation, password change and the
re-authentication budget (sections 9.1, 9.3, 15.3, 15.9)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import UserRole
from app.core.moderation import ContentSurface
from app.modules.auth.enums import RefreshTokenRevokeReason
from app.modules.auth.models import RefreshToken, User, UserProfile
from tests import moderation_doubles
from tests.factories.auth import DEFAULT_PASSWORD, create_user, unique_username
from tests.factories.moderation import REJECT_ALL_TEXT, REVIEW_ALL_TEXT, UNAVAILABLE_TEXT
from tests.integration.settings.helpers import API, bearer, headers, login, tokens_of

NEW_PASSWORD = "Yanardoner-Bozkir-2027"


@pytest.fixture(autouse=True)
def _forget_moderation_subjects() -> None:
    moderation_doubles.reset()


async def _profile(session: AsyncSession, user_id: uuid.UUID) -> UserProfile:
    profile: UserProfile = (
        await session.scalars(
            sa.select(UserProfile)
            .where(UserProfile.user_id == user_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    return profile


async def _password_hash(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    value: str | None = await session.scalar(
        sa.select(User.password_hash).where(User.id == user_id)
    )
    return value


@asynccontextmanager
async def _client_from(app: FastAPI, address: str) -> AsyncIterator[httpx.AsyncClient]:
    """A client whose requests come from ``address`` (another rate limiting client)."""
    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


# --- GET /account -------------------------------------------------------------------------------


async def test_the_account_shows_the_full_profile_and_is_never_cached(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(
        session,
        settings=api_settings.security,
        role=UserRole.EXPERT,
        display_name="Ayşe Yılmaz",  # noqa: RUF001 - Turkish dotless i
        bio="Ege kıyılarında çiçek fotoğrafçısı.",  # noqa: RUF001 - Turkish dotless i
        location_label="Manisa",
        specialties=["plant", "flower"],
    )

    response = await client.get(f"{API}/account", headers=headers(api_settings, user))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == user.email
    assert body["role"] == "expert"
    assert body["status"] == "active"
    assert body["display_name"] == "Ayşe Yılmaz"  # noqa: RUF001 - Turkish dotless i
    assert body["location_label"] == "Manisa"
    assert body["avatar_url"] is None
    assert body["specialties"] == ["flower", "plant"]
    assert response.headers["Cache-Control"] == "no-store"
    assert (await client.get(f"{API}/account")).status_code == 401


# --- PATCH /account/profile ---------------------------------------------------------------------


async def test_profile_fields_change_and_clear(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(
        session, settings=api_settings.security, display_name="Eski Ad", bio="Eski biyografi."
    )
    auth = headers(api_settings, user)
    username = unique_username("doga")

    changed = await client.patch(
        f"{API}/account/profile",
        json={
            "username": f"  {username}  ",
            "bio": "Kuş gözlemcisi.\r\n\r\n\r\n\r\nGediz Deltası.",  # noqa: RUF001
            "location_label": "İzmir",
        },
        headers=auth,
    )
    cleared = await client.patch(
        f"{API}/account/profile",
        json={"display_name": None, "bio": "   ", "location_label": None},
        headers=auth,
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["username"] == username
    assert changed.json()["bio"] == "Kuş gözlemcisi.\n\n\nGediz Deltası."  # noqa: RUF001
    assert changed.json()["display_name"] == "Eski Ad"
    assert cleared.status_code == 200
    body = cleared.json()
    assert (body["display_name"], body["bio"], body["location_label"]) == (None, None, None)
    assert body["username"] == username
    profile = await _profile(session, user.id)
    assert (profile.username, profile.bio, profile.location_label) == (username, None, None)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "empty_update"),
        ({"username": None}, "request_validation_failed"),
        ({"username": "a b"}, "request_validation_failed"),
        ({"display_name": "line\nbreak"}, "request_validation_failed"),
        ({"bio": "text\u202ewith override"}, "request_validation_failed"),
        ({"location_label": "two\nlines"}, "request_validation_failed"),
        ({"bio": "x" * 501}, "request_validation_failed"),
        ({"email": "other@example.org"}, "request_validation_failed"),
    ],
)
async def test_invalid_profile_edits_are_rejected(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    body: dict[str, Any],
    code: str,
) -> None:
    user = await create_user(session, settings=api_settings.security, bio="Değişmez.")

    response = await client.patch(
        f"{API}/account/profile", json=body, headers=headers(api_settings, user)
    )

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert response.headers["Cache-Control"] == "no-store"
    assert (await _profile(session, user.id)).bio == "Değişmez."


@pytest.mark.parametrize(
    "account_overrides", [{"bio_max_chars": 12, "location_label_max_chars": 5}]
)
async def test_the_configured_text_limits_apply(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)

    long_bio = await client.patch(
        f"{API}/account/profile", json={"bio": "Doğa yürüyüşçüsü"}, headers=auth
    )
    long_label = await client.patch(
        f"{API}/account/profile", json={"location_label": "Eskişehir"}, headers=auth
    )
    fits = await client.patch(
        f"{API}/account/profile", json={"bio": "Kuşçu", "location_label": "Muğla"}, headers=auth
    )

    assert long_bio.status_code == 422
    assert long_bio.json()["errors"][0]["loc"] == ["body", "bio"]
    assert long_label.status_code == 422
    assert fits.status_code == 200


async def test_a_taken_username_is_a_conflict_whatever_its_case(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    taken = unique_username("tilki")
    await create_user(session, settings=api_settings.security, username=taken)
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(
        f"{API}/account/profile",
        json={"username": taken.upper()},
        headers=headers(api_settings, user),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "username_taken"


async def test_concurrent_changes_to_one_username_give_exactly_one_conflict(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    wanted = unique_username("kartal")
    first = await create_user(session, settings=api_settings.security)
    second = await create_user(session, settings=api_settings.security)

    answers = await asyncio.gather(
        *(
            client.patch(
                f"{API}/account/profile",
                json={"username": wanted},
                headers=headers(api_settings, user),
            )
            for user in (first, second)
        )
    )

    assert sorted(answer.status_code for answer in answers) == [200, 409]
    owners = list(
        await session.scalars(sa.select(UserProfile.user_id).where(UserProfile.username == wanted))
    )
    assert len(owners) == 1


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_identity_and_profile_texts_are_moderated_on_their_surfaces(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security, display_name="Eski Ad")

    response = await client.patch(
        f"{API}/account/profile",
        json={
            "username": unique_username("yeni"),
            "display_name": "Yeni Ad",
            "bio": "Yeni biyografi.",
            "location_label": "Bursa",
        },
        headers=headers(api_settings, user),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "content_rejected"
    assert response.json()["rule"] == "reject_all_text"
    seen = {(subject.surface, subject.text) for subject in moderation_doubles.RejectAllText.seen}
    surfaces = {surface for surface, _ in seen}
    assert surfaces <= {ContentSurface.IDENTITY, ContentSurface.PROFILE}
    assert all(subject.author_id == user.id for subject in moderation_doubles.RejectAllText.seen)
    profile = await _profile(session, user.id)
    assert profile.display_name == "Eski Ad"
    assert profile.bio is None


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_each_field_goes_to_its_surface(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)
    expectations = {
        "username": ContentSurface.IDENTITY,
        "display_name": ContentSurface.IDENTITY,
        "bio": ContentSurface.PROFILE,
        "location_label": ContentSurface.PROFILE,
    }
    values = {
        "username": unique_username("ad"),
        "display_name": "Görünen Ad",
        "bio": "Biyografi.",
        "location_label": "Konya",
    }

    for field, surface in expectations.items():
        moderation_doubles.reset()
        response = await client.patch(
            f"{API}/account/profile", json={field: values[field]}, headers=auth
        )
        assert response.status_code == 422
        assert [subject.surface for subject in moderation_doubles.RejectAllText.seen] == [surface]


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_unchanged_and_cleared_fields_are_not_moderated(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    username = unique_username("ayni")
    user = await create_user(
        session, settings=api_settings.security, username=username, bio="Bir biyografi."
    )

    response = await client.patch(
        f"{API}/account/profile",
        json={"username": username, "bio": None},
        headers=headers(api_settings, user),
    )

    assert response.status_code == 200, response.text
    assert moderation_doubles.RejectAllText.seen == []
    assert (await _profile(session, user.id)).bio is None


@pytest.mark.parametrize(
    ("text_rules", "status", "code"),
    [
        ([REVIEW_ALL_TEXT], 422, "content_rejected"),
        ([UNAVAILABLE_TEXT], 503, "moderation_unavailable"),
    ],
)
async def test_review_is_a_rejection_and_an_outage_stores_nothing(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    status: int,
    code: str,
) -> None:
    user = await create_user(session, settings=api_settings.security)

    response = await client.patch(
        f"{API}/account/profile", json={"bio": "Doğa sever."}, headers=headers(api_settings, user)
    )

    assert response.status_code == status
    assert response.json()["code"] == code
    if status == 503:
        assert int(response.headers["Retry-After"]) >= 1
    assert (await _profile(session, user.id)).bio is None


# --- POST /account/password ---------------------------------------------------------------------


async def test_a_password_change_ends_every_other_session(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    assert user.email is not None
    this_device = await tokens_of(client, user)
    other_device = await tokens_of(client, user)

    response = await client.post(
        f"{API}/account/password",
        json={"current_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD},
        headers=bearer(this_device["access_token"]),
    )

    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    fresh = response.json()["tokens"]
    assert (await client.get(f"{API}/account", headers=bearer(fresh["access_token"]))).is_success
    for old in (this_device, other_device):
        stale = await client.get(f"{API}/account", headers=bearer(old["access_token"]))
        assert stale.status_code == 401
        assert stale.json()["code"] == "token_revoked"
        refreshed = await client.post(
            f"{API}/auth/refresh", json={"refresh_token": old["refresh_token"]}
        )
        assert refreshed.status_code == 401
    renewed = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": fresh["refresh_token"]}
    )
    assert renewed.status_code == 200
    reasons = set(
        await session.scalars(
            sa.select(RefreshToken.revoked_reason).where(RefreshToken.user_id == user.id)
        )
    )
    assert RefreshTokenRevokeReason.PASSWORD_CHANGED in reasons
    assert (await login(client, user.email)).status_code == 401
    assert (await login(client, user.email, NEW_PASSWORD)).status_code == 200


@pytest.mark.parametrize(
    ("passwords", "answer"),
    [
        (("Wrong-Password-2026", NEW_PASSWORD), (403, "invalid_password")),
        ((DEFAULT_PASSWORD, "short"), (422, "weak_password")),
        ((DEFAULT_PASSWORD, DEFAULT_PASSWORD), (422, "password_unchanged")),
        # Full-width K: equal to the current password after NFKC normalisation.
        ((DEFAULT_PASSWORD, "\uff2bizilcam-Orman-2026"), (422, "password_unchanged")),
    ],
)
async def test_refused_password_changes_leave_the_password(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    passwords: tuple[str, str],
    answer: tuple[int, str],
) -> None:
    user = await create_user(session, settings=api_settings.security)
    before = await _password_hash(session, user.id)
    current, new = passwords
    status, code = answer

    response = await client.post(
        f"{API}/account/password",
        json={"current_password": current, "new_password": new},
        headers=headers(api_settings, user),
    )

    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.headers["Cache-Control"] == "no-store"
    assert await _password_hash(session, user.id) == before
    assert (await client.get(f"{API}/account", headers=headers(api_settings, user))).is_success


@pytest.mark.parametrize(
    "account_overrides", [{"reauth_limit": {"limit": 3, "window_seconds": 900}}]
)
async def test_wrong_passwords_exhaust_the_reauthentication_limit(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)
    wrong = {"current_password": "Wrong-Password-2026", "new_password": NEW_PASSWORD}

    refused = [
        (await client.post(f"{API}/account/password", json=wrong, headers=auth)).status_code
        for _ in range(3)
    ]
    limited = await client.post(
        f"{API}/account/freeze", json={"password": DEFAULT_PASSWORD}, headers=auth
    )

    assert refused == [403, 403, 403]
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert (await client.get(f"{API}/account", headers=auth)).is_success


async def test_reauthentication_shares_the_account_login_budget(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    """20 failed logins and 10 failed re-authentications (other clients) use the
    account's whole login budget: the next login answers 429 (decision D79)."""
    user = await create_user(session, settings=api_settings.security)
    assert user.email is not None
    budget = api_settings.security.login_account_attempts_per_window
    assert budget == 30
    for index in range(4):
        async with _client_from(app, f"10.0.{index}.1") as other:
            for _ in range(5):
                failed = await login(other, user.email, "Wrong-Password-2026")
                assert failed.status_code == 401
    reauth_failures = [
        (
            await client.post(
                f"{API}/account/password",
                json={"current_password": "Wrong-Password-2026", "new_password": NEW_PASSWORD},
                headers=headers(api_settings, user),
            )
        ).status_code
        for _ in range(10)
    ]

    async with _client_from(app, "10.9.9.9") as fresh_client:
        limited = await login(fresh_client, user.email)

    assert reauth_failures == [403] * 10
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1


async def test_an_exhausted_login_budget_blocks_a_correct_password_change(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    assert user.email is not None
    for index in range(6):
        async with _client_from(app, f"10.1.{index}.1") as other:
            for _ in range(5):
                assert (await login(other, user.email, "Wrong-Password-2026")).status_code == 401
    before = await _password_hash(session, user.id)

    response = await client.post(
        f"{API}/account/password",
        json={"current_password": DEFAULT_PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers(api_settings, user),
    )

    assert response.status_code == 429
    assert await _password_hash(session, user.id) == before


async def test_account_endpoints_need_authentication(client: httpx.AsyncClient) -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("patch", "/account/profile", {"bio": "x"}),
        ("put", "/account/avatar", {"media_id": str(uuid.uuid4())}),
        ("delete", "/account/avatar", None),
        ("post", "/account/password", {"current_password": "a", "new_password": "b"}),
        ("post", "/account/freeze", {"password": "a"}),
        ("post", "/account/delete", {"password": "a"}),
    ]
    for method, path, body in calls:
        kwargs: dict[str, Any] = {} if body is None else {"json": body}
        response = await client.request(method.upper(), f"{API}{path}", **kwargs)
        assert response.status_code == 401, path
        assert response.headers["Cache-Control"] == "no-store"
