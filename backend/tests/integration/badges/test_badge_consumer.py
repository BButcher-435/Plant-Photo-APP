"""The ``badges`` consumer against PostgreSQL.

Covers awards on ``observation.verified`` (first discovery, category
expertise at its threshold, the endemic Anemone), what counts as a discovery,
idempotency (redelivery, concurrent duplicate deliveries, concurrent events
of one user), ``badge.awarded`` recorded once per award in the award's
transaction with the relay kick after the commit, ``contest.finalized``
(prizes with repeatable and one-off context keys, ``contest_winner``,
``contest_wins_count``), revoked awards never granted again, and unusable or
inactive catalogue entries.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.events.models import ProcessedEvent
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.badges import consumers
from app.modules.badges.consumers import BADGES_CONSUMER, BadgeDeps, BadgeOutcome, handle
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import Contest
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import create_user
from tests.factories.badges import award_badge, create_badge, default_badge_id
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import RecordingKick, envelope, verified_event
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.badges.helpers import (
    awarded_codes,
    awards_of,
    badge_events,
    finalized_event,
    verified_observation,
)
from tests.logs import capture_module_logs


async def _claims(session: AsyncSession, event_id: str) -> int:
    await session.commit()
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(ProcessedEvent)
        .where(
            ProcessedEvent.consumer == BADGES_CONSUMER,
            ProcessedEvent.event_id == uuid.UUID(event_id),
        )
    )
    await session.commit()
    return int(count or 0)


async def _codes_of(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    ids = {award.badge_id: award for award in await awards_of(session, user_id)}
    codes = await session.execute(
        sa.text("SELECT id, code FROM badges WHERE id = ANY(:ids)").bindparams(ids=list(ids))
    )
    await session.commit()
    return sorted(code for _, code in codes)


# --- observation.verified ---------------------------------------------------------------------


async def test_a_first_verified_species_earns_first_discovery(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    species = await create_species(session, category_code="flower")
    observation = await verified_observation(session, observer.id, species.id)
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=deps) is BadgeOutcome.AWARDED

    (award,) = await awards_of(session, observer.id)
    assert award.badge_id == default_badge_id("first_discovery")
    assert award.context_key == ""
    assert award.contest_id is None
    assert award.source_event_id == uuid.UUID(delivery["event_id"])
    assert award.revoked_at is None
    (event,) = await badge_events(session)
    assert event.aggregate_type == "user"
    assert event.aggregate_id == str(observer.id)
    assert event.payload == {
        "user_badge_id": str(award.id),
        "user_id": str(observer.id),
        "badge_id": str(award.badge_id),
        "badge_code": "first_discovery",
        "context_key": "",
        "contest_id": None,
        "awarded_at": event.payload["awarded_at"],
    }
    assert datetime.fromisoformat(event.payload["awarded_at"]) == award.awarded_at
    assert event.headers["causation_id"] == delivery["event_id"]
    assert await _claims(session, delivery["event_id"]) == 1
    assert kicks.calls == [deps.settings]


async def test_category_expertise_is_awarded_at_its_threshold(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    flowers = [await create_species(session, category_code="flower") for _ in range(10)]
    tree = await create_species(session, category_code="tree")
    observations = [
        await verified_observation(session, observer.id, species.id, days=index)
        for index, species in enumerate([tree, *flowers[:9]])
    ]

    assert await handle(envelope(verified_event(observations[-1])), deps=deps) is (
        BadgeOutcome.AWARDED
    )
    # Ten species overall, but only nine flowers: no flower expertise yet.
    assert awarded_codes(await badge_events(session)) == ["curious_explorer", "first_discovery"]

    tenth = await verified_observation(session, observer.id, flowers[9].id, days=20)
    assert await handle(envelope(verified_event(tenth)), deps=deps) is BadgeOutcome.AWARDED

    assert awarded_codes(await badge_events(session)) == [
        "curious_explorer",
        "expert_flower",
        "first_discovery",
    ]
    assert await _codes_of(session, observer.id) == [
        "curious_explorer",
        "expert_flower",
        "first_discovery",
    ]


async def test_the_endemic_anemone_earns_endemic_hunter(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await verified_observation(session, observer.id, anemone.id)

    assert await handle(envelope(verified_event(observation)), deps=deps) is BadgeOutcome.AWARDED

    assert await _codes_of(session, observer.id) == ["endemic_hunter", "first_discovery"]
    assert awarded_codes(await badge_events(session)) == ["endemic_hunter", "first_discovery"]


async def test_only_verified_live_observations_count(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    deleted_species = await create_species(session)
    pending_species = await create_species(session)
    deleted = await verified_observation(session, observer.id, deleted_species.id, deleted=True)
    await verified_observation(
        session, observer.id, pending_species.id, status=ObservationStatus.PENDING
    )
    await verified_observation(
        session, observer.id, pending_species.id, status=ObservationStatus.REJECTED
    )
    delivery = envelope(verified_event(deleted))

    assert await handle(delivery, deps=deps) is BadgeOutcome.NOTHING_NEW

    assert await awards_of(session, observer.id) == []
    assert await badge_events(session) == []
    assert await _claims(session, delivery["event_id"]) == 1
    assert kicks.calls == []


async def test_only_content_public_observations_count(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    """Awards are public (the profile showcase, with ``awarded_at``): an award earned
    by a private or followers-only observation would reveal its species, category or
    endemism and its verification time. Only content-public discoveries count, and
    only their verifications trigger an evaluation."""
    anemone = await create_anemone_coronaria(session)
    flower = await create_species(session, category_code="flower")
    tree = await create_species(session, category_code="tree")
    private = await verified_observation(
        session, observer.id, anemone.id, visibility=ContentVisibility.PRIVATE
    )
    followers_only = await verified_observation(
        session, observer.id, flower.id, visibility=ContentVisibility.FOLLOWERS
    )
    public = await verified_observation(session, observer.id, tree.id, days=1)

    # A public discovery exists, yet a hidden verification evaluates nothing.
    for hidden in (private, followers_only):
        delivery = envelope(verified_event(hidden))
        assert await handle(delivery, deps=deps) is BadgeOutcome.NOTHING_NEW
        assert await _claims(session, delivery["event_id"]) == 1
    assert await awards_of(session, observer.id) == []
    assert kicks.calls == []

    assert await handle(envelope(verified_event(public)), deps=deps) is BadgeOutcome.AWARDED

    # One public species: no endemic_hunter from the private Anemone.
    assert await _codes_of(session, observer.id) == ["first_discovery"]
    assert awarded_codes(await badge_events(session)) == ["first_discovery"]


async def test_banned_and_deleted_accounts_receive_no_badges(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick
) -> None:
    species = await create_species(session)
    for status in (UserStatus.BANNED, UserStatus.DELETED):
        user = await create_user(session, status=status)
        observation = await verified_observation(session, user.id, species.id)

        assert await handle(envelope(verified_event(observation)), deps=deps) is (
            BadgeOutcome.NOTHING_NEW
        )
        assert await awards_of(session, user.id) == []
    assert kicks.calls == []


async def test_frozen_accounts_still_receive_badges(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick
) -> None:
    """Freezing must not cost earned results (decision D46): they show after reactivation."""
    species = await create_species(session)
    user = await create_user(session, status=UserStatus.FROZEN)
    observation = await verified_observation(session, user.id, species.id)

    assert await handle(envelope(verified_event(observation)), deps=deps) is BadgeOutcome.AWARDED
    assert await _codes_of(session, user.id) == ["first_discovery"]


# --- Idempotency ------------------------------------------------------------------------------


async def test_a_redelivered_event_awards_nothing_twice(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    species = await create_species(session)
    observation = await verified_observation(session, observer.id, species.id)
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=deps) is BadgeOutcome.AWARDED
    assert await handle(delivery, deps=deps) is BadgeOutcome.DUPLICATE

    assert len(await awards_of(session, observer.id)) == 1
    assert len(await badge_events(session)) == 1
    assert await _claims(session, delivery["event_id"]) == 1
    assert len(kicks.calls) == 1


async def test_a_new_event_does_not_award_an_existing_badge_again(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    species = [await create_species(session) for _ in range(2)]
    first = await verified_observation(session, observer.id, species[0].id)
    assert await handle(envelope(verified_event(first)), deps=deps) is BadgeOutcome.AWARDED
    second = await verified_observation(session, observer.id, species[1].id, days=1)

    assert await handle(envelope(verified_event(second)), deps=deps) is BadgeOutcome.NOTHING_NEW

    assert len(await awards_of(session, observer.id)) == 1
    assert awarded_codes(await badge_events(session)) == ["first_discovery"]


async def test_concurrent_deliveries_of_one_event_award_once(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await verified_observation(session, observer.id, anemone.id)
    delivery = envelope(verified_event(observation))

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for _ in range(4)))

    assert sorted(outcomes) == sorted([BadgeOutcome.AWARDED, *[BadgeOutcome.DUPLICATE] * 3])
    assert await _codes_of(session, observer.id) == ["endemic_hunter", "first_discovery"]
    assert awarded_codes(await badge_events(session)) == ["endemic_hunter", "first_discovery"]
    assert await _claims(session, delivery["event_id"]) == 1
    assert len(kicks.calls) == 1


async def test_concurrent_events_of_one_user_award_each_badge_once(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    endemic = [await create_species(session, is_endemic=True) for _ in range(4)]
    observations = [
        await verified_observation(session, observer.id, species.id, days=index)
        for index, species in enumerate(endemic)
    ]
    deliveries = [envelope(verified_event(observation)) for observation in observations]

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for delivery in deliveries))

    assert BadgeOutcome.AWARDED in outcomes
    assert BadgeOutcome.DUPLICATE not in outcomes
    assert await _codes_of(session, observer.id) == ["endemic_hunter", "first_discovery"]
    assert awarded_codes(await badge_events(session)) == ["endemic_hunter", "first_discovery"]
    for delivery in deliveries:
        assert await _claims(session, delivery["event_id"]) == 1


async def test_a_revoked_award_is_never_granted_again(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick, observer: User
) -> None:
    moderator = await create_user(session)
    revoked = await award_badge(
        session,
        user_id=observer.id,
        badge_id=default_badge_id("first_discovery"),
        revoked_by_id=moderator.id,
    )
    species = await create_species(session)
    observation = await verified_observation(session, observer.id, species.id)

    assert await handle(envelope(verified_event(observation)), deps=deps) is (
        BadgeOutcome.NOTHING_NEW
    )

    (award,) = await awards_of(session, observer.id)
    assert award.id == revoked.id
    assert award.revoked_at is not None
    assert await badge_events(session) == []
    assert kicks.calls == []


# --- Relay kick -------------------------------------------------------------------------------


async def test_a_failing_kick_leaves_the_committed_awards(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    failing = RecordingKick(error=RuntimeError("broker at 10.0.0.7 refused"))
    deps = BadgeDeps(
        session_factory=deps.session_factory,
        settings=deps.settings,
        rules=deps.rules,
        kick_relay=failing,
    )
    species = await create_species(session)
    observation = await verified_observation(session, observer.id, species.id)

    with capture_module_logs(consumers) as logs:
        assert await handle(envelope(verified_event(observation)), deps=deps) is (
            BadgeOutcome.AWARDED
        )

    # The awards and their event were committed before the kick ran.
    assert len(await awards_of(session, observer.id)) == 1
    assert len(await badge_events(session)) == 1
    assert len(failing.calls) == 1
    kick_logs = [entry for entry in logs if entry["event"] == "badge_relay_kick_failed"]
    assert kick_logs == [
        {"event": "badge_relay_kick_failed", "error_type": "RuntimeError", "log_level": "warning"}
    ]


# --- Catalogue data ---------------------------------------------------------------------------


async def test_unusable_and_inactive_badges_are_skipped(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    unknown = await create_badge(session, rule_type="photo_count", rule_params={"threshold": 1})
    invalid = await create_badge(session, rule_params={"threshold": "one"})
    inactive = await create_badge(session, rule_params={"threshold": 1}, is_active=False)
    observations_badge = await create_badge(
        session, rule_type="verified_observation_count", rule_params={"threshold": 1}
    )
    species = await create_species(session)
    observation = await verified_observation(session, observer.id, species.id)

    assert await handle(envelope(verified_event(observation)), deps=deps) is BadgeOutcome.AWARDED

    awarded = {award.badge_id for award in await awards_of(session, observer.id)}
    assert awarded == {default_badge_id("first_discovery"), observations_badge.id}
    assert not awarded & {unknown.id, invalid.id, inactive.id}


async def test_a_moderator_threshold_change_applies_to_the_next_event(
    session: AsyncSession, deps: BadgeDeps, observer: User
) -> None:
    custom = await create_badge(session, rule_params={"threshold": 3})
    species = [await create_species(session) for _ in range(2)]
    first = await verified_observation(session, observer.id, species[0].id)
    await handle(envelope(verified_event(first)), deps=deps)
    await session.execute(
        sa.text("UPDATE badges SET rule_params = '{\"threshold\": 2}' WHERE id = :id").bindparams(
            id=custom.id
        )
    )
    await session.commit()
    second = await verified_observation(session, observer.id, species[1].id, days=1)

    assert await handle(envelope(verified_event(second)), deps=deps) is BadgeOutcome.AWARDED

    assert custom.id in {award.badge_id for award in await awards_of(session, observer.id)}


# --- contest.finalized ------------------------------------------------------------------------


async def test_winners_get_the_repeatable_prize_and_the_winner_badges(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick
) -> None:
    prize = await create_badge(
        session, code="spring_prize", rule_type="contest_prize", rule_params={}, is_repeatable=True
    )
    contest = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        finalized_at=datetime.now(UTC),
        prize_badge_id=prize.id,
    )
    users = [await create_user(session) for _ in range(4)]
    for rank, user in enumerate(users, start=1):
        await add_participant(
            session,
            contest_id=contest.id,
            user_id=user.id,
            score=10 - rank,
            final_rank=rank,
            is_winner=True,
        )
    event = finalized_event(
        contest,
        [(user.id, rank) for rank, user in enumerate(users, start=1)],
        prize_badge_id=prize.id,
    )

    assert await handle(envelope(event), deps=deps) is BadgeOutcome.AWARDED

    events = await badge_events(session)
    assert awarded_codes(events, users[0].id) == [
        "contest_champion",
        "contest_podium",
        "spring_prize",
    ]
    assert awarded_codes(events, users[1].id) == ["contest_podium", "spring_prize"]
    assert awarded_codes(events, users[2].id) == ["contest_podium", "spring_prize"]
    assert awarded_codes(events, users[3].id) == ["spring_prize"]
    for user in users:
        for award in await awards_of(session, user.id):
            assert award.context_key == str(contest.id)
            assert award.contest_id == contest.id
    assert all(event.payload["contest_id"] == str(contest.id) for event in events)
    assert len(kicks.calls) == 1


async def test_a_one_off_prize_is_awarded_once_across_contests(
    session: AsyncSession, deps: BadgeDeps
) -> None:
    prize = await create_badge(
        session, code="founders_prize", rule_type="contest_prize", rule_params={}
    )
    winner = await create_user(session)
    first = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        finalized_at=datetime.now(UTC),
        prize_badge_id=prize.id,
    )
    second = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        finalized_at=datetime.now(UTC),
        prize_badge_id=prize.id,
    )

    await handle(
        envelope(finalized_event(first, [(winner.id, 2)], prize_badge_id=prize.id)), deps=deps
    )
    await handle(
        envelope(finalized_event(second, [(winner.id, 2)], prize_badge_id=prize.id)), deps=deps
    )

    prizes = [award for award in await awards_of(session, winner.id) if award.badge_id == prize.id]
    (award,) = prizes
    assert award.context_key == ""
    assert award.contest_id == first.id
    podiums = [
        award
        for award in await awards_of(session, winner.id)
        if award.badge_id == default_badge_id("contest_podium")
    ]
    # The repeatable podium badge is earned once per contest.
    assert sorted(award.context_key for award in podiums) == sorted([str(first.id), str(second.id)])


async def test_contest_wins_count_uses_the_finalised_wins(
    session: AsyncSession, deps: BadgeDeps
) -> None:
    veteran_badge = await create_badge(
        session,
        code="two_time_winner",
        rule_type="contest_wins_count",
        rule_params={"threshold": 2},
    )
    winner = await create_user(session)
    earlier = await create_contest(
        session, status=ContestStatus.ARCHIVED, finalized_at=datetime.now(UTC)
    )
    await add_participant(
        session, contest_id=earlier.id, user_id=winner.id, final_rank=1, is_winner=True
    )
    unfinished = await create_contest(session, status=ContestStatus.ACTIVE)
    await add_participant(session, contest_id=unfinished.id, user_id=winner.id, is_winner=True)
    current = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC)
    )
    await add_participant(
        session, contest_id=current.id, user_id=winner.id, final_rank=2, is_winner=True
    )
    first_timer = await create_user(session)
    await add_participant(
        session, contest_id=current.id, user_id=first_timer.id, final_rank=1, is_winner=True
    )

    await handle(
        envelope(finalized_event(current, [(first_timer.id, 1), (winner.id, 2)])), deps=deps
    )

    events = await badge_events(session)
    assert awarded_codes(events, winner.id) == ["contest_podium", "two_time_winner"]
    assert awarded_codes(events, first_timer.id) == ["contest_champion", "contest_podium"]
    veteran = [
        award for award in await awards_of(session, winner.id) if award.badge_id == veteran_badge.id
    ]
    assert [(award.context_key, award.contest_id) for award in veteran] == [("", None)]


async def test_finalisation_skips_inactive_winners_and_survives_a_missing_prize(
    session: AsyncSession, deps: BadgeDeps
) -> None:
    contest = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC)
    )
    banned = await create_user(session, status=UserStatus.BANNED)
    winner = await create_user(session)
    missing_prize = uuid.uuid4()
    event = finalized_event(contest, [(banned.id, 1), (winner.id, 2)], prize_badge_id=missing_prize)

    with capture_module_logs(consumers) as logs:
        assert await handle(envelope(event), deps=deps) is BadgeOutcome.AWARDED

    assert await awards_of(session, banned.id) == []
    assert awarded_codes(await badge_events(session)) == ["contest_podium"]
    assert {
        "event": "contest_prize_badge_missing",
        "contest_id": str(contest.id),
        "badge_id": str(missing_prize),
        "log_level": "warning",
    } in logs


async def test_an_inactive_prize_badge_is_still_awarded(
    session: AsyncSession, deps: BadgeDeps
) -> None:
    prize = await create_badge(
        session,
        code="retired_prize",
        rule_type="contest_prize",
        rule_params={},
        is_active=False,
    )
    contest = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        finalized_at=datetime.now(UTC),
        prize_badge_id=prize.id,
    )
    winner = await create_user(session)

    await handle(
        envelope(finalized_event(contest, [(winner.id, 5)], prize_badge_id=prize.id)), deps=deps
    )

    assert [award.badge_id for award in await awards_of(session, winner.id)] == [prize.id]


async def _contests_won_by(session: AsyncSession, users: list[User], count: int) -> list[Contest]:
    contests = [
        await create_contest(session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC))
        for _ in range(count)
    ]
    for contest in contests:
        for user in users:
            await add_participant(session, contest_id=contest.id, user_id=user.id, is_winner=True)
    return contests


async def test_concurrent_finalisations_with_shared_winners_never_deadlock(
    session: AsyncSession, deps: BadgeDeps
) -> None:
    first_win = await create_badge(
        session, code="first_win", rule_type="contest_wins_count", rule_params={"threshold": 1}
    )
    for _ in range(3):
        alice = await create_user(session)
        bob = await create_user(session)
        contests = await _contests_won_by(session, [alice, bob], 2)
        # The same two winners in opposite rank order: both transactions insert
        # the same one-off awards, in one fixed order whatever the ranks.
        events = [
            finalized_event(contests[0], [(alice.id, 1), (bob.id, 2)]),
            finalized_event(contests[1], [(bob.id, 1), (alice.id, 2)]),
        ]

        outcomes = await asyncio.gather(*(handle(envelope(event), deps=deps) for event in events))

        # Each contest's own podium awards are new for both deliveries.
        assert outcomes == [BadgeOutcome.AWARDED, BadgeOutcome.AWARDED]
        for user in (alice, bob):
            awards = await awards_of(session, user.id)
            assert [award.badge_id for award in awards].count(first_win.id) == 1
            podiums = [
                award.context_key
                for award in awards
                if award.badge_id == default_badge_id("contest_podium")
            ]
            assert sorted(podiums) == sorted(str(contest.id) for contest in contests)
    assert awarded_codes(await badge_events(session)).count("first_win") == 6


async def test_a_redelivered_finalisation_awards_nothing_twice(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick
) -> None:
    contest = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC)
    )
    winner = await create_user(session)
    delivery = envelope(finalized_event(contest, [(winner.id, 1)]))

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for _ in range(3)))

    assert sorted(outcomes) == sorted([BadgeOutcome.AWARDED, *[BadgeOutcome.DUPLICATE] * 2])
    assert awarded_codes(await badge_events(session)) == ["contest_champion", "contest_podium"]
    assert len(kicks.calls) == 1


async def test_a_finalisation_without_winners_claims_the_event(
    session: AsyncSession, deps: BadgeDeps, kicks: RecordingKick
) -> None:
    contest = await create_contest(
        session, status=ContestStatus.FINISHED, finalized_at=datetime.now(UTC)
    )
    delivery = envelope(finalized_event(contest, [], participant_count=7))

    assert await handle(delivery, deps=deps) is BadgeOutcome.NOTHING_NEW

    assert await badge_events(session) == []
    assert await _claims(session, delivery["event_id"]) == 1
    assert kicks.calls == []
