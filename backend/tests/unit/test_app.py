"""Application factory: routes, docs exposure, middleware.

These requests do not run the lifespan, so no backing service is needed.
"""

from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.api.health import ReadinessCache
from app.core.config import Settings
from app.core.logging import REQUEST_ID_HEADER
from app.main import create_app

_STRONG = "x7Rq2vLp9sKd4mWz8nTb3cHy6fGj1aE5"


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_liveness_needs_no_dependencies(settings: Settings) -> None:
    async with _client(create_app(settings)) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers[REQUEST_ID_HEADER]


async def test_docs_are_exposed_outside_production(settings: Settings) -> None:
    async with _client(create_app(settings)) as client:
        response = await client.get("/openapi.json", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert {"/health/live", "/health/ready"} <= set(response.json()["paths"])


async def test_docs_are_disabled_in_production() -> None:
    production = Settings.model_validate(
        {
            "environment": "production",
            "public_base_url": "https://api.circuif.example",
            "security": {"jwt_secret": _STRONG, "refresh_token_pepper": _STRONG[::-1]},
            "storage": {
                "secret_key": "production-storage-secret",
                "presign_endpoint_url": "https://s3.circuif.example",
            },
        }
    )

    async with _client(create_app(production)) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            response = await client.get(path)
            assert response.status_code == 404, path


async def test_cors_preflight_for_configured_origin(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"cors_origins": ["https://app.circuif.example"]}))

    async with _client(app) as client:
        preflight = await client.options(
            "/health/live",
            headers={
                "Origin": "https://app.circuif.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        simple = await client.get("/health/live", headers={"Origin": "https://app.circuif.example"})
        foreign = await client.get("/health/live", headers={"Origin": "https://evil.example"})

    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "https://app.circuif.example"
    assert REQUEST_ID_HEADER in simple.headers["access-control-expose-headers"]
    assert "access-control-allow-origin" not in foreign.headers


async def test_no_cors_headers_without_configured_origins(settings: Settings) -> None:
    async with _client(create_app(settings)) as client:
        response = await client.get("/health/live", headers={"Origin": "https://app.example"})

    assert "access-control-allow-origin" not in response.headers


async def test_unhandled_errors_are_problem_json_even_in_debug(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"debug": True}))

    @app.get("/explode")
    async def explode() -> None:
        raise RuntimeError("boom")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/explode")

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert "boom" not in response.text


def test_each_app_shares_readiness_through_its_own_cache(settings: Settings) -> None:
    first, second = create_app(settings), create_app(settings)

    assert isinstance(first.state.readiness, ReadinessCache)
    assert first.state.readiness is not second.state.readiness
