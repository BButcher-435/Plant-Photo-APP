"""The outbox Celery tasks: the relay never fails, the cleanup follows the settings.

The tasks run eagerly (``apply``) through the real worker runtime; the
database work is replaced, so no backing service is needed. The tasks
against PostgreSQL and RabbitMQ are in ``tests/integration/workers``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from kombu.exceptions import OperationalError

from app.core.config import get_settings
from app.events.publisher import CeleryDispatcher
from app.workers import outbox
from app.workers.runtime import shutdown_runtime
from tests.logs import capture_module_logs


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("broker down"),
        ConnectionRefusedError(111, "database refused"),
        SoftTimeLimitExceeded("the task exceeded its time budget"),
    ],
)
def test_the_relay_logs_failures_and_never_raises(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def failing_relay(*args: Any, **kwargs: Any) -> int:
        raise error

    monkeypatch.setattr(outbox, "relay_once", failing_relay)

    with capture_module_logs(outbox) as logs:
        result = outbox.relay.apply()

    assert result.successful()
    assert result.get() == 0
    assert {
        "event": "outbox_relay_failed",
        "error_type": type(error).__name__,
        "log_level": "warning",
    } in logs


def test_the_relay_uses_the_outbox_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def recording_relay(session_factory: Any, dispatcher: Any, **kwargs: Any) -> int:
        calls.append({"dispatcher": dispatcher, **kwargs})
        return 3

    monkeypatch.setattr(outbox, "relay_once", recording_relay)

    with capture_module_logs(outbox) as logs:
        assert outbox.relay.apply().get() == 3

    (call,) = calls
    settings = get_settings().outbox
    assert isinstance(call["dispatcher"], CeleryDispatcher)
    assert call["batch_size"] == settings.relay_batch_size
    assert call["settings"] == settings
    assert {"event": "outbox_relay_published", "count": 3, "log_level": "info"} in logs


async def test_the_cleanup_purges_with_the_retention_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, timedelta] = {}

    async def purge_published(session_factory: Any, *, older_than: timedelta) -> int:
        calls["published"] = older_than
        return 4

    async def purge_processed(session_factory: Any, *, older_than: timedelta) -> int:
        calls["processed"] = older_than
        return 9

    monkeypatch.setattr(outbox, "purge_published_events", purge_published)
    monkeypatch.setattr(outbox, "purge_processed_events", purge_processed)
    monkeypatch.setattr(outbox, "db", type("FakeDatabase", (), {"sessionmaker": None})())

    result = await outbox.cleanup_outbox()

    settings = get_settings().outbox
    assert result == {"published_deleted": 4, "processed_deleted": 9}
    assert calls == {
        "published": timedelta(days=settings.published_retention_days),
        "processed": timedelta(days=settings.processed_retention_days),
    }
