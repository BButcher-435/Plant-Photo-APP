"""Liveness and readiness probes.

``/health/live`` only proves the process serves HTTP (restart if it fails).
``/health/ready`` checks dependencies concurrently, each bounded by
``CHECK_TIMEOUT_SECONDS``, and answers 503 only when a *critical* dependency
(PostgreSQL, Redis) is down - i.e. when this replica cannot serve requests
and should be taken out of the load balancer. Storage, the broker and the
background workers degrade individual features, not the API as a whole, so
their failure is reported as ``degraded`` with 200.

Cost and exposure. The endpoint is unauthenticated, so:

* One evaluation is shared per process for ``READINESS_CACHE_SECONDS``
  (single flight): probe or attacker traffic cannot turn into a database
  query, S3 requests and a fresh AMQP handshake per request.
* Every check fails within ``CHECK_TIMEOUT_SECONDS`` (storage through a
  no-retry client), so an evaluation always fits a 1 s orchestrator probe
  timeout. Configure probes with ``timeoutSeconds >= 1``.
* Failure details are an error class name or a fixed message, never hostnames
  or credentials. Outside development/test only the status of each check is
  returned: component versions, latencies and worker details are left out
  (they are logged instead). Still, ``/health/*`` should be reachable only
  from the load balancer or orchestrator.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import structlog
from fastapi import APIRouter, Request, Response, status
from kombu import Connection
from pydantic import BaseModel, ConfigDict

from app.core.config import Settings
from app.core.db import db
from app.core.redis import redis_manager
from app.core.storage import object_storage
from app.workers.heartbeat import heartbeat_key, heartbeat_max_age, parse_heartbeats

# Below the common 1 s probe timeout, with room for the HTTP round trip.
CHECK_TIMEOUT_SECONDS = 0.8
READINESS_CACHE_SECONDS = 3.0

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/health", tags=["health"])

ReadinessStatus = Literal["ok", "degraded", "unavailable"]
CheckStatus = Literal["ok", "fail"]


class CheckFailedError(Exception):
    """A probe failure whose message is safe to return to the caller."""


class CheckResult(BaseModel):
    status: CheckStatus
    critical: bool
    latency_ms: float
    detail: str | None = None


class CheckSummary(BaseModel):
    # Forbidding extra fields keeps the response-model union unambiguous: a
    # full CheckResult can never be serialised as a summary, or vice versa.
    model_config = ConfigDict(extra="forbid")

    status: CheckStatus


class ReadinessSummary(BaseModel):
    """What staging/production expose: the status of each check, nothing else."""

    status: ReadinessStatus
    checks: dict[str, CheckSummary]


class ReadinessReport(BaseModel):
    """Full report (development and test environments)."""

    status: ReadinessStatus
    checks: dict[str, CheckResult]

    def summary(self) -> ReadinessSummary:
        return ReadinessSummary(
            status=self.status,
            checks={name: CheckSummary(status=check.status) for name, check in self.checks.items()},
        )


class LivenessReport(BaseModel):
    status: Literal["ok"] = "ok"


Probe = Callable[[], Awaitable[str | None]]


@dataclass(frozen=True, slots=True)
class ReadinessCheck:
    name: str
    critical: bool
    probe: Probe


async def _probe_database() -> str | None:
    info = await db.ping()
    return f"postgis {info['postgis']}"


async def _probe_redis() -> str | None:
    await redis_manager.ping()
    return None


async def _probe_storage() -> str | None:
    # A single attempt with short timeouts (no botocore retry backoff).
    await object_storage.ping()
    return None


def _connect_broker(url: str, timeout: float) -> None:
    # A single attempt: kombu's default retry would sleep past the check timeout.
    with Connection(url, connect_timeout=timeout) as connection:
        connection.ensure_connection(max_retries=0)


def _broker_probe(settings: Settings) -> Probe:
    async def probe() -> str | None:
        # kombu/py-amqp are synchronous: keep the event loop free. The thread
        # may outlive a timed-out check by up to the connect timeout; the
        # readiness cache bounds how many such threads can exist.
        await asyncio.to_thread(_connect_broker, settings.broker.url, CHECK_TIMEOUT_SECONDS)
        return None

    return probe


def _worker_heartbeat_probe(settings: Settings) -> Probe:
    async def probe() -> str | None:
        raw = await redis_manager.client.hgetall(heartbeat_key(settings.redis.key_prefix))
        max_age = heartbeat_max_age(settings)
        now = datetime.now(UTC)
        ages = sorted(now - beat for beat in parse_heartbeats(raw).values())
        fresh = [age for age in ages if age <= max_age]
        if not fresh:
            msg = f"no worker heartbeat within {max_age.total_seconds():.0f}s"
            raise CheckFailedError(msg)
        return f"{len(fresh)} worker(s), last heartbeat {fresh[0].total_seconds():.0f}s ago"

    return probe


def readiness_checks(settings: Settings) -> tuple[ReadinessCheck, ...]:
    return (
        ReadinessCheck("database", critical=True, probe=_probe_database),
        ReadinessCheck("redis", critical=True, probe=_probe_redis),
        ReadinessCheck("storage", critical=False, probe=_probe_storage),
        ReadinessCheck("broker", critical=False, probe=_broker_probe(settings)),
        ReadinessCheck("worker_heartbeat", critical=False, probe=_worker_heartbeat_probe(settings)),
    )


async def _run_check(check: ReadinessCheck, timeout_seconds: float) -> CheckResult:
    started = time.perf_counter()
    try:
        detail = await asyncio.wait_for(check.probe(), timeout=timeout_seconds)
        outcome: CheckStatus = "ok"
    except TimeoutError:
        outcome, detail = "fail", f"timed out after {timeout_seconds:.1f}s"
        logger.warning("readiness_check_failed", check=check.name, error=detail)
    except CheckFailedError as exc:
        outcome, detail = "fail", str(exc)
        logger.warning("readiness_check_failed", check=check.name, error=detail)
    except Exception as exc:  # any failure is a check result, never a 500
        outcome, detail = "fail", type(exc).__name__
        logger.warning("readiness_check_failed", check=check.name, error=repr(exc))
    return CheckResult(
        status=outcome,
        critical=check.critical,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
        detail=detail,
    )


async def evaluate_readiness(
    checks: tuple[ReadinessCheck, ...], *, timeout_seconds: float = CHECK_TIMEOUT_SECONDS
) -> ReadinessReport:
    results = await asyncio.gather(*(_run_check(check, timeout_seconds) for check in checks))
    by_name = {check.name: result for check, result in zip(checks, results, strict=True)}
    failed = [result for result in results if result.status == "fail"]
    overall: ReadinessStatus
    if any(result.critical for result in failed):
        overall = "unavailable"
    elif failed:
        overall = "degraded"
    else:
        overall = "ok"
    return ReadinessReport(status=overall, checks=by_name)


class ReadinessCache:
    """Shares one readiness evaluation between callers for ``ttl_seconds``.

    Single flight: while an evaluation runs, every caller awaits that same
    task. It is shielded, so a caller that disconnects does not cancel the
    evaluation the others are waiting for.
    """

    def __init__(
        self,
        evaluate: Callable[[], Awaitable[ReadinessReport]],
        *,
        ttl_seconds: float = READINESS_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._evaluate = evaluate
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._report: ReadinessReport | None = None
        self._expires_at = 0.0
        self._refresh: asyncio.Task[ReadinessReport] | None = None

    async def get(self) -> ReadinessReport:
        if self._report is not None and self._clock() < self._expires_at:
            return self._report
        if self._refresh is None:
            self._refresh = asyncio.create_task(self._run())
        return await asyncio.shield(self._refresh)

    async def _run(self) -> ReadinessReport:
        try:
            report = await self._evaluate()
            self._report = report
            self._expires_at = self._clock() + self._ttl_seconds
            return report
        finally:
            self._refresh = None


def build_readiness_cache(settings: Settings) -> ReadinessCache:
    checks = readiness_checks(settings)

    async def evaluate() -> ReadinessReport:
        return await evaluate_readiness(checks)

    return ReadinessCache(evaluate)


@router.get("/live", response_model=LivenessReport, summary="Liveness probe")
async def live() -> LivenessReport:
    return LivenessReport()


@router.get(
    "/ready",
    response_model=ReadinessReport | ReadinessSummary,
    summary="Readiness probe",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessReport | ReadinessSummary}},
)
async def ready(request: Request, response: Response) -> ReadinessReport | ReadinessSummary:
    settings: Settings = request.app.state.settings
    cache: ReadinessCache = request.app.state.readiness
    report = await cache.get()
    if report.status == "unavailable":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report.summary() if settings.is_production_like else report
