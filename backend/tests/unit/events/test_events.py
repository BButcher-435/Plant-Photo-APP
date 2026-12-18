"""Event catalog, envelopes, subscriptions and outbox row construction."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import REQUEST_ID_CONTEXT_KEY
from app.events.consumer import PermanentEventError, parse_envelope
from app.events.enums import OutboxStatus
from app.events.events import (
    EVENT_TYPES,
    AnnouncementPublished,
    BadgeAwarded,
    CommentPublished,
    ContestFinalized,
    DomainEvent,
    EventEnvelope,
    FollowAccepted,
    FollowCreated,
    MessageSent,
    ObservationDeleted,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationSubmitted,
    ObservationVerificationRevoked,
    ObservationVerified,
    ObservationVisibilityChanged,
    PostLiked,
    PostStateChanged,
    SupportTicketAnswered,
    UserDeleted,
    UserLocationPreferenceApplied,
    build_event_registry,
)
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import (
    EVENT_NAMESPACE,
    backoff_delay,
    build_envelope,
    dispatch_task_id,
    failure_text,
)
from app.events.subscriptions import (
    SUBSCRIPTIONS,
    Subscription,
    subscriptions_for,
    validate_subscriptions,
)
from app.workers.runtime import PermanentTaskError

_NOW = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)


def _submitted() -> ObservationSubmitted:
    return ObservationSubmitted(
        observation_id=uuid.uuid4(), user_id=uuid.uuid4(), media_id=uuid.uuid4()
    )


def _row(event: DomainEvent, **overrides: Any) -> OutboxEvent:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "aggregate_type": event.aggregate_type,
        "aggregate_id": event.aggregate_id(),
        "event_type": event.event_type,
        "event_version": event.event_version,
        "payload": event.model_dump(mode="json"),
        "headers": {"correlation_id": "req-1", "causation_id": None},
        "occurred_at": _NOW,
        "attempts": 0,
        "status": OutboxStatus.PENDING,
    }
    values.update(overrides)
    return OutboxEvent(**values)


# --- Catalog ----------------------------------------------------------------


def test_catalog_lists_the_phase2_and_phase3_events() -> None:
    assert dict(EVENT_TYPES) == {
        "observation.submitted": ObservationSubmitted,
        "observation.verified": ObservationVerified,
        "observation.rejected": ObservationRejected,
        "observation.review_requested": ObservationReviewRequested,
        "observation.deleted": ObservationDeleted,
        "observation.verification_revoked": ObservationVerificationRevoked,
        "contest.finalized": ContestFinalized,
        "badge.awarded": BadgeAwarded,
        "observation.visibility_changed": ObservationVisibilityChanged,
        "post.state_changed": PostStateChanged,
        "post.liked": PostLiked,
        "comment.published": CommentPublished,
        "follow.created": FollowCreated,
        "follow.accepted": FollowAccepted,
        "message.sent": MessageSent,
        "user.location_preference_applied": UserLocationPreferenceApplied,
        "user.deleted": UserDeleted,
        "support.ticket_answered": SupportTicketAnswered,
        "announcement.published": AnnouncementPublished,
    }
    aggregates = {
        "contest.finalized": "contest",
        "badge.awarded": "user",
        "post.state_changed": "post",
        "post.liked": "post",
        "comment.published": "comment",
        "follow.created": "user",
        "follow.accepted": "user",
        "message.sent": "conversation",
        "user.location_preference_applied": "user",
        "user.deleted": "user",
        "support.ticket_answered": "support_ticket",
        "announcement.published": "announcement",
    }
    for event_type, event_class in EVENT_TYPES.items():
        assert event_class.aggregate_type == aggregates.get(event_type, "observation")
        assert event_class.event_version == 1


def test_events_are_frozen_and_reject_unknown_fields() -> None:
    event = _submitted()

    with pytest.raises(ValueError, match="frozen"):
        event.media_id = uuid.uuid4()  # type: ignore[misc]
    with pytest.raises(ValueError, match="extra"):
        ObservationSubmitted.model_validate({**event.model_dump(), "latitude": 38.5})


def test_aggregate_id_is_the_observation_id() -> None:
    event = _submitted()

    assert event.aggregate_id() == str(event.observation_id)


def test_verified_event_payload_is_json_safe() -> None:
    event = ObservationVerified(
        observation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        species_id=uuid.uuid4(),
        category_code="flower",
        verification_method="automatic",
        confidence_score=0.91,
        is_location_sensitive=True,
        observed_at=_NOW,
        verified_at=_NOW,
    )

    payload = event.model_dump(mode="json")

    assert payload["observed_at"] == "2026-04-12T09:30:00Z"
    assert payload["species_id"] == str(event.species_id)
    assert ObservationVerified.model_validate(payload) == event


def test_naive_timestamps_and_out_of_range_scores_are_rejected() -> None:
    values: dict[str, Any] = {
        "observation_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "species_id": uuid.uuid4(),
        "category_code": None,
        "verification_method": "expert",
        "confidence_score": None,
        "is_location_sensitive": False,
        "observed_at": _NOW,
        "verified_at": _NOW,
    }
    ObservationVerified.model_validate(values)
    with pytest.raises(ValueError, match="timezone"):
        ObservationVerified.model_validate({**values, "observed_at": datetime(2026, 1, 1)})  # noqa: DTZ001
    with pytest.raises(ValueError, match="less than or equal"):
        ObservationVerified.model_validate({**values, "confidence_score": 1.5})


def test_registry_rejects_duplicate_event_types() -> None:
    class Again(DomainEvent):
        event_type: ClassVar[str] = "observation.submitted"
        aggregate_type: ClassVar[str] = "observation"

        def aggregate_id(self) -> str:
            return "x"

    with pytest.raises(ValueError, match="duplicate event type"):
        build_event_registry(ObservationSubmitted, Again)


@pytest.mark.parametrize("field", ["latitude", "email", "raw_location", "exif", "note"])
def test_registry_rejects_location_and_personal_payload_fields(field: str) -> None:
    leaky = type(
        "Leaky",
        (DomainEvent,),
        {
            "__annotations__": {field: "str"},
            "event_type": "thing.leaked",
            "aggregate_type": "thing",
            "aggregate_id": lambda self: "x",
        },
    )

    with pytest.raises(TypeError, match="must not carry"):
        build_event_registry(leaky)


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        ({"event_type": "NoDot", "aggregate_type": "thing"}, "event_type"),
        ({"event_type": "thing.happened", "aggregate_type": "Thing!"}, "aggregate_type"),
        (
            {"event_type": "thing.happened", "aggregate_type": "thing", "event_version": 0},
            "version",
        ),
    ],
)
def test_registry_rejects_malformed_event_classes(attributes: dict[str, Any], message: str) -> None:
    bad = type("Bad", (DomainEvent,), {**attributes, "aggregate_id": lambda self: "x"})

    with pytest.raises(TypeError, match=message):
        build_event_registry(bad)


def test_registry_requires_aggregate_id() -> None:
    class NoId(DomainEvent):
        event_type: ClassVar[str] = "thing.happened"
        aggregate_type: ClassVar[str] = "thing"

    with pytest.raises(TypeError, match="aggregate_id"):
        build_event_registry(NoId)
    # Abstract: such an event cannot even be instantiated.
    with pytest.raises(TypeError, match="abstract"):
        NoId()


# --- Subscriptions ------------------------------------------------------------


def test_observation_submitted_goes_to_verification() -> None:
    (subscription,) = subscriptions_for("observation.submitted")

    assert subscription == Subscription("verification", "circuif.verification.verify_observation")
    assert subscription.queue == "verification"
    # An event type nobody subscribes to has no subscriptions.
    assert subscriptions_for("observation.exploded") == ()
    validate_subscriptions(SUBSCRIPTIONS)


@pytest.mark.parametrize(
    "task_name", ["verify", "circuif.verify", "other.queue.task", "circuif.Q.t"]
)
def test_subscription_task_names_must_be_routable(task_name: str) -> None:
    with pytest.raises(ValueError, match="circuif"):
        Subscription("verification", task_name)


def test_subscription_validation() -> None:
    entry = Subscription("verification", "circuif.verification.verify_observation")

    with pytest.raises(ValueError, match="unknown event type"):
        validate_subscriptions({"observation.exploded": (entry,)})
    with pytest.raises(ValueError, match="twice"):
        validate_subscriptions({"observation.submitted": (entry, entry)})
    with pytest.raises(ValueError, match="consumer"):
        Subscription("Bad Name", "circuif.verification.verify_observation")


# --- Envelopes ------------------------------------------------------------------


def test_envelope_round_trip() -> None:
    event = _submitted()
    row = _row(event)

    envelope = build_envelope(row)
    parsed, parsed_event = parse_envelope(envelope)

    assert set(envelope) == {
        "event_id",
        "event_type",
        "event_version",
        "aggregate_type",
        "aggregate_id",
        "payload",
        "headers",
        "occurred_at",
    }
    assert envelope["event_id"] == str(row.id)
    assert envelope["occurred_at"] == "2026-04-12T09:30:00Z"
    assert parsed == EventEnvelope.model_validate(envelope)
    assert parsed.event_id == row.id
    assert parsed.headers == {"correlation_id": "req-1", "causation_id": None}
    assert parsed_event == event


def test_permanent_event_error_is_a_permanent_task_error() -> None:
    assert issubclass(PermanentEventError, PermanentTaskError)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda e: {**e, "event_type": "observation.exploded"}, "unknown event type"),
        (lambda e: {**e, "event_version": 2}, "unsupported version 2"),
        (lambda e: {**e, "aggregate_type": "post"}, "aggregate type"),
        (lambda e: {**e, "aggregate_id": str(uuid.uuid4())}, "aggregate id"),
        (lambda e: {**e, "payload": {**e["payload"], "media_id": "nope"}}, "invalid payload"),
        (lambda e: {**e, "payload": {**e["payload"], "latitude": 38.1}}, "invalid payload"),
        (lambda e: {k: v for k, v in e.items() if k != "headers"}, "malformed"),
        (lambda e: {**e, "occurred_at": "2026-01-01T00:00:00"}, "malformed"),
        (lambda e: {**e, "unexpected": 1}, "malformed"),
    ],
)
def test_unprocessable_envelopes_are_permanent_errors(mutate: Any, message: str) -> None:
    envelope = build_envelope(_row(_submitted()))

    with pytest.raises(PermanentEventError, match=message) as exc_info:
        parse_envelope(mutate(envelope))

    # Never chained to pydantic's error, whose text quotes the input values.
    assert exc_info.value.__cause__ is None
    assert "38.1" not in exc_info.value.reason


def test_dispatch_task_ids_are_deterministic_per_event_and_consumer() -> None:
    event_id = uuid.uuid4()

    first = dispatch_task_id(event_id, "verification")

    assert first == dispatch_task_id(event_id, "verification")
    assert first == str(uuid.uuid5(EVENT_NAMESPACE, f"{event_id}:verification"))
    assert first != dispatch_task_id(event_id, "badges")
    assert first != dispatch_task_id(uuid.uuid4(), "verification")
    assert uuid.UUID("fc5bfc43-c8c2-5e1a-83cb-d964f8f94652") == EVENT_NAMESPACE


# --- Relay helpers ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("attempts", "cap"),
    [(1, 2.0), (2, 4.0), (3, 8.0), (8, 256.0), (9, 300.0), (10_000, 300.0), (0, 2.0)],
)
def test_backoff_is_full_jitter_up_to_the_capped_exponential(attempts: int, cap: float) -> None:
    upper = backoff_delay(attempts, base_seconds=2.0, max_seconds=300.0, uniform=lambda a, b: b)
    lower = backoff_delay(attempts, base_seconds=2.0, max_seconds=300.0, uniform=lambda a, b: a)

    assert upper == cap
    assert lower == 0.0
    for _ in range(50):
        assert 0.0 <= backoff_delay(attempts, base_seconds=2.0, max_seconds=300.0) <= cap


def test_failure_text_is_fixed_and_never_quotes_the_exception() -> None:
    subscription = Subscription("verification", "circuif.verification.verify_observation")
    error = RuntimeError("DETAIL:  Failing row contains (POINT(27.42 38.56), secret@example.com)")

    text = failure_text(error, subscription)

    assert text == "RuntimeError: publishing to verification failed"


# --- record_event -------------------------------------------------------------------


def test_record_event_adds_a_pending_row_without_flushing() -> None:
    session = AsyncSession()
    event = _submitted()
    structlog.contextvars.bind_contextvars(**{REQUEST_ID_CONTEXT_KEY: "req-42"})
    try:
        event_id = record_event(session, event)
    finally:
        structlog.contextvars.unbind_contextvars(REQUEST_ID_CONTEXT_KEY)

    (row,) = session.new
    assert isinstance(row, OutboxEvent)
    assert row.id == event_id
    assert event_id.version == 7
    assert row.event_type == "observation.submitted"
    assert row.event_version == 1
    assert row.aggregate_type == "observation"
    assert row.aggregate_id == str(event.observation_id)
    assert row.payload == event.model_dump(mode="json")
    assert row.headers == {"correlation_id": "req-42", "causation_id": None}
    assert row.status is OutboxStatus.PENDING
    assert row.attempts == 0


def test_record_event_takes_explicit_tracing_headers() -> None:
    session = AsyncSession()
    cause = uuid.uuid4()

    record_event(session, _submitted(), correlation_id="corr-1", causation_id=cause)

    (row,) = session.new
    assert row.headers == {"correlation_id": "corr-1", "causation_id": str(cause)}


def test_record_event_refuses_unregistered_events() -> None:
    class Unregistered(ObservationSubmitted):
        pass

    with pytest.raises(TypeError, match="not a registered domain event"):
        record_event(AsyncSession(), Unregistered.model_validate(_submitted().model_dump()))
