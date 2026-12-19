"""The ``map`` consumer's wiring: subscriptions, handler table, permanent and transient errors."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.events.consumer import PermanentEventError
from app.events.events import (
    ObservationRejected,
    ObservationVerified,
)
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.modules.map.consumers import HANDLERS, MAP_CONSUMER, MapDeps, handle
from app.workers.runtime import RetryRequested
from tests.factories.events import envelope

MAP_SUBSCRIPTION = Subscription(MAP_CONSUMER, "circuif.default.map")
MAP_EVENTS = {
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
        is_location_sensitive=False,
        observed_at=now,
        verified_at=now,
    )


def test_the_map_consumer_subscribes_to_exactly_its_handled_events() -> None:
    subscribed = {
        event_type for event_type, entries in SUBSCRIPTIONS.items() if MAP_SUBSCRIPTION in entries
    }

    assert subscribed == MAP_EVENTS == set(HANDLERS)
    assert MAP_SUBSCRIPTION.queue == "default"


async def test_other_event_types_are_dead_lettered(settings: Settings) -> None:
    rejected = ObservationRejected(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        rejection_reason="other",
        verification_method="automatic",
    )

    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(rejected), deps=MapDeps(_failing_factory, settings))


async def test_malformed_envelopes_are_dead_lettered(settings: Settings) -> None:
    with pytest.raises(PermanentEventError):
        await handle(
            {"event_type": "observation.verified"}, deps=MapDeps(_failing_factory, settings)
        )


def _failing_factory() -> Any:
    raise OperationalError("SELECT 1", {}, ConnectionRefusedError("database down"))


async def test_database_outages_are_retried(settings: Settings) -> None:
    with pytest.raises(RetryRequested) as retry:
        await handle(envelope(_verified()), deps=MapDeps(_failing_factory, settings))

    assert retry.value.countdown == settings.outbox.retry_base_seconds
    assert retry.value.reason == "OperationalError: transient infrastructure error"
