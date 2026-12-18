"""The account tasks: registration, retry bounds, the sweep never failing."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from celery.schedules import crontab

from app.core.config import Settings
from app.workers import account
from app.workers.base import CircuifTask
from app.workers.celery_app import (
    ACCOUNT_ERASURE_SWEEP_TASK_NAME,
    ACCOUNT_ERASURE_TASK_NAME,
    OBSERVATION_PRIVACY_TASK_NAME,
    TASK_MODULES,
    celery_app,
)
from app.workers.runtime import shutdown_runtime
from tests.logs import capture_module_logs


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


@pytest.mark.parametrize(
    ("task_name", "wrapper"),
    [
        (ACCOUNT_ERASURE_TASK_NAME, account.account_erasure),
        (OBSERVATION_PRIVACY_TASK_NAME, account.observation_privacy),
    ],
)
def test_the_consumer_tasks_are_registered_on_the_default_queue(
    task_name: str, wrapper: Any
) -> None:
    task = celery_app.tasks[task_name]

    assert "app.workers.account" in TASK_MODULES
    assert task is wrapper.task._get_current_object()
    assert task.name == wrapper.name == task_name
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "default"


def test_the_sweep_is_a_plain_maintenance_task() -> None:
    task = celery_app.tasks[ACCOUNT_ERASURE_SWEEP_TASK_NAME]

    assert task is account.account_erasure_sweep._get_current_object()
    assert task.ignore_result is True
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "maintenance"
    entry = celery_app.conf.beat_schedule["account-erasure-sweep"]
    assert entry["task"] == ACCOUNT_ERASURE_SWEEP_TASK_NAME
    assert entry["schedule"] == crontab(minute=37)


def test_the_retry_bounds_come_from_the_settings(settings: Settings) -> None:
    assert account.account_erasure.task.max_retries == settings.account.erasure_max_runs
    assert account.observation_privacy.task.max_retries == settings.outbox.max_attempts


def test_the_sweep_returns_its_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    budgets: list[float] = []

    async def sweep_run(*, budget_seconds: float) -> dict[str, int]:
        budgets.append(budget_seconds)
        return {"erased": 1, "incomplete": 0, "skipped": 2}

    monkeypatch.setattr(account, "sweep_run", sweep_run)

    result = account.account_erasure_sweep.apply()

    assert result.successful()
    assert result.get() == {"erased": 1, "incomplete": 0, "skipped": 2}
    assert len(budgets) == 1
    assert budgets[0] > 0


def test_a_failing_sweep_logs_the_error_type_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(**kwargs: Any) -> dict[str, int]:
        msg = "postgresql://user:secret@db/circuif refused"
        raise ConnectionError(msg)

    monkeypatch.setattr(account, "sweep_run", broken)

    with capture_module_logs(account) as logs:
        result = account.account_erasure_sweep.apply()

    assert result.successful()
    assert result.get() == {"erased": 0, "incomplete": 0, "skipped": 0}
    (failure,) = [entry for entry in logs if entry["event"] == "account_erasure_sweep_failed"]
    assert failure["error_type"] == "ConnectionError"
    assert "secret" not in repr(logs)
