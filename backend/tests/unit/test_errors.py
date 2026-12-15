"""RFC 9457 problem responses and request id propagation."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from app.core.errors import (
    PROBLEM_CONTENT_TYPE,
    AppError,
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationError,
    register_exception_handlers,
)
from app.core.logging import REQUEST_ID_HEADER, RequestContextMiddleware

_INTERNAL_SECRET = "postgres password is hunter2"


class _Credentials(BaseModel):
    email: str
    password: str
    age: int


def _build_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    errors: dict[str, AppError] = {
        "not-found": NotFoundError("Observation not found."),
        "conflict": ConflictError(),
        "forbidden": PermissionDeniedError(),
        "unauthenticated": AuthenticationError(),
        "invalid": ValidationError("Observation date is in the future.", code="observed_in_future"),
        "rate-limited": RateLimitedError(retry_after_seconds=30),
        "custom": NotFoundError(code="species_not_found", extensions={"species_id": "abc"}),
    }

    @app.get("/errors/{name}")
    async def raise_error(name: str) -> None:
        raise errors[name]

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError(_INTERNAL_SECRET)

    @app.get("/items")
    async def items(limit: int) -> dict[str, int]:
        return {"limit": limit}

    @app.post("/login")
    async def login(credentials: _Credentials) -> dict[str, str]:
        return {"email": credentials.email}

    @app.get("/ok")
    async def ok() -> dict[str, str]:
        return {"status": "ok"}

    return app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=_build_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def _assert_problem(response: httpx.Response, *, status: int, code: str) -> dict[str, object]:
    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_CONTENT_TYPE
    body = response.json()
    assert body["type"] == f"urn:circuif:problem:{code}"
    assert body["status"] == status
    assert body["code"] == code
    assert isinstance(body["title"], str)
    assert body["title"]
    assert body["instance"] == response.request.url.path
    assert body["request_id"] == response.headers[REQUEST_ID_HEADER]
    return dict(body)


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("not-found", 404, "not_found"),
        ("conflict", 409, "conflict"),
        ("forbidden", 403, "permission_denied"),
        ("unauthenticated", 401, "authentication_required"),
        ("invalid", 422, "observed_in_future"),
        ("rate-limited", 429, "rate_limited"),
    ],
)
async def test_app_errors_become_problem_documents(
    client: httpx.AsyncClient, name: str, status: int, code: str
) -> None:
    response = await client.get(f"/errors/{name}")

    body = _assert_problem(response, status=status, code=code)
    assert body["detail"]


async def test_problem_uses_error_detail(client: httpx.AsyncClient) -> None:
    body = _assert_problem(await client.get("/errors/not-found"), status=404, code="not_found")

    assert body["title"] == "Not Found"
    assert body["detail"] == "Observation not found."


async def test_problem_carries_custom_code_and_extensions(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/custom")

    body = _assert_problem(response, status=404, code="species_not_found")
    assert body["species_id"] == "abc"


async def test_authentication_error_sends_challenge(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/unauthenticated")

    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_rate_limited_error_sends_retry_after(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/rate-limited")

    body = _assert_problem(response, status=429, code="rate_limited")
    assert response.headers["Retry-After"] == "30"
    assert body["retry_after"] == 30


async def test_unknown_route_is_a_problem(client: httpx.AsyncClient) -> None:
    _assert_problem(await client.get("/does-not-exist"), status=404, code="not_found")


async def test_wrong_method_is_a_problem_and_keeps_allow_header(
    client: httpx.AsyncClient,
) -> None:
    response = await client.delete("/ok")

    _assert_problem(response, status=405, code="method_not_allowed")
    assert response.headers["Allow"] == "GET"


async def test_request_validation_error_lists_errors(client: httpx.AsyncClient) -> None:
    response = await client.get("/items", params={"limit": "many"})

    body = _assert_problem(response, status=422, code="request_validation_failed")
    errors = body["errors"]
    assert isinstance(errors, list)
    assert errors[0]["loc"] == ["query", "limit"]
    assert set(errors[0]) == {"loc", "message", "type"}


async def test_request_validation_error_does_not_echo_input(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/login",
        json={"email": "a@example.com", "password": "S3cret-Passw0rd!", "age": "old"},
    )

    _assert_problem(response, status=422, code="request_validation_failed")
    assert "S3cret-Passw0rd!" not in response.text
    assert "old" not in response.text


async def test_unexpected_error_is_generic_500(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")

    body = _assert_problem(response, status=500, code="internal_error")
    assert body["detail"] == "An unexpected error occurred."
    assert _INTERNAL_SECRET not in response.text
    assert "RuntimeError" not in response.text


async def test_incoming_request_id_is_propagated(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/conflict", headers={REQUEST_ID_HEADER: "edge-1234.abc"})

    assert response.headers[REQUEST_ID_HEADER] == "edge-1234.abc"
    assert response.json()["request_id"] == "edge-1234.abc"


@pytest.mark.parametrize("unsafe", ["has spaces", "x" * 129, "line\tbreak", "ünicode"])
async def test_unsafe_request_id_is_replaced(client: httpx.AsyncClient, unsafe: str) -> None:
    response = await client.get("/ok", headers={REQUEST_ID_HEADER.encode(): unsafe.encode()})

    generated = response.headers[REQUEST_ID_HEADER]
    assert generated != unsafe
    assert len(generated) == 32
    assert int(generated, 16) >= 0


async def test_successful_responses_carry_a_request_id(client: httpx.AsyncClient) -> None:
    first = await client.get("/ok")
    second = await client.get("/ok")

    assert first.status_code == 200
    assert first.headers[REQUEST_ID_HEADER] != second.headers[REQUEST_ID_HEADER]
