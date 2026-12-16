"""Helpers of the auth integration tests: API calls and database reads."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import RefreshToken, User
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username

AUTH = "/api/v1/auth"


def bearer(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


async def register(
    client: httpx.AsyncClient,
    *,
    email: str | None = None,
    password: str = DEFAULT_PASSWORD,
    username: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Register through the API; asserts 201 and returns the body."""
    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": email or unique_email(),
            "password": password,
            "username": username or unique_username(),
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def login(
    client: httpx.AsyncClient, email: str, password: str = DEFAULT_PASSWORD
) -> httpx.Response:
    return await client.post(f"{AUTH}/login", json={"email": email, "password": password})


async def refresh(client: httpx.AsyncClient, refresh_token: str) -> httpx.Response:
    return await client.post(f"{AUTH}/refresh", json={"refresh_token": refresh_token})


async def me(client: httpx.AsyncClient, access_token: str) -> httpx.Response:
    return await client.get(f"{AUTH}/me", headers=bearer(access_token))


async def tokens_of(session: AsyncSession, user_id: uuid.UUID) -> list[RefreshToken]:
    """Every refresh token row of ``user_id`` as committed now, oldest first."""
    rows = await session.scalars(
        sa.select(RefreshToken)
        .where(RefreshToken.user_id == user_id)
        .order_by(RefreshToken.id)
        .execution_options(populate_existing=True)
    )
    await session.commit()
    return list(rows)


async def live_tokens(session: AsyncSession, user_id: uuid.UUID) -> list[RefreshToken]:
    return [token for token in await tokens_of(session, user_id) if token.revoked_at is None]


async def user_row(session: AsyncSession, user_id: uuid.UUID) -> User:
    """The ``users`` row of ``user_id`` as committed now."""
    user = await session.scalar(
        sa.select(User).where(User.id == user_id).execution_options(populate_existing=True)
    )
    await session.commit()
    assert user is not None
    return user


def problem(response: httpx.Response) -> tuple[int, str]:
    """Status and problem ``code`` of an error response."""
    assert response.headers["content-type"] == "application/problem+json", response.text
    return response.status_code, str(response.json()["code"])
