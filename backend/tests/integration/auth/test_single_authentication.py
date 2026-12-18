"""A request whose dependencies need the caller twice (the home feed: its own
``CurrentPrincipal`` and the public read limit's ``OptionalPrincipal``) authenticates
once: one token decode and one Redis round trip for the denylist and the account
state together."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth import dependencies
from tests.factories.auth import auth_headers, create_user


async def test_the_home_feed_authenticates_its_caller_once(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    viewer = await create_user(session)
    calls: list[str] = []
    original = dependencies.authenticate_token

    async def counting(request: Any, token: str) -> dependencies.Principal:
        calls.append(token)
        return await original(request, token)

    monkeypatch.setattr(dependencies, "authenticate_token", counting)
    response = await client.get("/api/v1/feed", headers=auth_headers(api_settings, viewer))
    anonymous = await client.get("/api/v1/feed")

    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert anonymous.status_code == 401
    assert anonymous.json()["code"] == "authentication_required"
