"""The Phase 3 events: verification revoked, contest finalised, badge awarded."""

from __future__ import annotations

import math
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
    BadgeAwarded,
    ContestFinalized,
    ContestWinner,
    DomainEvent,
    ObservationVerificationRevoked,
)
from app.events.models import OutboxEvent
from app.events.publisher import build_envelope

_NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def _revoked(**overrides: Any) -> ObservationVerificationRevoked:
    values: dict[str, Any] = {
        "observation_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "species_id": uuid.uuid4(),
        "reason": "duplicate",
        "original_observation_id": uuid.uuid4(),
        "revoked_at": _NOW,
    }
    values.update(overrides)
    return ObservationVerificationRevoked(**values)


def _finalized(**overrides: Any) -> ContestFinalized:
    values: dict[str, Any] = {
        "contest_id": uuid.uuid4(),
        "slug": "manisa-endemik-flora-haftasi",
        "prize_badge_id": uuid.uuid4(),
        "winners": [
            ContestWinner(user_id=uuid.uuid4(), rank=1, score=7.0),
            ContestWinner(user_id=uuid.uuid4(), rank=2, score=3.5),
        ],
        "participant_count": 12,
        "finalized_at": _NOW,
    }
    values.update(overrides)
    return ContestFinalized(**values)


def _awarded(**overrides: Any) -> BadgeAwarded:
    values: dict[str, Any] = {
        "user_badge_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "badge_id": uuid.uuid4(),
        "badge_code": "endemic_hunter",
        "context_key": "",
        "contest_id": None,
        "awarded_at": _NOW,
    }
    values.update(overrides)
    return BadgeAwarded(**values)


def _row(event: DomainEvent) -> OutboxEvent:
    return OutboxEvent(
        id=uuid.uuid4(),
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id(),
        event_type=event.event_type,
        event_version=event.event_version,
        payload=event.model_dump(mode="json"),
        headers={"correlation_id": None, "causation_id": None},
        occurred_at=_NOW,
        attempts=0,
        status=OutboxStatus.PENDING,
    )


@pytest.mark.parametrize(
    ("event_class", "event_type", "aggregate_type"),
    [
        (ObservationVerificationRevoked, "observation.verification_revoked", "observation"),
        (ContestFinalized, "contest.finalized", "contest"),
        (BadgeAwarded, "badge.awarded", "user"),
    ],
)
def test_events_are_registered_as_version_1(
    event_class: type[DomainEvent], event_type: str, aggregate_type: str
) -> None:
    assert EVENT_TYPES[event_type] is event_class
    assert event_class.event_type == event_type
    assert event_class.aggregate_type == aggregate_type
    assert event_class.event_version == 1


def test_aggregate_ids_are_the_observation_contest_and_user() -> None:
    revoked, finalized, awarded = _revoked(), _finalized(), _awarded()

    assert revoked.aggregate_id() == str(revoked.observation_id)
    assert finalized.aggregate_id() == str(finalized.contest_id)
    assert awarded.aggregate_id() == str(awarded.user_id)


@pytest.mark.parametrize("event", [_revoked(), _finalized(), _awarded()])
def test_envelopes_round_trip_through_the_consumer_parser(event: DomainEvent) -> None:
    _, parsed = parse_envelope(build_envelope(_row(event)))

    assert parsed == event


@pytest.mark.parametrize(
    "event_class", [ObservationVerificationRevoked, ContestFinalized, BadgeAwarded, ContestWinner]
)
def test_payloads_carry_no_location_or_personal_fields(event_class: type[Any]) -> None:
    assert not set(event_class.model_fields) & FORBIDDEN_PAYLOAD_FIELDS


def test_events_are_frozen_and_reject_unknown_fields() -> None:
    event = _finalized()

    with pytest.raises(ValidationError, match="frozen"):
        event.participant_count = 3  # type: ignore[misc]
    with pytest.raises(ValidationError, match="frozen"):
        event.winners[0].rank = 9  # type: ignore[misc]
    with pytest.raises(ValidationError, match="extra"):
        ContestFinalized.model_validate({**event.model_dump(), "usernames": ["ayse"]})
    with pytest.raises(ValidationError, match="extra"):
        ContestWinner.model_validate({"user_id": uuid.uuid4(), "rank": 1, "score": 1, "name": "x"})


def test_revocation_reason_is_duplicate_only() -> None:
    assert _revoked().reason == "duplicate"
    with pytest.raises(ValidationError, match="reason"):
        _revoked(reason="misidentified")


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"rank": 0, "score": 1.0}, "rank"),
        ({"rank": 1, "score": -0.5}, "score"),
        ({"rank": 1, "score": math.inf}, "score"),
        ({"rank": 1, "score": math.nan}, "score"),
    ],
)
def test_winner_rank_and_score_bounds(values: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        ContestWinner(user_id=uuid.uuid4(), **values)


def test_finalized_event_bounds() -> None:
    assert _finalized(winners=[], prize_badge_id=None, participant_count=0).winners == []
    with pytest.raises(ValidationError, match="participant_count"):
        _finalized(participant_count=-1)
    with pytest.raises(ValidationError, match="slug"):
        _finalized(slug="")
    with pytest.raises(ValidationError, match="finalized_at"):
        _finalized(finalized_at=datetime(2026, 5, 1, 12, 0))  # noqa: DTZ001 - naive on purpose


def test_awarded_event_bounds() -> None:
    contest_id = uuid.uuid4()
    repeatable = _awarded(context_key=str(contest_id), contest_id=contest_id)

    assert repeatable.context_key == str(contest_id)
    with pytest.raises(ValidationError, match="badge_code"):
        _awarded(badge_code="")
    with pytest.raises(ValidationError, match="context_key"):
        _awarded(context_key="x" * 129)
    with pytest.raises(ValidationError, match="awarded_at"):
        _awarded(awarded_at=datetime(2026, 5, 1))  # noqa: DTZ001 - naive on purpose
