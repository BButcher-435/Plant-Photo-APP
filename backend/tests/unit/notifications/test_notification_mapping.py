"""Event -> notification mapping, dedupe keys and payload privacy (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.events.events import (
    FORBIDDEN_PAYLOAD_FIELDS,
    BadgeAwarded,
    ContestFinalized,
    ContestWinner,
    DomainEvent,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.modules.contests.service import ParticipantRow
from app.modules.notifications import service
from app.modules.notifications.consumers import (
    NotificationDeps,
    contest_result_draft,
    handle,
    notification_for,
)
from app.modules.notifications.enums import NotificationKind
from app.workers.runtime import RetryRequested
from tests.factories.events import envelope

NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
EVENT_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000001")
USER_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000002")
OTHER_USER_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000003")
OBSERVATION_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000004")
ORIGINAL_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000005")
SPECIES_ID = uuid.UUID("0193b7c4-0000-7000-8000-000000000006")


def _events() -> list[DomainEvent]:
    return [
        ObservationVerified(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            species_id=SPECIES_ID,
            category_code="flower",
            verification_method="expert",
            confidence_score=None,
            is_location_sensitive=True,
            observed_at=NOW,
            verified_at=NOW,
        ),
        ObservationRejected(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            rejection_reason="not_nature",
            verification_method="automatic",
        ),
        ObservationReviewRequested(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            category_code=None,
            reasons=["duplicate_conflict"],
        ),
        ObservationVerificationRevoked(
            observation_id=OBSERVATION_ID,
            user_id=USER_ID,
            species_id=SPECIES_ID,
            reason="duplicate",
            original_observation_id=ORIGINAL_ID,
            revoked_at=NOW,
        ),
        BadgeAwarded(
            user_badge_id=uuid.uuid4(),
            user_id=USER_ID,
            badge_id=uuid.uuid4(),
            badge_code="endemic_hunter",
            context_key="",
            contest_id=None,
            awarded_at=NOW,
        ),
    ]


def _finalized() -> ContestFinalized:
    return ContestFinalized(
        contest_id=uuid.uuid4(),
        slug="kayac-mineral-avi",
        prize_badge_id=uuid.uuid4(),
        winners=[ContestWinner(user_id=OTHER_USER_ID, rank=1, score=12.0)],
        participant_count=2,
        finalized_at=NOW,
    )


@pytest.mark.parametrize("event", _events(), ids=lambda event: event.event_type)
def test_single_recipient_notifications_go_to_the_events_user(event: DomainEvent) -> None:
    draft = notification_for(EVENT_ID, event)

    assert draft.user_id == USER_ID
    assert draft.dedupe_key == f"{EVENT_ID}:{draft.kind.value}"


@pytest.mark.parametrize("event", _events(), ids=lambda event: event.event_type)
def test_payloads_carry_no_location_names_or_other_users_data(event: DomainEvent) -> None:
    draft = notification_for(EVENT_ID, event)
    text = str(draft.payload)

    assert not set(draft.payload) & FORBIDDEN_PAYLOAD_FIELDS
    assert "original_observation_id" not in draft.payload
    assert "duplicate_of_id" not in draft.payload
    assert str(ORIGINAL_ID) not in text
    assert str(USER_ID) not in text
    assert all(value is None or isinstance(value, str | bool) for value in draft.payload.values())


def test_the_revocation_is_a_duplicate_rejection() -> None:
    draft = notification_for(EVENT_ID, _events()[3])

    assert draft.kind is NotificationKind.OBSERVATION_REJECTED
    assert draft.payload == {
        "observation_id": str(OBSERVATION_ID),
        "rejection_reason": "duplicate",
        "revoked": True,
    }


@pytest.mark.parametrize(
    ("reason", "sent"),
    [
        ("not_nature", "not_nature"),
        ("duplicate", "duplicate"),
        ("free text", "other"),
        ("", "other"),
    ],
)
def test_rejection_reasons_are_codes_only(reason: str, sent: str) -> None:
    event = ObservationRejected(
        observation_id=OBSERVATION_ID,
        user_id=USER_ID,
        rejection_reason=reason,
        verification_method="expert",
    )

    assert notification_for(EVENT_ID, event).payload["rejection_reason"] == sent


def test_a_contest_result_carries_the_participants_own_standing() -> None:
    event = _finalized()
    participant = ParticipantRow(user_id=USER_ID, final_rank=2, score=4.5, is_winner=False)

    draft = contest_result_draft(EVENT_ID, event, participant)

    assert draft.user_id == USER_ID
    assert draft.kind is NotificationKind.CONTEST_RESULT
    assert draft.payload == {
        "contest_id": str(event.contest_id),
        "slug": "kayac-mineral-avi",
        "rank": 2,
        "score": 4.5,
        "is_winner": False,
    }
    assert str(OTHER_USER_ID) not in str(draft.payload)
    assert draft.dedupe_key == f"{EVENT_ID}:contest_result"


def test_contest_results_have_no_single_recipient_mapping() -> None:
    with pytest.raises(ValueError, match="single-recipient"):
        notification_for(EVENT_ID, _finalized())


def test_dedupe_keys_fit_the_column() -> None:
    longest = max(NotificationKind, key=lambda kind: len(kind.value))

    assert len(service.dedupe_key(EVENT_ID, longest)) <= service.DEDUPE_KEY_MAX_LENGTH


class _BrokenFactory:
    """A session factory whose sessions fail to connect (an outage)."""

    def __call__(self) -> Any:
        return self

    async def __aenter__(self) -> Any:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("refused"))

    async def __aexit__(self, *args: object) -> None:
        return None


@pytest.mark.parametrize("event", [*_events(), _finalized()], ids=lambda event: event.event_type)
async def test_an_outage_is_retried_with_a_safe_reason(
    settings: Settings, event: DomainEvent
) -> None:
    deps = NotificationDeps(session_factory=_BrokenFactory(), settings=settings)  # type: ignore[arg-type]

    with pytest.raises(RetryRequested) as retry:
        await handle(envelope(event), deps=deps)

    assert retry.value.reason == "OperationalError: transient infrastructure error"
    assert retry.value.countdown == settings.outbox.retry_base_seconds
