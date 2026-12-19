"""Application configuration.

All runtime configuration is read from environment variables (and an optional
``.env`` file) through pydantic-settings. Variables use the ``CIRCUIF_`` prefix
and ``__`` as the nested delimiter, e.g. ``CIRCUIF_DATABASE__URL`` or
``CIRCUIF_SECURITY__JWT_SECRET``.

The settings object is the single source of truth for every process type
(API, Celery worker, Celery beat, Alembic, tests).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.geo import (
    DISCOVERABLE_H3_RESOLUTION,
    HEATMAP_H3_RESOLUTIONS,
    MAX_SENSITIVE_H3_RESOLUTION,
    SRID_WGS84,
)
from app.core.plugins import is_import_path

# Development-only defaults. They are rejected outside development/test so a
# misconfigured staging/production deployment fails fast at startup.
_DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"  # noqa: S105
_DEV_REFRESH_PEPPER = "dev-only-insecure-refresh-pepper-change-me-012345"
_DEV_STORAGE_ACCESS_KEY = "circuif"
_DEV_STORAGE_SECRET_KEY = "circuif-dev-secret"  # noqa: S105

_MIN_SECRET_LENGTH = 32

# RFC 7518 section 3.2: an HMAC key must be at least as long as the hash output.
HMAC_MIN_KEY_BYTES: dict[str, int] = {"HS256": 32, "HS384": 48, "HS512": 64}


class RateLimitRule(BaseModel):
    """One sliding-window limit: at most ``limit`` requests per ``window_seconds``.

    Every Phase 4 write limiter (``app.core.redis.SlidingWindowRateLimiter``)
    is configured with one of these (``CIRCUIF_SOCIAL__POST_LIMIT__LIMIT=50``).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    limit: int = Field(ge=1)
    window_seconds: int = Field(ge=1)


def _rule(limit: int, window_seconds: int) -> RateLimitRule:
    return RateLimitRule(limit=limit, window_seconds=window_seconds)


class _LimitedSection(BaseModel):
    """A settings section with :class:`RateLimitRule` fields.

    A partial rule (only ``CIRCUIF_SOCIAL__POST_LIMIT__LIMIT`` in the
    environment, say) is completed from the field's default instead of failing.
    """

    @model_validator(mode="before")
    @classmethod
    def _complete_partial_rules(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        completed = dict(data)
        for name, info in cls.model_fields.items():
            value = completed.get(name)
            if info.annotation is RateLimitRule and isinstance(value, Mapping):
                default = info.get_default(call_default_factory=True)
                if isinstance(default, RateLimitRule):
                    completed[name] = {**default.model_dump(), **value}
        return completed


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class DatabaseSettings(BaseModel):
    """PostgreSQL + PostGIS connection settings (async driver: asyncpg)."""

    url: str = "postgresql+asyncpg://circuif:circuif@localhost:5432/circuif"
    # The pool keeps ``pool_size`` connections open; up to ``max_overflow`` more are
    # opened for a burst and closed again when returned while the pool is full. An
    # opened connection costs a TCP (and TLS) handshake, the session start-up and,
    # since asyncpg caches prepared statements per connection, a PREPARE round trip
    # for every statement it runs for the first time. ``pool_size`` therefore covers
    # the connections a busy process holds at once (one per request in flight), so
    # steady traffic reuses them instead of opening and closing overflow connections
    # all the time; the cap per process stays ``pool_size + max_overflow``.
    pool_size: int = Field(default=20, ge=1)
    max_overflow: int = Field(default=10, ge=0)
    # How long a request waits for a pooled connection before the API answers 503
    # (``service_unavailable`` with ``Retry-After``): an overloaded process sheds
    # load within seconds instead of queueing requests for half a minute.
    pool_timeout_seconds: float = Field(default=5.0, gt=0)
    pool_recycle_seconds: int = Field(default=1800, ge=-1)
    statement_timeout_ms: int = Field(default=15_000, ge=0)
    # 0 = wait forever (PostgreSQL default). Alembic overrides it so that a DDL
    # statement queued behind a long transaction fails fast instead of
    # blocking every later query on the table.
    lock_timeout_ms: int = Field(default=0, ge=0)
    echo: bool = False

    @field_validator("url")
    @classmethod
    def _require_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            msg = "database url must use the async driver: postgresql+asyncpg://"
            raise ValueError(msg)
        return value


class HttpSettings(BaseModel):
    """Overload protection and runtime tuning of each API process.

    ``max_in_flight_requests`` caps the requests one process handles at once
    (health probes excluded; 0 disables the cap): beyond it a request is
    answered at once with 503 ``overloaded`` and ``Retry-After:
    retry_after_seconds`` instead of queueing behind the others. The same
    ``Retry-After`` accompanies the 503 ``service_unavailable`` of a request
    that found no free database connection within
    ``database.pool_timeout_seconds``.

    ``max_request_body_bytes`` caps a request body (413 ``payload_too_large``
    beyond it; 0 disables the cap). Files go straight to object storage, so
    every body is a small JSON document; without a cap one request could make
    the process buffer gigabytes before validation refuses it. The largest
    body is a contest with its region: the settings refuse a
    ``contests.region_max_vertices`` whose regions would not fit.

    ``hsts_max_age_seconds`` is the ``Strict-Transport-Security`` max-age every
    response carries when ``public_base_url`` is an https URL (always in
    staging and production); 0 leaves the header out, e.g. when the
    TLS-terminating proxy sets it (``app.core.security_headers``).

    ``gc_thresholds`` are the cyclic garbage collector's thresholds while the
    process serves (``gc.set_threshold``; ``None`` keeps the interpreter's
    ``(700, 10, 10)``). An API process holds a large long-lived heap and
    allocates fast: with the default thresholds its collector runs every few
    hundred allocations, and each pass over the older generations pauses
    every request in flight while it scans that heap.
    """

    max_in_flight_requests: int = Field(default=256, ge=0)
    retry_after_seconds: int = Field(default=2, ge=1, le=300)
    max_request_body_bytes: int = Field(default=1024 * 1024, ge=0)
    hsts_max_age_seconds: int = Field(default=365 * 24 * 3600, ge=0)
    gc_thresholds: tuple[int, int, int] | None = (10_000, 20, 20)

    @field_validator("gc_thresholds")
    @classmethod
    def _collector_stays_on(cls, value: tuple[int, int, int] | None) -> tuple[int, int, int] | None:
        # A zero threshold would switch automatic collection off (cyclic garbage leaks).
        if value is not None and min(value) < 1:
            msg = "http.gc_thresholds must be positive (0 disables the garbage collector)"
            raise ValueError(msg)
        return value


class RedisSettings(BaseModel):
    """Redis: cache, feed timelines, rate limiting, token denylist."""

    url: str = "redis://localhost:6379/0"
    max_connections: int = Field(default=100, ge=1)
    # How long a command waits for a free pooled connection before failing.
    # Bursts above max_connections queue for at most this long (FOG-1).
    pool_timeout_seconds: float = Field(default=2.0, gt=0)
    socket_timeout_seconds: float = Field(default=5.0, gt=0)
    key_prefix: str = "circuif"


class BrokerSettings(BaseModel):
    """Celery broker (RabbitMQ) and result backend (Redis)."""

    url: str = "amqp://circuif:circuif@localhost:5672/circuif"
    result_backend: str = "redis://localhost:6379/1"
    result_expires_seconds: int = Field(default=3600, ge=60)
    heartbeat_interval_seconds: float = Field(default=30.0, gt=0)
    task_soft_time_limit_seconds: int = Field(default=60, ge=1)
    task_time_limit_seconds: int = Field(default=90, ge=1)

    @model_validator(mode="after")
    def _limits_are_ordered(self) -> BrokerSettings:
        if self.task_time_limit_seconds <= self.task_soft_time_limit_seconds:
            msg = "task_time_limit_seconds must be greater than task_soft_time_limit_seconds"
            raise ValueError(msg)
        return self


class StorageSettings(BaseModel):
    """S3 compatible object storage (RustFS in development, S3/R2 in production).

    ``originals_bucket`` is private: it keeps the uploaded originals, whose EXIF
    may contain exact GPS coordinates, and the derivatives of non-public
    content (direct messages, followers-only / private posts). ``public_bucket``
    only receives EXIF-stripped derivatives of public content (and system
    assets such as badge icons) and is the origin a CDN fronts.

    ``endpoint_url`` is how the *server* reaches the store (e.g.
    ``http://rustfs:9000`` inside docker compose); ``presign_endpoint_url`` is
    how *clients* reach it. Presigned URLs are signed for the latter, because
    SigV4 signs the host and a rewritten URL would be rejected.
    """

    endpoint_url: str | None = "http://localhost:9000"
    presign_endpoint_url: str | None = None
    public_base_url: str | None = None
    region: str = "us-east-1"
    access_key: SecretStr = SecretStr(_DEV_STORAGE_ACCESS_KEY)
    secret_key: SecretStr = SecretStr(_DEV_STORAGE_SECRET_KEY)
    originals_bucket: str = "circuif-originals"
    public_bucket: str = "circuif-public"
    addressing_style: Literal["path", "virtual", "auto"] = "path"
    # Lifetime of presigned GET URLs for private derivatives (expert review, DMs,
    # followers-only/private media). Originals are never served to clients.
    presign_ttl_seconds: int = Field(default=300, ge=30, le=7 * 24 * 3600)
    # Lifetime of presigned POST upload forms. A form can be reused until it
    # expires, so it is kept short and uploads are promoted to a server-only
    # key before any check runs on them.
    upload_presign_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    max_upload_bytes: int = Field(default=15 * 1024 * 1024, ge=1024)

    @property
    def client_endpoint_url(self) -> str | None:
        """Endpoint embedded in URLs handed to clients."""
        return self.presign_endpoint_url or self.endpoint_url

    @model_validator(mode="after")
    def _buckets_are_distinct(self) -> StorageSettings:
        if self.originals_bucket == self.public_bucket:
            msg = "originals_bucket and public_bucket must differ (originals must stay private)"
            raise ValueError(msg)
        return self


class SecuritySettings(BaseModel):
    """JWT, refresh-token and password hashing settings."""

    jwt_secret: SecretStr = SecretStr(_DEV_JWT_SECRET)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "circuif-api"
    jwt_audience: str = "circuif-clients"
    access_token_ttl_seconds: int = Field(default=15 * 60, ge=60)
    refresh_token_ttl_seconds: int = Field(default=30 * 24 * 3600, ge=3600)
    refresh_token_pepper: SecretStr = SecretStr(_DEV_REFRESH_PEPPER)
    # Argon2id parameters (RFC 9106 second recommended option).
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=64 * 1024, ge=8 * 1024)
    argon2_parallelism: int = Field(default=4, ge=1)
    password_min_length: int = Field(default=10, ge=8)
    # Sliding-window rate limits (app.core.redis.SlidingWindowRateLimiter).
    # Login is admitted only if three limiters agree: client IP + account
    # (``login_attempts_per_window`` per ``login_window_seconds``), client IP
    # alone (``login_ip_attempts_per_window`` per ``login_window_seconds``)
    # and account alone (``login_account_attempts_per_window`` per
    # ``login_account_window_seconds``). The account key is a SHA-256 of the
    # folded e-mail, never the address itself.
    login_attempts_per_window: int = Field(default=10, ge=1)
    login_window_seconds: int = Field(default=300, ge=1)
    login_ip_attempts_per_window: int = Field(default=100, ge=1)
    login_account_attempts_per_window: int = Field(default=30, ge=1)
    login_account_window_seconds: int = Field(default=900, ge=1)
    # Registrations and token refreshes, keyed by client IP.
    registrations_per_window: int = Field(default=5, ge=1)
    registration_window_seconds: int = Field(default=3600, ge=1)
    refresh_attempts_per_window: int = Field(default=60, ge=1)
    refresh_window_seconds: int = Field(default=300, ge=1)
    # Lifetime of the cached ``{role, status, token_version}`` of a user that
    # every authenticated request checks (Redis ``auth:state:<user_id>``).
    # Bounded so that a missed invalidation heals within minutes.
    auth_state_cache_seconds: int = Field(default=60, ge=1, le=900)

    @model_validator(mode="after")
    def _jwt_secret_fits_algorithm(self) -> SecuritySettings:
        required = HMAC_MIN_KEY_BYTES[self.jwt_algorithm]
        if len(self.jwt_secret.get_secret_value().encode()) < required:
            msg = f"security.jwt_secret must be at least {required} bytes for {self.jwt_algorithm}"
            raise ValueError(msg)
        return self


class GeoSettings(BaseModel):
    """Spatial settings for location generalisation (H3) and heatmaps.

    H3 average cell areas: res 4 ~ 1,770 km^2, res 5 ~ 253 km^2, res 6 ~ 36 km^2,
    res 7 ~ 5.2 km^2.

    ``heatmap_h3_resolutions`` are the resolutions the heatmap is aggregated
    at (sorted, duplicates removed): a non-empty subset of
    :data:`HEATMAP_H3_RESOLUTIONS` that contains
    :data:`DISCOVERABLE_H3_RESOLUTION` (the "discoverable here" ranking reads
    the resolution-5 counts) and nothing finer than
    ``sensitive_h3_resolution`` (the heatmap mixes sensitive and
    non-sensitive species). The contribution ledger stores cells at exactly
    these candidate resolutions, so no other value can be aggregated.
    """

    srid: int = SRID_WGS84
    sensitive_h3_resolution: int = Field(default=6, ge=0, le=MAX_SENSITIVE_H3_RESOLUTION)
    generalized_h3_resolution: int = Field(default=7, ge=0, le=15)
    heatmap_h3_resolutions: tuple[int, ...] = HEATMAP_H3_RESOLUTIONS

    @field_validator("heatmap_h3_resolutions")
    @classmethod
    def _normalise_heatmap_resolutions(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def _sensitive_is_coarser(self) -> GeoSettings:
        if self.sensitive_h3_resolution > self.generalized_h3_resolution:
            msg = (
                "sensitive_h3_resolution must be coarser than or equal to "
                "generalized_h3_resolution (lower number = larger cells)"
            )
            raise ValueError(msg)
        resolutions = set(self.heatmap_h3_resolutions)
        if (
            not resolutions
            or not resolutions <= set(HEATMAP_H3_RESOLUTIONS)
            or DISCOVERABLE_H3_RESOLUTION not in resolutions
        ):
            allowed = ", ".join(str(resolution) for resolution in HEATMAP_H3_RESOLUTIONS)
            msg = (
                f"heatmap_h3_resolutions must be a non-empty subset of {{{allowed}}} "
                f"containing {DISCOVERABLE_H3_RESOLUTION}"
            )
            raise ValueError(msg)
        if max(resolutions) > self.sensitive_h3_resolution:
            msg = "heatmap resolutions must not be finer than sensitive_h3_resolution"
            raise ValueError(msg)
        return self


def _check_backoff(base_seconds: float, max_seconds: float, section: str) -> None:
    if base_seconds > max_seconds:
        msg = f"{section}.retry_base_seconds must not exceed {section}.retry_max_seconds"
        raise ValueError(msg)


class OutboxSettings(BaseModel):
    """Transactional outbox relay and retention of delivery bookkeeping.

    The relay runs on every beat tick (``relay_interval_seconds``, the safety
    net) and right after an API commit that recorded events
    (``kick_on_commit``). A row whose dispatch fails is retried with full
    jitter exponential backoff (``retry_base_seconds`` doubling up to
    ``retry_max_seconds``) and marked ``dead`` after ``max_attempts``.
    """

    relay_interval_seconds: float = Field(default=2.0, gt=0)
    relay_batch_size: int = Field(default=100, ge=1, le=1000)
    max_attempts: int = Field(default=10, ge=1)
    retry_base_seconds: float = Field(default=2.0, gt=0)
    retry_max_seconds: float = Field(default=300.0, gt=0)
    kick_on_commit: bool = True
    # Daily cleanup: published outbox rows and consumer idempotency markers
    # older than these are deleted (dead rows are kept for inspection).
    published_retention_days: int = Field(default=7, ge=1)
    processed_retention_days: int = Field(default=30, ge=1)

    @model_validator(mode="after")
    def _backoff_is_ordered(self) -> OutboxSettings:
        _check_backoff(self.retry_base_seconds, self.retry_max_seconds, "outbox")
        return self


class MediaSettings(BaseModel):
    """Upload limits and image processing parameters."""

    uploads_per_window: int = Field(default=60, ge=1)
    upload_window_seconds: int = Field(default=3600, ge=1)
    # Decompression-bomb guard: images with more pixels are rejected before
    # their pixel data is decoded.
    max_image_pixels: int = Field(default=50_000_000, ge=1_000_000)
    # Shorter images fail the quality stage of content moderation.
    min_image_side_px: int = Field(default=320, ge=16)
    # Longest side of the EXIF-free derivatives (thumb_256, display_1280).
    thumbnail_px: int = Field(default=256, ge=16)
    display_px: int = Field(default=1280, ge=16)
    # Media garbage collection (``circuif.maintenance.media_gc``): beat interval,
    # rows per batch, and how long post, message and avatar uploads may stay
    # unattached before they are discarded.
    gc_interval_seconds: int = Field(default=600, ge=60, le=86_400)
    gc_batch_size: int = Field(default=200, ge=1, le=2000)
    orphan_grace_seconds: int = Field(default=86_400, ge=3600, le=604_800)

    @model_validator(mode="after")
    def _derivative_sizes_are_ordered(self) -> MediaSettings:
        if self.thumbnail_px > self.display_px:
            msg = "media.thumbnail_px must not exceed media.display_px"
            raise ValueError(msg)
        return self


def _default_moderation_stages() -> list[str]:
    return ["integrity", "quality"]


def _default_rule_weights() -> dict[str, float]:
    return {"visual_recognition": 0.5, "habitat_match": 0.3, "external_reference": 0.2}


class VerificationSettings(BaseModel):
    """Hybrid verification pipeline: adapters, thresholds, weights and retries.

    ``classifier`` and ``external_reference`` name a built-in adapter
    (``mock``; ``gbif`` and ``disabled`` for the external reference) or an
    import path ``package.module:ClassName``. The mock classifier is allowed
    everywhere (there is no trained model yet); workers warn about it at
    start-up in staging and production.
    """

    classifier: str = "mock"
    external_reference: str = "mock"
    moderation_stages: list[str] = Field(default_factory=_default_moderation_stages)
    gbif_base_url: str = "https://api.gbif.org/v1"
    external_timeout_seconds: float = Field(default=3.0, gt=0)
    mock_classifier_confidence: float = Field(default=0.9, ge=0, le=1)
    auto_verify_threshold: float = Field(default=0.80, ge=0, le=1)
    min_prediction_confidence: float = Field(default=0.30, ge=0, le=1)
    duplicate_phash_max_distance: int = Field(default=6, ge=0, le=64)
    duplicate_dhash_max_distance: int = Field(default=8, ge=0, le=64)
    duplicate_embedding_min_similarity: float = Field(default=0.97, ge=0, le=1)
    duplicate_candidate_limit: int = Field(default=20, ge=1, le=200)
    habitat_max_distance_km: float = Field(default=50.0, gt=0)
    # ``location_consistency``: a photo whose EXIF GPS point lies farther than this
    # from the submitted point goes to expert review (never an automatic rejection).
    exif_location_tolerance_km: float = Field(default=25.0, ge=1, le=500, allow_inf_nan=False)
    max_attempts: int = Field(default=5, ge=1)
    retry_base_seconds: float = Field(default=10.0, gt=0)
    retry_max_seconds: float = Field(default=600.0, gt=0)
    # Weight of each scoring rule in the aggregate (weighted mean); rules
    # without an entry do not contribute to the score.
    weights: dict[str, float] = Field(default_factory=_default_rule_weights)

    @model_validator(mode="after")
    def _weights_and_backoff_are_valid(self) -> VerificationSettings:
        _check_weights(self.weights, "verification")
        _check_backoff(self.retry_base_seconds, self.retry_max_seconds, "verification")
        return self


def _check_weights(weights: dict[str, float], section: str) -> None:
    invalid = sorted(
        name for name, weight in weights.items() if not math.isfinite(weight) or weight < 0
    )
    if invalid:
        msg = f"{section}.weights must be finite and non-negative: {', '.join(invalid)}"
        raise ValueError(msg)
    if not sum(weights.values()) > 0:
        msg = f"{section}.weights must have a positive sum"
        raise ValueError(msg)


def _check_import_paths(paths: list[str], field: str) -> list[str]:
    invalid = [path for path in paths if not is_import_path(path)]
    if invalid:
        msg = f"{field} entries must look like 'package.module:Name': {invalid}"
        raise ValueError(msg)
    if len(set(paths)) != len(paths):
        msg = f"{field} must not list an import path twice"
        raise ValueError(msg)
    return paths


def _default_feed_weights() -> dict[str, float]:
    return {
        "recency_decay": 0.35,
        "affinity": 0.25,
        "species_rarity_bonus": 0.15,
        "verification_confidence": 0.10,
        "engagement_velocity": 0.10,
        "geo_proximity": 0.05,
    }


class FeedSettings(BaseModel):
    """Feed ranking (``FeedScorer``), Redis timelines and hybrid fan-out.

    ``weights`` maps score feature names to their weight; the names must be
    registered features (built-ins or ``feature_plugins``, checked when the
    scorer is built). Authors with at least ``celebrity_follower_threshold``
    accepted followers are pulled at read time instead of being pushed to
    every follower's home timeline.
    """

    weights: dict[str, float] = Field(default_factory=_default_feed_weights)
    feature_plugins: list[str] = Field(default_factory=list)
    recency_half_life_hours: float = Field(default=18.0, gt=0, allow_inf_nan=False)
    engagement_scale: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    proximity_scale_km: float = Field(default=50.0, gt=0, allow_inf_nan=False)
    home_timeline_max: int = Field(default=800, ge=50, le=5000)
    home_timeline_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=3600)
    author_timeline_max: int = Field(default=200, ge=20, le=2000)
    explore_max: int = Field(default=5000, ge=100, le=50_000)
    rebuild_lookback_days: int = Field(default=30, ge=1, le=365)
    candidate_limit: int = Field(default=300, ge=20, le=2000)
    # Newest posts taken from each followed celebrity's author timeline.
    celebrity_candidates: int = Field(default=50, ge=1, le=500)
    # Candidate sets smaller than this are topped up from the explore timeline.
    explore_fill_min: int = Field(default=100, ge=0, le=2000)
    celebrity_follower_threshold: int = Field(default=10_000, ge=2)
    fanout_batch_size: int = Field(default=500, ge=50, le=5000)
    snapshot_ttl_seconds: int = Field(default=900, ge=60, le=7200)
    # How long an authenticated first page without ``near`` may reuse the viewer's
    # previous ranking while nothing it was built from changed (0: rank every time).
    snapshot_reuse_seconds: int = Field(default=30, ge=0, le=300)
    # How long a process keeps the live post metadata it read for RANKING (the page
    # check always reads Redis and PostgreSQL again; 0: read Redis every time).
    ranking_meta_cache_seconds: float = Field(default=5.0, ge=0, le=60, allow_inf_nan=False)
    # Lifetime of the shared anonymous explore ranking.
    explore_snapshot_ttl_seconds: int = Field(default=30, ge=5, le=600)
    post_meta_ttl_seconds: int = Field(default=30 * 24 * 3600, ge=3600)
    page_size_default: int = Field(default=20, ge=1, le=100)
    page_size_max: int = Field(default=50, ge=1, le=100)
    # Newest posts of a new followee added to the follower's existing home timeline.
    follow_backfill_limit: int = Field(default=50, ge=1, le=500)
    # Per-client read limit of the feed routes (limiter ``feed-read``,
    # ``app.core.public_read.feed_read_rate_limit``).
    requests_per_window: int = Field(default=120, ge=1)
    window_seconds: int = Field(default=60, ge=1)

    @field_validator("feature_plugins")
    @classmethod
    def _feature_plugins_are_import_paths(cls, value: list[str]) -> list[str]:
        return _check_import_paths(value, "feed.feature_plugins")

    @model_validator(mode="after")
    def _weights_and_pages_are_valid(self) -> FeedSettings:
        _check_weights(self.weights, "feed")
        if self.page_size_default > self.page_size_max:
            msg = "feed.page_size_default must not exceed feed.page_size_max"
            raise ValueError(msg)
        if self.snapshot_reuse_seconds >= self.snapshot_ttl_seconds:
            # A reused ranking must outlive the reuse window by the time its pages need.
            msg = "feed.snapshot_reuse_seconds must be below feed.snapshot_ttl_seconds"
            raise ValueError(msg)
        return self


class MapSettings(BaseModel):
    """Map endpoints: heatmap, points/clusters, "discoverable here", recent nearby.

    The heatmap resolutions are ``geo.heatmap_h3_resolutions``. Zoom to
    heatmap resolution: zoom <= 6 -> 4, 7..8 -> 5, >= 9 -> 6, clamped into
    the configured resolutions. ``requests_per_window`` per
    ``window_seconds`` is the per-client limit of the map reads and of the
    species observation list (limiter ``map-read``,
    ``app.core.public_read.map_read_rate_limit``; panning costs two requests
    per viewport), and of the other public reads (limiter ``public-read``);
    the feed has its own (``feed.requests_per_window``).
    """

    max_cells_per_query: int = Field(default=4000, ge=100, le=20_000)
    heatmap_cache_seconds: int = Field(default=120, ge=1, le=3600)
    points_cache_seconds: int = Field(default=60, ge=1, le=3600)
    # Points returned before switching to clusters.
    points_max: int = Field(default=500, ge=1, le=5000)
    # Rows scanned to build clusters.
    points_scan_max: int = Field(default=5000, ge=1, le=50_000)
    # At or above this zoom the endpoint always returns points.
    cluster_max_zoom: int = Field(default=13, ge=0, le=22)
    # k-ring around the resolution-5 ancestor of ``near``.
    discoverable_ring: int = Field(default=1, ge=0, le=3)
    # Months on either side of the requested month.
    discoverable_month_window: int = Field(default=1, ge=0, le=6)
    recent_radius_km: float = Field(default=25.0, gt=0, le=500, allow_inf_nan=False)
    recent_days: int = Field(default=30, ge=1, le=365)
    requests_per_window: int = Field(default=240, ge=1)
    window_seconds: int = Field(default=60, ge=1)

    @model_validator(mode="after")
    def _scan_covers_points(self) -> MapSettings:
        if self.points_scan_max < self.points_max:
            msg = "map.points_scan_max must not be smaller than map.points_max"
            raise ValueError(msg)
        return self


# One H3 cell at resolution 6 covers ~36.13 km^2 on average: a smaller contest
# region could identify a sensitive observation's cell from its membership.
MIN_CONTEST_REGION_AREA_KM2: Final = 36.2
# A region travels in a JSON request body, so every region the vertex limit
# admits must fit in ``http.max_request_body_bytes``. One position as compact
# JSON at full double precision ("[-179.12345678901235,-89.12345678901235],"
# is 42 bytes) with its share of the ring brackets, and room for the other
# fields of a contest body (two 20 000-character texts at up to 4 UTF-8 bytes
# a character, title, slug and names).
REGION_POSITION_JSON_BYTES: Final = 48
CONTEST_BODY_ALLOWANCE_BYTES: Final = 192 * 1024


class ContestSettings(BaseModel):
    """Contest lifecycle, ranking, leaderboard cache and region validation."""

    # Finished contests are finalised this long after ``ends_at`` so that
    # observations still in review can count.
    finalize_grace_hours: int = Field(default=48, ge=0, le=336)
    winners_count: int = Field(default=3, ge=1, le=50)
    leaderboard_cache_seconds: int = Field(default=5, ge=1, le=300)
    leaderboard_max: int = Field(default=100, ge=1, le=1000)
    region_min_area_km2: float = Field(
        default=100.0, ge=MIN_CONTEST_REGION_AREA_KM2, allow_inf_nan=False
    )
    region_max_area_km2: float = Field(default=200_000.0, gt=0, allow_inf_nan=False)
    region_max_vertices: int = Field(default=5000, ge=4, le=100_000)
    # Beat interval of ``circuif.maintenance.contest_lifecycle``.
    lifecycle_interval_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _region_area_bounds_are_ordered(self) -> ContestSettings:
        if self.region_min_area_km2 > self.region_max_area_km2:
            msg = "contests.region_min_area_km2 must not exceed contests.region_max_area_km2"
            raise ValueError(msg)
        return self


class BadgeSettings(BaseModel):
    """Badge rule engine: extra ``BadgeRule`` classes by import path."""

    rule_plugins: list[str] = Field(default_factory=list)

    @field_validator("rule_plugins")
    @classmethod
    def _rule_plugins_are_import_paths(cls, value: list[str]) -> list[str]:
        return _check_import_paths(value, "badges.rule_plugins")


class NotificationSettings(BaseModel):
    """In-app notifications: retention, contest result and announcement batching."""

    # Read notifications older than this are purged nightly.
    retention_days: int = Field(default=180, ge=1, le=3650)
    # Contest result notifications per transaction.
    contest_batch_size: int = Field(default=500, ge=1, le=10_000)
    # Announcement notifications (``announcement.published`` with ``notify``) per transaction.
    broadcast_batch_size: int = Field(default=1000, ge=1, le=10_000)


def _check_page_sizes(default: int, maximum: int, section: str) -> None:
    if default > maximum:
        msg = f"{section}.page_size_default must not exceed {section}.page_size_max"
        raise ValueError(msg)


class SocialSettings(_LimitedSection):
    """Posts, comments, reactions, the follow graph and blocks (``app.modules.social``).

    The ``*_limit`` rules configure the per-user write limiters
    (``social-post``, ``social-edit``, ``social-comment``, ``social-reaction``,
    ``social-follow``, ``social-block``, ``social-report``). Text lengths are
    capped by their column widths.
    """

    # Capped by ``PostCreate.media_ids`` (``social.schemas.MAX_POST_PHOTOS``): the request
    # schema is the effective limit and this setting may only tighten it (contract 16.2).
    max_post_photos: int = Field(default=4, ge=1, le=4)
    post_body_max_chars: int = Field(default=5000, ge=1, le=5000)
    comment_max_chars: int = Field(default=2000, ge=1, le=2000)
    page_size_default: int = Field(default=20, ge=1, le=100)
    page_size_max: int = Field(default=50, ge=1, le=100)
    # Top-up rounds of a list page when rows are skipped (invisible authors).
    list_max_rounds: int = Field(default=4, ge=1, le=10)
    max_blocks_per_user: int = Field(default=5000, ge=1, le=100_000)
    post_limit: RateLimitRule = _rule(30, 3600)
    edit_limit: RateLimitRule = _rule(60, 3600)
    comment_limit: RateLimitRule = _rule(120, 3600)
    reaction_limit: RateLimitRule = _rule(600, 3600)
    follow_limit: RateLimitRule = _rule(200, 3600)
    block_limit: RateLimitRule = _rule(100, 3600)
    report_limit: RateLimitRule = _rule(20, 3600)

    @model_validator(mode="after")
    def _pages_are_ordered(self) -> SocialSettings:
        _check_page_sizes(self.page_size_default, self.page_size_max, "social")
        return self


# Built-in moderation rule and adapter names: lower-case identifiers.
_BUILTIN_NAME = re.compile(r"[a-z][a-z0-9_]*")
# A DNS host name (lower case, no scheme, no port, no trailing dot).
_HOST_NAME = re.compile(
    r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
BUILTIN_IMAGE_ADAPTERS: Final = frozenset({"none", "mock"})


def _default_image_thresholds() -> dict[str, ImageLabelThreshold]:
    return {
        "nsfw": ImageLabelThreshold(review=0.6, reject=0.9),
        "violence": ImageLabelThreshold(review=0.7, reject=0.95),
    }


def _default_text_rules() -> list[str]:
    # The built-in rules of app.core.moderation_rules, in run order.
    return ["blocked_terms", "link_limit", "coordinate_disclosure", "reserved_names"]


def _default_image_rules() -> list[str]:
    return ["image_labels"]


def _default_max_links() -> dict[str, int]:
    return {
        "post": 2,
        "comment": 1,
        "message": 3,
        "profile": 1,
        "identity": 0,
        "observation_note": 1,
    }


class ImageLabelThreshold(BaseModel):
    """Scores of one image label at which an image is held for review or rejected."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    review: float = Field(ge=0, le=1, allow_inf_nan=False)
    reject: float = Field(ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def _review_below_reject(self) -> ImageLabelThreshold:
        if self.review > self.reject:
            msg = "an image threshold's review score must not exceed its reject score"
            raise ValueError(msg)
        return self


class ModerationSettings(BaseModel):
    """``ContentModerationPipeline`` (``app.core.moderation``) for user text and images.

    ``text_rules`` and ``image_rules`` list the rules in run order: a built-in
    rule name (``app.core.moderation_rules``; by default ``blocked_terms``,
    ``link_limit``, ``coordinate_disclosure``, ``reserved_names`` and
    ``image_labels``) or an import path ``package.module:Name``. ``image_adapter`` is
    the image classifier seam: ``none`` (no classifier, every image passes the
    label rule), ``mock`` (deterministic test labels from
    ``mock_image_labels``, keyed by the image's SHA-256) or an import path.
    ``max_links`` has exactly one entry per ``ContentSurface`` value.
    """

    text_rules: list[str] = Field(default_factory=_default_text_rules)
    image_rules: list[str] = Field(default_factory=_default_image_rules)
    image_adapter: str = "none"
    image_thresholds: dict[str, ImageLabelThreshold] = Field(
        default_factory=_default_image_thresholds
    )
    blocked_terms_path: str | None = None
    blocked_terms_extra: list[str] = Field(default_factory=list)
    max_links: dict[str, int] = Field(default_factory=_default_max_links)
    blocked_link_domains: list[str] = Field(default_factory=list)
    coordinate_min_decimals: int = Field(default=4, ge=2, le=8)
    mock_image_labels: dict[str, dict[str, float]] = Field(default_factory=dict)

    @field_validator("text_rules", "image_rules")
    @classmethod
    def _rules_are_names_or_paths(cls, value: list[str]) -> list[str]:
        invalid = [
            entry
            for entry in value
            if not (_BUILTIN_NAME.fullmatch(entry) or is_import_path(entry))
        ]
        if invalid:
            msg = f"moderation rules must be built-in names or 'package.module:Name': {invalid}"
            raise ValueError(msg)
        if len(set(value)) != len(value):
            msg = "moderation rules must not list a rule twice"
            raise ValueError(msg)
        return value

    @field_validator("image_adapter")
    @classmethod
    def _adapter_is_known(cls, value: str) -> str:
        if value not in BUILTIN_IMAGE_ADAPTERS and not is_import_path(value):
            msg = "moderation.image_adapter must be 'none', 'mock' or 'package.module:Name'"
            raise ValueError(msg)
        return value

    @field_validator("max_links")
    @classmethod
    def _one_link_limit_per_surface(cls, value: dict[str, int]) -> dict[str, int]:
        from app.core.moderation import ContentSurface  # noqa: PLC0415 (import cycle)

        expected = {surface.value for surface in ContentSurface}
        if set(value) != expected:
            missing = sorted(expected - set(value))
            unknown = sorted(set(value) - expected)
            msg = (
                "moderation.max_links needs exactly one entry per content surface "
                f"(missing: {missing}, unknown: {unknown})"
            )
            raise ValueError(msg)
        negative = sorted(key for key, limit in value.items() if limit < 0)
        if negative:
            msg = f"moderation.max_links must not be negative: {negative}"
            raise ValueError(msg)
        return value

    @field_validator("blocked_link_domains")
    @classmethod
    def _domains_are_host_names(cls, value: list[str]) -> list[str]:
        invalid = [domain for domain in value if not _HOST_NAME.fullmatch(domain)]
        if invalid:
            msg = f"moderation.blocked_link_domains must be lower-case host names: {invalid}"
            raise ValueError(msg)
        return value

    @field_validator("mock_image_labels")
    @classmethod
    def _mock_labels_are_scores(
        cls, value: dict[str, dict[str, float]]
    ) -> dict[str, dict[str, float]]:
        for digest, labels in value.items():
            if not _SHA256_HEX.fullmatch(digest):
                msg = "moderation.mock_image_labels keys must be lower-case SHA-256 hex digests"
                raise ValueError(msg)
            for score in labels.values():
                if not math.isfinite(score) or not 0 <= score <= 1:
                    msg = "moderation.mock_image_labels scores must be finite and within 0..1"
                    raise ValueError(msg)
        return value


class MessagesSettings(_LimitedSection):
    """Direct messages: limits, sync log retention and the WebSocket delivery protocol.

    Limiters: ``dm-send``, ``dm-send-daily``, ``dm-open`` (creations only),
    ``dm-open-attempt`` (every open), ``dm-state`` (read, mute/archive,
    clear, unsend), ``dm-sync`` (polling), ``dm-ws-ip`` (per client address,
    before authentication) and ``dm-ws-user`` (after authentication).
    Timings are floats so tests can use sub-second values.
    """

    body_max_chars: int = Field(default=4000, ge=1, le=4000)
    send_limit: RateLimitRule = _rule(30, 60)
    daily_send_limit: RateLimitRule = _rule(1000, 86_400)
    new_conversation_limit: RateLimitRule = _rule(30, 86_400)
    open_attempt_limit: RateLimitRule = _rule(120, 3600)
    state_limit: RateLimitRule = _rule(300, 60)
    sync_limit: RateLimitRule = _rule(120, 60)
    ws_connect_limit: RateLimitRule = _rule(30, 60)
    ws_ip_connect_limit: RateLimitRule = _rule(120, 60)
    sync_retention_days: int = Field(default=30, ge=1, le=365)
    sync_purge_batch_size: int = Field(default=500, ge=10, le=5000)
    ws_auth_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    ws_heartbeat_seconds: float = Field(default=25.0, gt=0, allow_inf_nan=False)
    ws_idle_timeout_seconds: float = Field(default=75.0, gt=0, allow_inf_nan=False)
    ws_ack_timeout_seconds: float = Field(default=30.0, gt=0, allow_inf_nan=False)
    ws_send_timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    ws_safety_poll_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    ws_max_unacked_frames: int = Field(default=4, ge=1, le=32)
    ws_batch_size: int = Field(default=100, ge=1, le=100)
    ws_max_frame_bytes: int = Field(default=8192, ge=512, le=65_536)
    ws_frames_per_minute: int = Field(default=120, ge=10)
    ws_max_connections_per_user: int = Field(default=5, ge=1, le=50)
    ws_max_connections_per_process: int = Field(default=5000, ge=1)
    ws_fetch_concurrency: int = Field(default=8, ge=1, le=64)
    hub_reconnect_max_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _timings_are_consistent(self) -> MessagesSettings:
        if self.ws_idle_timeout_seconds < 2 * self.ws_heartbeat_seconds:
            msg = "messages.ws_idle_timeout_seconds must be at least 2 x ws_heartbeat_seconds"
            raise ValueError(msg)
        if self.ws_safety_poll_seconds < self.ws_heartbeat_seconds:
            msg = "messages.ws_safety_poll_seconds must not be below ws_heartbeat_seconds"
            raise ValueError(msg)
        return self


class AccountSettings(_LimitedSection):
    """Account management: re-authentication, profile, privacy batches and erasure.

    Limiters: ``account-reauth`` (password change, freeze, delete),
    ``account-profile`` (profile, avatar, settings and notification
    preference writes) and ``location-apply``.
    """

    reauth_limit: RateLimitRule = _rule(10, 900)
    profile_limit: RateLimitRule = _rule(30, 3600)
    location_apply_limit: RateLimitRule = _rule(3, 86_400)
    avatar_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    bio_max_chars: int = Field(default=500, ge=1, le=500)
    location_label_max_chars: int = Field(default=120, ge=1, le=120)
    privacy_batch_size: int = Field(default=200, ge=10, le=2000)
    erasure_batch_size: int = Field(default=500, ge=50, le=5000)
    erasure_settle_seconds: int = Field(default=60, ge=0, le=3600)
    erasure_max_runs: int = Field(default=100, ge=1, le=1000)
    erasure_sweep_grace_minutes: int = Field(default=30, ge=5, le=1440)
    erasure_sweep_max_users: int = Field(default=20, ge=1, le=500)


class SupportSettings(_LimitedSection):
    """Support tickets and the help endpoints (limiters ``support-ticket``, ``support-close``)."""

    ticket_limit: RateLimitRule = _rule(5, 86_400)
    close_limit: RateLimitRule = _rule(30, 3600)
    # Open plus in-progress tickets one user may have at once.
    max_open_tickets: int = Field(default=10, ge=1, le=100)
    help_cache_seconds: int = Field(default=3600, ge=60, le=86_400)


class ObservationSettings(_LimitedSection):
    """Observation writes: limiter ``observation-write`` (create and PATCH; delete never)."""

    write_limit: RateLimitRule = _rule(120, 3600)


class Settings(BaseSettings):
    """Root settings object."""

    model_config = SettingsConfigDict(
        env_prefix="CIRCUIF_",
        env_nested_delimiter="__",
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Circuif API"
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False
    api_prefix: str = "/api/v1"
    # The address clients reach the API at; the OpenAPI document's ``servers`` entry.
    public_base_url: AnyHttpUrl = AnyHttpUrl("http://localhost:8000")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = False
    cors_origins: list[str] = Field(default_factory=list)

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    http: HttpSettings = Field(default_factory=HttpSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    broker: BrokerSettings = Field(default_factory=BrokerSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    geo: GeoSettings = Field(default_factory=GeoSettings)
    outbox: OutboxSettings = Field(default_factory=OutboxSettings)
    media: MediaSettings = Field(default_factory=MediaSettings)
    verification: VerificationSettings = Field(default_factory=VerificationSettings)
    feed: FeedSettings = Field(default_factory=FeedSettings)
    map: MapSettings = Field(default_factory=MapSettings)
    contests: ContestSettings = Field(default_factory=ContestSettings)
    badges: BadgeSettings = Field(default_factory=BadgeSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    social: SocialSettings = Field(default_factory=SocialSettings)
    moderation: ModerationSettings = Field(default_factory=ModerationSettings)
    messages: MessagesSettings = Field(default_factory=MessagesSettings)
    account: AccountSettings = Field(default_factory=AccountSettings)
    support: SupportSettings = Field(default_factory=SupportSettings)
    observations: ObservationSettings = Field(default_factory=ObservationSettings)

    @property
    def is_production_like(self) -> bool:
        return self.environment in {Environment.STAGING, Environment.PRODUCTION}

    @model_validator(mode="after")
    def _cross_section_bounds(self) -> Settings:
        pool = self.database.pool_size + self.database.max_overflow
        if self.messages.ws_fetch_concurrency > pool:
            msg = (
                "messages.ws_fetch_concurrency must not exceed "
                "database.pool_size + database.max_overflow"
            )
            raise ValueError(msg)
        if self.account.avatar_max_bytes > self.storage.max_upload_bytes:
            msg = "account.avatar_max_bytes must not exceed storage.max_upload_bytes"
            raise ValueError(msg)
        body_limit = self.http.max_request_body_bytes
        region_body = (
            self.contests.region_max_vertices * REGION_POSITION_JSON_BYTES
            + CONTEST_BODY_ALLOWANCE_BYTES
        )
        if body_limit and region_body > body_limit:
            msg = (
                f"contests.region_max_vertices needs request bodies of up to {region_body} "
                f"bytes: raise http.max_request_body_bytes ({body_limit}) or lower the limit"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _reject_insecure_defaults(self) -> Settings:
        if not self.is_production_like:
            return self
        problems: list[str] = []
        if self.debug:
            problems.append("debug must be disabled")
        if self.database.echo:
            problems.append("database.echo must be disabled (it logs SQL parameters)")
        jwt_secret = self.security.jwt_secret.get_secret_value()
        if jwt_secret == _DEV_JWT_SECRET or len(jwt_secret) < _MIN_SECRET_LENGTH:
            problems.append(
                f"security.jwt_secret must be a unique value of >= {_MIN_SECRET_LENGTH} chars"
            )
        pepper = self.security.refresh_token_pepper.get_secret_value()
        if pepper == _DEV_REFRESH_PEPPER or len(pepper) < _MIN_SECRET_LENGTH:
            problems.append(
                "security.refresh_token_pepper must be a unique value of "
                f">= {_MIN_SECRET_LENGTH} chars"
            )
        if self.storage.secret_key.get_secret_value() == _DEV_STORAGE_SECRET_KEY:
            problems.append("storage.secret_key must not use the development default")
        if "*" in self.cors_origins:
            problems.append("cors_origins must not contain '*'")
        problems.extend(self._plain_http_client_urls())
        if problems:
            msg = f"insecure configuration for {self.environment.value}: " + "; ".join(problems)
            raise ValueError(msg)
        return self

    def _plain_http_client_urls(self) -> list[str]:
        """Client-facing addresses that are not https, as configuration problems.

        Clients send bearer tokens to ``public_base_url``, upload originals
        (with GPS EXIF) through presigned forms signed for the client storage
        endpoint and load photos from ``storage.public_base_url``; browsers
        send credentials to the CORS origins. None of it may travel in clear
        text outside development and test.
        """
        problems: list[str] = []
        if self.public_base_url.scheme != "https":
            problems.append("public_base_url must be an https URL")
        if self.storage.client_endpoint_url and not _is_https(self.storage.client_endpoint_url):
            problems.append(
                "storage.presign_endpoint_url (or storage.endpoint_url when it is unset) "
                "must be an https URL"
            )
        if self.storage.public_base_url and not _is_https(self.storage.public_base_url):
            problems.append("storage.public_base_url must be an https URL")
        if any(origin != "*" and not _is_https(origin) for origin in self.cors_origins):
            problems.append("cors_origins must be https origins")
        return problems


def _is_https(url: str) -> bool:
    return urlsplit(url.strip()).scheme.lower() == "https"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached)."""
    return Settings()
