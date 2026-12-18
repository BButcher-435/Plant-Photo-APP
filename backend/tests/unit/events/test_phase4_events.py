"""The Phase 4 events: posts, comments, follows, messages, account and support."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.events.consumer import parse_envelope
from app.events.enums import OutboxStatus
from app.events.events import (
    EVENT_TYPES,
    FORBIDDEN_PAYLOAD_FIELDS,
    CommentPublished,
    DomainEvent,
    FollowAccepted,
    FollowCreated,
    MessageSent,
    ObservationVisibilityChanged,
    PostLiked,
    PostStateChanged,
    SupportTicketAnswered,
    UserDeleted,
    UserLocationPreferenceApplied,
    build_event_registry,
)
from app.events.models import OutboxEvent
from app.events.publisher import build_envelope

_NOW = datetime(2026, 6, 1, 9, 30, tzinfo=UTC)
_IDS = {name: uuid.uuid4() for name in ("a", "b", "c", "d", "e")}


def _events() -> list[tuple[DomainEvent, uuid.UUID]]:
    """One event of each Phase 4 type and the id its aggregate_id() must return."""
    a, b, c, d, e = (_IDS[name] for name in "abcde")
    return [
        (ObservationVisibilityChanged(observation_id=a, user_id=b, changed_at=_NOW), a),
        (PostStateChanged(post_id=a, author_id=b, change="held"), a),
        (PostLiked(post_id=a, author_id=b, user_id=c), a),
        (
            CommentPublished(
                comment_id=a,
                post_id=b,
                post_author_id=c,
                author_id=d,
                parent_id=e,
                parent_author_id=c,
            ),
            a,
        ),
        (FollowCreated(follower_id=a, followee_id=b, status="pending"), b),
        (FollowAccepted(follower_id=a, followee_id=b), b),
        (
            MessageSent(message_id=a, conversation_id=b, sender_id=c, recipient_id=d, sent_at=_NOW),
            b,
        ),
        (UserLocationPreferenceApplied(user_id=a, requested_at=_NOW), a),
        (UserDeleted(user_id=a, deleted_at=_NOW), a),
        (SupportTicketAnswered(ticket_id=a, user_id=b, status="resolved", answered_at=_NOW), a),
    ]


@pytest.mark.parametrize(("event", "aggregate_id"), _events())
def test_events_are_registered_with_their_aggregate(
    event: DomainEvent, aggregate_id: uuid.UUID
) -> None:
    assert EVENT_TYPES[event.event_type] is type(event)
    assert type(event).event_version == 1
    assert event.aggregate_id() == str(aggregate_id)
    assert not set(type(event).model_fields) & FORBIDDEN_PAYLOAD_FIELDS


@pytest.mark.parametrize(("event", "aggregate_id"), _events())
def test_events_round_trip_through_an_envelope(event: DomainEvent, aggregate_id: uuid.UUID) -> None:
    row = OutboxEvent(
        id=uuid.uuid4(),
        event_type=event.event_type,
        event_version=1,
        aggregate_type=type(event).aggregate_type,
        aggregate_id=event.aggregate_id(),
        payload=event.model_dump(mode="json"),
        headers={},
        status=OutboxStatus.PENDING,
        occurred_at=_NOW,
    )

    parsed, decoded = parse_envelope(build_envelope(row))

    assert parsed.aggregate_id == str(aggregate_id)
    assert decoded == event


def test_payloads_carry_ids_flags_codes_and_times_only() -> None:
    for event, _ in _events():
        for name, value in event.model_dump().items():
            assert isinstance(value, uuid.UUID | datetime | str | None), (event.event_type, name)
            if isinstance(value, str):
                assert value in {"held", "pending", "resolved"}, (event.event_type, name)


@pytest.mark.parametrize(
    ("event_class", "values"),
    [
        (
            PostStateChanged,
            {"post_id": uuid.uuid4(), "author_id": uuid.uuid4(), "change": "edited"},
        ),
        (
            FollowCreated,
            {"follower_id": uuid.uuid4(), "followee_id": uuid.uuid4(), "status": "blocked"},
        ),
        (
            SupportTicketAnswered,
            {
                "ticket_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "status": "deleted",
                "answered_at": _NOW,
            },
        ),
        (UserDeleted, {"user_id": uuid.uuid4(), "deleted_at": datetime(2026, 1, 1)}),  # noqa: DTZ001
        (
            PostLiked,
            {
                "post_id": uuid.uuid4(),
                "author_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "body": "x",
            },
        ),
    ],
)
def test_invalid_payloads_are_rejected(
    event_class: type[DomainEvent], values: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        event_class(**values)


@pytest.mark.parametrize(
    "field",
    ["body", "bio", "caption", "details", "subject", "text", "response", "token", "password_hash"],
)
def test_free_text_and_credential_fields_are_forbidden(field: str) -> None:
    assert field in FORBIDDEN_PAYLOAD_FIELDS

    leaky = type(
        "Leaky",
        (UserDeleted,),
        {"__annotations__": {field: str}, "event_type": "user.leaked"},
    )
    with pytest.raises(TypeError, match=field):
        build_event_registry(leaky)
