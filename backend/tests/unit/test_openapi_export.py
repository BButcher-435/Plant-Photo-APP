"""``docs/openapi.json`` is the generated OpenAPI document (contract 16.10).

Clients are generated from the committed export, so it must equal what
:func:`app.api.openapi.build_openapi` produces for the current code. After a
change of a route, a schema or the document builder run ``make openapi``
(``python scripts/docs_tool.py openapi`` from ``backend/``) and commit the
file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import Settings
from scripts.docs_tool import OPENAPI_DOCUMENT, DefaultSettings, render_openapi_document

EXPORT = Path(__file__).resolve().parents[3] / OPENAPI_DOCUMENT


def test_the_committed_openapi_export_equals_the_generated_document() -> None:
    if not EXPORT.is_file():
        pytest.skip(f"{OPENAPI_DOCUMENT} is not part of this checkout (container run)")

    generated = render_openapi_document()

    assert EXPORT.read_text(encoding="utf-8") == generated, (
        f"{OPENAPI_DOCUMENT} is out of date: run `make openapi`"
    )


def test_the_export_ignores_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CIRCUIF_PUBLIC_BASE_URL", "https://api.example.test")

    document = json.loads(render_openapi_document())

    assert document["servers"] == [
        {"url": str(Settings.model_fields["public_base_url"].default).rstrip("/")}
    ]
    assert str(DefaultSettings().public_base_url) != "https://api.example.test/"
