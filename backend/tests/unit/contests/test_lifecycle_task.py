"""The contest beat task never fails and stops starting work before its budget ends."""

from __future__ import annotations

from typing import Any

import pytest

from app.workers import contests as contest_tasks
from tests.logs import capture_module_logs


def test_the_stop_time_leaves_a_margin() -> None:
    assert contest_tasks.stop_after(55.0) == 45.0
    assert contest_tasks.stop_after(10.0) == 5.0


def test_the_beat_task_logs_and_returns_on_any_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*, budget_seconds: float | None = None) -> dict[str, int]:
        msg = "postgres://user:secret@db/circuif is down"
        raise ConnectionError(msg)

    monkeypatch.setattr(contest_tasks, "lifecycle_run", broken)

    with capture_module_logs(contest_tasks) as logs:
        counts: Any = contest_tasks.contest_lifecycle.apply().get()

    assert counts == {"activated": 0, "finished": 0, "finalized": 0, "skipped": 0, "failures": 1}
    (entry,) = [log for log in logs if log["event"] == "contest_lifecycle_failed"]
    assert entry["error_type"] == "ConnectionError"
    assert "secret" not in str(logs)


def test_the_beat_task_returns_the_run_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run(*, budget_seconds: float | None = None) -> dict[str, int]:
        assert budget_seconds is not None
        return {"activated": 1, "finished": 2, "finalized": 1, "skipped": 0, "failures": 0}

    monkeypatch.setattr(contest_tasks, "lifecycle_run", run)

    assert contest_tasks.contest_lifecycle.apply().get() == {
        "activated": 1,
        "finished": 2,
        "finalized": 1,
        "skipped": 0,
        "failures": 0,
    }
