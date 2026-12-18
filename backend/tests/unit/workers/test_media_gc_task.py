"""The media GC beat task: its three jobs in order, bounds from the settings, never failing.

The jobs themselves run against PostgreSQL and the object store in
``tests/integration/media/test_media_lifecycle.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.config import Settings
from app.workers import maintenance
from app.workers.runtime import shutdown_runtime
from tests.logs import capture_module_logs


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


def test_the_gc_runs_its_three_jobs_in_order(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def discard(session_factory: Any, **kwargs: Any) -> int:
        calls.append(("discard_orphaned_media", kwargs))
        return 2

    async def originals(session_factory: Any, **kwargs: Any) -> int:
        calls.append(("purge_attached_originals", kwargs))
        return 3

    async def objects(session_factory: Any, **kwargs: Any) -> int:
        calls.append(("purge_discarded_media", kwargs))
        return 4

    monkeypatch.setattr(maintenance, "discard_orphaned_media", discard)
    monkeypatch.setattr(maintenance, "purge_attached_originals", originals)
    monkeypatch.setattr(maintenance, "purge_discarded_media", objects)
    before = datetime.now(UTC)

    with capture_module_logs(maintenance) as logs:
        result = maintenance.media_gc.apply()

    assert result.successful()
    assert result.get() == {"discarded": 2, "originals_purged": 3, "objects_purged": 4}
    assert [name for name, _ in calls] == [
        "discard_orphaned_media",
        "purge_attached_originals",
        "purge_discarded_media",
    ]
    media = settings.media
    orphan_bound = calls[0][1]["created_before"]
    attached_bound = calls[1][1]["attached_before"]
    assert before - timedelta(seconds=media.orphan_grace_seconds + 5) < orphan_bound
    assert orphan_bound <= datetime.now(UTC) - timedelta(seconds=media.orphan_grace_seconds)
    assert attached_bound <= datetime.now(UTC) - timedelta(seconds=media.gc_interval_seconds)
    assert all(kwargs["batch_size"] == media.gc_batch_size for _, kwargs in calls)
    assert logs[-1]["event"] == "media_gc_completed"


def test_a_failing_gc_logs_the_error_type_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(session_factory: Any, **kwargs: Any) -> int:
        msg = "postgresql://user:secret@db/circuif refused"
        raise ConnectionError(msg)

    monkeypatch.setattr(maintenance, "discard_orphaned_media", broken)

    with capture_module_logs(maintenance) as logs:
        result = maintenance.media_gc.apply()

    assert result.successful()
    assert result.get() == {"discarded": 0, "originals_purged": 0, "objects_purged": 0}
    assert logs == [
        {"event": "media_gc_failed", "error_type": "ConnectionError", "log_level": "warning"}
    ]
