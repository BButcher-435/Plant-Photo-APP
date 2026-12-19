"""The ``badges`` consumer's wiring: subscriptions, handler table, the worker task,
permanent and transient errors, and the start-up check of the rule plugins.

The task body runs through the real worker runtime (``task.run``) with the
consumer replaced, so no backing service is needed; the consumer against
PostgreSQL is covered by ``tests/integration/badges``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from celery.exceptions import Reject, Retry
from sqlalchemy.exc import OperationalError

from app.core.config import BadgeSettings, Settings
from app.events.consumer import PermanentEventError
from app.events.events import (
    ContestFinalized,
    DomainEvent,
    ObservationRejected,
    ObservationVerified,
)
from app.events.publisher import request_relay_sync
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.modules.badges import consumers, rules
from app.modules.badges.consumers import BADGES_CONSUMER, HANDLERS, BadgeDeps, handle
from app.modules.badges.rules import BadgeRuleRegistry, builtin_rules
from app.workers import badge as badge_worker
from app.workers.celery_app import BADGES_TASK_NAME
from app.workers.runtime import RetryRequested, TaskRetryError, shutdown_runtime
from tests.factories.events import envelope
from tests.logs import capture_module_logs

BADGES_SUBSCRIPTION = Subscription(BADGES_CONSUMER, "circuif.badges.award")
BADGE_EVENTS = {"observation.verified", "contest.finalized"}


@pytest.fixture(autouse=True)
def runtime_is_shut_down() -> Iterator[None]:
    yield
    shutdown_runtime()


def _verified() -> ObservationVerified:
    now = datetime.now(UTC)
    return ObservationVerified(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="flower",
        verification_method="automatic",
        confidence_score=0.9,
        is_location_sensitive=False,
        observed_at=now,
        verified_at=now,
    )


def _finalized() -> ContestFinalized:
    return ContestFinalized(
        contest_id=uuid.uuid4(),
        slug="manisa-flora",
        prize_badge_id=None,
        winners=[],
        participant_count=0,
        finalized_at=datetime.now(UTC),
    )


class _FailingSession:
    async def __aenter__(self) -> _FailingSession:
        statement = "SELECT 1"
        raise OperationalError(statement, {}, ConnectionRefusedError("refused by 10.0.0.7"))

    async def __aexit__(self, *exc: object) -> None:
        return None


def _failing_factory() -> _FailingSession:
    return _FailingSession()


def _deps(settings: Settings) -> BadgeDeps:
    return BadgeDeps(
        session_factory=_failing_factory,  # type: ignore[arg-type]
        settings=settings,
        rules=BadgeRuleRegistry(builtin_rules()),
    )


def test_the_consumer_subscribes_to_exactly_its_handled_events() -> None:
    subscribed = {
        event_type
        for event_type, entries in SUBSCRIPTIONS.items()
        if BADGES_SUBSCRIPTION in entries
    }

    assert subscribed == BADGE_EVENTS == set(HANDLERS)
    assert BADGES_SUBSCRIPTION.queue == "badges"
    assert all(
        entry.task_name == BADGES_TASK_NAME
        for entries in SUBSCRIPTIONS.values()
        for entry in entries
        if entry.consumer == BADGES_CONSUMER
    )
    assert rules.BADGE_TRIGGERS == BADGE_EVENTS


def test_relay_kicks_default_to_the_worker_variant(settings: Settings) -> None:
    deps = BadgeDeps(
        session_factory=_failing_factory,  # type: ignore[arg-type]
        settings=settings,
        rules=BadgeRuleRegistry(),
    )

    assert deps.kick_relay is request_relay_sync


async def test_other_event_types_are_dead_lettered(settings: Settings) -> None:
    rejected = ObservationRejected(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        rejection_reason="other",
        verification_method="automatic",
    )

    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(rejected), deps=_deps(settings))
    with pytest.raises(PermanentEventError, match="malformed"):
        await handle({"event_type": "observation.verified"}, deps=_deps(settings))


@pytest.mark.parametrize("event", [_verified(), _finalized()])
async def test_outages_become_retry_requests(settings: Settings, event: DomainEvent) -> None:
    with capture_module_logs(consumers) as logs, pytest.raises(RetryRequested) as caught:
        await handle(envelope(event), deps=_deps(settings))

    assert caught.value.countdown == settings.outbox.retry_base_seconds
    assert caught.value.reason == "OperationalError: transient infrastructure error"
    assert "10.0.0.7" not in repr(logs)
    assert logs[0]["event"] == "badge_event_retry"
    assert logs[0]["error_type"] == "OperationalError"


async def test_the_task_wrapper_calls_the_consumer(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[dict[str, Any]] = []

    async def fake(envelope: dict[str, Any], **kwargs: Any) -> None:
        received.append(envelope)

    monkeypatch.setattr(badge_worker, "handle", fake)
    delivery = envelope(_verified())

    await badge_worker.award_badges(envelope=delivery)

    assert received == [delivery]


def test_a_retry_request_retries_the_task_with_the_same_envelope(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    async def fake(envelope: dict[str, Any], **kwargs: Any) -> None:
        raise RetryRequested(
            countdown=2.0, reason="OperationalError: transient infrastructure error"
        )

    calls: list[dict[str, Any]] = []

    def fake_retry(**options: Any) -> Retry:
        calls.append(options)
        raise Retry("retrying")

    task = badge_worker.award_badges.task
    monkeypatch.setattr(badge_worker, "handle", fake)
    monkeypatch.setattr(task, "retry", fake_retry)
    delivery = envelope(_verified())

    with pytest.raises(Retry):
        task.run(envelope=delivery)

    (options,) = calls
    assert options["countdown"] == 2.0
    assert options["kwargs"] == {"envelope": delivery}
    assert options["max_retries"] == settings.outbox.max_attempts
    assert isinstance(options["exc"], TaskRetryError)


def test_unhandled_envelopes_are_rejected_without_requeue() -> None:
    rejected = ObservationRejected(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        rejection_reason="other",
        verification_method="automatic",
    )

    with pytest.raises(Reject) as unhandled:
        badge_worker.award_badges.task.run(envelope=envelope(rejected))

    assert unhandled.value.requeue is False  # type: ignore[attr-defined]
    assert "does not handle 'observation.rejected'" in unhandled.value.reason  # type: ignore[attr-defined]


def test_worker_start_up_stops_on_an_unusable_rule_plugin(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    broken = settings.model_copy(
        update={"badges": BadgeSettings(rule_plugins=["tests.unit.badges.rule_plugins:AsyncRule"])}
    )
    rules.default_rule_registry.cache_clear()
    monkeypatch.setattr(rules, "get_settings", lambda: broken)
    try:
        with capture_module_logs(badge_worker) as logs, pytest.raises(SystemExit) as stopped:
            badge_worker.load_badge_rules()
    finally:
        rules.default_rule_registry.cache_clear()

    assert stopped.value.code == 1
    assert logs[0]["event"] == "badge_rule_plugins_invalid"
    assert logs[0]["log_level"] == "critical"


def test_worker_start_up_builds_the_registry_once(settings: Settings) -> None:
    rules.default_rule_registry.cache_clear()
    try:
        badge_worker.load_badge_rules()
        registry = rules.default_rule_registry()
        badge_worker.load_badge_rules()
        assert rules.default_rule_registry() is registry
        assert "contest_winner" in registry
    finally:
        rules.default_rule_registry.cache_clear()
