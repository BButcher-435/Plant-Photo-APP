"""Settings parsing and validation."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from app.core.config import (
    HMAC_MIN_KEY_BYTES,
    BrokerSettings,
    DatabaseSettings,
    Environment,
    GeoSettings,
    RedisSettings,
    SecuritySettings,
    Settings,
    StorageSettings,
)
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION

_STRONG_JWT_SECRET = "jwt-secret-for-tests-" + "a1b2c3d4" * 4
_STRONG_PEPPER = "refresh-pepper-for-tests-" + "e5f6a7b8" * 4


def _production_values(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "environment": "production",
        "security": {
            "jwt_secret": _STRONG_JWT_SECRET,
            "refresh_token_pepper": _STRONG_PEPPER,
        },
        "storage": {"secret_key": "a-production-storage-secret"},
    }
    values.update(overrides)
    return values


def _settings(**values: Any) -> Settings:
    # Never read a developer's .env file from inside the test-suite.
    return Settings(_env_file=None, **values)


def test_test_environment_is_active(settings: Settings) -> None:
    assert settings.environment is Environment.TEST
    assert not settings.is_production_like
    # The invariant the database fixtures rely on; the name itself is
    # configurable (CIRCUIF_TEST_DATABASE_URL, POSTGRES_TEST_DB).
    database = make_url(settings.database.url).database
    assert database is not None
    assert database.endswith("_test")


def test_nested_values_are_read_from_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIRCUIF_SECURITY__ACCESS_TOKEN_TTL_SECONDS", "120")
    monkeypatch.setenv("CIRCUIF_CORS_ORIGINS", '["https://app.example"]')

    settings = _settings()

    assert settings.security.access_token_ttl_seconds == 120
    assert settings.cors_origins == ["https://app.example"]


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_production_like_rejects_development_secrets(environment: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        _settings(environment=environment)

    message = str(exc_info.value)
    assert "security.jwt_secret" in message
    assert "security.refresh_token_pepper" in message
    assert "storage.secret_key" in message


def test_production_rejects_short_secrets() -> None:
    values = _production_values(
        security={"jwt_secret": "short", "refresh_token_pepper": _STRONG_PEPPER}
    )
    with pytest.raises(ValidationError, match=r"security\.jwt_secret"):
        _settings(**values)


def test_production_rejects_debug_and_wildcard_cors() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _settings(**_production_values(debug=True, cors_origins=["*"]))

    message = str(exc_info.value)
    assert "debug must be disabled" in message
    assert "cors_origins" in message


def test_production_rejects_sql_echo() -> None:
    with pytest.raises(ValidationError, match=r"database\.echo"):
        _settings(**_production_values(database={"echo": True}))


def test_production_accepts_strong_configuration() -> None:
    settings = _settings(**_production_values(cors_origins=["https://circuif.example"]))

    assert settings.environment is Environment.PRODUCTION
    assert settings.is_production_like


def test_development_allows_default_secrets() -> None:
    assert _settings(environment="development").environment is Environment.DEVELOPMENT


def test_database_url_requires_async_driver() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        DatabaseSettings(url="postgresql://circuif:circuif@localhost/circuif")


def test_broker_hard_limit_must_exceed_soft_limit() -> None:
    with pytest.raises(ValidationError, match="task_time_limit_seconds"):
        BrokerSettings(task_soft_time_limit_seconds=60, task_time_limit_seconds=60)


def test_geo_sensitive_resolution_must_be_coarser() -> None:
    with pytest.raises(ValidationError, match="sensitive_h3_resolution"):
        GeoSettings(sensitive_h3_resolution=8, generalized_h3_resolution=7)


def test_geo_heatmap_must_not_be_finer_than_sensitive_resolution() -> None:
    with pytest.raises(ValidationError, match="heatmap"):
        GeoSettings(heatmap_h3_resolutions=(5, 7))


def test_storage_buckets_must_differ() -> None:
    with pytest.raises(ValidationError, match="must differ"):
        StorageSettings(originals_bucket="circuif-media", public_bucket="circuif-media")


def test_presigned_urls_default_to_the_server_endpoint() -> None:
    storage = StorageSettings(endpoint_url="http://rustfs:9000")

    assert storage.client_endpoint_url == "http://rustfs:9000"


def test_presign_endpoint_overrides_the_client_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CIRCUIF_STORAGE__ENDPOINT_URL", "http://rustfs:9000")
    monkeypatch.setenv("CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL", "http://10.0.2.2:9000")

    storage = _settings().storage

    assert storage.endpoint_url == "http://rustfs:9000"
    assert storage.client_endpoint_url == "http://10.0.2.2:9000"


def test_presigned_lifetimes_are_short_by_default() -> None:
    storage = StorageSettings()

    assert storage.presign_ttl_seconds == 300
    assert storage.upload_presign_ttl_seconds == 300
    with pytest.raises(ValidationError):
        StorageSettings(presign_ttl_seconds=10)


def test_redis_pool_wait_is_bounded() -> None:
    redis = RedisSettings()

    assert 0 < redis.pool_timeout_seconds <= redis.socket_timeout_seconds
    with pytest.raises(ValidationError):
        RedisSettings(pool_timeout_seconds=0)


def test_migrations_lock_timeout_defaults_to_postgres_default() -> None:
    assert DatabaseSettings().lock_timeout_ms == 0


@pytest.mark.parametrize("algorithm", sorted(HMAC_MIN_KEY_BYTES))
def test_jwt_secret_must_fit_the_hmac_algorithm(algorithm: str) -> None:
    required = HMAC_MIN_KEY_BYTES[algorithm]

    SecuritySettings(jwt_algorithm=algorithm, jwt_secret="k" * required)
    with pytest.raises(ValidationError, match=algorithm):
        SecuritySettings(jwt_algorithm=algorithm, jwt_secret="k" * (required - 1))


def test_sensitive_resolution_is_capped() -> None:
    with pytest.raises(ValidationError):
        GeoSettings(
            sensitive_h3_resolution=MAX_SENSITIVE_H3_RESOLUTION + 1,
            generalized_h3_resolution=MAX_SENSITIVE_H3_RESOLUTION + 1,
            heatmap_h3_resolutions=(4,),
        )
