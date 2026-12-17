"""``POST /api/v1/auth/login``: credentials, status ordering, rehash, sessions."""

from __future__ import annotations

import uuid

import argon2
import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.enums import UserRole
from app.core.security import AccessTokenCodec
from app.modules.auth import service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from tests.factories.auth import DEFAULT_PASSWORD, password_hash
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import login, me, problem, tokens_of, user_row
from tests.logs import capture_module_logs


async def test_login_starts_a_new_session(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
) -> None:
    user = await make_user(role=UserRole.EXPERT, specialties=["tree", "flower"])
    assert user.email is not None

    first = await login(client, f"  {user.email.upper()} ")
    second = await login(client, user.email)

    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    body = first.json()
    assert body["user"]["id"] == str(user.id)
    assert body["user"]["role"] == "expert"
    assert body["user"]["specialties"] == ["flower", "tree"]
    claims = AccessTokenCodec(security).decode(body["tokens"]["access_token"])
    assert (claims.user_id, claims.role, claims.token_version) == (user.id, UserRole.EXPERT, 0)
    assert (await me(client, body["tokens"]["access_token"])).status_code == 200
    # One new family per login.
    families = {token.family_id for token in await tokens_of(session, user.id)}
    assert len(families) == 2
    assert second.json()["tokens"]["refresh_token"] != body["tokens"]["refresh_token"]
    assert (await user_row(session, user.id)).last_login_at is not None


@pytest.mark.parametrize("password", ["Wrong-Password-2026", DEFAULT_PASSWORD.lower()])
async def test_wrong_passwords_are_invalid_credentials(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser, password: str
) -> None:
    user = await make_user()
    assert user.email is not None

    response = await login(client, user.email, password)

    assert problem(response) == (401, "invalid_credentials")
    assert response.headers["www-authenticate"] == "Bearer"
    assert await tokens_of(session, user.id) == []
    assert (await user_row(session, user.id)).last_login_at is None


@pytest.mark.parametrize("email", ["nobody@example.org", "not an address", "a@localhost"])
async def test_unknown_or_invalid_addresses_are_invalid_credentials(
    client: httpx.AsyncClient, email: str
) -> None:
    assert problem(await login(client, email)) == (401, "invalid_credentials")


async def test_anonymised_accounts_cannot_log_in(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    await make_user(status=UserStatus.DELETED)

    # A tombstone has no e-mail: every address is unknown to it.
    assert problem(await login(client, "deleted@example.org")) == (401, "invalid_credentials")


@pytest.mark.parametrize(
    ("status", "code"),
    [(UserStatus.BANNED, "account_banned"), (UserStatus.FROZEN, "account_frozen")],
)
async def test_account_status_is_only_revealed_with_the_right_password(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    status: UserStatus,
    code: str,
) -> None:
    user = await make_user(status=status)
    assert user.email is not None

    wrong = await login(client, user.email, "Wrong-Password-2026")
    right = await login(client, user.email)

    assert problem(wrong) == (401, "invalid_credentials")
    assert problem(right) == (403, code)
    assert await tokens_of(session, user.id) == []
    assert (await user_row(session, user.id)).last_login_at is None


async def test_outdated_hashes_are_upgraded_at_login(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
) -> None:
    # Hashed with the production defaults; the app runs cheaper parameters.
    user = await make_user(settings=SecuritySettings())
    assert user.email is not None
    old_hash = user.password_hash
    assert old_hash is not None

    with capture_module_logs(service) as logs:
        response = await login(client, user.email)

    assert response.status_code == 200
    new_hash = (await user_row(session, user.id)).password_hash
    assert new_hash is not None
    assert new_hash != old_hash
    parameters = argon2.extract_parameters(new_hash)
    assert parameters.time_cost == security.argon2_time_cost
    assert parameters.memory_cost == security.argon2_memory_cost_kib
    assert parameters.parallelism == security.argon2_parallelism
    assert any(entry.get("password_rehashed") is True for entry in logs)
    # The upgraded hash keeps working and is not rehashed again.
    with capture_module_logs(service) as logs:
        assert (await login(client, user.email)).status_code == 200
    assert (await user_row(session, user.id)).password_hash == new_hash
    assert all(entry.get("password_rehashed") is not True for entry in logs)


async def test_a_password_changed_during_verification_fails_the_login(
    session: AsyncSession, make_user: MakeUser, security: SecuritySettings
) -> None:
    user = await make_user()
    user_id = user.id
    assert user.email is not None
    toolkit = service.AuthToolkit(security)
    identity = service.login_identity(user.email)
    candidate = await service.find_login_candidate(session, identity)
    assert candidate is not None
    check = await service.check_password(toolkit, candidate, DEFAULT_PASSWORD)
    assert check.valid
    await session.execute(
        sa.update(User)
        .where(User.id == user_id)
        .values(password_hash=password_hash("Another-Password-77", security))
    )
    await session.commit()

    with pytest.raises(service.InvalidCredentialsError):
        await service.open_session(session, toolkit, candidate)
    await session.rollback()

    assert await tokens_of(session, user_id) == []


async def test_login_issues_tokens_with_the_current_role_and_version(
    client: httpx.AsyncClient, make_user: MakeUser, security: SecuritySettings
) -> None:
    user = await make_user(role=UserRole.MODERATOR, token_version=4)
    assert user.email is not None

    body = (await login(client, user.email)).json()

    claims = AccessTokenCodec(security).decode(body["tokens"]["access_token"])
    assert (claims.role, claims.token_version) == (UserRole.MODERATOR, 4)
    assert uuid.UUID(body["user"]["id"]) == user.id
