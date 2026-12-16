"""The verification Celery tasks: registration, routing, retries, failure hook, start-up.

The task bodies run through the real worker runtime (``task.run``); the
pipeline itself is replaced, so no backing service is needed. The pipeline
against PostgreSQL and S3 is covered by
``tests/integration/observations/verification``.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from celery.exceptions import Reject, Retry, SoftTimeLimitExceeded

from app.core.config import Settings, get_settings
from app.events.publisher import PUBLISH_RETRY_POLICY, PUBLISH_TIMEOUT_SECONDS
from app.modules.observations.verification import pipeline
from app.modules.observations.verification.pipeline import HandlingResult, ReconcileReport
from app.workers import verify
from app.workers.base import CircuifTask
from app.workers.celery_app import (
    RECONCILE_INTERVAL_SECONDS,
    RECONCILE_TASK_NAME,
    TASK_MODULES,
    VERIFY_TASK_NAME,
    celery_app,
    create_celery_app,
)
from app.workers.runtime import RetryRequested, TaskRetryError, shutdown_runtime
from tests.logs import capture_module_logs

ENVELOPE: dict[str, Any] = {
    "event_id": "0193b7c4-0000-7000-8000-000000000001",
    "event_type": "observation.submitted",
    "payload": {"observation_id": "0193b7c4-0000-7000-8000-0000000000aa"},
}


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


def test_the_verify_task_is_registered_with_the_verification_policy(settings: Settings) -> None:
    task = celery_app.tasks[VERIFY_TASK_NAME]

    assert "app.workers.verify" in TASK_MODULES
    assert "app.workers.verify" in celery_app.conf.include
    assert task is verify.verify_observation.task._get_current_object()
    assert task.name == verify.verify_observation.name == "circuif.verification.verify_observation"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.verification.max_attempts
    assert task.soft_time_limit == settings.broker.task_soft_time_limit_seconds
    assert task.time_limit == settings.broker.task_time_limit_seconds
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "verification"


def test_the_verify_task_consumes_the_submitted_event_subscription() -> None:
    subscription = pipeline._verification_subscription()

    assert (subscription.consumer, subscription.task_name) == ("verification", VERIFY_TASK_NAME)
    assert subscription.queue == "verification"
    assert subscription.consumer == pipeline.VERIFICATION_CONSUMER


def test_the_reconcile_task_runs_on_maintenance_every_five_minutes(settings: Settings) -> None:
    task = celery_app.tasks[RECONCILE_TASK_NAME]

    assert task is verify.reconcile._get_current_object()
    assert task.name == "circuif.verification.reconcile"
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "maintenance"
    app = create_celery_app(settings)
    try:
        entry = app.conf.beat_schedule["verification-reconcile"]
    finally:
        celery_app.set_current()
    assert entry == {"task": RECONCILE_TASK_NAME, "schedule": RECONCILE_INTERVAL_SECONDS}
    assert RECONCILE_INTERVAL_SECONDS == 300


async def test_the_handler_stays_a_plain_coroutine_function(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[dict[str, Any]] = []

    async def handle(envelope: dict[str, Any], **kwargs: Any) -> HandlingResult:
        received.append(envelope)
        return HandlingResult.VERIFIED

    monkeypatch.setattr(verify, "handle_observation_submitted", handle)

    await verify.verify_observation(envelope=ENVELOPE)

    assert received == [ENVELOPE]


def test_a_retry_request_retries_the_task_with_the_same_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handle(envelope: dict[str, Any], **kwargs: Any) -> HandlingResult:
        raise RetryRequested(countdown=20.0, reason="ClassifierUnavailableError: down")

    calls: list[dict[str, Any]] = []

    def fake_retry(**options: Any) -> Retry:
        calls.append(options)
        raise Retry("retrying")

    task = verify.verify_observation.task
    monkeypatch.setattr(verify, "handle_observation_submitted", handle)
    monkeypatch.setattr(task, "retry", fake_retry)

    with pytest.raises(Retry):
        task.run(envelope=ENVELOPE)

    (options,) = calls
    assert options["countdown"] == 20.0
    assert options["kwargs"] == {"envelope": ENVELOPE}
    assert options["max_retries"] == get_settings().verification.max_attempts
    assert isinstance(options["exc"], TaskRetryError)
    assert str(options["exc"]) == "ClassifierUnavailableError: down"


def test_a_malformed_envelope_is_rejected_without_requeue() -> None:
    with pytest.raises(Reject) as rejected:
        verify.verify_observation.task.run(envelope={"event_type": "observation.submitted"})

    assert rejected.value.requeue is False  # type: ignore[attr-defined]
    assert rejected.value.reason == "malformed event envelope"  # type: ignore[attr-defined]


def test_the_failure_hook_only_logs_the_observation_and_the_error_type() -> None:
    error = RuntimeError("SELECT ... latitude 38.5777116")

    with capture_module_logs(verify) as logs:
        verify.log_verify_failure(None, error, "task-1", (), {"envelope": ENVELOPE}, None)
        # Celery may call it twice: nothing but another log line.
        verify.log_verify_failure(None, error, "task-1", (), {"envelope": ENVELOPE}, None)

    assert (
        logs
        == [
            {
                "event": "verification_task_failed",
                "task_id": "task-1",
                "observation_id": "0193b7c4-0000-7000-8000-0000000000aa",
                "error_type": "RuntimeError",
                "log_level": "error",
            }
        ]
        * 2
    )


def test_the_failure_hook_is_installed_on_the_verify_task() -> None:
    task = celery_app.tasks[VERIFY_TASK_NAME]

    assert type(task).on_failure is verify.log_verify_failure


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"envelope": ENVELOPE}, "0193b7c4-0000-7000-8000-0000000000aa"),
        ({"envelope": {"payload": {"observation_id": "not-a-uuid"}}}, None),
        ({"envelope": {"payload": {"observation_id": 7}}}, None),
        ({"envelope": {"payload": "x"}}, None),
        ({"envelope": "x"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_the_observation_id_is_read_defensively(
    kwargs: dict[str, Any] | None, expected: str | None
) -> None:
    assert verify.envelope_observation_id(kwargs) == expected


def test_reconcile_runs_with_the_celery_sender_and_returns_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_reconcile(session_factory: Any, **kwargs: Any) -> ReconcileReport:
        calls.append(kwargs)
        return ReconcileReport(resent=2, visibility_fixed=1)

    monkeypatch.setattr(verify, "reconcile_verifications", fake_reconcile)

    with capture_module_logs(verify) as logs:
        result = verify.reconcile.run()

    assert result == ReconcileReport(resent=2, visibility_fixed=1).as_dict()
    (call,) = calls
    assert call["send_task"] is verify.send_verify_task
    assert call["settings"] == get_settings()
    assert logs[0]["event"] == "verification_reconcile_completed"
    assert logs[0]["resent"] == 2


def test_reconcile_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing(*args: Any, **kwargs: Any) -> ReconcileReport:
        raise ConnectionRefusedError(111, "database refused")

    monkeypatch.setattr(verify, "reconcile_verifications", failing)

    with capture_module_logs(verify) as logs:
        result = verify.reconcile.run()

    assert result == ReconcileReport(failures=1).as_dict()
    assert logs == [
        {
            "event": "verification_reconcile_run_failed",
            "error_type": "ConnectionRefusedError",
            "log_level": "warning",
        }
    ]


def test_a_reconcile_run_over_its_budget_is_logged_never_dead_lettered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A backlog longer than the budget: run_async raises SoftTimeLimitExceeded
    # outside the coroutine. The task must still succeed (an acks_late task
    # that fails is rejected and dead-lettered), and the next tick goes on.
    async def slow(*args: Any, **kwargs: Any) -> ReconcileReport:
        await asyncio.sleep(10)
        return ReconcileReport()

    monkeypatch.setattr(verify, "reconcile_verifications", slow)
    monkeypatch.setattr(verify.reconcile, "soft_time_limit", 2)

    with capture_module_logs(verify) as logs:
        result = verify.reconcile.apply()

    assert result.state == "SUCCESS"
    assert result.result == ReconcileReport(failures=1).as_dict()
    assert logs == [
        {
            "event": "verification_reconcile_run_failed",
            "error_type": "SoftTimeLimitExceeded",
            "log_level": "warning",
        }
    ]


def test_celerys_soft_limit_signal_inside_reconcile_is_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def interrupted(*args: Any, **kwargs: Any) -> ReconcileReport:
        raise SoftTimeLimitExceeded

    monkeypatch.setattr(verify, "reconcile_verifications", interrupted)

    assert verify.reconcile.apply().result == ReconcileReport(failures=1).as_dict()


def test_reconcile_gets_a_deadline_before_its_budget_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadlines: list[float | None] = []

    async def record(session_factory: Any, **kwargs: Any) -> ReconcileReport:
        deadlines.append(kwargs["deadline"])
        return ReconcileReport()

    monkeypatch.setattr(verify, "reconcile_verifications", record)
    monkeypatch.setattr(verify.reconcile, "soft_time_limit", 60)
    started = time.monotonic()

    verify.reconcile.apply()

    (deadline,) = deadlines
    assert deadline is not None
    # Budget 55 s (soft limit minus the runtime margin), new work stops 10 s earlier.
    assert started + 44 <= deadline <= time.monotonic() + 45


def test_the_stop_margin_leaves_half_of_a_short_budget() -> None:
    assert verify.stop_after(55.0) == 55.0 - verify.RECONCILE_STOP_MARGIN_SECONDS
    assert verify.stop_after(12.0) == 6.0


async def test_reconcile_without_a_budget_has_no_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadlines: list[float | None] = []

    async def record(session_factory: Any, **kwargs: Any) -> ReconcileReport:
        deadlines.append(kwargs["deadline"])
        return ReconcileReport()

    monkeypatch.setattr(verify, "reconcile_verifications", record)
    monkeypatch.setattr(verify, "db", SimpleNamespace(sessionmaker=None))

    assert await verify.reconcile_run() == ReconcileReport().as_dict()
    assert deadlines == [None]


def test_the_celery_sender_publishes_with_confirms_and_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    def record(name: str, **options: Any) -> None:
        sent.append((name, options))

    monkeypatch.setattr(celery_app, "send_task", record)
    task_id = str(uuid.uuid4())

    verify.send_verify_task(VERIFY_TASK_NAME, ENVELOPE, task_id)

    assert sent == [
        (
            VERIFY_TASK_NAME,
            {
                "kwargs": {"envelope": ENVELOPE},
                "task_id": task_id,
                "ignore_result": True,
                "retry": True,
                "retry_policy": PUBLISH_RETRY_POLICY,
                "timeout": PUBLISH_TIMEOUT_SECONDS,
                "confirm_timeout": PUBLISH_TIMEOUT_SECONDS,
            },
        )
    ]


def test_worker_start_up_loads_the_adapters_once() -> None:
    pipeline.default_deps.cache_clear()
    try:
        verify.load_verification_dependencies()
        loaded = pipeline.default_deps.cache_info().currsize
        assert loaded == 1
    finally:
        pipeline.default_deps.cache_clear()


def test_an_invalid_adapter_configuration_stops_the_worker_at_start_up(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    broken = settings.model_copy(
        update={
            "verification": settings.verification.model_copy(
                update={"external_reference": "no-such-source"}
            )
        }
    )
    monkeypatch.setattr(pipeline, "get_settings", lambda: broken)
    pipeline.default_deps.cache_clear()
    try:
        with capture_module_logs(verify) as logs, pytest.raises(SystemExit) as stopped:
            verify.load_verification_dependencies()
    finally:
        pipeline.default_deps.cache_clear()

    assert stopped.value.code == 1
    (log,) = logs
    assert log["event"] == "verification_dependencies_invalid"
    assert log["log_level"] == "critical"
    assert "no-such-source" in log["error"]
