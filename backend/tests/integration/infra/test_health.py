"""Health endpoints against the real database, Redis, RabbitMQ and moto S3."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import redis
from asgi_lifespan import LifespanManager

from app.core.config import Environment, Settings, StorageSettings
from app.core.storage import object_storage
from app.main import create_app
from app.workers.heartbeat import HEARTBEAT_STALE_FACTOR

pytestmark = pytest.mark.integration

_UNREACHABLE_PORT = 1


@pytest.fixture
def app_settings(settings: Settings, storage_settings: StorageSettings) -> Settings:
    return settings.model_copy(update={"storage": storage_settings})


@asynccontextmanager
async def _serve(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with (
        LifespanManager(app) as manager,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app), base_url="http://test"
        ) as client,
    ):
        yield client


def _with(settings: Settings, section: str, **values: str) -> Settings:
    current = getattr(settings, section)
    return settings.model_copy(update={section: current.model_copy(update=values)})


async def test_liveness(app_settings: Settings) -> None:
    async with _serve(app_settings) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_is_degraded_without_worker_heartbeat(
    app_settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    async with _serve(app_settings) as client:
        await object_storage.ensure_buckets()
        response = await client.get("/health/ready")

    max_age_seconds = app_settings.broker.heartbeat_interval_seconds * HEARTBEAT_STALE_FACTOR
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    checks = body["checks"]
    assert set(checks) == {"database", "redis", "storage", "broker", "worker_heartbeat"}
    for name in ("database", "redis", "storage", "broker"):
        assert checks[name]["status"] == "ok", (name, checks[name])
    assert checks["database"]["critical"] is True
    assert checks["database"]["detail"].startswith("postgis ")
    assert checks["worker_heartbeat"] == {
        "status": "fail",
        "critical": False,
        "latency_ms": checks["worker_heartbeat"]["latency_ms"],
        "detail": f"no worker heartbeat within {max_age_seconds:.0f}s",
    }


async def test_ready_is_ok_with_fresh_worker_heartbeat(
    app_settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    client_redis, key = heartbeat_hash
    now = datetime.now(UTC)
    client_redis.hset(
        key,
        mapping={
            "celery@worker-1": (now - timedelta(seconds=5)).isoformat(),
            "celery@gone": (now - timedelta(hours=1)).isoformat(),
        },
    )

    async with _serve(app_settings) as client:
        await object_storage.ensure_buckets()
        response = await client.get("/health/ready")

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "ok", body
    assert body["checks"]["worker_heartbeat"]["detail"].startswith("1 worker(s)")


async def test_ready_reports_stale_heartbeat(
    app_settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    client_redis, key = heartbeat_hash
    stale = datetime.now(UTC) - timedelta(
        seconds=app_settings.broker.heartbeat_interval_seconds * 4
    )
    client_redis.hset(key, "celery@slow", stale.isoformat())

    async with _serve(app_settings) as client:
        await object_storage.ensure_buckets()
        body = (await client.get("/health/ready")).json()

    assert body["checks"]["worker_heartbeat"]["status"] == "fail"


async def test_ready_is_degraded_when_storage_and_broker_are_down(
    app_settings: Settings,
) -> None:
    broken = _with(
        _with(app_settings, "broker", url=f"amqp://guest:guest@127.0.0.1:{_UNREACHABLE_PORT}//"),
        "storage",
        endpoint_url=f"http://127.0.0.1:{_UNREACHABLE_PORT}",
    )

    async with _serve(broken) as client:
        started = time.perf_counter()
        response = await client.get("/health/ready")
        elapsed = time.perf_counter() - started

    body = response.json()
    assert response.status_code == 200
    # No retry backoff against the dead storage: fits a 1 s probe timeout.
    assert elapsed < 1.0
    assert body["status"] == "degraded"
    assert body["checks"]["broker"]["status"] == "fail"
    assert body["checks"]["broker"]["detail"] == "OperationalError"
    assert body["checks"]["storage"]["status"] == "fail"
    assert body["checks"]["database"]["status"] == "ok"
    assert "127.0.0.1" not in response.text


async def test_ready_is_unavailable_when_redis_is_down(app_settings: Settings) -> None:
    broken = _with(app_settings, "redis", url=f"redis://127.0.0.1:{_UNREACHABLE_PORT}/0")

    async with _serve(broken) as client:
        response = await client.get("/health/ready")

    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "unavailable"
    assert body["checks"]["redis"]["status"] == "fail"
    assert body["checks"]["redis"]["critical"] is True


async def test_ready_is_unavailable_when_database_is_down(app_settings: Settings) -> None:
    broken = _with(
        app_settings,
        "database",
        url=f"postgresql+asyncpg://circuif:circuif@127.0.0.1:{_UNREACHABLE_PORT}/circuif_test",
    )

    async with _serve(broken) as client:
        response = await client.get("/health/ready")

    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "unavailable"
    assert body["checks"]["database"]["status"] == "fail"
    assert body["checks"]["redis"]["status"] == "ok"


async def test_ready_is_served_from_the_cache(
    app_settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    client_redis, key = heartbeat_hash

    async with _serve(app_settings) as client:
        await object_storage.ensure_buckets()
        first = (await client.get("/health/ready")).json()
        # A worker starts beating, but the cached report is still served.
        client_redis.hset(key, "celery@worker-1", datetime.now(UTC).isoformat())
        second = (await client.get("/health/ready")).json()

    assert first["checks"]["worker_heartbeat"]["status"] == "fail"
    assert second == first


async def test_ready_hides_details_in_production_like_environments(
    app_settings: Settings, heartbeat_hash: tuple[redis.Redis, str]
) -> None:
    # model_copy skips validation: only the environment-dependent output matters.
    production = app_settings.model_copy(update={"environment": Environment.PRODUCTION})

    async with _serve(production) as client:
        await object_storage.ensure_buckets()
        response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "degraded",
        "checks": {
            "database": {"status": "ok"},
            "redis": {"status": "ok"},
            "storage": {"status": "ok"},
            "broker": {"status": "ok"},
            "worker_heartbeat": {"status": "fail"},
        },
    }
    assert "postgis" not in response.text


async def test_production_readiness_still_answers_503(app_settings: Settings) -> None:
    broken = _with(app_settings, "redis", url=f"redis://127.0.0.1:{_UNREACHABLE_PORT}/0")
    production = broken.model_copy(update={"environment": Environment.PRODUCTION})

    async with _serve(production) as client:
        response = await client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["redis"] == {"status": "fail"}
