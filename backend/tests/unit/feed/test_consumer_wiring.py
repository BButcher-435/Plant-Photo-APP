"""The ``feed`` consumer's wiring: subscriptions, task, handler table and error mapping."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.events.consumer import PermanentEventError
from app.events.events import (
    BadgeAwarded,
    DomainEvent,
    ObservationDeleted,
    ObservationVerified,
)
from app.events.subscriptions import SUBSCRIPTIONS, Subscription
from app.modules.feed.consumers import FEED_CONSUMER, HANDLERS, FeedDeps, handle
from app.modules.feed.timeline import TimelineStore
from app.workers import fanout
from app.workers.celery_app import FEED_TASK_NAME
from app.workers.runtime import RetryRequested
from tests.factories.events import envelope

FEED_SUBSCRIPTION = Subscription(FEED_CONSUMER, "circuif.fanout.feed")
FEED_EVENTS = {
    "observation.verified",
    "observation.deleted",
    "observation.verification_revoked",
    "observation.visibility_changed",
    "post.state_changed",
    "follow.created",
    "follow.accepted",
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


def _failing_factory() -> Any:
    raise OperationalError("SELECT 1", {}, ConnectionRefusedError("database down"))


@pytest.fixture
async def deps(settings: Settings) -> AsyncIterator[FeedDeps]:
    # Never used: the database fails first. Port 1 refuses connections.
    redis = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    store = TimelineStore(redis, key_prefix="unit", settings=settings.feed)
    yield FeedDeps(session_factory=_failing_factory, settings=settings, store=store)  # type: ignore[arg-type]
    await redis.aclose()


def test_the_feed_consumer_subscribes_to_exactly_its_handled_events() -> None:
    subscribed = {
        event_type for event_type, entries in SUBSCRIPTIONS.items() if FEED_SUBSCRIPTION in entries
    }

    assert subscribed == FEED_EVENTS == set(HANDLERS)
    assert FEED_SUBSCRIPTION.queue == "fanout"
    assert FEED_CONSUMER == "feed"


def test_the_worker_task_wraps_the_handler(settings: Settings) -> None:
    assert fanout.fanout_feed.name == FEED_TASK_NAME == "circuif.fanout.feed"
    assert fanout.fanout_feed.task.max_retries == settings.outbox.max_attempts
    assert fanout.fanout_feed.task.ignore_result is True


async def test_the_worker_coroutine_delegates_to_the_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[dict[str, Any]] = []

    async def fake_handle(received_envelope: dict[str, Any], **_: Any) -> None:
        received.append(received_envelope)

    monkeypatch.setattr(fanout, "handle", fake_handle)
    delivery = envelope(_verified())

    await fanout.fanout_feed(envelope=delivery)

    assert received == [delivery]


async def test_other_event_types_are_dead_lettered(deps: FeedDeps) -> None:
    awarded = BadgeAwarded(
        user_badge_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        badge_id=uuid.uuid4(),
        badge_code="first_discovery",
        context_key="",
        contest_id=None,
        awarded_at=datetime.now(UTC),
    )

    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(awarded), deps=deps)


async def test_malformed_envelopes_are_dead_lettered(deps: FeedDeps) -> None:
    with pytest.raises(PermanentEventError):
        await handle({"event_type": "observation.verified"}, deps=deps)


@pytest.mark.parametrize(
    "event",
    [
        _verified(),
        ObservationDeleted(observation_id=uuid.uuid4(), user_id=uuid.uuid4(), was_verified=True),
    ],
)
async def test_database_outages_are_retried(
    deps: FeedDeps, settings: Settings, event: DomainEvent
) -> None:
    with pytest.raises(RetryRequested) as retry:
        await handle(envelope(event), deps=deps)

    assert retry.value.countdown == settings.outbox.retry_base_seconds
    assert retry.value.reason == "OperationalError: transient infrastructure error"
