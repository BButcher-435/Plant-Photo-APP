"""Authentication dependencies against a probe router, and the auth-state cache."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import UserRole
from app.core.redis import redis_manager
from app.core.schemas import PublicSchema
from app.core.security import AccessTokenCodec, AccessTokenDenylist, Permission
from app.modules.auth import service
from app.modules.auth.dependencies import (
    CurrentPrincipal,
    OptionalPrincipal,
    Principal,
    invalidate_auth_state,
    require_permission,
)
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from tests.factories.auth import auth_headers
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import problem

PROBE = "/api/v1/probe"


class _Caller(PublicSchema):
    user_id: uuid.UUID | None
    role: UserRole | None = None


_probe = APIRouter(prefix="/probe")


@_probe.get("/required")
async def _required(principal: CurrentPrincipal) -> _Caller:
    return _Caller(user_id=principal.user_id, role=principal.role)


@_probe.get("/optional")
async def _optional(principal: OptionalPrincipal) -> _Caller:
    if principal is None:
        return _Caller(user_id=None)
    return _Caller(user_id=principal.user_id, role=principal.role)


@_probe.get("/review")
async def _review(
    principal: Annotated[Principal, Depends(require_permission(Permission.OBSERVATION_REVIEW))],
) -> _Caller:
    return _Caller(user_id=principal.user_id, role=principal.role)


@pytest.fixture
def probe(app: FastAPI, api_settings: Settings, client: httpx.AsyncClient) -> httpx.AsyncClient:
    """The client, with the probe routes mounted on the app under test."""
    app.include_router(_probe, prefix=api_settings.api_prefix)
    return client


async def _both(client: httpx.AsyncClient, headers: dict[str, str]) -> list[httpx.Response]:
    return [
        await client.get(f"{PROBE}/required", headers=headers),
        await client.get(f"{PROBE}/optional", headers=headers),
    ]


def _state_key(user_id: uuid.UUID) -> str:
    return redis_manager.key("auth", "state", user_id)


async def test_without_credentials_required_is_401_and_optional_is_anonymous(
    probe: httpx.AsyncClient,
) -> None:
    required = await probe.get(f"{PROBE}/required")
    optional = await probe.get(f"{PROBE}/optional")

    assert problem(required) == (401, "authentication_required")
    assert required.headers["www-authenticate"] == "Bearer"
    assert optional.status_code == 200
    assert optional.json() == {"user_id": None, "role": None}


async def test_a_valid_token_identifies_the_caller(
    probe: httpx.AsyncClient, make_user: MakeUser, api_settings: Settings
) -> None:
    user = await make_user(role=UserRole.EXPERT, token_version=3)

    for response in await _both(probe, auth_headers(api_settings, user)):
        assert response.status_code == 200
        assert response.json() == {"user_id": str(user.id), "role": "expert"}


@pytest.mark.parametrize(
    "header",
    ["Basic dXNlcjpwYXNz", "Bearer", "Bearer not.a.jwt", "Token abc", "Bearer a b"],
)
async def test_malformed_or_invalid_headers_are_never_anonymous(
    probe: httpx.AsyncClient, header: str
) -> None:
    for response in await _both(probe, {"Authorization": header}):
        assert problem(response) == (401, "invalid_token")
        assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'


async def test_tokens_signed_with_another_key_or_expired_are_invalid(
    probe: httpx.AsyncClient, make_user: MakeUser, security: SecuritySettings
) -> None:
    user = await make_user()
    foreign = security.model_copy(update={"jwt_secret": security.jwt_secret.__class__("x" * 64)})
    expired = AccessTokenCodec(
        security, clock=lambda: datetime.now(UTC) - timedelta(seconds=10_000)
    ).issue(user_id=user.id, role=user.role, token_version=0)

    for headers in (
        auth_headers(foreign, user),
        {"Authorization": f"Bearer {expired.token}"},
    ):
        for response in await _both(probe, headers):
            assert problem(response) == (401, "invalid_token")


async def test_a_denylisted_token_is_revoked(
    probe: httpx.AsyncClient, make_user: MakeUser, security: SecuritySettings
) -> None:
    user = await make_user()
    issued = AccessTokenCodec(security).issue(user_id=user.id, role=user.role, token_version=0)
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    await denylist.revoke(issued.jti, issued.expires_at)

    for response in await _both(probe, {"Authorization": f"Bearer {issued.token}"}):
        assert problem(response) == (401, "token_revoked")
        assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'


@pytest.mark.parametrize(
    ("stored", "token"),
    [
        ({"token_version": 2}, {"token_version": 1}),
        ({"role": UserRole.USER}, {"role": UserRole.EXPERT}),
        ({"status": UserStatus.FROZEN}, {}),
        ({"status": UserStatus.BANNED}, {}),
    ],
    ids=["old-version", "other-role", "frozen", "banned"],
)
async def test_tokens_that_disagree_with_the_account_are_revoked(
    probe: httpx.AsyncClient,
    make_user: MakeUser,
    security: SecuritySettings,
    stored: dict[str, Any],
    token: dict[str, Any],
) -> None:
    user = await make_user(**stored)
    claims = {"role": user.role, "token_version": user.token_version, **token}
    issued = AccessTokenCodec(security).issue(user_id=user.id, **claims)

    for response in await _both(probe, {"Authorization": f"Bearer {issued.token}"}):
        assert problem(response) == (401, "token_revoked")


async def test_tokens_of_deleted_or_unknown_accounts_are_revoked(
    probe: httpx.AsyncClient, make_user: MakeUser, security: SecuritySettings
) -> None:
    tombstone = await make_user(status=UserStatus.DELETED)
    codec = AccessTokenCodec(security)

    unknown = uuid.uuid4()
    for user_id in (tombstone.id, unknown):
        issued = codec.issue(user_id=user_id, role=UserRole.USER, token_version=0)
        for response in await _both(probe, {"Authorization": f"Bearer {issued.token}"}):
            assert problem(response) == (401, "token_revoked")
    # Only existing accounts have a state to cache.
    assert await redis_manager.client.get(_state_key(unknown)) is None


async def test_require_permission_answers_403_for_other_roles(
    probe: httpx.AsyncClient, make_user: MakeUser, api_settings: Settings
) -> None:
    user = await make_user()
    expert = await make_user(role=UserRole.EXPERT)

    denied = await probe.get(f"{PROBE}/review", headers=auth_headers(api_settings, user))
    allowed = await probe.get(f"{PROBE}/review", headers=auth_headers(api_settings, expert))
    anonymous = await probe.get(f"{PROBE}/review")

    assert problem(denied) == (403, "permission_denied")
    assert allowed.status_code == 200
    assert problem(anonymous) == (401, "authentication_required")


async def test_the_auth_state_is_cached_until_invalidated(
    probe: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    api_settings: Settings,
) -> None:
    user = await make_user()
    headers = auth_headers(api_settings, user)
    assert (await probe.get(f"{PROBE}/required", headers=headers)).status_code == 200
    key = _state_key(user.id)
    cached = await redis_manager.client.get(key)
    assert cached is not None
    assert service.AuthState.from_json(cached) == service.AuthState(
        UserRole.USER, UserStatus.ACTIVE, 0
    )
    assert 0 < await redis_manager.client.ttl(key) <= api_settings.security.auth_state_cache_seconds

    # A change that is not followed by an invalidation is only seen once the
    # entry expires ...
    await session.execute(sa.update(User).where(User.id == user.id).values(token_version=5))
    await session.commit()
    assert (await probe.get(f"{PROBE}/required", headers=headers)).status_code == 200
    # ... which is why every change invalidates after its commit.
    await invalidate_auth_state(user.id, settings=api_settings.security)

    assert problem(await probe.get(f"{PROBE}/required", headers=headers)) == (
        401,
        "token_revoked",
    )
    # Readers that see the tombstone do not cache.
    assert await redis_manager.client.get(key) == service.AUTH_STATE_TOMBSTONE


async def test_a_state_loaded_before_a_change_is_never_cached_after_it(
    probe: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    user_id = user.id
    cache = service.AuthStateCache(
        redis_manager.client, key_prefix=redis_manager.key_prefix, ttl_seconds=60
    )
    loaded = asyncio.Event()
    release = asyncio.Event()

    async def stale_loader() -> service.AuthState | None:
        state = await service.load_auth_state(session, user_id)
        await session.commit()
        loaded.set()
        await release.wait()
        return state

    async def fresh_loader() -> service.AuthState | None:
        state = await service.load_auth_state(session, user_id)
        await session.commit()
        return state

    reader = asyncio.create_task(cache.resolve(user_id, stale_loader))
    await loaded.wait()
    # The writer commits a status change and invalidates while the reader
    # still holds the old state.
    assert await service.set_account_status(session, user_id, UserStatus.FROZEN)
    await session.commit()
    await cache.invalidate(user_id)
    release.set()
    stale = await reader

    assert stale is not None
    assert stale.status is UserStatus.ACTIVE
    # The reader's SET NX lost against the tombstone: the stale state is not cached.
    assert await redis_manager.client.get(cache.key(user_id)) == service.AUTH_STATE_TOMBSTONE
    fresh = await cache.resolve(user_id, fresh_loader)
    assert fresh is not None
    assert fresh.status is UserStatus.FROZEN
    assert fresh.token_version == 1
    assert await redis_manager.client.get(cache.key(user_id)) == service.AUTH_STATE_TOMBSTONE


async def test_after_the_tombstone_expires_the_state_is_cached_again(
    probe: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    user_id = user.id
    cache = service.AuthStateCache(
        redis_manager.client, key_prefix=redis_manager.key_prefix, ttl_seconds=1
    )

    async def loader() -> service.AuthState | None:
        state = await service.load_auth_state(session, user_id)
        await session.commit()
        return state

    await cache.invalidate(user_id)
    await cache.resolve(user_id, loader)
    assert await redis_manager.client.get(cache.key(user_id)) == service.AUTH_STATE_TOMBSTONE
    await asyncio.sleep(1.2)

    state = await cache.resolve(user_id, loader)

    assert state is not None
    assert await redis_manager.client.get(cache.key(user_id)) == state.to_json()


async def test_garbage_in_the_cache_is_ignored_and_not_trusted(
    probe: httpx.AsyncClient, make_user: MakeUser, api_settings: Settings
) -> None:
    user = await make_user(status=UserStatus.BANNED)
    key = _state_key(user.id)
    # Pretend an active state is cached in a format the reader does not know.
    await redis_manager.client.set(key, b'{"role": "user", "status": "active"}', ex=60)

    response = await probe.get(f"{PROBE}/required", headers=auth_headers(api_settings, user))

    assert problem(response) == (401, "token_revoked")
