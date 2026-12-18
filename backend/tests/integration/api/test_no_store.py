"""``Cache-Control: no-store`` on every answer under the private prefixes (contract section 2).

Responses under ``/account``, ``/settings``, ``/me``, ``/messages``,
``/admin``, ``/support`` and ``/auth/reactivate`` hold one user's or a
moderator's data: no answer of them, successful or a problem document, may
be kept by a browser or a proxy. The sweeps call every route under these
prefixes without a token and, for the moderator routes, with a plain user's
token, so a router added later without a no-store route class fails here.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from typing import Final

import httpx
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import UserRole
from tests.factories.auth import auth_headers, create_user

API: Final = "/api/v1"
PRIVATE_PREFIXES: Final = (
    "/account",
    "/settings",
    "/me",
    "/messages",
    "/admin",
    "/support",
    "/auth/reactivate",
)
# Credentials travel in the body: no token is needed, an empty body is a 422.
REACTIVATE: Final = f"{API}/auth/reactivate"
_PATH_PARAMETER = re.compile(r"\{[^}]+\}")


def _private_operations(app: FastAPI, prefix: str) -> Iterator[tuple[str, str]]:
    """``(method, concrete path)`` of every HTTP route under ``API + prefix``."""
    root = f"{API}{prefix}"
    for context in iter_route_contexts(app.routes):
        path = context.path_format or ""
        if not isinstance(context.original_route, APIRoute):
            continue
        if path != root and not path.startswith(f"{root}/"):
            continue
        concrete = _PATH_PARAMETER.sub(lambda _match: str(uuid.uuid4()), path)
        for method in sorted(context.methods or ()):
            yield method, concrete


async def _call(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    body = None if method in {"GET", "DELETE"} else {}
    return await client.request(method, path, json=body, headers=headers)


def _no_store(response: httpx.Response) -> bool:
    directives = response.headers.get("cache-control", "").split(",")
    return "no-store" in {directive.strip() for directive in directives}


def _problems(responses: list[tuple[str, str, httpx.Response]], expected: int) -> list[str]:
    return [
        f"{method} {path}: {response.status_code} {response.headers.get('cache-control')!r}"
        for method, path, response in responses
        if response.status_code != expected or not _no_store(response)
    ]


async def test_every_private_route_refuses_an_anonymous_caller_with_no_store(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    refused: list[tuple[str, str, httpx.Response]] = []
    invalid: list[tuple[str, str, httpx.Response]] = []
    for prefix in PRIVATE_PREFIXES:
        for method, path in _private_operations(app, prefix):
            answers = invalid if path == REACTIVATE else refused
            answers.append((method, path, await _call(client, method, path)))

    assert len(refused) > 50
    assert _problems(refused, 401) == []
    assert [path for _, path, _ in invalid] == [REACTIVATE]
    assert _problems(invalid, 422) == []


async def test_every_admin_route_refuses_a_plain_user_with_no_store(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    headers = auth_headers(api_settings, user)

    responses = [
        (method, path, await _call(client, method, path, headers))
        for method, path in _private_operations(app, "/admin")
    ]

    assert len(responses) > 30
    assert _problems(responses, 403) == []


async def test_moderator_reads_and_unknown_ids_answer_with_no_store(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    moderator = await create_user(session, settings=api_settings.security, role=UserRole.MODERATOR)
    headers = auth_headers(api_settings, moderator)
    lists = [
        "/admin/contests",
        "/admin/announcements",
        "/admin/events",
        "/admin/badges",
        "/admin/reports",
        "/admin/support/tickets",
    ]
    unknown = [
        f"/admin/contests/{uuid.uuid4()}",
        f"/admin/events/{uuid.uuid4()}",
        f"/admin/reports/{uuid.uuid4()}",
        f"/admin/support/tickets/{uuid.uuid4()}",
    ]

    found = [("GET", path, await client.get(f"{API}{path}", headers=headers)) for path in lists]
    missing = [("GET", path, await client.get(f"{API}{path}", headers=headers)) for path in unknown]
    invalid = [
        (
            "PATCH",
            "/admin/badges/{id}",
            await client.patch(
                f"{API}/admin/badges/{uuid.uuid4()}", json={"sort_order": "x"}, headers=headers
            ),
        )
    ]

    assert _problems(found, 200) == []
    assert _problems(missing, 404) == []
    assert _problems(invalid, 422) == []
