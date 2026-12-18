"""The ``notifications`` consumer against PostgreSQL: every event mapping,
recipients' preferences and status, idempotency and contest result batches."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.consumer import PermanentEventError, is_event_claimed
from app.events.events import (
    BadgeAwarded,
    ContestFinalized,
    ContestWinner,
    DomainEvent,
    ObservationDeleted,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationSubmitted,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.contests import service as contests_service
from app.modules.contests.enums import ContestStatus
from app.modules.notifications.consumers import (
    NOTIFICATIONS_CONSUMER,
    HandlingOutcome,
    NotificationDeps,
    handle,
)
from app.modules.notifications.enums import NotificationKind
from app.workers.runtime import RetryRequested
from tests.factories.auth import create_user
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import envelope
from tests.factories.notifications import notifications_of
from tests.factories.settings import set_user_settings
from tests.integration.notifications.conftest import CONTEST_BATCH_SIZE

NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
OBSERVATION_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000aa")
SPECIES_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000bb")
ORIGINAL_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000cc")
USER_BADGE_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000dd")
BADGE_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000ee")
CONTEST_ID = uuid.UUID("0193b7c4-0000-7000-8000-0000000000ff")


def verified(user_id: uuid.UUID) -> ObservationVerified:
    return ObservationVerified(
        observation_id=OBSERVATION_ID,
        user_id=user_id,
        species_id=SPECIES_ID,
        category_code="flower",
        verification_method="automatic",
        confidence_score=0.93,
        is_location_sensitive=True,
        observed_at=NOW,
        verified_at=NOW,
    )


def rejected(user_id: uuid.UUID, reason: str = "low_quality") -> ObservationRejected:
    return ObservationRejected(
        observation_id=OBSERVATION_ID,
        user_id=user_id,
        rejection_reason=reason,
        verification_method="automatic",
    )


def review_requested(user_id: uuid.UUID) -> ObservationReviewRequested:
    return ObservationReviewRequested(
        observation_id=OBSERVATION_ID,
        user_id=user_id,
        category_code="flower",
        reasons=["low_confidence", "duplicate_conflict"],
    )


def revoked(user_id: uuid.UUID) -> ObservationVerificationRevoked:
    return ObservationVerificationRevoked(
        observation_id=OBSERVATION_ID,
        user_id=user_id,
        species_id=SPECIES_ID,
        reason="duplicate",
        original_observation_id=ORIGINAL_ID,
        revoked_at=NOW,
    )


def awarded(user_id: uuid.UUID, contest_id: uuid.UUID | None = None) -> BadgeAwarded:
    return BadgeAwarded(
        user_badge_id=USER_BADGE_ID,
        user_id=user_id,
        badge_id=BADGE_ID,
        badge_code="contest_champion" if contest_id else "first_discovery",
        context_key=str(contest_id) if contest_id else "",
        contest_id=contest_id,
        awarded_at=NOW,
    )


EventFactory = Callable[[uuid.UUID], DomainEvent]

# (event, kind, payload) of every single-recipient mapping (contract 15.1).
MAPPINGS: list[tuple[EventFactory, NotificationKind, dict[str, Any]]] = [
    (
        verified,
        NotificationKind.OBSERVATION_VERIFIED,
        {"observation_id": str(OBSERVATION_ID), "species_id": str(SPECIES_ID)},
    ),
    (
        rejected,
        NotificationKind.OBSERVATION_REJECTED,
        {"observation_id": str(OBSERVATION_ID), "rejection_reason": "low_quality"},
    ),
    (
        review_requested,
        NotificationKind.OBSERVATION_IN_REVIEW,
        {"observation_id": str(OBSERVATION_ID)},
    ),
    (
        revoked,
        NotificationKind.OBSERVATION_REJECTED,
        {"observation_id": str(OBSERVATION_ID), "rejection_reason": "duplicate", "revoked": True},
    ),
    (
        awarded,
        NotificationKind.BADGE_AWARDED,
        {
            "user_badge_id": str(USER_BADGE_ID),
            "badge_id": str(BADGE_ID),
            "badge_code": "first_discovery",
            "contest_id": None,
        },
    ),
    (
        lambda user_id: awarded(user_id, CONTEST_ID),
        NotificationKind.BADGE_AWARDED,
        {
            "user_badge_id": str(USER_BADGE_ID),
            "badge_id": str(BADGE_ID),
            "badge_code": "contest_champion",
            "contest_id": str(CONTEST_ID),
        },
    ),
]
MAPPING_IDS = [
    "verified",
    "rejected",
    "review_requested",
    "revoked",
    "badge_awarded",
    "contest_badge_awarded",
]


async def _claimed(session: AsyncSession, delivery: dict[str, Any]) -> bool:
    await session.commit()
    claimed = await is_event_claimed(
        session, NOTIFICATIONS_CONSUMER, uuid.UUID(delivery["event_id"])
    )
    await session.commit()
    return claimed


# --- Single-recipient events ------------------------------------------------------------------


@pytest.mark.parametrize(("make", "kind", "payload"), MAPPINGS, ids=MAPPING_IDS)
async def test_each_event_notifies_its_user_with_their_own_data(
    session: AsyncSession,
    deps: NotificationDeps,
    recipient: User,
    *,
    make: EventFactory,
    kind: NotificationKind,
    payload: dict[str, Any],
) -> None:
    delivery = envelope(make(recipient.id))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    (row,) = await notifications_of(session, recipient.id)
    assert row.kind is kind
    assert row.payload == payload
    assert row.dedupe_key == f"{delivery['event_id']}:{kind.value}"
    assert row.actor_id is None
    assert row.read_at is None
    assert await _claimed(session, delivery)


@pytest.mark.parametrize(("make", "kind", "payload"), MAPPINGS, ids=MAPPING_IDS)
async def test_a_redelivered_event_notifies_once(
    session: AsyncSession,
    deps: NotificationDeps,
    recipient: User,
    *,
    make: EventFactory,
    kind: NotificationKind,
    payload: dict[str, Any],
) -> None:
    delivery = envelope(make(recipient.id))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED
    assert await handle(delivery, deps=deps) is HandlingOutcome.DUPLICATE

    assert len(await notifications_of(session, recipient.id)) == 1


async def test_concurrent_deliveries_notify_once(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    delivery = envelope(verified(recipient.id))

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for _ in range(4)))

    assert sorted(outcomes) == sorted([HandlingOutcome.APPLIED] + [HandlingOutcome.DUPLICATE] * 3)
    assert len(await notifications_of(session, recipient.id)) == 1


async def test_the_same_event_id_in_an_unclaimed_retry_does_not_notify_twice(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    event_id = uuid.uuid4()
    first = envelope(verified(recipient.id), event_id=event_id)
    await handle(first, deps=deps)
    # The claim is lost (e.g. processed_events purged): the dedupe key still holds.
    await session.execute(sa.text("DELETE FROM processed_events"))
    await session.commit()

    assert await handle(first, deps=deps) is HandlingOutcome.SKIPPED
    assert len(await notifications_of(session, recipient.id)) == 1


async def test_a_verification_and_its_revocation_are_two_notifications(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    await handle(envelope(verified(recipient.id)), deps=deps)
    await handle(envelope(revoked(recipient.id)), deps=deps)

    rows = await notifications_of(session, recipient.id)
    assert [row.kind for row in rows] == [
        NotificationKind.OBSERVATION_VERIFIED,
        NotificationKind.OBSERVATION_REJECTED,
    ]
    assert str(ORIGINAL_ID) not in str(rows[1].payload)


async def test_an_unknown_rejection_reason_is_sent_as_other(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    await handle(
        envelope(rejected(recipient.id, reason="Looks like a photo of a screen")), deps=deps
    )

    (row,) = await notifications_of(session, recipient.id)
    assert row.payload == {"observation_id": str(OBSERVATION_ID), "rejection_reason": "other"}


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED, UserStatus.DELETED])
async def test_inactive_recipients_get_nothing(
    session: AsyncSession, deps: NotificationDeps, status: UserStatus
) -> None:
    user = await create_user(session, status=status)
    delivery = envelope(verified(user.id))

    assert await handle(delivery, deps=deps) is HandlingOutcome.SKIPPED

    assert await notifications_of(session, user.id) == []
    assert await _claimed(session, delivery)


@pytest.mark.parametrize(
    ("preferences", "make", "delivered"),
    [
        ({"observation_verified": False}, verified, False),
        ({"observation_verified": {"in_app": False}}, verified, False),
        ({"observation_verified": {"in_app": False, "push": True}}, verified, False),
        ({"observation_verified": {"push": False}}, verified, True),
        ({"observation_verified": True}, verified, True),
        ({"observation_verified": "off"}, verified, True),
        ({"badge_awarded": False}, verified, True),
        ({"badge_awarded": False}, awarded, False),
        ({"observation_rejected": False}, revoked, False),
        ({"observation_rejected": {"in_app": False}}, rejected, False),
        ({"observation_in_review": False}, review_requested, False),
        ({}, review_requested, True),
    ],
)
async def test_notification_preferences_turn_kinds_off(
    session: AsyncSession,
    deps: NotificationDeps,
    recipient: User,
    *,
    preferences: dict[str, Any],
    make: EventFactory,
    delivered: bool,
) -> None:
    await set_user_settings(session, recipient.id, notification_preferences=preferences)
    delivery = envelope(make(recipient.id))

    outcome = await handle(delivery, deps=deps)

    assert outcome is (HandlingOutcome.APPLIED if delivered else HandlingOutcome.SKIPPED)
    assert len(await notifications_of(session, recipient.id)) == (1 if delivered else 0)
    assert await _claimed(session, delivery)


@pytest.mark.parametrize(
    "event",
    [
        ObservationSubmitted(observation_id=OBSERVATION_ID, user_id=SPECIES_ID, media_id=BADGE_ID),
        ObservationDeleted(observation_id=OBSERVATION_ID, user_id=SPECIES_ID, was_verified=True),
    ],
    ids=["submitted", "deleted"],
)
async def test_events_the_consumer_does_not_handle_are_permanent_errors(
    deps: NotificationDeps, event: DomainEvent
) -> None:
    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(event), deps=deps)


# --- Contest results --------------------------------------------------------------------------


def _finalized(contest_id: uuid.UUID, winners: list[ContestWinner], count: int) -> ContestFinalized:
    return ContestFinalized(
        contest_id=contest_id,
        slug="manisa-endemik-flora-haftasi",
        prize_badge_id=None,
        winners=winners,
        participant_count=count,
        finalized_at=NOW,
    )


async def _finalised_contest(
    session: AsyncSession, standings: list[tuple[User, int, float, bool]]
) -> uuid.UUID:
    contest = await create_contest(
        session,
        slug="manisa-endemik-flora-haftasi",
        status=ContestStatus.FINISHED,
        finalized_at=NOW,
    )
    for user, rank, score, is_winner in standings:
        await add_participant(
            session,
            contest_id=contest.id,
            user_id=user.id,
            score=score,
            final_rank=rank,
            is_winner=is_winner,
        )
    return contest.id


async def test_every_participant_gets_their_own_contest_result_in_batches(
    session: AsyncSession, deps: NotificationDeps
) -> None:
    users = [await create_user(session) for _ in range(5)]
    standings = [
        (user, rank, score, rank <= 3)
        for user, rank, score in zip(users, (1, 2, 3, 4, 5), (9.0, 7.5, 3.0, 1.0, 0.0), strict=True)
    ]
    contest_id = await _finalised_contest(session, standings)
    winners = [
        ContestWinner(user_id=user.id, rank=rank, score=score)
        for user, rank, score, _ in standings[:3]
    ]
    delivery = envelope(_finalized(contest_id, winners, len(users)))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    for user, rank, score, is_winner in standings:
        (row,) = await notifications_of(session, user.id)
        assert row.kind is NotificationKind.CONTEST_RESULT
        assert row.payload == {
            "contest_id": str(contest_id),
            "slug": "manisa-endemik-flora-haftasi",
            "rank": rank,
            "score": score,
            "is_winner": is_winner,
        }
        assert row.dedupe_key == f"{delivery['event_id']}:contest_result"
    assert await _claimed(session, delivery)
    assert await handle(delivery, deps=deps) is HandlingOutcome.DUPLICATE
    for user in users:
        assert len(await notifications_of(session, user.id)) == 1


async def test_contest_results_skip_inactive_and_opted_out_participants(
    session: AsyncSession, deps: NotificationDeps
) -> None:
    active = await create_user(session)
    frozen = await create_user(session, status=UserStatus.FROZEN)
    opted_out = await create_user(session)
    channel_off = await create_user(session)
    await set_user_settings(
        session, opted_out.id, notification_preferences={"contest_result": False}
    )
    await set_user_settings(
        session, channel_off.id, notification_preferences={"contest_result": {"in_app": False}}
    )
    contest_id = await _finalised_contest(
        session,
        [
            (active, 1, 4.0, True),
            (frozen, 2, 3.0, True),
            (opted_out, 3, 2.0, True),
            (channel_off, 4, 1.0, False),
        ],
    )

    outcome = await handle(envelope(_finalized(contest_id, [], 4)), deps=deps)

    assert outcome is HandlingOutcome.APPLIED
    assert len(await notifications_of(session, active.id)) == 1
    for skipped in (frozen, opted_out, channel_off):
        assert await notifications_of(session, skipped.id) == []


async def test_a_participant_count_that_fills_whole_batches_is_claimed_with_an_empty_batch(
    session: AsyncSession, deps: NotificationDeps
) -> None:
    users = [await create_user(session) for _ in range(2 * CONTEST_BATCH_SIZE)]
    contest_id = await _finalised_contest(
        session, [(user, rank, 1.0, False) for rank, user in enumerate(users, start=1)]
    )
    delivery = envelope(_finalized(contest_id, [], len(users)))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    for user in users:
        assert len(await notifications_of(session, user.id)) == 1
    assert await _claimed(session, delivery)


async def test_a_contest_without_participants_is_claimed_without_notifications(
    session: AsyncSession, deps: NotificationDeps
) -> None:
    contest_id = await _finalised_contest(session, [])
    delivery = envelope(_finalized(contest_id, [], 0))

    assert await handle(delivery, deps=deps) is HandlingOutcome.SKIPPED
    assert await _claimed(session, delivery)


async def test_a_retried_contest_delivery_finishes_without_duplicates(
    session: AsyncSession, deps: NotificationDeps, monkeypatch: pytest.MonkeyPatch
) -> None:
    users = [await create_user(session) for _ in range(5)]
    contest_id = await _finalised_contest(
        session, [(user, rank, 1.0, False) for rank, user in enumerate(users, start=1)]
    )
    delivery = envelope(_finalized(contest_id, [], len(users)))
    real = contests_service.participants_of
    calls = 0

    async def flaky(session: AsyncSession, contest_id: uuid.UUID, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OperationalError("SELECT", {}, ConnectionResetError("connection lost"))
        return await real(session, contest_id, **kwargs)

    monkeypatch.setattr(contests_service, "participants_of", flaky)
    with pytest.raises(RetryRequested) as retry:
        await handle(delivery, deps=deps)
    assert retry.value.reason == "OperationalError: transient infrastructure error"
    assert retry.value.countdown == deps.settings.outbox.retry_base_seconds

    # The first batch is committed, the event is not claimed yet.
    notified = [user for user in users if await notifications_of(session, user.id)]
    assert len(notified) == CONTEST_BATCH_SIZE
    assert not await _claimed(session, delivery)

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED
    for user in users:
        assert len(await notifications_of(session, user.id)) == 1
    assert await _claimed(session, delivery)
