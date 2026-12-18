"""``public_read_rate_limit``: the per-client limit shared by the map and feed reads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from starlette.requests import Request

from app.core.config import Settings
from app.core.enums import UserRole
from app.core.errors import RateLimitedError, register_exception_handlers
from app.core.public_read import public_read_rate_limit
from app.modules.auth.dependencies import Principal


def _limited_settings(settings: Settings, limit: int) -> Settings:
    return settings.model_copy(
        update={"map": settings.map.model_copy(update={"requests_per_window": limit})}
    )


def _app(settings: Settings) -> FastAPI:
    application = FastAPI()
    application.state.settings = settings
    register_exception_handlers(application)

    @application.get("/probe")
    async def probe(_: Annotated[None, Depends(public_read_rate_limit)]) -> dict[str, bool]:
        return {"ok": True}

    return application


def _request(application: FastAPI, client: tuple[str, int] = ("10.9.8.7", 1)) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/probe",
        "headers": [],
        "client": client,
        "app": application,
    }
    return Request(scope)


async def test_anonymous_clients_are_limited_per_network(worker_resources: Settings) -> None:
    application = _app(_limited_settings(worker_resources, 2))

    async def get(host: str) -> httpx.Response:
        transport = httpx.ASGITransport(app=application, client=(host, 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/probe")

    first, second, third = [await get("10.0.0.1") for _ in range(3)]
    other = await get("10.0.0.2")

    assert (first.status_code, second.status_code) == (200, 200)
    assert third.status_code == 429
    assert third.json()["code"] == "rate_limited"
    assert int(third.headers["Retry-After"]) >= 1
    assert other.status_code == 200


async def test_authenticated_callers_have_a_budget_of_their_own(
    worker_resources: Settings,
) -> None:
    application = _app(_limited_settings(worker_resources, 2))
    principal = Principal(
        user_id=uuid.uuid4(),
        role=UserRole.USER,
        token_version=0,
        jti=uuid.uuid4(),
        expires_at=datetime.now(UTC),
    )
    request = _request(application)

    await public_read_rate_limit(request, principal)
    await public_read_rate_limit(request, principal)
    with pytest.raises(RateLimitedError) as caught:
        await public_read_rate_limit(request, principal)
    # The same network without a token still has its own window.
    await public_read_rate_limit(request, None)

    assert caught.value.retry_after_seconds >= 1
