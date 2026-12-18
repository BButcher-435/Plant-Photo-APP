"""Hostile request bodies: malformed text, deep nesting, size and privileged fields.

Every such request is answered with a problem document of the 4xx class; none
reaches a handler as a 500, and no body field can set what only the server
decides (role, status, token version, counters).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username

AUTH = "/api/v1/auth"
PROBLEM = "application/problem+json"


def _assert_problem(response: httpx.Response, *statuses: int) -> dict[str, Any]:
    assert response.status_code in statuses, response.text
    assert response.headers["content-type"].startswith(PROBLEM)
    body: dict[str, Any] = response.json()
    assert body["status"] == response.status_code
    text = response.text
    assert "Traceback" not in text
    assert "sqlalchemy" not in text.lower()
    return body


def _register_json(**fields: str) -> str:
    """A registration body as raw JSON text (escapes are kept verbatim)."""
    values = {
        "email": f'"{unique_email()}"',
        "password": f'"{DEFAULT_PASSWORD}"',
        "username": f'"{unique_username()}"',
    }
    values.update(fields)
    return "{" + ",".join(f'"{key}":{value}' for key, value in values.items()) + "}"


@pytest.mark.parametrize(
    "fields",
    [
        {"username": '"ab\\ud800cd"'},
        {"display_name": '"Ay\\udfffse"'},
        {"email": '"a\\ud83d@example.org"'},
        {"password": '"Gizli-\\udc00-Parola-2026"'},
    ],
    ids=["username", "display_name", "email", "password"],
)
async def test_lone_surrogates_are_a_validation_problem(
    client: httpx.AsyncClient, fields: dict[str, str]
) -> None:
    response = await client.post(
        f"{AUTH}/register",
        content=_register_json(**fields).encode(),
        headers={"Content-Type": "application/json"},
    )
    _assert_problem(response, 422)


async def test_deeply_nested_body_is_a_client_error(client: httpx.AsyncClient) -> None:
    depth = 200_000
    body = _register_json(display_name="[" * depth + "]" * depth)
    response = await client.post(
        f"{AUTH}/register", content=body.encode(), headers={"Content-Type": "application/json"}
    )
    _assert_problem(response, 400, 422)


async def test_malformed_json_is_a_client_error(client: httpx.AsyncClient) -> None:
    response = await client.post(
        f"{AUTH}/login",
        content=b'{"email": "a@example.org", "password": ',
        headers={"Content-Type": "application/json"},
    )
    _assert_problem(response, 400, 422)


async def test_oversized_body_is_refused_before_it_is_read(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    limit = api_settings.http.max_request_body_bytes
    padding = "x" * limit
    response = await client.post(
        f"{AUTH}/login",
        content=f'{{"email":"a@example.org","password":"{padding}"}}'.encode(),
        headers={"Content-Type": "application/json"},
    )
    body = _assert_problem(response, 413)
    assert body["code"] == "payload_too_large"
    assert body["max_bytes"] == limit


async def test_oversized_chunked_body_is_refused(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    chunk = b"x" * 65536
    chunks = api_settings.http.max_request_body_bytes // len(chunk) + 2

    async def stream() -> AsyncIterator[bytes]:
        yield b'{"email":"a@example.org","password":"'
        for _ in range(chunks):
            yield chunk
        yield b'"}'

    response = await client.post(
        f"{AUTH}/login", content=stream(), headers={"Content-Type": "application/json"}
    )
    body = _assert_problem(response, 413)
    assert body["code"] == "payload_too_large"


async def test_small_chunked_body_still_reaches_the_handler(client: httpx.AsyncClient) -> None:
    async def stream() -> AsyncIterator[bytes]:
        yield b'{"email":"nobody@example.org",'
        yield b'"password":"Yanlis-Parola-2026"}'

    response = await client.post(
        f"{AUTH}/login", content=stream(), headers={"Content-Type": "application/json"}
    )
    body = _assert_problem(response, 401)
    assert body["code"] == "invalid_credentials"


@pytest.mark.parametrize(
    "extra",
    [
        {"role": "moderator"},
        {"status": "active"},
        {"token_version": 0},
        {"id": "01890a5d-ac96-774b-bcce-b302099a8057"},
        {"follower_count": 1000},
        {"specialties": ["flower"]},
    ],
    ids=lambda extra: next(iter(extra)),
)
async def test_registration_refuses_server_decided_fields(
    client: httpx.AsyncClient, extra: dict[str, Any]
) -> None:
    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": unique_email(),
            "password": DEFAULT_PASSWORD,
            "username": unique_username(),
            **extra,
        },
    )
    body = _assert_problem(response, 422)
    assert body["code"] == "request_validation_failed"
