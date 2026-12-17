"""Celery dispatcher and relay kicks of the outbox publisher (no broker needed).

The relay loop itself (claiming, backoff, broker outages, concurrency) runs
against PostgreSQL and RabbitMQ in ``tests/integration/events/test_relay.py``.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from celery import Celery
from fastapi import BackgroundTasks
from kombu.exceptions import OperationalError

from app.core.config import Settings
from app.events import publisher
from app.events.enums import OutboxStatus
from app.events.events import ObservationSubmitted
from app.events.models import OutboxEvent
from app.events.publisher import (
    KICK_TIMEOUT_SECONDS,
    PUBLISH_RETRY_POLICY,
    PUBLISH_TIMEOUT_SECONDS,
    BrokerUnavailableError,
    CeleryDispatcher,
    broker_connection_errors,
    build_envelope,
    dispatch_task_id,
    request_relay,
    request_relay_sync,
    schedule_relay,
)
from app.events.subscriptions import Subscription
from app.workers.celery_app import RELAY_TASK_NAME
from tests.logs import capture_module_logs

_UNREACHABLE_BROKER = "amqp://guest:guest@127.0.0.1:1//"
_KICK_OPTIONS = {
    "ignore_result": True,
    "retry": False,
    "timeout": KICK_TIMEOUT_SECONDS,
    "confirm_timeout": KICK_TIMEOUT_SECONDS,
}
_SUBSCRIPTION = Subscription("verification", "circuif.verification.verify_observation")


class RecordingApp:
    """A Celery app whose ``send_task`` records calls (optionally failing or blocking)."""

    def __init__(self) -> None:
        # The production transport (py-amqp); nothing ever connects to it.
        self._app = Celery("publisher-tests", broker=_UNREACHABLE_BROKER, set_as_current=False)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error: BaseException | None = None
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def connection_for_write(self) -> Any:
        return self._app.connection_for_write()

    def send_task(self, name: str, **options: Any) -> None:
        self.calls.append((name, options))
        self.entered.set()
        self.release.wait(10)
        if self.error is not None:
            raise self.error


@pytest.fixture
def fake_app() -> Iterator[RecordingApp]:
    app = RecordingApp()
    yield app
    app.release.set()


def _row() -> OutboxEvent:
    event = ObservationSubmitted(
        observation_id=uuid.uuid4(), user_id=uuid.uuid4(), media_id=uuid.uuid4()
    )
    return OutboxEvent(
        id=uuid.uuid4(),
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id(),
        event_type=event.event_type,
        event_version=event.event_version,
        payload=event.model_dump(mode="json"),
        headers={"correlation_id": "req-7", "causation_id": None},
        occurred_at=datetime(2026, 4, 12, 9, 30, tzinfo=UTC),
        attempts=0,
        status=OutboxStatus.PENDING,
    )


def _kicks_on(settings: Settings, enabled: bool = True) -> Settings:
    return settings.model_copy(
        update={"outbox": settings.outbox.model_copy(update={"kick_on_commit": enabled})}
    )


# --- CeleryDispatcher --------------------------------------------------------------


async def test_dispatch_sends_the_envelope_with_a_deterministic_task_id(
    fake_app: RecordingApp,
) -> None:
    row = _row()
    dispatcher = CeleryDispatcher(fake_app)  # type: ignore[arg-type]

    await dispatcher.dispatch(row, _SUBSCRIPTION)
    await dispatcher.dispatch(row, _SUBSCRIPTION)

    first, second = fake_app.calls
    assert first == second  # a re-publish keeps the task id
    name, options = first
    assert name == "circuif.verification.verify_observation"
    assert options == {
        "kwargs": {"envelope": build_envelope(row)},
        "task_id": dispatch_task_id(row.id, "verification"),
        "ignore_result": True,
        "retry": True,
        "retry_policy": PUBLISH_RETRY_POLICY,
        "timeout": PUBLISH_TIMEOUT_SECONDS,
        "confirm_timeout": PUBLISH_TIMEOUT_SECONDS,
    }


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("connection refused"),
        ConnectionRefusedError(111, "refused"),
        # A publish (or its confirm) that timed out.
        TimeoutError("timed out"),
    ],
)
async def test_connection_failures_mean_the_broker_is_unavailable(
    fake_app: RecordingApp, error: Exception
) -> None:
    fake_app.error = error
    dispatcher = CeleryDispatcher(fake_app)  # type: ignore[arg-type]

    with pytest.raises(BrokerUnavailableError) as raised:
        await dispatcher.dispatch(_row(), _SUBSCRIPTION)

    # A fixed text: never the broker's message.
    assert str(raised.value) == f"{type(error).__name__}: the broker is unreachable"


async def test_other_failures_are_row_specific(fake_app: RecordingApp) -> None:
    fake_app.error = ValueError("cannot serialise")
    dispatcher = CeleryDispatcher(fake_app)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="cannot serialise"):
        await dispatcher.dispatch(_row(), _SUBSCRIPTION)


def test_connection_errors_include_the_transport_errors() -> None:
    app = Celery("publisher-tests", broker=_UNREACHABLE_BROKER, set_as_current=False)

    errors = broker_connection_errors(app)

    assert OperationalError in errors
    assert any(issubclass(ConnectionRefusedError, error) for error in errors)
    assert not any(issubclass(ValueError, error) for error in errors)


# --- Kicks -------------------------------------------------------------------


async def test_request_relay_sends_one_fire_and_forget_kick(
    fake_app: RecordingApp, settings: Settings
) -> None:
    sent = await request_relay(_kicks_on(settings), app=fake_app)  # type: ignore[arg-type]

    assert sent is True
    assert fake_app.calls == [(RELAY_TASK_NAME, _KICK_OPTIONS)]


async def test_request_relay_does_nothing_when_kicks_are_off(
    fake_app: RecordingApp, settings: Settings
) -> None:
    sent = await request_relay(_kicks_on(settings, enabled=False), app=fake_app)  # type: ignore[arg-type]

    assert sent is False
    assert fake_app.calls == []


async def test_only_one_kick_is_in_flight(fake_app: RecordingApp, settings: Settings) -> None:
    settings = _kicks_on(settings)
    fake_app.release.clear()
    first = asyncio.create_task(request_relay(settings, app=fake_app))  # type: ignore[arg-type]
    assert await asyncio.to_thread(fake_app.entered.wait, 10)

    with capture_module_logs(publisher) as logs:
        skipped = await request_relay(settings, app=fake_app)  # type: ignore[arg-type]
    fake_app.release.set()

    assert skipped is False
    assert await first is True
    assert len(fake_app.calls) == 1
    assert [log["event"] for log in logs] == ["outbox_relay_kick_skipped"]
    # The slot is free again.
    assert await request_relay(settings, app=fake_app) is True  # type: ignore[arg-type]


async def test_kick_failures_are_logged_never_raised(
    fake_app: RecordingApp, settings: Settings
) -> None:
    fake_app.error = OperationalError("amqp://circuif:secret@rabbitmq unreachable")

    with capture_module_logs(publisher) as logs:
        sent = await request_relay(_kicks_on(settings), app=fake_app)  # type: ignore[arg-type]

    assert sent is False
    assert logs == [
        {
            "event": "outbox_relay_kick_failed",
            "error_type": "OperationalError",
            "log_level": "warning",
        }
    ]


def test_the_worker_variant_kicks_synchronously(fake_app: RecordingApp, settings: Settings) -> None:
    assert request_relay_sync(_kicks_on(settings), app=fake_app) is True  # type: ignore[arg-type]
    assert request_relay_sync(_kicks_on(settings, False), app=fake_app) is False  # type: ignore[arg-type]
    fake_app.error = OSError("broker down")
    with capture_module_logs(publisher) as logs:
        assert request_relay_sync(_kicks_on(settings), app=fake_app) is False  # type: ignore[arg-type]

    assert len(fake_app.calls) == 2
    assert all(call == (RELAY_TASK_NAME, _KICK_OPTIONS) for call in fake_app.calls)
    assert logs[0]["event"] == "outbox_relay_kick_failed"
    assert logs[0]["error_type"] == "OSError"


def test_schedule_relay_runs_the_kick_after_the_response(settings: Settings) -> None:
    enabled = BackgroundTasks()
    disabled = BackgroundTasks()

    schedule_relay(enabled, _kicks_on(settings))
    schedule_relay(disabled, _kicks_on(settings, enabled=False))

    (task,) = enabled.tasks
    assert task.func is request_relay
    assert task.args == (_kicks_on(settings),)
    assert disabled.tasks == []
