"""Fixtures of the client API addition unit tests: the generated OpenAPI document."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from app.core.config import Settings
from app.main import create_app


@pytest.fixture(scope="module")
def openapi_app(settings: Settings) -> FastAPI:
    """An application (never started: generating the document needs no service)."""
    return create_app(settings)


@pytest.fixture(scope="module")
def document(openapi_app: FastAPI) -> dict[str, Any]:
    return openapi_app.openapi()
