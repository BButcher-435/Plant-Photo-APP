"""The journal and notification tasks: registration, routing, retries, the purge beat task.

The task bodies run through the real worker runtime (``task.run``); the
consumers are replaced, so no backing service is needed. The consumers
against PostgreSQL are covered by ``tests/integration/agenda`` and
``tests/integration/notifications``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from celery.exceptions import Reject, Retry
from celery.schedules import crontab

from app.core.config import Settings
from app.events.subscriptions import subscriptions_for
from app.modules.agenda import consumers as agenda_consumers
from app.modules.notifications import consumers as notification_consumers
from app.workers import projections
from app.workers.base import CircuifTask
from app.workers.celery_app import (
    AGENDA_TASK_NAME,
    NOTIFICATIONS_PURGE_SCHEDULE,
    NOTIFICATIONS_PURGE_TASK_NAME,
    NOTIFICATIONS_TASK_NAME,
    TASK_MODULES,
    celery_app,
    create_celery_app,
)
from app.workers.runtime import RetryRequested, TaskRetryError, shutdown_runtime
from tests.logs import capture_module_logs

ENVELOPE: dict[str, Any] = {
    "event_id": "0193b7c4-0000-7000-8000-000000000001",
    "event_type": "observation.verified",
    "payload": {"observation_id": "0193b7c4-0000-7000-8000-0000000000aa"},
}

AGENDA_EVENTS = {
    "observation.verified",
    "observation.deleted",
    "observation.verification_revoked",
    "observation.visibility_changed",
}
NOTIFICATION_EVENTS = {
    "observation.verified",
    "observation.rejected",
    "observation.review_requested",
    "observation.verification_revoked",
    "badge.awarded",
    "contest.finalized",
    "post.liked",
    "comment.published",
    "follow.created",
    "follow.accepted",
    "message.sent",
    "support.ticket_answered",
    "announcement.published",
}


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


@pytest.mark.parametrize(
    ("task_name", "wrapper"),
    [(AGENDA_TASK_NAME, projections.agenda), (NOTIFICATIONS_TASK_NAME, projections.notifications)],
)
def test_the_consumer_tasks_are_registered_on_the_default_queue(
    settings: Settings, task_name: str, wrapper: Any
) -> None:
    task = celery_app.tasks[task_name]

    assert "app.workers.projections" in TASK_MODULES
    assert "app.workers.projections" in celery_app.conf.include
    assert task is wrapper.task._get_current_object()
    assert task.name == wrapper.name == task_name
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert task.acks_late is True
    assert task.max_retries == settings.outbox.max_attempts
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "default"


def test_task_names_follow_the_contract() -> None:
    assert AGENDA_TASK_NAME == "circuif.default.agenda"
    assert NOTIFICATIONS_TASK_NAME == "circuif.default.notifications"
    assert NOTIFICATIONS_PURGE_TASK_NAME == "circuif.maintenance.notifications_purge"


@pytest.mark.parametrize(
    ("consumer", "task_name", "events", "handlers"),
    [
        ("agenda", AGENDA_TASK_NAME, AGENDA_EVENTS, agenda_consumers.HANDLERS),
        (
            "notifications",
            NOTIFICATIONS_TASK_NAME,
            NOTIFICATION_EVENTS,
            notification_consumers.HANDLERS,
        ),
    ],
)
def test_each_consumer_subscribes_exactly_to_the_events_it_handles(
    consumer: str, task_name: str, events: set[str], handlers: Any
) -> None:
    subscribed = {
        event_type
        for event_type in (*AGENDA_EVENTS, *NOTIFICATION_EVENTS, "observation.submitted")
        for subscription in subscriptions_for(event_type)
        if subscription.consumer == consumer
    }

    assert subscribed == events
    assert set(handlers) == events
    for event_type in events:
        (subscription,) = [
            entry for entry in subscriptions_for(event_type) if entry.consumer == consumer
        ]
        assert subscription.task_name == task_name
        assert subscription.queue == "default"
    assert agenda_consumers.AGENDA_CONSUMER == "agenda"
    assert notification_consumers.NOTIFICATIONS_CONSUMER == "notifications"


async def test_the_handlers_stay_plain_coroutine_functions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[tuple[str, dict[str, Any]]] = []

    async def agenda(envelope: dict[str, Any], **kwargs: Any) -> None:
        received.append(("agenda", envelope))

    async def notifications(envelope: dict[str, Any], **kwargs: Any) -> None:
        received.append(("notifications", envelope))

    monkeypatch.setattr(projections, "handle_agenda_event", agenda)
    monkeypatch.setattr(projections, "handle_notification_event", notifications)

    await projections.agenda(envelope=ENVELOPE)
    await projections.notifications(envelope=ENVELOPE)

    assert received == [("agenda", ENVELOPE), ("notifications", ENVELOPE)]


@pytest.mark.parametrize(
    ("wrapper", "attribute"),
    [
        (projections.agenda, "handle_agenda_event"),
        (projections.notifications, "handle_notification_event"),
    ],
)
def test_a_retry_request_retries_the_task_with_the_same_envelope(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, wrapper: Any, attribute: str
) -> None:
    async def handle(envelope: dict[str, Any], **kwargs: Any) -> None:
        raise RetryRequested(
            countdown=2.0, reason="OperationalError: transient infrastructure error"
        )

    calls: list[dict[str, Any]] = []

    def fake_retry(**options: Any) -> Retry:
        calls.append(options)
        raise Retry("retrying")

    task = wrapper.task
    monkeypatch.setattr(projections, attribute, handle)
    monkeypatch.setattr(task, "retry", fake_retry)

    with pytest.raises(Retry):
        task.run(envelope=ENVELOPE)

    (options,) = calls
    assert options["countdown"] == 2.0
    assert options["kwargs"] == {"envelope": ENVELOPE}
    assert options["max_retries"] == settings.outbox.max_attempts
    assert isinstance(options["exc"], TaskRetryError)
    assert str(options["exc"]) == "OperationalError: transient infrastructure error"


@pytest.mark.parametrize("wrapper", [projections.agenda, projections.notifications])
def test_malformed_and_foreign_envelopes_are_rejected_without_requeue(wrapper: Any) -> None:
    with pytest.raises(Reject) as malformed:
        wrapper.task.run(envelope={"event_type": "observation.verified"})
    foreign = {
        "event_id": "0193b7c4-0000-7000-8000-000000000002",
        "event_type": "observation.submitted",
        "event_version": 1,
        "aggregate_type": "observation",
        "aggregate_id": "0193b7c4-0000-7000-8000-0000000000aa",
        "payload": {
            "observation_id": "0193b7c4-0000-7000-8000-0000000000aa",
            "user_id": "0193b7c4-0000-7000-8000-0000000000bb",
            "media_id": "0193b7c4-0000-7000-8000-0000000000cc",
        },
        "headers": {},
        "occurred_at": "2026-05-01T12:00:00+00:00",
    }
    with pytest.raises(Reject) as unhandled:
        wrapper.task.run(envelope=foreign)

    assert malformed.value.requeue is False  # type: ignore[attr-defined]
    assert malformed.value.reason == "malformed event envelope"  # type: ignore[attr-defined]
    assert unhandled.value.requeue is False  # type: ignore[attr-defined]
    assert "does not handle 'observation.submitted'" in unhandled.value.reason  # type: ignore[attr-defined]


def test_the_purge_runs_daily_on_the_maintenance_queue(settings: Settings) -> None:
    task = celery_app.tasks[NOTIFICATIONS_PURGE_TASK_NAME]

    assert task is projections.notifications_purge._get_current_object()
    assert isinstance(task, CircuifTask)
    assert task.ignore_result is True
    assert celery_app.amqp.router.route({}, task.name, (), {})["queue"].name == "maintenance"
    app = create_celery_app(settings)
    try:
        entry = app.conf.beat_schedule["notifications-purge"]
    finally:
        celery_app.set_current()
    assert entry == {
        "task": NOTIFICATIONS_PURGE_TASK_NAME,
        "schedule": NOTIFICATIONS_PURGE_SCHEDULE,
    }
    assert crontab(hour=4, minute=17) == NOTIFICATIONS_PURGE_SCHEDULE


def test_the_purge_task_returns_the_deleted_count(monkeypatch: pytest.MonkeyPatch) -> None:
    async def purge() -> int:
        return 3

    monkeypatch.setattr(projections, "purge_run", purge)

    assert projections.notifications_purge.run() == 3


def test_the_purge_task_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    async def purge() -> int:
        msg = "connection to 10.0.0.7 refused"
        raise ConnectionError(msg)

    monkeypatch.setattr(projections, "purge_run", purge)

    with capture_module_logs(projections) as logs:
        assert projections.notifications_purge.run() == 0

    assert logs == [
        {
            "event": "notifications_purge_failed",
            "error_type": "ConnectionError",
            "log_level": "warning",
        }
    ]
