"""The versioned API router is mounted under ``settings.api_prefix``."""

from __future__ import annotations

import httpx
import pytest
from fastapi import APIRouter
from fastapi.routing import iter_route_contexts

from app import main
from app.api.router import api_router
from app.core.config import Settings
from app.core.schemas import PublicSchema


class _Pong(PublicSchema):
    pong: bool


def test_health_probes_stay_outside_the_versioned_api() -> None:
    # Modules add their routers to it with include_router; health stays in app.api.health.
    paths = [context.path or "" for context in iter_route_contexts(api_router.routes)]
    assert not any(path.startswith("/health") for path in paths)


async def test_module_routes_are_served_under_the_api_prefix(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    module = APIRouter(prefix="/probe", tags=["probe"])

    @module.get("/ping", response_model=_Pong)
    async def ping() -> _Pong:
        return _Pong(pong=True)

    versioned = APIRouter()
    versioned.include_router(module)
    monkeypatch.setattr(main, "api_router", versioned)
    app = main.create_app(settings.model_copy(update={"api_prefix": "/api/v9"}))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        mounted = await client.get("/api/v9/probe/ping")
        unprefixed = await client.get("/probe/ping")
        health = await client.get("/health/live")

    assert mounted.status_code == 200
    assert mounted.json() == {"pong": True}
    assert unprefixed.status_code == 404
    assert health.status_code == 200
