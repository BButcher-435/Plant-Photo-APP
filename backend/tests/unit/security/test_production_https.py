"""Staging and production refuse plain-http client-facing addresses.

Clients send bearer tokens to ``public_base_url``, upload originals (GPS
EXIF included) through presigned forms signed for the client storage
endpoint, load photos from ``storage.public_base_url`` and, in a browser,
send credentials to the CORS origins. ``Settings._reject_insecure_defaults``
refuses http for each of them outside development and test; the development
defaults (``.env.example``, ``docker-compose.yml``) stay plain http.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings

_STRONG_JWT_SECRET = "jwt-secret-for-tests-" + "a1b2c3d4" * 4
_STRONG_PEPPER = "refresh-pepper-for-tests-" + "e5f6a7b8" * 4
_REPOSITORY = Path(__file__).resolve().parents[4]


def _values(environment: str, **overrides: Any) -> dict[str, Any]:
    storage: dict[str, Any] = {
        "secret_key": "a-production-storage-secret",
        "endpoint_url": "http://rustfs.internal:9000",
        "presign_endpoint_url": "https://s3.circuif.example",
        "public_base_url": "https://cdn.circuif.example/circuif-public",
    }
    storage.update(overrides.pop("storage", {}))
    values: dict[str, Any] = {
        "environment": environment,
        "public_base_url": "https://api.circuif.example",
        "cors_origins": ["https://app.circuif.example"],
        "security": {"jwt_secret": _STRONG_JWT_SECRET, "refresh_token_pepper": _STRONG_PEPPER},
        "storage": storage,
    }
    values.update(overrides)
    return values


def _settings(**values: Any) -> Settings:
    # Never read a developer's .env file from inside the test-suite.
    return Settings(_env_file=None, **values)


_PRODUCTION_LIKE = pytest.mark.parametrize("environment", ["staging", "production"])

_PLAIN_HTTP: dict[str, tuple[dict[str, Any], str]] = {
    "public_base_url": ({"public_base_url": "http://api.circuif.example"}, "public_base_url"),
    "presign_endpoint_url": (
        {"storage": {"presign_endpoint_url": "http://s3.circuif.example"}},
        "storage.presign_endpoint_url",
    ),
    "endpoint_url_without_presign": (
        {"storage": {"presign_endpoint_url": None}},
        "storage.presign_endpoint_url (or storage.endpoint_url",
    ),
    "storage_public_base_url": (
        {"storage": {"public_base_url": "http://cdn.circuif.example/circuif-public"}},
        "storage.public_base_url",
    ),
    "cors_origin": (
        {"cors_origins": ["https://app.circuif.example", "http://app.circuif.example"]},
        "cors_origins must be https origins",
    ),
    "cors_origin_without_scheme": (
        {"cors_origins": ["app.circuif.example"]},
        "cors_origins must be https origins",
    ),
    "cors_custom_scheme": ({"cors_origins": ["capacitor://localhost"]}, "cors_origins"),
}


@_PRODUCTION_LIKE
def test_https_configuration_is_accepted(environment: str) -> None:
    settings = _settings(**_values(environment))

    assert settings.is_production_like
    assert settings.public_base_url.scheme == "https"


@_PRODUCTION_LIKE
@pytest.mark.parametrize("case", _PLAIN_HTTP.values(), ids=_PLAIN_HTTP.keys())
def test_plain_http_client_urls_are_refused(
    environment: str, case: tuple[dict[str, Any], str]
) -> None:
    overrides, problem = case

    with pytest.raises(ValidationError) as exc_info:
        _settings(**_values(environment, **overrides))

    message = str(exc_info.value)
    assert f"insecure configuration for {environment}" in message
    assert problem in message


@_PRODUCTION_LIKE
def test_every_plain_http_url_is_reported_at_once(environment: str) -> None:
    values = _values(
        environment,
        public_base_url="http://api.circuif.example",
        cors_origins=["http://app.circuif.example"],
        storage={
            "presign_endpoint_url": "http://s3.circuif.example",
            "public_base_url": "http://cdn.circuif.example",
        },
    )

    with pytest.raises(ValidationError) as exc_info:
        _settings(**values)

    message = str(exc_info.value)
    for problem in (
        "public_base_url must be an https URL",
        "storage.presign_endpoint_url",
        "storage.public_base_url must be an https URL",
        "cors_origins must be https origins",
    ):
        assert problem in message


@_PRODUCTION_LIKE
def test_scheme_is_case_insensitive_and_unset_storage_urls_are_allowed(environment: str) -> None:
    # No client endpoint and no public base URL: boto3 and public_url() fall
    # back to the provider's https addresses.
    values = _values(
        environment,
        storage={
            "endpoint_url": None,
            "presign_endpoint_url": None,
            "public_base_url": None,
        },
        cors_origins=["HTTPS://app.circuif.example"],
    )

    settings = _settings(**values)

    assert settings.storage.client_endpoint_url is None


@_PRODUCTION_LIKE
def test_the_internal_server_endpoint_may_stay_http(environment: str) -> None:
    settings = _settings(**_values(environment))

    assert settings.storage.endpoint_url == "http://rustfs.internal:9000"
    assert settings.storage.client_endpoint_url == "https://s3.circuif.example"


@pytest.mark.parametrize("environment", ["development", "test"])
def test_development_and_test_keep_plain_http(environment: str) -> None:
    settings = _settings(
        environment=environment,
        public_base_url="http://127.0.0.1:8000",
        cors_origins=["http://localhost:3000"],
        storage={
            "presign_endpoint_url": "http://10.0.2.2:9000",
            "public_base_url": "http://10.0.2.2:9000/circuif-public",
        },
    )

    assert settings.public_base_url.scheme == "http"


def test_the_development_files_default_to_development() -> None:
    # The plain-http defaults of the local stack only work because they are
    # development settings; a deployment overrides both.
    env_file, compose_file = _REPOSITORY / ".env.example", _REPOSITORY / "docker-compose.yml"
    if not (env_file.is_file() and compose_file.is_file()):
        pytest.skip("the repository root is not part of this checkout (container run)")
    env_example = env_file.read_text(encoding="utf-8")
    compose = compose_file.read_text(encoding="utf-8")

    assert re.search(r"^CIRCUIF_ENVIRONMENT=development$", env_example, re.MULTILINE)
    assert "CIRCUIF_ENVIRONMENT: ${CIRCUIF_ENVIRONMENT:-development}" in compose
