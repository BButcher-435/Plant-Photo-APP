"""Authentication over every operation of the OpenAPI document (architecture 8, 8.3).

Every operation that declares ``security`` answers 401 with the problem
document to each unusable credential, as ``app/modules/auth/dependencies.py``
defines it:

* no ``Authorization`` header: ``authentication_required`` where the token is
  required; an operation whose token is optional serves the anonymous caller;
* a header that is no ``Bearer`` token, a token that is no JWT of this
  service, a wrong signature, an expired token, an access token of another
  issuer/audience: ``invalid_token``, on optional operations too (an invalid
  token never becomes an anonymous request);
* a valid token of an account that does not exist, is deleted, banned or
  frozen, whose ``token_version`` was raised or whose role changed:
  ``token_revoked``.

Operations without ``security`` are pinned: a new public operation fails here
until it is reviewed and listed.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Final

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.openapi import Authentication
from app.core.config import Settings
from app.core.enums import UserRole
from app.core.security import AccessTokenCodec
from app.modules.auth.enums import UserStatus
from tests.factories.auth import auth_headers, create_user
from tests.integration.security.matrix import (
    Operation,
    app_operations,
    call,
    problem_mismatch,
    report,
)

# Operations anyone may call without a token (api.md 2, 5, 6, 9, 10; health 4.2).
PUBLIC_OPERATIONS: Final = frozenset(
    {
        "GET /health/live",
        "GET /health/ready",
        "POST /api/v1/auth/register",
        "POST /api/v1/auth/login",
        "POST /api/v1/auth/reactivate",
        "POST /api/v1/auth/refresh",
        "GET /api/v1/species/categories",
        "GET /api/v1/species",
        "GET /api/v1/species/{species_id}",
        "GET /api/v1/badges",
        "GET /api/v1/contests",
        "GET /api/v1/announcements",
        "GET /api/v1/events",
    }
)
# Public reads that personalise their answer for a signed-in caller (``[{}, {"bearer": []}]``):
# the anonymous caller sees what everyone may see (contract 16.1, privacy 7.7).
OPTIONAL_OPERATIONS: Final = frozenset(
    {
        "GET /api/v1/species/{species_id}/observations",
        "GET /api/v1/observations/{observation_id}",
        "GET /api/v1/users/{user_id}/journal",
        "GET /api/v1/users/{user_id}/journal/summary",
        "GET /api/v1/map/heatmap",
        "GET /api/v1/map/observations",
        "GET /api/v1/map/discoverable",
        "GET /api/v1/map/recent",
        "GET /api/v1/users/{user_id}/badges",
        "GET /api/v1/feed/explore",
        "GET /api/v1/contests/{slug}",
        "GET /api/v1/contests/{slug}/leaderboard",
        "GET /api/v1/announcements/{announcement_id}",
        "GET /api/v1/events/{slug}",
        "GET /api/v1/users/lookup",
        "GET /api/v1/users/{user_id}",
        "GET /api/v1/users/{user_id}/followers",
        "GET /api/v1/users/{user_id}/following",
        "GET /api/v1/posts/{post_id}",
        "GET /api/v1/users/{user_id}/posts",
        "GET /api/v1/posts/{post_id}/comments",
        "GET /api/v1/comments/{comment_id}/replies",
        "GET /api/v1/help/guide",
        "GET /api/v1/help/verification-rules",
    }
)
OPERATION_COUNT: Final = 148

HeaderFactory = Callable[[AsyncSession, Settings], Awaitable[dict[str, str]]]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _codec(settings: Settings, **security: object) -> AccessTokenCodec:
    return AccessTokenCodec(settings.security.model_copy(update=security))


async def _wrong_signature(_session: AsyncSession, settings: Settings) -> dict[str, str]:
    codec = _codec(settings, jwt_secret=SecretStr("another-service-secret-" + "x" * 48))
    return _bearer(codec.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token)


async def _expired(session: AsyncSession, settings: Settings) -> dict[str, str]:
    user = await create_user(session)
    issued_at = datetime.now(UTC) - timedelta(hours=1)
    codec = AccessTokenCodec(settings.security, clock=lambda: issued_at)
    issued = codec.issue(user_id=user.id, role=user.role, token_version=user.token_version)
    return _bearer(issued.token)


async def _other_audience(session: AsyncSession, settings: Settings) -> dict[str, str]:
    user = await create_user(session)
    codec = _codec(settings, jwt_audience="another-audience")
    return _bearer(codec.issue(user_id=user.id, role=user.role, token_version=0).token)


async def _other_issuer(session: AsyncSession, settings: Settings) -> dict[str, str]:
    user = await create_user(session)
    codec = _codec(settings, jwt_issuer="another-issuer")
    return _bearer(codec.issue(user_id=user.id, role=user.role, token_version=0).token)


async def _unknown_user(_session: AsyncSession, settings: Settings) -> dict[str, str]:
    codec = AccessTokenCodec(settings.security)
    return _bearer(codec.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token)


def _account_in(status: UserStatus) -> HeaderFactory:
    async def headers(session: AsyncSession, settings: Settings) -> dict[str, str]:
        return auth_headers(settings, await create_user(session, status=status))

    return headers


async def _raised_token_version(session: AsyncSession, settings: Settings) -> dict[str, str]:
    user = await create_user(session, token_version=1)
    codec = AccessTokenCodec(settings.security)
    return _bearer(codec.issue(user_id=user.id, role=user.role, token_version=0).token)


async def _changed_role(session: AsyncSession, settings: Settings) -> dict[str, str]:
    """A token claiming a role the account does not have (a demoted moderator)."""
    user = await create_user(session, role=UserRole.USER)
    codec = AccessTokenCodec(settings.security)
    return _bearer(codec.issue(user_id=user.id, role=UserRole.MODERATOR, token_version=0).token)


def _fixed(header: str) -> HeaderFactory:
    async def headers(_session: AsyncSession, _settings: Settings) -> dict[str, str]:
        return {"Authorization": header}

    return headers


def _unsigned_token() -> str:
    """A token with ``alg: none`` claiming the moderator role (no signature)."""

    def segment(value: dict[str, object]) -> str:
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    now = int(datetime.now(UTC).timestamp())
    claims = {"sub": str(uuid.uuid4()), "role": "moderator", "ver": 0, "jti": str(uuid.uuid4())}
    claims |= {"iat": now, "nbf": now, "exp": now + 600, "typ": "access"}
    claims |= {"iss": "circuif-api", "aud": "circuif-clients"}
    return f"{segment({'alg': 'none', 'typ': 'JWT'})}.{segment(claims)}."


INVALID: Final[dict[str, HeaderFactory]] = {
    "basic_scheme": _fixed("Basic dXNlcjpwYXNzd29yZA=="),
    "empty_bearer": _fixed("Bearer "),
    "not_a_jwt": _fixed("Bearer not.a.jwt"),
    "two_tokens": _fixed("Bearer a.b.c d.e.f"),
    "oversized": _fixed("Bearer " + "a" * 5000),
    "unsigned": _fixed(f"Bearer {_unsigned_token()}"),
    "wrong_signature": _wrong_signature,
    "expired": _expired,
    "other_audience": _other_audience,
    "other_issuer": _other_issuer,
}
REVOKED: Final[dict[str, HeaderFactory]] = {
    "unknown_user": _unknown_user,
    "deleted_user": _account_in(UserStatus.DELETED),
    "banned_user": _account_in(UserStatus.BANNED),
    "frozen_user": _account_in(UserStatus.FROZEN),
    "raised_token_version": _raised_token_version,
    "changed_role": _changed_role,
}


def _authenticated(app: FastAPI) -> list[Operation]:
    return [item for item in app_operations(app) if item.authentication is not Authentication.NONE]


async def _sweep(
    client: httpx.AsyncClient, operations: list[Operation], headers: dict[str, str], code: str
) -> None:
    failures: list[str] = []
    for operation in operations:
        response = await call(client, operation, headers=headers)
        mismatch = problem_mismatch(response, 401, code)
        if mismatch is None and "Bearer" not in response.headers.get("www-authenticate", ""):
            mismatch = "no WWW-Authenticate: Bearer header"
        if mismatch is not None:
            failures.append(f"{operation.label}: {mismatch}")
    report(failures)


async def test_the_document_classifies_every_operation_as_reviewed(app: FastAPI) -> None:
    operations = app_operations(app)
    labels = {item.label: item.authentication for item in operations}

    assert len(operations) == OPERATION_COUNT
    public = {label for label, auth in labels.items() if auth is Authentication.NONE}
    optional = {label for label, auth in labels.items() if auth is Authentication.OPTIONAL}
    assert public == PUBLIC_OPERATIONS
    assert optional == OPTIONAL_OPERATIONS
    # Nothing under /admin, /review, /me or /account is ever public or optional.
    for label in public | optional:
        path = label.split(" ", 1)[1]
        assert not path.startswith(
            ("/api/v1/admin", "/api/v1/review", "/api/v1/me", "/api/v1/account")
        ), label


async def test_every_required_operation_refuses_a_request_without_a_token(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    required = [
        item for item in app_operations(app) if item.authentication is Authentication.REQUIRED
    ]

    await _sweep(client, required, {}, "authentication_required")


async def test_public_and_optional_operations_serve_the_anonymous_caller(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    failures: list[str] = []
    for operation in app_operations(app):
        if operation.authentication is Authentication.REQUIRED:
            continue
        response = await call(client, operation)
        if response.status_code in {401, 403}:
            failures.append(f"{operation.label}: {response.status_code} {response.text[:200]}")
    report(failures)


@pytest.mark.parametrize("credential", sorted(INVALID))
async def test_every_authenticated_operation_refuses_an_unusable_token(
    credential: str,
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
) -> None:
    headers = await INVALID[credential](session, api_settings)

    await _sweep(client, _authenticated(app), headers, "invalid_token")


@pytest.mark.parametrize("credential", sorted(REVOKED))
async def test_every_authenticated_operation_refuses_a_token_of_an_inactive_account(
    credential: str,
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
) -> None:
    headers = await REVOKED[credential](session, api_settings)

    await _sweep(client, _authenticated(app), headers, "token_revoked")
