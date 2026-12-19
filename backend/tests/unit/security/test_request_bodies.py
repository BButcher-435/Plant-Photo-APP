"""Mass assignment: no request body of any operation accepts unknown fields.

A field the schema does not declare (``role``, ``status``, ``user_id``,
counters) is refused with 422 instead of being ignored, so a client can
never believe it set one and a later schema change cannot start honouring
one by accident. Checked on the OpenAPI document of the real application:
a body model with ``extra="forbid"`` is an object schema with
``additionalProperties: false``.
"""

from __future__ import annotations

from typing import Any

from app.main import create_app

_REF_PREFIX = "#/components/schemas/"


def _object_schemas(schema: dict[str, Any], components: dict[str, Any]) -> list[str]:
    """Names of the component object schemas a request body may be."""
    ref = schema.get("$ref")
    if ref is not None:
        return [ref.removeprefix(_REF_PREFIX)]
    names: list[str] = []
    for key in ("anyOf", "oneOf", "allOf"):
        for option in schema.get(key, []):
            names.extend(_object_schemas(option, components))
    return names


def test_every_request_body_forbids_unknown_fields() -> None:
    document = create_app().openapi()
    components = document["components"]["schemas"]
    checked: list[str] = []
    lenient: list[str] = []
    for path, item in document["paths"].items():
        for method, operation in item.items():
            content = operation.get("requestBody", {}).get("content", {})
            for media in content.values():
                for name in _object_schemas(media["schema"], components):
                    label = f"{method.upper()} {path}: {name}"
                    checked.append(label)
                    if components[name].get("additionalProperties") is not False:
                        lenient.append(label)
    assert len(checked) > 40, checked
    assert not lenient, lenient
