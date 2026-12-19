"""The OpenAPI document of the real API (contract 16.1; decision D85).

:func:`build_openapi` generates FastAPI's document and makes it describe what
the API actually does, so a client generated from ``openapi.json`` behaves
like the production API (nothing is patched in by hand):

* **Errors.** Every error answer is a problem document
  (``application/problem+json``, :class:`~app.core.errors.ProblemOut`,
  component ``Problem``). Every operation's ``422`` response and a
  ``default`` response describe it; FastAPI's ``HTTPValidationError`` and
  ``ValidationError`` components (a shape the API never sends) are removed.
* **Authentication.** One scheme, ``bearer`` (HTTP bearer, JWT access
  tokens). An operation is classified from its dependency tree (route and
  router dependencies, recursively): one that depends on the required
  principal (``get_current_principal``, directly or through
  ``require_permission``) gets ``security: [{"bearer": []}]``; one that
  depends only on the optional principal (``get_optional_principal``: no
  ``Authorization`` header means anonymous, a present but invalid token is
  still 401) gets ``[{}, {"bearer": []}]``; any other gets no ``security``.
* **Servers.** ``[{"url": settings.public_base_url}]``.

Component names are unique (no FastAPI module-qualified names): every
response and request model has a distinct class name.

``app.main.create_app`` installs it as ``app.openapi``; the document is
built once per application and cached on ``app.openapi_schema``, like
FastAPI's own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from enum import StrEnum
from typing import Any, Final

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute

from app.core.config import Settings
from app.core.errors import PROBLEM_CONTENT_TYPE, ProblemOut
from app.modules.auth.dependencies import get_current_principal, get_optional_principal

__all__ = [
    "BEARER_SCHEME",
    "PROBLEM_COMPONENT",
    "Authentication",
    "build_openapi",
    "dependency_calls",
    "operation_authentication",
    "server_url",
]

PROBLEM_COMPONENT: Final = "Problem"
BEARER_SCHEME: Final = "bearer"
# FastAPI's validation error components: the API answers 422 with a problem document.
FASTAPI_VALIDATION_COMPONENTS: Final = ("HTTPValidationError", "ValidationError")
HTTP_METHODS: Final = frozenset({"get", "put", "post", "delete", "options", "head", "patch"})
_SCHEMA_REF_TEMPLATE: Final = "#/components/schemas/{model}"
_PROBLEM_DESCRIPTION: Final = (
    "A problem document (RFC 9457): branch on its stable code; 429 and 503 carry Retry-After."
)


class Authentication(StrEnum):
    """What an operation needs from the caller."""

    NONE = "none"
    OPTIONAL = "optional"
    REQUIRED = "required"


def dependency_calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    """Every callable of ``dependant``'s dependency tree (depth first)."""
    for dependency in dependant.dependencies:
        if dependency.call is not None:
            yield dependency.call
        yield from dependency_calls(dependency)


def operation_authentication(dependant: Dependant) -> Authentication:
    """The authentication an operation's dependency tree asks for (module docstring)."""
    calls = set(dependency_calls(dependant))
    if get_current_principal in calls:
        return Authentication.REQUIRED
    if get_optional_principal in calls:
        return Authentication.OPTIONAL
    return Authentication.NONE


def _security(authentication: Authentication) -> list[dict[str, list[str]]] | None:
    if authentication is Authentication.REQUIRED:
        return [{BEARER_SCHEME: []}]
    if authentication is Authentication.OPTIONAL:
        return [{}, {BEARER_SCHEME: []}]
    return None


def server_url(settings: Settings) -> str:
    """``settings.public_base_url`` without a trailing slash (paths start with one)."""
    return str(settings.public_base_url).rstrip("/")


def _operations(document: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for path_item in document.get("paths", {}).values():
        for method, operation in path_item.items():
            if method in HTTP_METHODS:
                yield operation


def _describe_problems(document: dict[str, Any]) -> None:
    schemas: dict[str, Any] = document.setdefault("components", {}).setdefault("schemas", {})
    for name in FASTAPI_VALIDATION_COMPONENTS:
        schemas.pop(name, None)
    problem = ProblemOut.model_json_schema(ref_template=_SCHEMA_REF_TEMPLATE)
    for name, definition in {**problem.pop("$defs", {}), PROBLEM_COMPONENT: problem}.items():
        if name in schemas and schemas[name] != definition:
            msg = f"the OpenAPI component {name!r} is defined twice"
            raise RuntimeError(msg)
        schemas[name] = definition
    reference = {"$ref": _SCHEMA_REF_TEMPLATE.format(model=PROBLEM_COMPONENT)}
    content = {PROBLEM_CONTENT_TYPE: {"schema": reference}}
    for operation in _operations(document):
        responses: dict[str, Any] = operation.setdefault("responses", {})
        if "422" in responses:
            responses["422"] = {"description": "Validation failed", "content": content}
        responses["default"] = {"description": _PROBLEM_DESCRIPTION, "content": content}


def _describe_security(document: dict[str, Any], routes: Sequence[BaseRoute]) -> None:
    components: dict[str, Any] = document.setdefault("components", {})
    components["securitySchemes"] = {
        BEARER_SCHEME: {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access token from /auth/login, /auth/register or /auth/refresh.",
        }
    }
    paths: Mapping[str, Mapping[str, Any]] = document.get("paths", {})
    for context in iter_route_contexts(routes):
        if not isinstance(context.original_route, APIRoute) or not context.include_in_schema:
            continue
        security = _security(operation_authentication(context.dependant))
        for method in context.methods or ():
            operation = paths.get(context.path_format or "", {}).get(method.lower())
            if operation is None:
                continue
            if security is None:
                operation.pop("security", None)
            else:
                operation["security"] = security


def build_openapi(app: FastAPI) -> dict[str, Any]:
    """The application's OpenAPI document (module docstring), built once and cached."""
    if app.openapi_schema:
        return app.openapi_schema
    settings: Settings = app.state.settings
    document = get_openapi(
        title=app.title,
        version=app.version,
        openapi_version=app.openapi_version,
        summary=app.summary,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
        servers=[{"url": server_url(settings)}],
        separate_input_output_schemas=app.separate_input_output_schemas,
    )
    _describe_problems(document)
    _describe_security(document, app.routes)
    app.openapi_schema = document
    return document
