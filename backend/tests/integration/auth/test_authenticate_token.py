"""``authenticate_token`` authenticates a raw access token on any connection
(the WebSocket handshake passes the token outside the Authorization header)."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.core.security import AccessTokenCodec
from app.modules.auth.dependencies import authenticate_token
from app.modules.auth.models import User
from app.modules.auth.service import TokenRevokedError
from tests.integration.auth.conftest import MakeUser


def _websocket(app: FastAPI) -> HTTPConnection:
    return HTTPConnection(
        {"type": "websocket", "app": app, "path": "/api/v1/messages/ws", "headers": []}
    )


def _token(settings: Settings, user: User, *, token_version: int | None = None) -> str:
    return (
        AccessTokenCodec(settings.security)
        .issue(
            user_id=user.id,
            role=user.role,
            token_version=user.token_version if token_version is None else token_version,
        )
        .token
    )


async def test_a_valid_token_yields_the_principal(
    app: FastAPI, api_settings: Settings, make_user: MakeUser
) -> None:
    user = await make_user()

    principal = await authenticate_token(_websocket(app), _token(api_settings, user))

    assert (principal.user_id, principal.role, principal.token_version) == (
        user.id,
        user.role,
        0,
    )


async def test_stale_and_malformed_tokens_are_refused(
    app: FastAPI, api_settings: Settings, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    stale = _token(api_settings, user)
    await session.execute(
        sa.update(User).where(User.id == user.id).values(token_version=User.token_version + 1)
    )
    await session.commit()

    with pytest.raises(TokenRevokedError):
        await authenticate_token(_websocket(app), stale)
    with pytest.raises(AuthenticationError):
        await authenticate_token(_websocket(app), "not-a-token")
