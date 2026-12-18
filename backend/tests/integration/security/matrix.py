"""The operations of the API's OpenAPI document as cases of the authorization matrix.

The matrix is built from the document the application builds
(``app.openapi()``), which equals the committed ``docs/openapi.json``
(``tests/unit/test_openapi_export.py``), so every operation a client can call
is covered and a new operation joins the matrix without a test change.

:func:`operations` lists them with the authentication the document declares
(``security``: required, optional or none); :meth:`Operation.url` fills the
path parameters; :func:`call` sends a request with a JSON body where the
operation has one (``{}`` by default: authentication and permission
dependencies answer before the body is validated).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx
from fastapi import FastAPI

from app.api.openapi import BEARER_SCHEME, Authentication
from app.core.errors import PROBLEM_CONTENT_TYPE

# backend/tests/integration/security/matrix.py -> repository root
COMMITTED_DOCUMENT: Final = Path(__file__).resolve().parents[4] / "docs" / "openapi.json"
HTTP_METHODS: Final = ("get", "post", "put", "patch", "delete")
_PARAMETER = re.compile(r"\{([a-z_]+)\}")


@dataclass(frozen=True, slots=True)
class Operation:
    """One operation of the document."""

    method: str
    path: str
    authentication: Authentication
    has_body: bool

    @property
    def label(self) -> str:
        return f"{self.method.upper()} {self.path}"

    @property
    def parameters(self) -> tuple[str, ...]:
        return tuple(_PARAMETER.findall(self.path))

    def url(self, values: Mapping[str, object] | None = None) -> str:
        """The path with every parameter filled from ``values`` (a random UUID or
        slug for the ones not given)."""
        given = values or {}

        def fill(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in given:
                return str(given[name])
            return f"no-such-{uuid.uuid4().hex[:8]}" if name == "slug" else str(uuid.uuid4())

        return _PARAMETER.sub(fill, self.path)


def _authentication(operation: Mapping[str, Any]) -> Authentication:
    security = operation.get("security")
    if not security:
        return Authentication.NONE
    if security == [{BEARER_SCHEME: []}]:
        return Authentication.REQUIRED
    if security == [{}, {BEARER_SCHEME: []}]:
        return Authentication.OPTIONAL
    msg = f"unexpected security requirement {security!r}"
    raise AssertionError(msg)


def operations(document: Mapping[str, Any]) -> list[Operation]:
    """Every operation of ``document`` in document order."""
    found: list[Operation] = []
    for path, item in document["paths"].items():
        for method in HTTP_METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            found.append(
                Operation(
                    method=method,
                    path=path,
                    authentication=_authentication(operation),
                    has_body="requestBody" in operation,
                )
            )
    return found


def app_operations(app: FastAPI) -> list[Operation]:
    """The operations of the application's document; equal to the committed export
    when the checkout has one (a container run has no ``docs/``)."""
    found = operations(app.openapi())
    if COMMITTED_DOCUMENT.is_file():
        committed = operations(json.loads(COMMITTED_DOCUMENT.read_text(encoding="utf-8")))
        assert {item.label for item in committed} == {item.label for item in found}
    return found


async def call(
    client: httpx.AsyncClient,
    operation: Operation,
    *,
    headers: Mapping[str, str] | None = None,
    values: Mapping[str, object] | None = None,
    body: Any = None,
    params: Mapping[str, str] | None = None,
) -> httpx.Response:
    """Send ``operation`` (``{}`` as the body of an operation that takes one)."""
    payload = body if body is not None else ({} if operation.has_body else None)
    return await client.request(
        operation.method.upper(),
        operation.url(values),
        headers=dict(headers or {}),
        json=payload,
        params=params,
    )


def problem_mismatch(response: httpx.Response, status: int, code: str) -> str | None:
    """Why ``response`` is not the problem document ``status``/``code``; ``None`` if it is."""
    if response.status_code != status:
        return f"status {response.status_code} instead of {status}: {response.text[:200]}"
    if response.headers.get("content-type") != PROBLEM_CONTENT_TYPE:
        return f"content type {response.headers.get('content-type')!r}"
    body = response.json()
    if body.get("status") != status or body.get("code") != code:
        return f"problem {body.get('status')}/{body.get('code')} instead of {status}/{code}"
    return None


def report(failures: Iterable[str]) -> None:
    """Fail with every collected mismatch at once (one line each)."""
    lines = sorted(failures)
    assert not lines, f"{len(lines)} operation(s) failed:\n" + "\n".join(lines)
