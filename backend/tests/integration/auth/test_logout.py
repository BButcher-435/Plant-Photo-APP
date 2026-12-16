"""``POST /logout`` and ``/logout-all``, and their races with ``/refresh``.

The deterministic race tests hold one use case's locks in an open
transaction, start the other one, wait until PostgreSQL reports it waiting on
a lock (``pg_stat_activity``), then commit the first: both lock orders are
exercised every run. A randomised API race complements them.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.db import create_engine
from app.core.security import AccessTokenCodec
from app.modules.auth import service
from app.modules.auth.enums import RefreshTokenRevokeReason
from app.modules.auth.models import User
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import (
    AUTH,
    bearer,
    live_tokens,
    login,
    me,
    problem,
    refresh,
    tokens_of,
    user_row,
)

_LOCK_WAIT_TIMEOUT_SECONDS = 10.0


async def _logged_in(client: httpx.AsyncClient, user: User) -> dict[str, str]:
    assert user.email is not None
    response = await login(client, user.email)
    assert response.status_code == 200, response.text
    tokens: dict[str, str] = response.json()["tokens"]
    return tokens


async def _logout(client: httpx.AsyncClient, access: str, refresh_token: str) -> httpx.Response:
    return await client.post(
        f"{AUTH}/logout", json={"refresh_token": refresh_token}, headers=bearer(access)
    )


# --- logout ---------------------------------------------------------------------


async def test_logout_ends_the_family_and_the_access_token(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    first = await _logged_in(client, user)
    rotated = (await refresh(client, first["refresh_token"])).json()["tokens"]
    other_device = await _logged_in(client, user)

    response = await _logout(client, rotated["access_token"], rotated["refresh_token"])

    assert response.status_code == 204
    assert response.content == b""
    assert problem(await me(client, rotated["access_token"])) == (401, "token_revoked")
    assert problem(await refresh(client, rotated["refresh_token"])) == (
        401,
        "invalid_refresh_token",
    )
    rows = await tokens_of(session, user.id)
    assert sorted(str(row.revoked_reason) for row in rows) == ["None", "logout", "rotated"]
    # Other sessions of the user keep working.
    assert (await me(client, other_device["access_token"])).status_code == 200
    assert (await refresh(client, other_device["refresh_token"])).status_code == 200


async def test_logout_with_someone_elses_token_reveals_and_revokes_nothing(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    caller = await _logged_in(client, await make_user())
    victim = await make_user()
    victim_tokens = await _logged_in(client, victim)

    foreign = await _logout(client, caller["access_token"], victim_tokens["refresh_token"])
    unknown_caller = await _logged_in(client, await make_user())
    unknown = await _logout(client, unknown_caller["access_token"], "never-issued-token")

    assert foreign.status_code == unknown.status_code == 204
    assert foreign.content == unknown.content == b""
    assert all(row.revoked_at is None for row in await tokens_of(session, victim.id))
    assert (await refresh(client, victim_tokens["refresh_token"])).status_code == 200
    # The caller's own access token is still logged out.
    assert problem(await me(client, caller["access_token"])) == (401, "token_revoked")


async def test_logout_requires_a_bearer_token(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    tokens = await _logged_in(client, await make_user())

    response = await client.post(f"{AUTH}/logout", json={"refresh_token": tokens["refresh_token"]})

    assert problem(response) == (401, "authentication_required")
    assert response.headers["www-authenticate"] == "Bearer"
    assert (await refresh(client, tokens["refresh_token"])).status_code == 200


# --- logout-all -------------------------------------------------------------------


async def test_logout_all_ends_every_session(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    api_settings: Settings,
) -> None:
    user = await make_user()
    phone = await _logged_in(client, user)
    tablet = await _logged_in(client, user)
    tablet = (await refresh(client, tablet["refresh_token"])).json()["tokens"]

    response = await client.post(f"{AUTH}/logout-all", headers=bearer(phone["access_token"]))

    assert response.status_code == 204
    assert (await user_row(session, user.id)).token_version == 1
    rows = await tokens_of(session, user.id)
    assert {row.revoked_reason for row in rows} == {
        RefreshTokenRevokeReason.LOGOUT,
        RefreshTokenRevokeReason.ROTATED,
    }
    for tokens in (phone, tablet):
        assert problem(await me(client, tokens["access_token"])) == (401, "token_revoked")
        assert problem(await refresh(client, tokens["refresh_token"])) == (
            401,
            "invalid_refresh_token",
        )
    # The cached auth state was replaced by a tombstone.
    redis = Redis.from_url(api_settings.redis.url)
    try:
        key = f"{api_settings.redis.key_prefix}:auth:state:{user.id}"
        assert await redis.get(key) == service.AUTH_STATE_TOMBSTONE
        assert 0 < await redis.ttl(key) <= api_settings.security.auth_state_cache_seconds
    finally:
        await redis.aclose()
    # A new login works and carries the new version.
    again = await _logged_in(client, user)
    assert (await me(client, again["access_token"])).status_code == 200


async def test_logout_all_requires_a_bearer_token(client: httpx.AsyncClient) -> None:
    assert problem(await client.post(f"{AUTH}/logout-all")) == (401, "authentication_required")


# --- races ------------------------------------------------------------------------------


@pytest.fixture
async def engines(settings: Settings) -> AsyncIterator[Callable[[str], AsyncEngine]]:
    """Unpooled engines named after the use case they run (``application_name``)."""
    created: list[AsyncEngine] = []

    def make(name: str) -> AsyncEngine:
        engine = create_engine(settings.database, application_name=name, null_pool=True)
        created.append(engine)
        return engine

    try:
        yield make
    finally:
        for engine in created:
            await engine.dispose()


async def _wait_for_lock_wait(session: AsyncSession, application_name: str) -> None:
    deadline = time.monotonic() + _LOCK_WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        waiting = await session.scalar(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE application_name = :name AND wait_event_type = 'Lock'"
            ),
            {"name": application_name},
        )
        await session.commit()
        if waiting:
            return
        await asyncio.sleep(0.02)
    pytest.fail(f"{application_name} never waited for a lock")


async def test_logout_all_first_makes_a_concurrent_refresh_fail(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
    engines: Callable[[str], AsyncEngine],
) -> None:
    user = await make_user()
    tokens = await _logged_in(client, user)
    toolkit = service.AuthToolkit(security)
    name = f"auth-race-refresh-{uuid.uuid4().hex[:8]}"

    async with (
        AsyncSession(engines("auth-race-logout-all"), expire_on_commit=False) as logout_all,
        AsyncSession(engines(name), expire_on_commit=False) as refresher,
    ):
        await service.end_all_sessions(logout_all, user.id)  # holds the user row lock
        rotation = asyncio.create_task(
            service.rotate_refresh_token(refresher, toolkit, tokens["refresh_token"])
        )
        await _wait_for_lock_wait(session, name)
        await logout_all.commit()
        outcome = await rotation
        await refresher.commit()

    assert isinstance(outcome, service.RefreshDenied)
    assert outcome.error.code == "invalid_refresh_token"
    assert await live_tokens(session, user.id) == []
    assert problem(await me(client, tokens["access_token"])) == (401, "token_revoked")


async def test_refresh_first_has_its_successor_revoked_by_logout_all(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
    engines: Callable[[str], AsyncEngine],
) -> None:
    user = await make_user()
    tokens = await _logged_in(client, user)
    toolkit = service.AuthToolkit(security)
    name = f"auth-race-logout-all-{uuid.uuid4().hex[:8]}"

    async with (
        AsyncSession(engines("auth-race-refresh"), expire_on_commit=False) as refresher,
        AsyncSession(engines(name), expire_on_commit=False) as logout_all,
    ):
        # Holds FOR SHARE on the user, FOR UPDATE on the token, and the successor.
        grant = await service.rotate_refresh_token(refresher, toolkit, tokens["refresh_token"])
        ending = asyncio.create_task(service.end_all_sessions(logout_all, user.id))
        await _wait_for_lock_wait(session, name)
        await refresher.commit()
        revoked = await ending
        await logout_all.commit()

    assert isinstance(grant, service.TokenGrant)
    # The successor committed by the refresh was seen and revoked.
    assert revoked == 1
    assert await live_tokens(session, user.id) == []
    assert (await user_row(session, user.id)).token_version == 1
    claims = AccessTokenCodec(security).decode(grant.access_token)
    assert claims.token_version == 0
    assert problem(await me(client, grant.access_token)) == (401, "token_revoked")
    assert problem(await refresh(client, grant.refresh_token)) == (401, "invalid_refresh_token")


async def test_a_refresh_in_flight_has_its_successor_revoked_by_logout(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    security: SecuritySettings,
    engines: Callable[[str], AsyncEngine],
) -> None:
    user = await make_user()
    tokens = await _logged_in(client, user)
    toolkit = service.AuthToolkit(security)
    name = f"auth-race-logout-{uuid.uuid4().hex[:8]}"

    async with (
        AsyncSession(engines("auth-race-refresh"), expire_on_commit=False) as refresher,
        AsyncSession(engines(name), expire_on_commit=False) as logout,
    ):
        grant = await service.rotate_refresh_token(refresher, toolkit, tokens["refresh_token"])
        revoking = asyncio.create_task(
            service.revoke_token_family(
                logout, toolkit, user_id=user.id, refresh_token=tokens["refresh_token"]
            )
        )
        await _wait_for_lock_wait(session, name)
        await refresher.commit()
        assert await revoking is True
        await logout.commit()

    assert isinstance(grant, service.TokenGrant)
    assert await live_tokens(session, user.id) == []
    assert problem(await refresh(client, grant.refresh_token)) == (401, "invalid_refresh_token")


async def test_random_races_of_refresh_and_logout_all_leave_no_session(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    for _ in range(12):
        tokens = await _logged_in(client, user)

        refreshed, ended = await asyncio.gather(
            refresh(client, tokens["refresh_token"]),
            client.post(f"{AUTH}/logout-all", headers=bearer(tokens["access_token"])),
        )

        assert ended.status_code == 204
        assert refreshed.status_code in {200, 401}
        assert await live_tokens(session, user.id) == []
        if refreshed.status_code == 200:
            granted = refreshed.json()["tokens"]
            assert problem(await me(client, granted["access_token"])) == (401, "token_revoked")
            assert problem(await refresh(client, granted["refresh_token"])) == (
                401,
                "invalid_refresh_token",
            )
        else:
            assert problem(refreshed) == (401, "invalid_refresh_token")
