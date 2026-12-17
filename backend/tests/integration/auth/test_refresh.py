"""``POST /api/v1/auth/refresh``: strict rotation and reuse detection."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.enums import UserRole
from app.core.security import AccessTokenCodec
from app.modules.auth import service
from app.modules.auth.enums import RefreshTokenRevokeReason, UserStatus
from app.modules.auth.models import RefreshToken, User
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import (
    live_tokens,
    login,
    me,
    problem,
    refresh,
    register,
    tokens_of,
)
from tests.logs import capture_module_logs


async def _session_of(
    client: httpx.AsyncClient, make_user: MakeUser
) -> tuple[User, dict[str, str]]:
    user = await make_user()
    assert user.email is not None
    response = await login(client, user.email)
    assert response.status_code == 200
    tokens: dict[str, str] = response.json()["tokens"]
    return user, tokens


async def test_refresh_rotates_within_the_family(
    client: httpx.AsyncClient, session: AsyncSession, security: SecuritySettings
) -> None:
    body = await register(client)
    user_id = uuid.UUID(body["user"]["id"])
    first = body["tokens"]

    second_response = await refresh(client, first["refresh_token"])
    assert second_response.status_code == 200, second_response.text
    assert second_response.headers["cache-control"] == "no-store"
    second = second_response.json()["tokens"]
    third = (await refresh(client, second["refresh_token"])).json()["tokens"]

    assert second["token_type"] == "bearer"
    assert second["refresh_expires_in"] == security.refresh_token_ttl_seconds
    assert len({first["refresh_token"], second["refresh_token"], third["refresh_token"]}) == 3
    rows = await tokens_of(session, user_id)
    assert len(rows) == 3
    assert len({row.family_id for row in rows}) == 1
    oldest, middle, newest = rows
    for rotated, successor in ((oldest, middle), (middle, newest)):
        assert rotated.revoked_reason is RefreshTokenRevokeReason.ROTATED
        assert rotated.revoked_at is not None
        assert rotated.replaced_by_id == successor.id
        assert rotated.last_used_at == rotated.revoked_at
    assert newest.revoked_at is None
    assert newest.expires_at > newest.issued_at
    assert (await me(client, third["access_token"])).status_code == 200


async def test_reusing_a_rotated_token_revokes_its_whole_family(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user, stolen = await _session_of(client, make_user)
    assert user.email is not None
    other_device = (await login(client, user.email)).json()["tokens"]
    legitimate = (await refresh(client, stolen["refresh_token"])).json()["tokens"]

    with capture_module_logs(service) as logs:
        replay = await refresh(client, stolen["refresh_token"])

    assert problem(replay) == (401, "refresh_token_reused")
    rows = await tokens_of(session, user.id)
    family = next(row.family_id for row in rows if row.revoked_reason is not None)
    in_family = [row for row in rows if row.family_id == family]
    assert {row.revoked_reason for row in in_family} == {
        RefreshTokenRevokeReason.ROTATED,
        RefreshTokenRevokeReason.REUSE_DETECTED,
    }
    # The successor the thief or the user holds is dead as well ...
    assert problem(await refresh(client, legitimate["refresh_token"])) == (
        401,
        "invalid_refresh_token",
    )
    # ... while the user's other sessions are untouched.
    assert (await refresh(client, other_device["refresh_token"])).status_code == 200
    (warning,) = [entry for entry in logs if entry["event"] == "refresh_token_reuse_detected"]
    assert warning == {
        "event": "refresh_token_reuse_detected",
        "user_id": str(user.id),
        "family_id": str(family),
        "revoked": 1,
        "log_level": "warning",
    }


async def test_concurrent_refreshes_of_one_token_end_the_family(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    # Strict rotation, no grace window: the second use of a token is reuse.
    user, tokens = await _session_of(client, make_user)

    responses = await asyncio.gather(
        refresh(client, tokens["refresh_token"]), refresh(client, tokens["refresh_token"])
    )

    outcomes = sorted(
        "ok" if response.status_code == 200 else problem(response)[1] for response in responses
    )
    assert outcomes == ["ok", "refresh_token_reused"]
    assert await live_tokens(session, user.id) == []


@pytest.mark.parametrize("presented", ["", "x", "not-a-real-token-" + "a" * 40])
async def test_unknown_tokens_are_invalid(client: httpx.AsyncClient, presented: str) -> None:
    response = await refresh(client, presented)

    expected = (
        (422, "request_validation_failed") if not presented else (401, "invalid_refresh_token")
    )
    assert problem(response) == expected


async def test_access_tokens_are_not_refresh_tokens(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    _, tokens = await _session_of(client, make_user)

    response = await refresh(client, tokens["access_token"][:256])

    assert problem(response) == (401, "invalid_refresh_token")


async def test_expired_tokens_are_invalid(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user, tokens = await _session_of(client, make_user)
    await session.execute(
        sa.update(RefreshToken)
        .where(RefreshToken.user_id == user.id)
        .values(
            issued_at=sa.func.now() - timedelta(days=40),
            expires_at=sa.func.now() - timedelta(seconds=1),
        )
    )
    await session.commit()

    assert problem(await refresh(client, tokens["refresh_token"])) == (
        401,
        "invalid_refresh_token",
    )
    # Expiry is not reuse: nothing is revoked.
    assert all(row.revoked_at is None for row in await tokens_of(session, user.id))


async def test_tokens_revoked_otherwise_are_invalid_without_side_effects(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user, tokens = await _session_of(client, make_user)
    assert user.email is not None
    other = (await login(client, user.email)).json()["tokens"]
    logout = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": tokens["refresh_token"]},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert logout.status_code == 204

    assert problem(await refresh(client, tokens["refresh_token"])) == (
        401,
        "invalid_refresh_token",
    )
    reasons = sorted(str(row.revoked_reason) for row in await tokens_of(session, user.id))
    assert reasons == ["None", "logout"]
    assert (await refresh(client, other["refresh_token"])).status_code == 200


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (UserStatus.FROZEN, RefreshTokenRevokeReason.ACCOUNT_FROZEN),
        (UserStatus.BANNED, RefreshTokenRevokeReason.ADMIN),
    ],
)
async def test_a_non_active_owner_loses_the_family(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    status: UserStatus,
    reason: RefreshTokenRevokeReason,
) -> None:
    user, tokens = await _session_of(client, make_user)
    rotated = (await refresh(client, tokens["refresh_token"])).json()["tokens"]
    # A status written without revoking tokens (the refresh must not rely on it).
    await session.execute(sa.update(User).where(User.id == user.id).values(status=status))
    await session.commit()

    response = await refresh(client, rotated["refresh_token"])

    assert problem(response) == (401, "invalid_refresh_token")
    rows = await tokens_of(session, user.id)
    assert [row.revoked_reason for row in rows] == [RefreshTokenRevokeReason.ROTATED, reason]


async def test_the_new_access_token_carries_the_current_role_and_version(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
) -> None:
    user, tokens = await _session_of(client, make_user)
    await session.execute(
        sa.update(User).where(User.id == user.id).values(role=UserRole.EXPERT, token_version=9)
    )
    await session.commit()

    body = (await refresh(client, tokens["refresh_token"])).json()

    claims = AccessTokenCodec(security).decode(body["tokens"]["access_token"])
    assert (claims.role, claims.token_version) == (UserRole.EXPERT, 9)
