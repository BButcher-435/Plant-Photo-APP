"""Readiness aggregation, public summary and the per-process readiness cache."""

from __future__ import annotations

import asyncio

import pytest

from app.api.health import (
    CHECK_TIMEOUT_SECONDS,
    CheckFailedError,
    ReadinessCache,
    ReadinessCheck,
    ReadinessReport,
    evaluate_readiness,
)


async def _ok() -> str | None:
    return "fine"


async def _broken() -> str | None:
    msg = "connection to 10.0.0.12:5432 failed for user circuif"
    raise ConnectionError(msg)


async def _reported_failure() -> str | None:
    msg = "no worker heartbeat within 90s"
    raise CheckFailedError(msg)


async def _slow() -> str | None:
    await asyncio.sleep(5)
    return None


async def test_all_checks_passing_is_ok() -> None:
    report = await evaluate_readiness(
        (ReadinessCheck("db", critical=True, probe=_ok), ReadinessCheck("s3", False, _ok))
    )

    assert report.status == "ok"
    assert report.checks["db"].status == "ok"
    assert report.checks["db"].detail == "fine"
    assert report.checks["db"].latency_ms >= 0


async def test_non_critical_failure_degrades() -> None:
    report = await evaluate_readiness(
        (ReadinessCheck("db", True, _ok), ReadinessCheck("s3", False, _broken))
    )

    assert report.status == "degraded"
    assert report.checks["s3"].status == "fail"
    assert report.checks["s3"].critical is False


async def test_critical_failure_makes_unavailable() -> None:
    report = await evaluate_readiness(
        (ReadinessCheck("db", True, _broken), ReadinessCheck("s3", False, _ok))
    )

    assert report.status == "unavailable"


async def test_failure_detail_does_not_leak_error_messages() -> None:
    report = await evaluate_readiness((ReadinessCheck("db", True, _broken),))

    assert report.checks["db"].detail == "ConnectionError"


async def test_reported_failure_detail_is_kept() -> None:
    report = await evaluate_readiness((ReadinessCheck("workers", False, _reported_failure),))

    assert report.checks["workers"].detail == "no worker heartbeat within 90s"


async def test_slow_checks_time_out_independently() -> None:
    loop = asyncio.get_running_loop()
    started = loop.time()

    report = await evaluate_readiness(
        (ReadinessCheck("slow", False, _slow), ReadinessCheck("db", True, _ok)),
        timeout_seconds=0.1,
    )

    assert loop.time() - started < 1
    assert report.status == "degraded"
    assert report.checks["slow"].detail == "timed out after 0.1s"
    assert report.checks["db"].status == "ok"


def test_default_check_timeout_fits_a_one_second_probe() -> None:
    assert CHECK_TIMEOUT_SECONDS < 1


# --- public summary -------------------------------------------------------------


async def test_summary_keeps_only_statuses() -> None:
    report = await evaluate_readiness(
        (ReadinessCheck("db", True, _ok), ReadinessCheck("workers", False, _reported_failure))
    )

    summary = report.summary()

    assert summary.model_dump() == {
        "status": "degraded",
        "checks": {"db": {"status": "ok"}, "workers": {"status": "fail"}},
    }


# --- cache ----------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _CountingEvaluation:
    def __init__(self, *, delay: float = 0.0) -> None:
        self.calls = 0
        self._delay = delay

    async def __call__(self) -> ReadinessReport:
        self.calls += 1
        await asyncio.sleep(self._delay)
        return await evaluate_readiness((ReadinessCheck("db", True, _ok),))


async def test_cache_shares_one_evaluation_between_concurrent_callers() -> None:
    evaluation = _CountingEvaluation(delay=0.05)
    cache = ReadinessCache(evaluation, ttl_seconds=3)

    reports = await asyncio.gather(*(cache.get() for _ in range(50)))

    assert evaluation.calls == 1
    assert all(report is reports[0] for report in reports)


async def test_cache_reuses_the_report_until_it_expires() -> None:
    evaluation = _CountingEvaluation()
    clock = _Clock()
    cache = ReadinessCache(evaluation, ttl_seconds=3, clock=clock)

    first = await cache.get()
    clock.now += 2.9
    assert await cache.get() is first
    assert evaluation.calls == 1

    clock.now += 0.2
    assert await cache.get() is not first
    assert evaluation.calls == 2


async def test_cancelled_caller_does_not_cancel_the_shared_evaluation() -> None:
    evaluation = _CountingEvaluation(delay=0.1)
    cache = ReadinessCache(evaluation, ttl_seconds=3)

    impatient = asyncio.create_task(cache.get())
    await asyncio.sleep(0.01)
    patient = asyncio.create_task(cache.get())
    impatient.cancel()

    report = await patient
    assert report.status == "ok"
    assert evaluation.calls == 1
    assert impatient.cancelled()


async def test_failed_evaluation_is_retried_by_the_next_caller() -> None:
    attempts = 0

    async def flaky() -> ReadinessReport:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("boom")
        return await evaluate_readiness((ReadinessCheck("db", True, _ok),))

    cache = ReadinessCache(flaky, ttl_seconds=3)

    with pytest.raises(RuntimeError, match="boom"):
        await cache.get()
    assert (await cache.get()).status == "ok"
