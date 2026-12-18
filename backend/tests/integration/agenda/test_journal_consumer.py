"""The ``agenda`` consumer against PostgreSQL: journal entries and first sightings.

Covers idempotency (redelivery, concurrent duplicate deliveries), order
tolerance (a deletion processed before, during or after the verification),
the first-sighting election (earlier observations verified later,
concurrent verifications of one species, deletions passing the flag on) and
the claim being part of the journal transaction.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.events.consumer import PermanentEventError, is_event_claimed
from app.events.events import ObservationSubmitted
from app.events.models import ProcessedEvent
from app.modules.agenda import service
from app.modules.agenda.consumers import (
    AGENDA_CONSUMER,
    AgendaDeps,
    HandlingOutcome,
    handle,
)
from app.modules.auth.models import User
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.models import Observation
from app.modules.species.service import SpeciesBrief
from tests.factories.agenda import create_verified_observation, first_sightings, journal_entries
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope, revoked_event, verified_event
from tests.factories.observations import create_observation
from tests.factories.verification import set_observation
from tests.locks import backend_pid, wait_until_blocked

APRIL: datetime = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)


async def _verified(
    session: AsyncSession,
    observer: User,
    species: SpeciesBrief,
    *,
    days: int = 0,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
) -> Observation:
    return await create_verified_observation(
        session,
        user_id=observer.id,
        species_id=species.id,
        observed_at=APRIL + timedelta(days=days),
        visibility=visibility,
    )


async def _claims(session: AsyncSession, event_id: uuid.UUID) -> int:
    await session.commit()
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(ProcessedEvent)
        .where(ProcessedEvent.consumer == AGENDA_CONSUMER, ProcessedEvent.event_id == event_id)
    )
    await session.commit()
    return int(count or 0)


# --- Recording ------------------------------------------------------------------------------


async def test_a_verified_observation_enters_the_journal_as_first_sighting(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await create_verified_observation(
        session,
        user_id=observer.id,
        species_id=flower.id,
        observed_at=APRIL,
        visibility=ContentVisibility.FOLLOWERS,
        # The upload category differs from the verified species' category.
        category_code="tree",
    )
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    (entry,) = await journal_entries(session, observer.id)
    assert entry.observation_id == observation.id
    assert entry.species_id == flower.id
    assert entry.category_code == "flower"
    assert entry.observed_at == APRIL
    assert entry.visibility is ContentVisibility.FOLLOWERS
    assert entry.is_first_of_species is True
    assert await _claims(session, uuid.UUID(delivery["event_id"])) == 1


async def test_a_redelivered_event_changes_nothing(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED
    assert await handle(delivery, deps=deps) is HandlingOutcome.DUPLICATE

    entries = await journal_entries(session, observer.id)
    assert [entry.observation_id for entry in entries] == [observation.id]
    assert await _claims(session, uuid.UUID(delivery["event_id"])) == 1


async def test_another_verified_event_of_the_same_observation_adds_no_entry(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)

    assert await handle(envelope(verified_event(observation)), deps=deps) is (
        HandlingOutcome.APPLIED
    )
    assert await handle(envelope(verified_event(observation)), deps=deps) is (
        HandlingOutcome.SKIPPED
    )

    assert len(await journal_entries(session, observer.id)) == 1


async def test_concurrent_deliveries_of_one_event_apply_it_once(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    delivery = envelope(verified_event(observation))

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for _ in range(4)))

    assert sorted(outcomes) == sorted([HandlingOutcome.APPLIED] + [HandlingOutcome.DUPLICATE] * 3)
    assert len(await journal_entries(session, observer.id)) == 1
    assert await _claims(session, uuid.UUID(delivery["event_id"])) == 1


@pytest.mark.parametrize(
    "status",
    [ObservationStatus.PENDING, ObservationStatus.EXPERT_REVIEW, ObservationStatus.REJECTED],
)
async def test_an_observation_that_is_not_verified_is_claimed_without_an_entry(
    session: AsyncSession,
    deps: AgendaDeps,
    observer: User,
    flower: SpeciesBrief,
    status: ObservationStatus,
) -> None:
    observation = await create_verified_observation(
        session, user_id=observer.id, species_id=flower.id, status=status
    )
    event = verified_event(observation)
    delivery = envelope(event)

    assert await handle(delivery, deps=deps) is HandlingOutcome.SKIPPED

    assert await journal_entries(session, observer.id) == []
    assert await _claims(session, uuid.UUID(delivery["event_id"])) == 1


async def test_an_unknown_observation_is_claimed_without_an_entry(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    event = verified_event(observation).model_copy(update={"observation_id": uuid.uuid4()})

    assert await handle(envelope(event), deps=deps) is HandlingOutcome.SKIPPED
    assert await journal_entries(session, observer.id) == []


# --- Order tolerance --------------------------------------------------------------------------


async def test_a_deletion_processed_before_the_verification_leaves_no_entry(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    await set_observation(session, observation.id, deleted_at=datetime.now(UTC))

    assert await handle(envelope(deleted_event(observation)), deps=deps) is (
        HandlingOutcome.SKIPPED
    )
    assert await handle(envelope(verified_event(observation)), deps=deps) is (
        HandlingOutcome.SKIPPED
    )

    assert await journal_entries(session, observer.id) == []


async def test_a_deletion_in_progress_is_waited_for_and_then_seen(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    async with deps.session_factory() as deleter:
        # What DELETE /observations/{id} does: lock the row FOR UPDATE, soft delete.
        await deleter.execute(
            sa.select(Observation.id).where(Observation.id == observation.id).with_for_update()
        )
        consumer = asyncio.create_task(handle(envelope(verified_event(observation)), deps=deps))
        # FOR SHARE must wait for the deletion's FOR UPDATE.
        await wait_until_blocked(session, consumer, holder_pid=await backend_pid(deleter))
        await deleter.execute(
            sa.update(Observation)
            .where(Observation.id == observation.id)
            .values(deleted_at=sa.func.now())
        )
        await deleter.commit()

    assert await consumer is HandlingOutcome.SKIPPED
    assert await journal_entries(session, observer.id) == []


async def test_a_deletion_after_the_verification_removes_the_entry(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    await handle(envelope(verified_event(observation)), deps=deps)
    await set_observation(session, observation.id, deleted_at=datetime.now(UTC))
    delivery = envelope(deleted_event(observation))

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED
    assert await handle(delivery, deps=deps) is HandlingOutcome.DUPLICATE

    assert await journal_entries(session, observer.id) == []


async def test_a_deletion_event_removes_the_entry_whatever_was_verified_says(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)
    await handle(envelope(verified_event(observation)), deps=deps)

    outcome = await handle(envelope(deleted_event(observation, was_verified=False)), deps=deps)

    assert outcome is HandlingOutcome.APPLIED
    assert await journal_entries(session, observer.id) == []


async def test_a_revocation_removes_the_entry_and_passes_the_first_sighting_on(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    copy = await _verified(session, observer, flower, days=0)
    original = await _verified(session, observer, flower, days=3)
    for observation in (copy, original):
        await handle(envelope(verified_event(observation)), deps=deps)
    assert await first_sightings(session, observer.id) == {flower.id: copy.id}
    await set_observation(
        session,
        copy.id,
        status=ObservationStatus.REJECTED,
        rejection_reason=RejectionReason.DUPLICATE,
    )

    outcome = await handle(
        envelope(revoked_event(copy, original_observation_id=original.id)), deps=deps
    )

    assert outcome is HandlingOutcome.APPLIED
    entries = await journal_entries(session, observer.id)
    assert [entry.observation_id for entry in entries] == [original.id]
    assert entries[0].is_first_of_species is True


async def test_removing_an_observation_without_an_entry_is_fine(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observation = await _verified(session, observer, flower)

    assert await handle(envelope(revoked_event(observation)), deps=deps) is (
        HandlingOutcome.SKIPPED
    )


# --- First sightings ------------------------------------------------------------------------


async def test_an_earlier_observation_verified_later_takes_the_first_sighting_over(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    later = await _verified(session, observer, flower, days=10)
    earlier = await _verified(session, observer, flower, days=1)

    await handle(envelope(verified_event(later)), deps=deps)
    assert await first_sightings(session, observer.id) == {flower.id: later.id}
    await handle(envelope(verified_event(earlier)), deps=deps)

    entries = await journal_entries(session, observer.id)
    assert [(entry.observation_id, entry.is_first_of_species) for entry in entries] == [
        (earlier.id, True),
        (later.id, False),
    ]


async def test_equal_observation_times_are_ordered_by_observation_id(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    first, second = sorted(
        [await _verified(session, observer, flower), await _verified(session, observer, flower)],
        key=lambda observation: observation.id,
    )
    for observation in (second, first):
        await handle(envelope(verified_event(observation)), deps=deps)

    assert await first_sightings(session, observer.id) == {flower.id: first.id}


async def test_first_sightings_are_per_user_and_species(
    session: AsyncSession,
    deps: AgendaDeps,
    observer: User,
    flower: SpeciesBrief,
    tree: SpeciesBrief,
) -> None:
    other = await create_user(session)
    mine_flower = await _verified(session, observer, flower, days=5)
    mine_tree = await _verified(session, observer, tree, days=6)
    theirs = await _verified(session, other, flower, days=1)
    for observation in (mine_flower, mine_tree, theirs):
        await handle(envelope(verified_event(observation)), deps=deps)

    assert await first_sightings(session, observer.id) == {
        flower.id: mine_flower.id,
        tree.id: mine_tree.id,
    }
    assert await first_sightings(session, other.id) == {flower.id: theirs.id}


async def test_concurrent_verifications_of_one_species_elect_the_earliest_once(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observations = [await _verified(session, observer, flower, days=day) for day in (7, 3, 9, 5)]

    for _ in range(2):
        outcomes = await asyncio.gather(
            *(handle(envelope(verified_event(item)), deps=deps) for item in observations)
        )
        assert set(outcomes) <= {HandlingOutcome.APPLIED, HandlingOutcome.SKIPPED}

    entries = await journal_entries(session, observer.id)
    assert len(entries) == 4
    flagged = [entry.observation_id for entry in entries if entry.is_first_of_species]
    assert flagged == [observations[1].id]


async def test_concurrent_verifications_and_deletions_keep_one_correct_first_sighting(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    kept_early = await _verified(session, observer, flower, days=2)
    removed_earliest = await _verified(session, observer, flower, days=1)
    kept_late = await _verified(session, observer, flower, days=8)
    await handle(envelope(verified_event(removed_earliest)), deps=deps)
    await set_observation(session, removed_earliest.id, deleted_at=datetime.now(UTC))

    await asyncio.gather(
        handle(envelope(verified_event(kept_late)), deps=deps),
        handle(envelope(deleted_event(removed_earliest)), deps=deps),
        handle(envelope(verified_event(kept_early)), deps=deps),
    )

    entries = await journal_entries(session, observer.id)
    assert [(entry.observation_id, entry.is_first_of_species) for entry in entries] == [
        (kept_early.id, True),
        (kept_late.id, False),
    ]


async def test_deleting_the_first_sighting_passes_the_flag_to_the_next_one(
    session: AsyncSession, deps: AgendaDeps, observer: User, flower: SpeciesBrief
) -> None:
    observations = [await _verified(session, observer, flower, days=day) for day in (1, 2, 3)]
    for observation in observations:
        await handle(envelope(verified_event(observation)), deps=deps)

    for index, observation in enumerate(observations):
        await set_observation(session, observation.id, deleted_at=datetime.now(UTC))
        await handle(envelope(deleted_event(observation)), deps=deps)
        remaining = observations[index + 1 :]
        expected = {flower.id: remaining[0].id} if remaining else {}
        assert await first_sightings(session, observer.id) == expected


# --- Transactions and envelopes -------------------------------------------------------------


async def test_a_failure_rolls_back_the_entry_and_the_claim(
    session: AsyncSession,
    deps: AgendaDeps,
    observer: User,
    flower: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = await _verified(session, observer, flower)
    delivery = envelope(verified_event(observation))

    async def broken(*args: object, **kwargs: object) -> uuid.UUID | None:
        msg = "election failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(service, "reelect_first_sighting", broken)
    with pytest.raises(RuntimeError, match="election failed"):
        await handle(delivery, deps=deps)

    assert await journal_entries(session, observer.id) == []
    assert not await is_event_claimed(session, AGENDA_CONSUMER, uuid.UUID(delivery["event_id"]))
    await session.commit()
    monkeypatch.undo()
    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED


async def test_events_the_consumer_does_not_handle_are_permanent_errors(
    session: AsyncSession, deps: AgendaDeps, observer: User
) -> None:
    observation = await create_observation(session, user_id=observer.id)
    submitted = ObservationSubmitted(
        observation_id=observation.id, user_id=observer.id, media_id=observation.media_id
    )

    with pytest.raises(PermanentEventError, match="does not handle"):
        await handle(envelope(submitted), deps=deps)
    with pytest.raises(PermanentEventError, match="malformed"):
        await handle({"event_type": "observation.verified"}, deps=deps)
