"""The OpenAPI document describes the real API (contract 16.1).

Errors are problem documents, authentication is classified from each
operation's dependency tree, the server is ``settings.public_base_url``,
component names are unique and the list tabs say what they mean.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any, Final

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import AnyHttpUrl

from app.api.openapi import (
    BEARER_SCHEME,
    PROBLEM_COMPONENT,
    Authentication,
    build_openapi,
    operation_authentication,
    server_url,
)
from app.core.config import Settings
from app.core.errors import PROBLEM_CONTENT_TYPE, ProblemOut
from app.main import create_app

API: Final = "/api/v1"
HTTP_METHODS: Final = frozenset({"get", "put", "post", "delete", "patch", "head", "options"})
PROBLEM_REF: Final = {"$ref": f"#/components/schemas/{PROBLEM_COMPONENT}"}
OPTIONAL: Final = [{}, {BEARER_SCHEME: []}]
REQUIRED: Final = [{BEARER_SCHEME: []}]


def _operations(document: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if method in HTTP_METHODS:
                yield path, method, operation


# --- Errors -------------------------------------------------------------------------------------


def test_no_operation_references_fastapis_validation_error(document: dict[str, Any]) -> None:
    text = json.dumps(document)

    assert "HTTPValidationError" not in text
    assert "#/components/schemas/ValidationError" not in text
    assert "HTTPValidationError" not in document["components"]["schemas"]
    assert "ValidationError" not in document["components"]["schemas"]


def test_every_error_answer_is_a_problem_document(document: dict[str, Any]) -> None:
    validated = 0
    for path, method, operation in _operations(document):
        responses = operation["responses"]
        default = responses["default"]["content"]
        assert default == {PROBLEM_CONTENT_TYPE: {"schema": PROBLEM_REF}}, (path, method)
        if "422" in responses:
            validated += 1
            assert responses["422"]["content"] == {PROBLEM_CONTENT_TYPE: {"schema": PROBLEM_REF}}
    assert validated > 50


def test_the_problem_component_lists_every_member_the_handlers_emit(
    document: dict[str, Any],
) -> None:
    problem = document["components"]["schemas"][PROBLEM_COMPONENT]

    assert set(problem["properties"]) == set(ProblemOut.model_fields)
    assert set(problem["required"]) == {"type", "title", "status", "instance", "code"}
    assert set(problem["properties"]) >= {
        "errors",
        "retry_after",
        "issues",
        "max_bytes",
        "rule",
        "finding_code",
        "request_id",
        "detail",
    }
    # Members the handlers leave out are optional, never null.
    for name in ("detail", "retry_after", "rule", "finding_code"):
        assert problem["properties"][name].get("type") in {"string", "integer"}
        assert "anyOf" not in problem["properties"][name]
    assert "ProblemFieldError" in document["components"]["schemas"]


# --- Authentication -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "method", "expected"),
    [
        ("/observations/{observation_id}", "get", OPTIONAL),
        ("/map/observations", "get", OPTIONAL),
        ("/map/heatmap", "get", OPTIONAL),
        ("/feed/explore", "get", OPTIONAL),
        ("/contests/{slug}", "get", OPTIONAL),
        ("/contests/{slug}/leaderboard", "get", OPTIONAL),
        ("/events/{slug}", "get", OPTIONAL),
        ("/users/{user_id}/journal", "get", OPTIONAL),
        ("/users/{user_id}/badges", "get", OPTIONAL),
        ("/users/{user_id}", "get", OPTIONAL),
        ("/posts/{post_id}", "get", OPTIONAL),
        ("/species/{species_id}/observations", "get", OPTIONAL),
        ("/announcements/{announcement_id}", "get", OPTIONAL),
        ("/feed", "get", REQUIRED),
        ("/notifications", "get", REQUIRED),
        ("/messages/conversations", "get", REQUIRED),
        ("/messages/conversations", "post", REQUIRED),
        ("/admin/contests", "get", REQUIRED),
        ("/auth/login", "post", None),
        ("/announcements", "get", None),
    ],
)
def test_operations_declare_the_authentication_they_accept(
    document: dict[str, Any], path: str, method: str, expected: list[dict[str, Any]] | None
) -> None:
    operation = document["paths"][f"{API}{path}"][method]

    assert operation.get("security") == expected


def test_health_probes_need_no_token(document: dict[str, Any]) -> None:
    assert "security" not in document["paths"]["/health/live"]["get"]


def test_one_bearer_scheme_is_declared(document: dict[str, Any]) -> None:
    assert document["components"]["securitySchemes"] == {
        BEARER_SCHEME: {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "Access token from /auth/login, /auth/register or /auth/refresh.",
        }
    }
    schemes = {
        name
        for _, _, operation in _operations(document)
        for requirement in operation.get("security", [])
        for name in requirement
    }
    assert schemes == {BEARER_SCHEME}


def test_every_operation_with_a_principal_dependency_declares_security(
    openapi_app: FastAPI, document: dict[str, Any]
) -> None:
    checked = 0
    for context in iter_route_contexts(openapi_app.routes):
        if not isinstance(context.original_route, APIRoute) or not context.include_in_schema:
            continue
        authentication = operation_authentication(context.dependant)
        for method in context.methods or ():
            operation = document["paths"][context.path_format][method.lower()]
            if authentication is Authentication.NONE:
                assert "security" not in operation, (context.path_format, method)
            else:
                checked += 1
                assert operation["security"] in (OPTIONAL, REQUIRED), (context.path_format, method)
                assert (operation["security"] == REQUIRED) is (
                    authentication is Authentication.REQUIRED
                )
    assert checked > 100


# --- Servers, names, caching --------------------------------------------------------------------


def test_the_server_is_the_public_base_url(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"public_base_url": AnyHttpUrl("https://api.circuif.example/")}
    )

    document = create_app(configured).openapi()

    assert document["servers"] == [{"url": "https://api.circuif.example"}]
    assert server_url(settings) == "http://localhost:8000"


def test_component_names_are_unique_and_never_module_qualified(
    document: dict[str, Any],
) -> None:
    names = list(document["components"]["schemas"])

    assert len(names) == len(set(names))
    mangled = [name for name in names if "__" in name or name.startswith("app_")]
    assert mangled == []
    titles = [
        schema.get("title", "")
        for schema in document["components"]["schemas"].values()
        if isinstance(schema, dict)
    ]
    assert not [title for title in titles if "__" in title]
    assert {"AwardContestOut", "PublicUserOut", "Problem", "ContestPageOut"} <= set(names)
    assert "ContestBriefOut" in names


def test_the_renamed_and_retyped_components_keep_their_json(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]

    award = schemas["AwardContestOut"]["properties"]
    assert set(award) == {"id", "slug", "title", "status", "finalized_at"}
    assert award["status"] == {"$ref": "#/components/schemas/ContestStatus"}
    prize = schemas["PrizeBadgeOut"]["properties"]
    assert prize["tier"] == {"$ref": "#/components/schemas/BadgeTier"}


def test_the_document_is_built_once_per_application(settings: Settings) -> None:
    application = create_app(settings)

    first = application.openapi()

    assert application.openapi() is first
    assert build_openapi(application) is first


# --- Parameters and texts -----------------------------------------------------------------------


def _parameter(document: dict[str, Any], path: str, name: str) -> dict[str, Any]:
    parameters = document["paths"][f"{API}{path}"]["get"]["parameters"]
    (parameter,) = [item for item in parameters if item["name"] == name]
    return dict(parameter)


def test_list_tabs_state_what_they_mean(document: dict[str, Any]) -> None:
    contests = _parameter(document, "/contests", "status")
    events = _parameter(document, "/events", "when")

    assert contests["schema"]["enum"] == ["active", "upcoming", "past"]
    assert "not a status" in contests["description"]
    assert "scheduled" in contests["description"]
    assert "finished and archived" in contests["description"]
    assert events["schema"]["enum"] == ["upcoming", "past"]
    assert "completed" in events["description"]


def test_month_parameters_say_which_month_they_mean(document: dict[str, Any]) -> None:
    heatmap = _parameter(document, "/map/heatmap", "month")
    discoverable = _parameter(document, "/map/discoverable", "month")

    assert "UTC month of observed_at" in heatmap["description"]
    assert "Europe/Istanbul" in discoverable["description"]


def test_the_heatmap_sensitivity_filter_is_documented(document: dict[str, Any]) -> None:
    sensitivity = _parameter(document, "/map/heatmap", "sensitivity")

    assert sensitivity["schema"]["enum"] == ["all", "sensitive", "non_sensitive"]
    assert sensitivity["schema"]["default"] == "all"


def test_announcement_bodies_are_documented_as_plain_text(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]

    for name in ("AnnouncementOut", "AdminAnnouncementOut", "AnnouncementCreateIn"):
        assert "Plain text" in schemas[name]["properties"]["body"]["description"], name


def test_map_points_document_their_location_fields(document: dict[str, Any]) -> None:
    point = document["components"]["schemas"]["MapPointOut"]["properties"]

    assert point["location_visibility"]["enum"] == ["exact", "generalized"]
    assert {"type": "null"} in point["cell"]["anyOf"]
