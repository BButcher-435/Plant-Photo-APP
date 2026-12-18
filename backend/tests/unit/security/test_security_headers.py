"""Security headers on every HTTP response (``app.core.security_headers``).

The requests do not run the lifespan, so no backing service is needed: the
liveness probe, unknown paths, the body limit, CORS preflights and test
routes cover successful, error, middleware-made and unhandled answers.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import AnyHttpUrl

from app.core.config import Settings
from app.core.security_headers import CONTENT_SECURITY_POLICY, SecurityHeadersMiddleware
from app.main import create_app

_STRONG = "x7Rq2vLp9sKd4mWz8nTb3cHy6fGj1aE5"
_BASE_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
}
_API_HEADERS = {**_BASE_HEADERS, "content-security-policy": CONTENT_SECURITY_POLICY}
_ORIGIN = "https://app.circuif.example"


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def _with_routes(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/test/json")
    async def json_route() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/test/explode")
    async def explode() -> None:
        raise RuntimeError("boom")

    return app


def _assert_headers(response: httpx.Response, expected: dict[str, str]) -> None:
    for name, value in expected.items():
        assert response.headers.get_list(name) == [value], name


_Call = Callable[[httpx.AsyncClient], Any]
_CALLS: dict[str, _Call] = {
    "success": lambda client: client.get("/test/json"),
    "liveness": lambda client: client.get("/health/live"),
    "not_found_problem": lambda client: client.get("/api/v1/no-such-route"),
    "method_not_allowed": lambda client: client.delete("/health/live"),
    "unhandled_500": lambda client: client.get("/test/explode"),
    "body_too_large_413": lambda client: client.post(
        "/api/v1/auth/login",
        content=b"{}",
        headers={"Content-Length": str(10 * 1024 * 1024), "Content-Type": "application/json"},
    ),
    "cors_preflight": lambda client: client.options(
        "/api/v1/auth/login",
        headers={"Origin": _ORIGIN, "Access-Control-Request-Method": "POST"},
    ),
    "openapi_document": lambda client: client.get("/openapi.json"),
}


@pytest.mark.parametrize("call", _CALLS.values(), ids=_CALLS.keys())
async def test_every_response_carries_the_security_headers(settings: Settings, call: _Call) -> None:
    app = _with_routes(settings.model_copy(update={"cors_origins": [_ORIGIN]}))

    async with _client(app) as client:
        response = await call(client)

    _assert_headers(response, _API_HEADERS)
    # The test settings serve plain http: no HSTS.
    assert "strict-transport-security" not in response.headers


async def test_the_unhandled_500_is_still_a_bare_problem_document(settings: Settings) -> None:
    async with _client(_with_routes(settings)) as client:
        response = await client.get("/test/explode")

    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert "boom" not in response.text
    _assert_headers(response, _API_HEADERS)


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/docs/oauth2-redirect"])
async def test_documentation_pages_work_without_the_csp(settings: Settings, path: str) -> None:
    async with _client(create_app(settings)) as client:
        response = await client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    # Swagger UI and ReDoc load scripts from a CDN and run inline code.
    assert "content-security-policy" not in response.headers
    _assert_headers(response, _BASE_HEADERS)


async def test_a_path_below_the_documentation_keeps_the_csp(settings: Settings) -> None:
    async with _client(create_app(settings)) as client:
        response = await client.get("/docs/anything")

    assert response.status_code == 404
    _assert_headers(response, _API_HEADERS)


def _production(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "production",
        "public_base_url": "https://api.circuif.example",
        "security": {"jwt_secret": _STRONG, "refresh_token_pepper": _STRONG[::-1]},
        "storage": {
            "secret_key": "production-storage-secret",
            "presign_endpoint_url": "https://s3.circuif.example",
        },
    }
    values.update(overrides)
    return Settings.model_validate(values)


async def test_production_documentation_paths_have_no_exemption() -> None:
    async with _client(create_app(_production())) as client:
        responses = [await client.get(path) for path in ("/docs", "/redoc", "/openapi.json")]

    for response in responses:
        assert response.status_code == 404
        _assert_headers(response, _API_HEADERS)


async def test_https_deployments_send_hsts() -> None:
    async with _client(_with_routes(_production())) as client:
        responses = [
            await client.get("/health/live"),
            await client.get("/test/json"),
            await client.get("/test/explode"),
        ]

    for response in responses:
        assert response.headers.get_list("strict-transport-security") == ["max-age=31536000"]


async def test_hsts_max_age_is_configurable_and_zero_disables_it() -> None:
    short = _production(http={"hsts_max_age_seconds": 600})
    off = _production(http={"hsts_max_age_seconds": 0})

    async with _client(create_app(short)) as client:
        short_response = await client.get("/health/live")
    async with _client(_with_routes(off)) as client:
        off_responses = [await client.get("/health/live"), await client.get("/test/explode")]

    assert short_response.headers["strict-transport-security"] == "max-age=600"
    for response in off_responses:
        assert "strict-transport-security" not in response.headers
        _assert_headers(response, _API_HEADERS)


async def test_development_over_https_sends_hsts(settings: Settings) -> None:
    https = settings.model_copy(
        update={"public_base_url": AnyHttpUrl("https://dev.circuif.example")}
    )

    async with _client(create_app(https)) as client:
        response = await client.get("/health/live")

    assert response.headers["strict-transport-security"] == "max-age=31536000"


async def test_the_middleware_replaces_a_header_the_app_set() -> None:
    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"x-frame-options", b"ALLOWALL"), (b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = SecurityHeadersMiddleware(inner, headers={"X-Frame-Options": "DENY"})
    transport = httpx.ASGITransport(app=middleware)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/")

    assert response.headers.get_list("x-frame-options") == ["DENY"]
    assert response.text == "ok"
