"""The generated OpenAPI document describes the post endpoints as they behave (contract 16.1
and 16.2): the idempotent 200 of ``POST /posts`` carries its body schema, and the post request
fields publish the rules the server enforces."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from app.core.config import Settings, SocialSettings
from app.main import create_app
from app.modules.social.schemas import MAX_POST_PHOTOS

API = "/api/v1"


@pytest.fixture(scope="module")
def document(settings: Settings) -> dict[str, Any]:
    app: FastAPI = create_app(settings)
    return app.openapi()


def _ref(schema: dict[str, Any]) -> str:
    ref: str = schema["$ref"]
    return ref.rsplit("/", 1)[-1]


def _property(document: dict[str, Any], component: str, field: str) -> dict[str, Any]:
    schema: dict[str, Any] = document["components"]["schemas"][component]["properties"][field]
    return schema


def test_the_idempotent_resubmit_of_a_photo_post_documents_its_body(
    document: dict[str, Any],
) -> None:
    responses = document["paths"][f"{API}/posts"]["post"]["responses"]

    for code in ("200", "201"):
        content = responses[code]["content"]["application/json"]["schema"]
        assert _ref(content) == "PostCardOut", code


def test_every_successful_answer_with_a_body_has_a_schema(document: dict[str, Any]) -> None:
    missing = [
        f"{method.upper()} {path} {code}"
        for path, operations in document["paths"].items()
        for method, operation in operations.items()
        for code, response in operation.get("responses", {}).items()
        if code.startswith("2") and code != "204" and "content" not in response
    ]

    assert missing == []


def _visibility_values(schema: dict[str, Any]) -> set[str]:
    branches = schema.get("anyOf", [schema])
    return {value for branch in branches for value in branch.get("enum", ())}


@pytest.mark.parametrize("component", ["PostCreate", "PostUpdate"])
def test_post_visibility_offers_public_and_followers_only(
    document: dict[str, Any], component: str
) -> None:
    schema = _property(document, component, "visibility")

    assert _visibility_values(schema) == {"public", "followers"}
    assert "$ref" not in str(schema)


def test_post_photos_publish_their_effective_bounds(document: dict[str, Any]) -> None:
    schema = _property(document, "PostCreate", "media_ids")

    assert schema["maxItems"] == MAX_POST_PHOTOS
    assert schema["uniqueItems"] is True
    # The setting's default equals the schema constant (settings may only tighten it).
    assert SocialSettings().max_post_photos == MAX_POST_PHOTOS
