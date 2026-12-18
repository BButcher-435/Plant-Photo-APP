"""The ``contests`` consumer's wiring: subscriptions, handlers, permanent and transient errors."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.events.consumer import PermanentEventError
from app.events.events import (
    BadgeAwarded,
    DomainEvent,
    ObservationDeleted,
    ObservationRejected,
    ObservationVerified,
)
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.modules.contests.consumers import CONTESTS_CONSUMER, HANDLERS, ContestDeps, handle
from app.workers.celery_app import CONTESTS_TASK_NAME
from app.workers.runtime import RetryRequested
from tests.factories.events import envelope

CONTESTS_SUBSCRIPTION = Subscription(CONTESTS_CONSUMER, CONTESTS_TASK_NAME)
CONTEST_EVENTS = {
    "observation.verified",
    "observation.deleted",
    "observation.verification_revoked",
    "observation.visibility_changed",
}


def _verified() -> ObservationVerified:
    now = datetime.now(UTC)
    return ObservationVerified(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="flower",
        verification_method="automatic",
        confidence_score=0.9,
        is_location_sensitive=True,
        observed_at=now,
        verified_at=now,
    )


def _failing_factory() -> Any:
    raise OperationalError("SELECT 1", {}, ConnectionRefusedError("database down"))


def test_the_consumer_subscribes_to_exactly_its_handled_events() -> None:
    subscribed = {
        event_type
        for event_type, entries in SUBSCRIPTIONS.items()
        if CONTESTS_SUBSCRIPTION in entries
    }

    assert subscribed == CONTEST_EVENTS == set(HANDLERS)
    assert CONTESTS_SUBSCRIPTION.queue == "default"
    assert CONTESTS_CONSUMER == "contests"
    assert CONTESTS_TASK_NAME == "circuif.default.contests"


@pytest.mark.parametrize(
    "event",
    [
        ObservationRejected(
            observation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            rejection_reason="other",
            verification_method="automatic",
        ),
        BadgeAwarded(
            user_badge_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            badge_id=uuid.uuid4(),
            badge_code="first_discovery",
            context_key="",
            contest_id=None,
            awarded_at=datetime.now(UTC),
        ),
    ],
)
async def test_other_event_types_are_dead_lettered(settings: Settings, event: DomainEvent) -> None:
    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(event), deps=ContestDeps(_failing_factory, settings))


async def test_malformed_envelopes_are_dead_lettered(settings: Settings) -> None:
    with pytest.raises(PermanentEventError):
        await handle(
            {"event_type": "observation.verified"}, deps=ContestDeps(_failing_factory, settings)
        )


@pytest.mark.parametrize(
    "event",
    [
        _verified(),
        ObservationDeleted(observation_id=uuid.uuid4(), user_id=uuid.uuid4(), was_verified=True),
    ],
)
async def test_database_outages_are_retried(settings: Settings, event: DomainEvent) -> None:
    with pytest.raises(RetryRequested) as retry:
        await handle(envelope(event), deps=ContestDeps(_failing_factory, settings))

    assert retry.value.countdown == settings.outbox.retry_base_seconds
    assert retry.value.reason == "OperationalError: transient infrastructure error"


async def test_programming_errors_are_not_retried(settings: Settings) -> None:
    def broken_factory() -> Any:
        msg = "a bug, not an outage"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="a bug"):
        await handle(envelope(_verified()), deps=ContestDeps(broken_factory, settings))
