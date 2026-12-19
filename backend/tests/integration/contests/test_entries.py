"""The ``contests`` consumer: automatic entries, qualification, removal and rescoring."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.enums import ContentVisibility, LocationVisibility
from app.modules.contests.consumers import ContestDeps, ContestOutcome, handle
from app.modules.contests.enums import ContestScoring, ContestStatus, EntryStatus
from app.modules.contests.models import Contest
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import create_user
from tests.factories.events import envelope, verified_event
from tests.factories.observations import DEFAULT_OBSERVED_AT, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_species
from tests.integration.contests.helpers import (
    ISTANBUL_REGION_WKT,
    MANISA_REGION_WKT,
    box_wkt,
    cell_centre_of,
    contest,
    deleted,
    entries_of,
    joined,
    observe,
    revoked,
    standing,
    verified,
)


async def test_a_verified_observation_enters_every_joined_contest_it_qualifies_for(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    later = await contest(
        session,
        starts_at=DEFAULT_OBSERVED_AT + timedelta(days=1),
        ends_at=DEFAULT_OBSERVED_AT + timedelta(days=9),
    )
    not_joined = await contest(session)
    await joined(session, running.id, observer.id)
    await joined(session, later.id, observer.id)
    observation = await observe(session, observer.id, species.id)

    outcome = await handle(verified(observation), deps=deps)

    assert outcome is ContestOutcome.APPLIED
    entries = await entries_of(session, running.id)
    assert list(entries) == [observation.id]
    assert entries[observation.id].status is EntryStatus.COUNTED
    assert entries[observation.id].points == 1.0
    assert await entries_of(session, later.id) == {}
    assert await entries_of(session, not_joined.id) == {}
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (1.0, 1)
    assert row.last_scored_at == entries[observation.id].created_at


async def test_redelivery_and_a_second_event_change_nothing(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    delivery = verified(observation)

    assert await handle(delivery, deps=deps) is ContestOutcome.APPLIED
    assert await handle(delivery, deps=deps) is ContestOutcome.DUPLICATE
    # Another event id for the same observation: the entry exists already.
    assert await handle(verified(observation), deps=deps) is ContestOutcome.SKIPPED

    assert len(await entries_of(session, running.id)) == 1
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (1.0, 1)


async def test_concurrent_duplicate_deliveries_enter_once(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    delivery = verified(observation)

    outcomes = await asyncio.gather(*(handle(delivery, deps=deps) for _ in range(4)))

    assert sorted(outcomes) == sorted([ContestOutcome.APPLIED, *[ContestOutcome.DUPLICATE] * 3])
    assert len(await entries_of(session, running.id)) == 1


async def test_categories_follow_the_verified_species(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    flower = await create_species(session, category_code="flower")
    tree = await create_species(session, category_code="tree")
    flowers_only = await contest(session, categories=["flower"])
    await joined(session, flowers_only.id, observer.id)
    # The upload's own category choice does not matter: the verified species' does.
    oak = await observe(session, observer.id, tree.id)
    tulip = await observe(session, observer.id, flower.id, hours=1)

    assert await handle(verified(oak), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(verified(tulip), deps=deps) is ContestOutcome.APPLIED

    assert list(await entries_of(session, flowers_only.id)) == [tulip.id]


async def test_endemic_contests_take_endemic_species_only(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    common = await create_species(session)
    endemic = await create_species(session, is_endemic=True)
    endemic_only = await contest(
        session, endemic_only=True, scoring_rule=ContestScoring.ENDEMIC_COUNT
    )
    await joined(session, endemic_only.id, observer.id)
    plain = await observe(session, observer.id, common.id)
    rare = await observe(session, observer.id, endemic.id, hours=1)

    assert await handle(verified(plain), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(verified(rare), deps=deps) is ContestOutcome.APPLIED

    entries = await entries_of(session, endemic_only.id)
    assert list(entries) == [rare.id]
    row = await standing(session, endemic_only.id, observer.id)
    assert row is not None
    assert row.score == 1.0


async def test_regions_test_the_public_representation_of_the_location(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    # A sensitive observation is shown as the centre of its resolution-6 cell.
    centre_lat, centre_lon = cell_centre_of(SPIL_LATITUDE, SPIL_LONGITUDE, 6)
    assert abs(centre_lon - SPIL_LONGITUDE) > 0.002
    split = (centre_lon + SPIL_LONGITUDE) / 2
    west = box_wkt(split - 0.5, 38.3, split, 38.9)
    east = box_wkt(split, 38.3, split + 0.5, 38.9)
    raw_is_west = split > SPIL_LONGITUDE
    raw_side, centre_side = (west, east) if raw_is_west else (east, west)
    covers_raw_only = await contest(session, region_wkt=raw_side)
    covers_centre_only = await contest(session, region_wkt=centre_side)
    elsewhere = await contest(session, region_wkt=ISTANBUL_REGION_WKT)
    for item in (covers_raw_only, covers_centre_only, elsewhere):
        await joined(session, item.id, observer.id)
    observation = await observe(session, observer.id, species.id, sensitive=True)

    assert await handle(verified(observation), deps=deps) is ContestOutcome.APPLIED

    assert await entries_of(session, covers_raw_only.id) == {}
    assert list(await entries_of(session, covers_centre_only.id)) == [observation.id]
    assert await entries_of(session, elsewhere.id) == {}
    assert centre_lat


async def test_hidden_locations_never_enter_region_contests(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    regional = await contest(session, region_wkt=MANISA_REGION_WKT)
    anywhere = await contest(session)
    await joined(session, regional.id, observer.id)
    await joined(session, anywhere.id, observer.id)
    hidden = await observe(session, observer.id, species.id, requested=LocationVisibility.HIDDEN)

    assert await handle(verified(hidden), deps=deps) is ContestOutcome.APPLIED

    assert await entries_of(session, regional.id) == {}
    assert list(await entries_of(session, anywhere.id)) == [hidden.id]


async def test_an_exact_location_inside_the_region_enters(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    regional = await contest(session, region_wkt=MANISA_REGION_WKT)
    await joined(session, regional.id, observer.id)
    observation = await observe(session, observer.id, species.id)

    assert await handle(verified(observation), deps=deps) is ContestOutcome.APPLIED

    assert list(await entries_of(session, regional.id)) == [observation.id]


@pytest.mark.parametrize("visibility", [ContentVisibility.FOLLOWERS, ContentVisibility.PRIVATE])
async def test_observations_that_are_not_public_never_enter(
    session: AsyncSession,
    deps: ContestDeps,
    fast_security: SecuritySettings,
    visibility: ContentVisibility,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id, visibility=visibility)

    assert await handle(verified(observation), deps=deps) is ContestOutcome.SKIPPED

    assert await entries_of(session, running.id) == {}


async def test_deleted_or_unverified_observations_are_skipped(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    gone = await observe(session, observer.id, species.id, deleted=True)
    rejected = await observe(session, observer.id, species.id, status=ObservationStatus.REJECTED)
    event = verified_event(rejected)

    assert await handle(verified(gone), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(envelope(event), deps=deps) is ContestOutcome.SKIPPED

    assert await entries_of(session, running.id) == {}


async def test_observations_outside_the_window_are_skipped(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(
        session,
        starts_at=DEFAULT_OBSERVED_AT,
        ends_at=DEFAULT_OBSERVED_AT + timedelta(hours=2),
    )
    await joined(session, running.id, observer.id)
    at_start = await observe(session, observer.id, species.id)
    before = await observe(session, observer.id, species.id, hours=-0.5)
    at_end = await observe(session, observer.id, species.id, hours=2)

    assert await handle(verified(before), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(verified(at_end), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(verified(at_start), deps=deps) is ContestOutcome.APPLIED

    assert list(await entries_of(session, running.id)) == [at_start.id]


@pytest.mark.parametrize(
    ("status", "finalized", "enters"),
    [
        (ContestStatus.SCHEDULED, False, True),
        (ContestStatus.ACTIVE, False, True),
        (ContestStatus.FINISHED, False, True),
        (ContestStatus.FINISHED, True, False),
        (ContestStatus.ARCHIVED, True, False),
        (ContestStatus.DRAFT, False, False),
    ],
)
async def test_entries_follow_the_lifecycle(
    session: AsyncSession,
    deps: ContestDeps,
    fast_security: SecuritySettings,
    *,
    status: ContestStatus,
    finalized: bool,
    enters: bool,
) -> None:
    # A scheduled contest whose start has passed accepts entries before the
    # lifecycle task activates it; a finished one until it is finalised.
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    target = await contest(
        session,
        status=status,
        finalized_at=DEFAULT_OBSERVED_AT + timedelta(days=12) if finalized else None,
    )
    await joined(session, target.id, observer.id)
    observation = await observe(session, observer.id, species.id)

    outcome = await handle(verified(observation), deps=deps)

    assert outcome is (ContestOutcome.APPLIED if enters else ContestOutcome.SKIPPED)
    assert bool(await entries_of(session, target.id)) is enters


async def test_removal_rescores_the_remaining_entries(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    first = await observe(session, observer.id, species.id, hours=1)
    second = await observe(session, observer.id, species.id, hours=2)
    await handle(verified(second), deps=deps)
    await handle(verified(first), deps=deps)
    entries = await entries_of(session, running.id)
    assert (entries[first.id].points, entries[second.id].points) == (1.0, 0.0)

    assert await handle(deleted(first), deps=deps) is ContestOutcome.APPLIED

    entries = await entries_of(session, running.id)
    assert list(entries) == [second.id]
    assert entries[second.id].points == 1.0
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (1.0, 1)
    assert row.last_scored_at == entries[second.id].created_at

    assert await handle(revoked(second), deps=deps) is ContestOutcome.APPLIED

    assert await entries_of(session, running.id) == {}
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count, row.last_scored_at) == (0.0, 0, None)


async def test_removing_an_observation_without_entries_is_fine(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    delivery = deleted(observation)

    assert await handle(delivery, deps=deps) is ContestOutcome.SKIPPED
    assert await handle(delivery, deps=deps) is ContestOutcome.DUPLICATE


async def test_a_delete_processed_before_the_verification_leaves_nothing(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id, deleted=True)

    assert await handle(deleted(observation), deps=deps) is ContestOutcome.SKIPPED
    assert await handle(verified(observation), deps=deps) is ContestOutcome.SKIPPED

    assert await entries_of(session, running.id) == {}


async def test_finalised_contests_keep_their_entries(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session)
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    await handle(verified(observation), deps=deps)
    await session.execute(
        sa.update(Contest)
        .where(Contest.id == running.id)
        .values(status=ContestStatus.FINISHED, finalized_at=sa.func.now())
    )
    await session.commit()

    assert await handle(deleted(observation), deps=deps) is ContestOutcome.SKIPPED

    assert list(await entries_of(session, running.id)) == [observation.id]
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert row.score == 1.0


async def test_the_entry_limit_counts_the_earliest_observations(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = [await create_species(session) for _ in range(3)]
    limited = await contest(session, max_entries_per_user=2)
    await joined(session, limited.id, observer.id)
    observations = [
        await observe(session, observer.id, item.id, hours=hour)
        for hour, item in zip((3, 1, 2), species, strict=True)
    ]
    for observation in observations:
        await handle(verified(observation), deps=deps)

    entries = await entries_of(session, limited.id)
    statuses = {observation.id: entries[observation.id].status for observation in observations}
    assert statuses == {
        observations[0].id: EntryStatus.DISQUALIFIED,
        observations[1].id: EntryStatus.COUNTED,
        observations[2].id: EntryStatus.COUNTED,
    }
    row = await standing(session, limited.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (2.0, 2)

    await handle(deleted(observations[1]), deps=deps)

    entries = await entries_of(session, limited.id)
    assert entries[observations[0].id].status is EntryStatus.COUNTED
    row = await standing(session, limited.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (2.0, 2)


async def test_rarity_weighted_contests_score_rare_species_higher(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    common = await create_species(session, rarity_score=0.25)
    protected = await create_species(session, is_protected=True, rarity_score=0.1)
    weighted = await contest(session, scoring_rule=ContestScoring.RARITY_WEIGHTED)
    await joined(session, weighted.id, observer.id)
    plain = await observe(session, observer.id, common.id)
    rare = await observe(session, observer.id, protected.id, hours=1)
    for observation in (plain, rare):
        await handle(verified(observation), deps=deps)

    entries = await entries_of(session, weighted.id)
    assert entries[plain.id].points == pytest.approx(1.5)
    assert entries[rare.id].points == pytest.approx(2.6)
    row = await standing(session, weighted.id, observer.id)
    assert row is not None
    assert row.score == pytest.approx(4.1)


async def test_concurrent_entries_of_one_participant_are_all_scored(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = [await create_species(session) for _ in range(5)]
    first = await contest(session)
    second = await contest(
        session, scoring_rule=ContestScoring.VERIFIED_COUNT, max_entries_per_user=3
    )
    await joined(session, first.id, observer.id)
    await joined(session, second.id, observer.id)
    observations = [
        await observe(session, observer.id, item.id, hours=index)
        for index, item in enumerate(species)
    ]

    outcomes = await asyncio.gather(
        *(handle(verified(observation), deps=deps) for observation in observations)
    )

    assert set(outcomes) == {ContestOutcome.APPLIED}
    row = await standing(session, first.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (5.0, 5)
    entries = await entries_of(session, second.id)
    counted = sorted(
        (observation.observed_at, observation.id)
        for observation in observations
        if entries[observation.id].status is EntryStatus.COUNTED
    )
    assert [item for _, item in counted] == [observation.id for observation in observations[:3]]
    row = await standing(session, second.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (3.0, 3)


async def test_concurrent_participants_do_not_block_each_other(
    session: AsyncSession, deps: ContestDeps, fast_security: SecuritySettings
) -> None:
    species = await create_species(session)
    running = await contest(session)
    observers = [await create_user(session, settings=fast_security) for _ in range(4)]
    observations = []
    for observer in observers:
        await joined(session, running.id, observer.id)
        observations.append(await observe(session, observer.id, species.id))

    await asyncio.gather(*(handle(verified(item), deps=deps) for item in observations))

    for observer in observers:
        row = await standing(session, running.id, observer.id)
        assert row is not None
        assert row.score == 1.0
