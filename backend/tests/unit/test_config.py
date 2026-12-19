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
    MediaSettings,
    OutboxSettings,
    RedisSettings,
    SecuritySettings,
    Settings,
    StorageSettings,
    VerificationSettings,
)
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION

_STRONG_JWT_SECRET = "jwt-secret-for-tests-" + "a1b2c3d4" * 4
_STRONG_PEPPER = "refresh-pepper-for-tests-" + "e5f6a7b8" * 4


def _production_values(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "environment": "production",
        "public_base_url": "https://api.circuif.example",
        "security": {
            "jwt_secret": _STRONG_JWT_SECRET,
            "refresh_token_pepper": _STRONG_PEPPER,
        },
        "storage": {
            "secret_key": "a-production-storage-secret",
            "presign_endpoint_url": "https://s3.circuif.example",
        },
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


# --- Phase 2 sections -------------------------------------------------------


def test_phase2_sections_have_the_documented_defaults() -> None:
    settings = _settings()

    security = settings.security
    assert (security.login_attempts_per_window, security.login_window_seconds) == (10, 300)
    assert security.login_ip_attempts_per_window == 100
    assert security.login_account_attempts_per_window == 30
    assert security.login_account_window_seconds == 900
    assert (security.registrations_per_window, security.registration_window_seconds) == (5, 3600)
    assert (security.refresh_attempts_per_window, security.refresh_window_seconds) == (60, 300)
    assert security.auth_state_cache_seconds == 60

    outbox = settings.outbox
    assert outbox.relay_interval_seconds == 2.0
    assert outbox.relay_batch_size == 100
    assert outbox.max_attempts == 10
    assert (outbox.retry_base_seconds, outbox.retry_max_seconds) == (2.0, 300.0)
    assert outbox.kick_on_commit is True
    assert (outbox.published_retention_days, outbox.processed_retention_days) == (7, 30)

    media = settings.media
    assert (media.uploads_per_window, media.upload_window_seconds) == (60, 3600)
    assert media.max_image_pixels == 50_000_000
    assert media.min_image_side_px == 320
    assert (media.thumbnail_px, media.display_px) == (256, 1280)

    verification = settings.verification
    assert verification.classifier == "mock"
    assert verification.external_reference == "mock"
    assert verification.moderation_stages == ["integrity", "quality"]
    assert verification.gbif_base_url == "https://api.gbif.org/v1"
    assert verification.auto_verify_threshold == 0.80
    assert verification.min_prediction_confidence == 0.30
    assert verification.duplicate_phash_max_distance == 6
    assert verification.duplicate_dhash_max_distance == 8
    assert verification.duplicate_embedding_min_similarity == 0.97
    assert verification.max_attempts == 5
    assert verification.weights == {
        "visual_recognition": 0.5,
        "habitat_match": 0.3,
        "external_reference": 0.2,
    }


def test_mutable_defaults_are_not_shared() -> None:
    first, second = VerificationSettings(), VerificationSettings()

    first.moderation_stages.append("nsfw")
    first.weights["visual_recognition"] = 1.0

    assert second.moderation_stages == ["integrity", "quality"]
    assert second.weights["visual_recognition"] == 0.5


def test_phase2_values_are_read_from_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIRCUIF_OUTBOX__RELAY_BATCH_SIZE", "250")
    monkeypatch.setenv("CIRCUIF_OUTBOX__KICK_ON_COMMIT", "false")
    monkeypatch.setenv("CIRCUIF_MEDIA__MIN_IMAGE_SIDE_PX", "512")
    monkeypatch.setenv("CIRCUIF_VERIFICATION__CLASSIFIER", "acme.models:PlantNet")
    monkeypatch.setenv("CIRCUIF_VERIFICATION__WEIGHTS", '{"visual_recognition": 1}')
    monkeypatch.setenv("CIRCUIF_SECURITY__LOGIN_ACCOUNT_WINDOW_SECONDS", "60")

    settings = _settings()

    assert settings.outbox.relay_batch_size == 250
    assert settings.outbox.kick_on_commit is False
    assert settings.media.min_image_side_px == 512
    assert settings.verification.classifier == "acme.models:PlantNet"
    assert settings.verification.weights == {"visual_recognition": 1.0}
    assert settings.security.login_account_window_seconds == 60


@pytest.mark.parametrize(
    "field",
    [
        "login_attempts_per_window",
        "login_window_seconds",
        "login_ip_attempts_per_window",
        "login_account_attempts_per_window",
        "login_account_window_seconds",
        "registrations_per_window",
        "registration_window_seconds",
        "refresh_attempts_per_window",
        "refresh_window_seconds",
        "auth_state_cache_seconds",
    ],
)
def test_rate_limits_and_cache_lifetime_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        SecuritySettings.model_validate({field: 0})


def test_auth_state_cache_lifetime_is_bounded() -> None:
    SecuritySettings(auth_state_cache_seconds=900)
    with pytest.raises(ValidationError, match="auth_state_cache_seconds"):
        SecuritySettings(auth_state_cache_seconds=901)


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"relay_interval_seconds": 0}, "relay_interval_seconds"),
        ({"relay_batch_size": 0}, "relay_batch_size"),
        ({"relay_batch_size": 1001}, "relay_batch_size"),
        ({"max_attempts": 0}, "max_attempts"),
        ({"retry_base_seconds": 0}, "retry_base_seconds"),
        ({"published_retention_days": 0}, "published_retention_days"),
        ({"processed_retention_days": 0}, "processed_retention_days"),
    ],
)
def test_outbox_bounds(values: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        OutboxSettings.model_validate(values)


@pytest.mark.parametrize("section", [OutboxSettings, VerificationSettings])
def test_retry_base_must_not_exceed_retry_max(
    section: type[OutboxSettings] | type[VerificationSettings],
) -> None:
    section.model_validate({"retry_base_seconds": 5, "retry_max_seconds": 5})
    with pytest.raises(ValidationError, match="retry_base_seconds must not exceed"):
        section.model_validate({"retry_base_seconds": 6, "retry_max_seconds": 5})


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"max_image_pixels": 999_999}, "max_image_pixels"),
        ({"min_image_side_px": 15}, "min_image_side_px"),
        ({"uploads_per_window": 0}, "uploads_per_window"),
        ({"upload_window_seconds": 0}, "upload_window_seconds"),
        ({"thumbnail_px": 2000}, "thumbnail_px must not exceed"),
    ],
)
def test_media_bounds(values: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        MediaSettings.model_validate(values)


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"mock_classifier_confidence": 1.1}, "mock_classifier_confidence"),
        ({"auto_verify_threshold": -0.1}, "auto_verify_threshold"),
        ({"min_prediction_confidence": 2}, "min_prediction_confidence"),
        ({"duplicate_phash_max_distance": 65}, "duplicate_phash_max_distance"),
        ({"duplicate_dhash_max_distance": -1}, "duplicate_dhash_max_distance"),
        ({"duplicate_embedding_min_similarity": 1.5}, "duplicate_embedding_min_similarity"),
        ({"duplicate_candidate_limit": 201}, "duplicate_candidate_limit"),
        ({"habitat_max_distance_km": 0}, "habitat_max_distance_km"),
        ({"external_timeout_seconds": 0}, "external_timeout_seconds"),
        ({"max_attempts": 0}, "max_attempts"),
    ],
)
def test_verification_bounds(values: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        VerificationSettings.model_validate(values)


@pytest.mark.parametrize(
    "weights",
    [
        {"visual_recognition": -0.1, "habitat_match": 1.0},
        {"visual_recognition": float("nan")},
        {"visual_recognition": float("inf")},
    ],
)
def test_weights_must_be_finite_and_non_negative(weights: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match="finite and non-negative"):
        VerificationSettings(weights=weights)


@pytest.mark.parametrize("weights", [{}, {"visual_recognition": 0.0, "habitat_match": 0.0}])
def test_weights_must_have_a_positive_sum(weights: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match="positive sum"):
        VerificationSettings(weights=weights)


def test_zero_weight_for_a_single_rule_is_allowed() -> None:
    settings = VerificationSettings(weights={"visual_recognition": 1.0, "habitat_match": 0.0})

    assert settings.weights["habitat_match"] == 0.0


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_mock_classifier_stays_allowed_in_production_like_environments(environment: str) -> None:
    settings = _settings(**_production_values(environment=environment))

    assert settings.verification.classifier == "mock"
