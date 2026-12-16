"""The refresh-token purge task: registration, routing, schedule and retention.

The task runs eagerly (``apply``) through the real worker runtime with the
database work replaced; the purge against PostgreSQL is tested in
``tests/integration/auth/test_refresh_token_purge.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest

from app.workers import maintenance
from app.workers.base import CircuifTask
from app.workers.celery_app import (
    MAINTENANCE_QUEUE,
    REFRESH_TOKEN_PURGE_SCHEDULE,
    REFRESH_TOKEN_PURGE_TASK_NAME,
    TASK_MODULES,
    celery_app,
)
from app.workers.runtime import shutdown_runtime
from tests.logs import capture_module_logs


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


def test_the_purge_task_is_registered_on_the_maintenance_queue() -> None:
    assert "app.workers.maintenance" in TASK_MODULES
    assert "app.workers.maintenance" in celery_app.conf.include
    task = celery_app.tasks[REFRESH_TOKEN_PURGE_TASK_NAME]
    assert task.name == maintenance.purge_refresh_tokens.name == REFRESH_TOKEN_PURGE_TASK_NAME
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    route = celery_app.amqp.router.route({}, REFRESH_TOKEN_PURGE_TASK_NAME, (), {})
    assert route["queue"].name == MAINTENANCE_QUEUE


def test_the_purge_runs_daily_from_beat() -> None:
    entry = celery_app.conf.beat_schedule["refresh-token-purge"]

    assert entry["task"] == REFRESH_TOKEN_PURGE_TASK_NAME
    assert entry["schedule"] == REFRESH_TOKEN_PURGE_SCHEDULE
    assert "options" not in entry
    assert REFRESH_TOKEN_PURGE_SCHEDULE.remaining_estimate(
        REFRESH_TOKEN_PURGE_SCHEDULE.now()
    ) <= timedelta(days=1)


def test_the_task_purges_tokens_expired_for_thirty_days(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[timedelta] = []

    async def purge(session_factory: Any, *, older_than: timedelta) -> int:
        calls.append(older_than)
        return 12

    monkeypatch.setattr(maintenance, "purge_expired_refresh_tokens", purge)

    with capture_module_logs(maintenance) as logs:
        result = maintenance.purge_refresh_tokens.task.apply()

    assert result.successful()
    assert result.get() == 12
    assert calls == [timedelta(days=30)]
    assert {
        "event": "refresh_token_purge_completed",
        "deleted": 12,
        "retention_days": 30,
        "log_level": "info",
    } in logs
