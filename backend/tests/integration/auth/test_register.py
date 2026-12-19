"""``POST /api/v1/auth/register``."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.security import RefreshTokenHasher
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.settings.models import UserSettings
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username
from tests.integration.auth.helpers import AUTH, me, problem, register, tokens_of, user_row


async def test_registration_creates_the_account_and_a_session(
    client: httpx.AsyncClient, session: AsyncSession, security: SecuritySettings
) -> None:
    email = unique_email("Ayse")
    username = unique_username("Ayse")
    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": f"  {email.upper()} ",
            "password": DEFAULT_PASSWORD,
            "username": username,
            "display_name": " Ayşe Y\u0131lmaz ",
        },
    )

    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    user_id = uuid.UUID(body["user"]["id"])
    local, domain = email.upper().split("@")
    assert body["user"] == {
        "id": str(user_id),
        # Domain lowercased, the local part's case kept (CITEXT ignores it).
        "email": f"{local}@{domain.lower()}",
        "role": "user",
        "status": "active",
        "username": username,
        "display_name": "Ayşe Y\u0131lmaz",
        "avatar_url": None,
        "specialties": [],
    }
    tokens = body["tokens"]
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == security.access_token_ttl_seconds
    assert tokens["refresh_expires_in"] == security.refresh_token_ttl_seconds

    user = await user_row(session, user_id)
    assert user.status is UserStatus.ACTIVE
    assert user.token_version == 0
    assert user.last_login_at is not None
    assert user.password_hash is not None
    assert user.password_hash.startswith("$argon2id$")
    assert DEFAULT_PASSWORD not in user.password_hash
    profile = await session.get(UserProfile, user_id)
    assert profile is not None
    assert profile.username == username
    # A missing user_settings row means defaults.
    assert await session.get(UserSettings, user_id) is None

    (token,) = await tokens_of(session, user_id)
    assert token.token_hash == RefreshTokenHasher(security).hash(tokens["refresh_token"])
    assert tokens["refresh_token"] not in token.token_hash
    assert token.revoked_at is None
    # KVKK: no network metadata is stored with sessions.
    assert token.ip_address is None
    assert token.user_agent is None
    assert (await me(client, tokens["access_token"])).json() == body["user"]


async def test_each_registration_starts_its_own_token_family(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    first = await register(client)
    second = await register(client)

    (one,) = await tokens_of(session, uuid.UUID(first["user"]["id"]))
    (two,) = await tokens_of(session, uuid.UUID(second["user"]["id"]))
    assert one.family_id != two.family_id


@pytest.mark.parametrize("email", ["not-an-address", "ali@localhost", "ali@@example.org"])
async def test_invalid_emails_are_rejected(client: httpx.AsyncClient, email: str) -> None:
    response = await client.post(
        f"{AUTH}/register",
        json={"email": email, "password": DEFAULT_PASSWORD, "username": unique_username()},
    )

    assert problem(response) == (422, "invalid_email")


@pytest.mark.parametrize(
    ("password", "issues"),
    [
        ("Qz7!kp", ["too_short"]),
        ("password123456", ["too_common"]),
        ("aaaaaaaaaaaa", ["too_common", "repetitive"]),
        ("x" * 257, ["too_long"]),
    ],
)
async def test_weak_passwords_are_rejected_with_their_issues(
    client: httpx.AsyncClient, session: AsyncSession, password: str, issues: list[str]
) -> None:
    response = await client.post(
        f"{AUTH}/register",
        json={"email": unique_email(), "password": password, "username": unique_username()},
    )

    assert problem(response) == (422, "weak_password")
    body = response.json()
    assert body["issues"] == issues
    # The password itself is never echoed.
    assert password not in response.text
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 0


async def test_a_password_containing_the_email_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": "kizilcamorman@example.org",
            "password": "Kizilcamorman-2026",
            "username": unique_username(),
        },
    )

    assert problem(response) == (422, "weak_password")
    assert "contains_email" in response.json()["issues"]


async def test_duplicate_email_is_a_conflict_whatever_its_case(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    email = unique_email()
    await register(client, email=email)

    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": email.upper(),
            "password": DEFAULT_PASSWORD,
            "username": unique_username(),
        },
    )

    assert problem(response) == (409, "email_taken")
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


async def test_duplicate_username_is_a_conflict_whatever_its_case(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    username = unique_username("Name")
    await register(client, username=username)

    response = await client.post(
        f"{AUTH}/register",
        json={"email": unique_email(), "password": DEFAULT_PASSWORD, "username": username.lower()},
    )

    assert problem(response) == (409, "username_taken")
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1
    assert await session.scalar(sa.select(sa.func.count()).select_from(UserProfile)) == 1


async def test_concurrent_registrations_of_one_address_create_one_account(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    email = unique_email()

    responses = await asyncio.gather(
        *(
            client.post(
                f"{AUTH}/register",
                json={"email": email, "password": DEFAULT_PASSWORD, "username": unique_username()},
            )
            for _ in range(4)
        )
    )

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [201, 409, 409, 409]
    assert {problem(r)[1] for r in responses if r.status_code == 409} == {"email_taken"}
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"email": "a@example.org", "password": DEFAULT_PASSWORD},
        {"email": "a@example.org", "password": DEFAULT_PASSWORD, "username": "ab"},
        {
            "email": "a@example.org",
            "password": DEFAULT_PASSWORD,
            "username": "valid_name",
            "role": "moderator",
        },
    ],
)
async def test_malformed_bodies_are_rejected_without_echoing_input(
    client: httpx.AsyncClient, body: dict[str, str]
) -> None:
    response = await client.post(f"{AUTH}/register", json=body)

    assert problem(response) == (422, "request_validation_failed")
    assert DEFAULT_PASSWORD not in response.text
