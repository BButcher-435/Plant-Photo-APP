"""Inline event delivery (``app.workers.inline``) without a database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.config import Settings
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.workers import inline
from app.workers.inline import (
    CONSUMER_MODULES,
    InlineDispatcher,
    InlineDispatchError,
    consumer_handlers,
)
from app.workers.runtime import PermanentTaskError, RetryRequested

_TASK = "circuif.default.notifications"
_SUBSCRIPTION = Subscription("notifications", _TASK)


def _row() -> OutboxEvent:
    return OutboxEvent(
        id=uuid.uuid4(),
        event_type="user.deleted",
        event_version=1,
        aggregate_type="user",
        aggregate_id=str(uuid.uuid4()),
        payload={"user_id": str(uuid.uuid4()), "deleted_at": "2026-06-01T09:00:00+00:00"},
        headers={},
        status=OutboxStatus.PENDING,
        occurred_at=datetime(2026, 6, 1, 9, tzinfo=UTC),
    )


def test_every_subscribed_task_has_a_handler_factory() -> None:
    subscribed = {entry.task_name for entries in SUBSCRIPTIONS.values() for entry in entries}

    assert set(CONSUMER_MODULES) == subscribed


def test_each_factory_runs_once_per_call(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    calls: list[tuple[str, Settings]] = []

    def factory_for(task_name: str) -> Any:
        def factory(given: Settings) -> Any:
            calls.append((task_name, given))

            async def handler(envelope: dict[str, Any]) -> object:
                return task_name

            return handler

        return factory

    monkeypatch.setattr(
        inline, "CONSUMER_MODULES", {name: factory_for(name) for name in CONSUMER_MODULES}
    )

    handlers = consumer_handlers(settings)

    assert set(handlers) == set(CONSUMER_MODULES)
    assert sorted(name for name, _ in calls) == sorted(CONSUMER_MODULES)
    assert all(given is settings for _, given in calls)


async def test_a_delivery_calls_the_handler_with_the_envelope() -> None:
    received: list[dict[str, Any]] = []

    async def handler(envelope: dict[str, Any]) -> object:
        received.append(envelope)
        return None

    row = _row()
    await InlineDispatcher({_TASK: handler}).dispatch(row, _SUBSCRIPTION)

    assert [envelope["event_id"] for envelope in received] == [str(row.id)]
    assert received[0]["event_type"] == "user.deleted"


async def test_retry_requests_are_retried_then_give_up() -> None:
    attempts: list[int] = []

    async def flaky(envelope: dict[str, Any]) -> object:
        attempts.append(1)
        if len(attempts) < 3:
            raise RetryRequested(60.0, "Timeout: transient infrastructure error")
        return None

    await InlineDispatcher({_TASK: flaky}, max_countdown_seconds=0).dispatch(_row(), _SUBSCRIPTION)
    assert len(attempts) == 3

    async def always(envelope: dict[str, Any]) -> object:
        raise RetryRequested(0.0, "Timeout: transient infrastructure error")

    with pytest.raises(InlineDispatchError, match="after 2 attempts"):
        await InlineDispatcher({_TASK: always}, max_attempts=2).dispatch(_row(), _SUBSCRIPTION)


async def test_permanent_errors_and_missing_handlers_fail_the_delivery() -> None:
    async def rejecting(envelope: dict[str, Any]) -> object:
        raise PermanentTaskError("malformed envelope")

    with pytest.raises(InlineDispatchError, match=r"rejected user\.deleted"):
        await InlineDispatcher({_TASK: rejecting}).dispatch(_row(), _SUBSCRIPTION)
    with pytest.raises(InlineDispatchError, match="no inline handler"):
        await InlineDispatcher({}).dispatch(_row(), _SUBSCRIPTION)
    with pytest.raises(ValueError, match="max_attempts"):
        InlineDispatcher({}, max_attempts=0)
