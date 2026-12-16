"""No API response can carry a raw location, altitude or EXIF (FOG-6, KVKK).

Generic over every route mounted under ``settings.api_prefix``, so routes
added later are covered automatically (health probes are outside the prefix
and exempt). For each route:

* its response model must be a :class:`app.core.schemas.PublicSchema`
  subclass, checked member by member through unions, containers and generic
  pages (``CursorPage[T]``); a route without a response model may only answer
  without a body (e.g. 204);
* the OpenAPI schema of every 2xx response, with every ``$ref`` reachable
  from it, must not contain a property *named* ``raw_location``,
  ``altitude_m`` or ``exif`` (``public_altitude_m`` is fine).

Request bodies are exempt: the observation create body legitimately carries
``altitude_m``. The checkers are tested against deliberately broken apps.
"""

from __future__ import annotations

import types
import typing
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from fastapi import APIRouter, FastAPI, Response
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from fastapi.utils import is_body_allowed_for_status_code
from pydantic import BaseModel

from app.core.config import Settings
from app.core.orm import SENSITIVE_COLUMN_NAMES
from app.core.pagination import CursorPage
from app.core.schemas import PublicSchema, RequestSchema
from app.main import create_app

_CONTAINERS = (list, tuple, set, frozenset, Sequence)
_SCHEMA_CHILD_KEYS = ("items", "additionalProperties", "not", "contains", "propertyNames")
_SCHEMA_LIST_KEYS = ("anyOf", "oneOf", "allOf", "prefixItems")


def _api_routes(app: FastAPI, prefix: str) -> Iterator[RouteContext]:
    """Every API route under ``prefix``, including those of included routers.

    FastAPI includes routers lazily, so ``app.routes`` holds the included
    routers, not their routes; ``iter_route_contexts`` resolves them with
    their effective path and response model.
    """
    for context in iter_route_contexts(app.routes):
        path = context.path or ""
        if isinstance(context.original_route, APIRoute) and path.startswith(
            f"{prefix.rstrip('/')}/"
        ):
            yield context


def _model_members(annotation: Any) -> Iterator[Any]:
    """The leaf types of a response annotation (unions, containers, Annotated, pages)."""
    origin = typing.get_origin(annotation)
    if origin is typing.Annotated:
        yield from _model_members(typing.get_args(annotation)[0])
    elif origin in (typing.Union, types.UnionType):
        for member in typing.get_args(annotation):
            yield from _model_members(member)
    elif origin is not None and isinstance(origin, type) and issubclass(origin, _CONTAINERS):
        for member in typing.get_args(annotation):
            if member is not Ellipsis:
                yield from _model_members(member)
    else:
        yield annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            # Parametrised generic models (CursorPage[ObservationOut]).
            for member in annotation.__pydantic_generic_metadata__["args"]:
                yield from _model_members(member)


def response_model_violations(app: FastAPI, prefix: str) -> list[str]:
    problems: list[str] = []
    for route in _api_routes(app, prefix):
        where = f"{sorted(route.methods or ())} {route.path}"
        if route.response_model is None:
            if is_body_allowed_for_status_code(route.status_code):
                problems.append(f"{where}: no response model for a response with a body")
            continue
        for member in _model_members(route.response_model):
            if member is type(None):
                continue
            if not (isinstance(member, type) and issubclass(member, PublicSchema)):
                problems.append(f"{where}: {member!r} is not a PublicSchema")
    return problems


def _resolve(document: Mapping[str, Any], reference: str) -> Mapping[str, Any]:
    node: Any = document
    for part in reference.removeprefix("#/").split("/"):
        node = node[part]
    return typing.cast(Mapping[str, Any], node)


def _sensitive_properties(
    document: Mapping[str, Any], schema: Any, path: str, seen: set[str]
) -> Iterator[str]:
    if isinstance(schema, list):
        for index, item in enumerate(schema):
            yield from _sensitive_properties(document, item, f"{path}[{index}]", seen)
        return
    if not isinstance(schema, Mapping):
        return
    reference = schema.get("$ref")
    if isinstance(reference, str) and reference not in seen:
        seen.add(reference)
        yield from _sensitive_properties(document, _resolve(document, reference), reference, seen)
    for name, child in schema.get("properties", {}).items():
        if name in SENSITIVE_COLUMN_NAMES:
            yield f"{path}.properties.{name}"
        yield from _sensitive_properties(document, child, f"{path}.{name}", seen)
    for key in (*_SCHEMA_CHILD_KEYS, *_SCHEMA_LIST_KEYS):
        if key in schema:
            yield from _sensitive_properties(document, schema[key], f"{path}.{key}", seen)
    for name, child in schema.get("$defs", {}).items():
        yield from _sensitive_properties(document, child, f"{path}.$defs.{name}", seen)


def openapi_violations(app: FastAPI, prefix: str) -> list[str]:
    document = app.openapi()
    problems: list[str] = []
    for path, operations in document.get("paths", {}).items():
        if not path.startswith(f"{prefix.rstrip('/')}/"):
            continue
        for method, operation in operations.items():
            for status, response in operation.get("responses", {}).items():
                if not str(status).startswith("2"):
                    continue
                for media_type, content in response.get("content", {}).items():
                    where = f"{method.upper()} {path} {status} {media_type}"
                    problems.extend(
                        f"{where}: {found}"
                        for found in _sensitive_properties(
                            document, content.get("schema", {}), "schema", set()
                        )
                    )
    return problems


# --- The application -------------------------------------------------------------------


def test_no_api_route_can_reveal_raw_location_data(settings: Settings) -> None:
    app = create_app(settings)

    assert response_model_violations(app, settings.api_prefix) == []
    assert openapi_violations(app, settings.api_prefix) == []


# --- The checkers ----------------------------------------------------------------------


class _Exif(BaseModel):
    exif: dict[str, str]


class _LeakyPlain(BaseModel):
    altitude_m: float | None
    camera: _Exif


class _PlainItem(BaseModel):
    name: str


class _Location(PublicSchema):
    latitude: float | None
    public_altitude_m: float | None


class _CreateBody(RequestSchema):
    latitude: float
    longitude: float
    altitude_m: float | None = None


def _app(router: APIRouter, prefix: str = "/api/v1") -> FastAPI:
    """Mounted like the real modules: module router -> versioned router -> app."""
    versioned = APIRouter()
    versioned.include_router(router)
    app = FastAPI()
    app.include_router(versioned, prefix=prefix)
    return app


def test_plain_models_and_nested_sensitive_properties_are_reported() -> None:
    router = APIRouter()

    @router.get("/leaky", response_model=_LeakyPlain)
    async def leaky() -> _LeakyPlain:
        return _LeakyPlain(altitude_m=None, camera=_Exif(exif={}))

    app = _app(router)

    assert response_model_violations(app, "/api/v1") == [
        f"['GET'] /api/v1/leaky: {_LeakyPlain!r} is not a PublicSchema"
    ]
    found = openapi_violations(app, "/api/v1")
    assert any(problem.endswith("properties.altitude_m") for problem in found)
    assert any("_Exif" in problem and problem.endswith("properties.exif") for problem in found)


def test_pages_and_unions_are_checked_member_by_member() -> None:
    router = APIRouter()

    @router.get("/page", response_model=CursorPage[_PlainItem])
    async def page() -> CursorPage[_PlainItem]:
        return CursorPage[_PlainItem](items=[])

    @router.get("/either", response_model=_Location | _PlainItem | None)
    async def either() -> _Location | None:
        return None

    @router.get("/many", response_model=list[_Location])
    async def many() -> list[_Location]:
        return []

    problems = response_model_violations(_app(router), "/api/v1")

    assert problems == [
        f"['GET'] /api/v1/page: {_PlainItem!r} is not a PublicSchema",
        f"['GET'] /api/v1/either: {_PlainItem!r} is not a PublicSchema",
    ]


def test_bodyless_routes_need_no_model_but_json_routes_do() -> None:
    router = APIRouter()

    @router.delete("/thing", status_code=204)
    async def delete_thing() -> Response:
        return Response(status_code=204)

    @router.get("/untyped")
    async def untyped() -> dict[str, Any]:
        return {"altitude_m": 1.0}

    problems = response_model_violations(_app(router), "/api/v1")

    assert len(problems) == 1
    assert problems[0].startswith("['GET'] /api/v1/untyped:")


def test_request_bodies_public_altitude_and_other_prefixes_are_exempt() -> None:
    router = APIRouter()

    @router.post("/observations", response_model=_Location, status_code=202)
    async def create(body: _CreateBody) -> _Location:
        return _Location(latitude=None, public_altitude_m=None)

    outside = APIRouter()

    @outside.get("/status", response_model=_LeakyPlain)
    async def status() -> _LeakyPlain:
        return _LeakyPlain(altitude_m=None, camera=_Exif(exif={}))

    app = _app(router)
    app.include_router(outside, prefix="/health")

    assert response_model_violations(app, "/api/v1") == []
    assert openapi_violations(app, "/api/v1") == []
    # The body's altitude_m is in the document, just not in a response.
    assert "altitude_m" in app.openapi()["components"]["schemas"]["_CreateBody"]["properties"]
