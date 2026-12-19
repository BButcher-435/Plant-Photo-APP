"""The ``map`` consumer against the real database: what feeds the heatmap, exact counts
under redelivery, any arrival order and concurrent consumers on one area."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import h3
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GeoSettings, SecuritySettings
from app.core.enums import ContentVisibility, LocationVisibility
from app.events.consumer import is_event_claimed
from app.modules.map.consumers import MAP_CONSUMER, MapDeps, MapOutcome, handle
from app.modules.map.models import HeatmapContribution
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.workers.heatmap import update_heatmap
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope, revoked_event, verified_event
from tests.factories.map import HeatmapRow, contribution_ids, expected_heatmap, heatmap_snapshot
from tests.factories.observations import DEFAULT_OBSERVED_AT, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.observations import create_observation as insert_observation
from tests.factories.species import create_anemone_coronaria, create_species


def _ancestors(cell: int) -> dict[int, int]:
    text = h3.int_to_str(cell)
    return {
        resolution: int(h3.str_to_int(h3.cell_to_parent(text, resolution)))
        if h3.get_resolution(text) > resolution
        else cell
        for resolution in (4, 5, 6)
    }


async def _verified(
    session: AsyncSession, user_id: uuid.UUID, species_id: uuid.UUID, **overrides: object
) -> Observation:
    values: dict[str, object] = {
        "status": ObservationStatus.VERIFIED,
        "species_id": species_id,
        "is_location_sensitive": False,
    }
    values.update(overrides)
    return await insert_observation(session, user_id=user_id, **values)  # type: ignore[arg-type]


async def _species_and_user(
    session: AsyncSession, security: SecuritySettings
) -> tuple[uuid.UUID, uuid.UUID]:
    user = await create_user(session, settings=security)
    species = await create_species(session, category_code="tree")
    return user.id, species.id


async def test_a_verified_public_observation_counts_at_every_heatmap_resolution(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)

    outcome = await handle(envelope(verified_event(observation)), deps=map_deps)

    assert outcome is MapOutcome.COUNTED
    cells = _ancestors(observation.generalized_grid_id)
    snapshot = await heatmap_snapshot(session)
    assert snapshot == {
        (resolution, cells[resolution], species_id, 4): HeatmapRow(
            "tree", False, 1, DEFAULT_OBSERVED_AT
        )
        for resolution in (4, 5, 6)
    }
    contribution = await session.get(HeatmapContribution, observation.id)
    assert contribution is not None
    assert (contribution.cell_r4, contribution.cell_r5, contribution.cell_r6) == (
        cells[4],
        cells[5],
        cells[6],
    )
    assert contribution.category_code == "tree"
    assert contribution.month == DEFAULT_OBSERVED_AT.month


async def test_a_sensitive_species_is_counted_from_its_res6_cell_and_flagged(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user = await create_user(session, settings=fast_security)
    anemone = await create_anemone_coronaria(session)
    observation = await _verified(session, user.id, anemone.id, is_location_sensitive=True)
    assert observation.grid_resolution == 6

    await handle(envelope(verified_event(observation)), deps=map_deps)

    snapshot = await heatmap_snapshot(session)
    assert {key[0] for key in snapshot} == {4, 5, 6}
    assert all(row.is_sensitive and row.category_code == "flower" for row in snapshot.values())
    assert (6, observation.generalized_grid_id, anemone.id, 4) in snapshot


async def test_a_stored_cell_coarser_than_res6_only_feeds_the_resolutions_it_covers(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    geo = GeoSettings(sensitive_h3_resolution=5, heatmap_h3_resolutions=(4, 5))
    deps = MapDeps(map_deps.session_factory, map_deps.settings.model_copy(update={"geo": geo}))
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id, is_location_sensitive=True, geo=geo)

    await handle(envelope(verified_event(observation)), deps=deps)

    contribution = await session.get(HeatmapContribution, observation.id)
    assert contribution is not None
    assert contribution.cell_r5 == observation.generalized_grid_id
    assert contribution.cell_r6 is None
    assert {key[0] for key in await heatmap_snapshot(session)} == {4, 5}


async def test_observations_that_must_not_feed_the_heatmap_are_claimed_and_skipped(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    excluded = [
        await _verified(session, user_id, species_id, requested=LocationVisibility.HIDDEN),
        await _verified(session, user_id, species_id, visibility=ContentVisibility.FOLLOWERS),
        await _verified(session, user_id, species_id, visibility=ContentVisibility.PRIVATE),
        await _verified(session, user_id, species_id, deleted=True),
        await _verified(session, user_id, species_id, status=ObservationStatus.REJECTED),
        await _verified(session, user_id, species_id, status=ObservationStatus.EXPERT_REVIEW),
    ]

    for observation in excluded:
        delivery = envelope(verified_event(observation))
        assert await handle(delivery, deps=map_deps) is MapOutcome.SKIPPED
        assert await is_event_claimed(session, MAP_CONSUMER, uuid.UUID(delivery["event_id"]))

    assert await heatmap_snapshot(session) == {}
    assert await contribution_ids(session) == set()


async def test_an_unknown_observation_is_skipped(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    ghost = await _verified(session, user_id, species_id, commit=False)
    delivery = envelope(verified_event(ghost))
    await session.rollback()

    assert await handle(delivery, deps=map_deps) is MapOutcome.SKIPPED
    assert await heatmap_snapshot(session) == {}


async def test_removal_events_decrement_and_finally_delete_the_rows(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    first = await _verified(session, user_id, species_id)
    second = await _verified(session, user_id, species_id)
    for observation in (first, second):
        await handle(envelope(verified_event(observation)), deps=map_deps)
    assert {row.observation_count for row in (await heatmap_snapshot(session)).values()} == {2}

    removed = await handle(envelope(deleted_event(first)), deps=map_deps)

    assert removed is MapOutcome.REMOVED
    snapshot = await heatmap_snapshot(session)
    assert {row.observation_count for row in snapshot.values()} == {1}
    assert len(snapshot) == 3

    revoked = await handle(
        envelope(revoked_event(second, original_observation_id=first.id)), deps=map_deps
    )

    assert revoked is MapOutcome.REMOVED
    assert await heatmap_snapshot(session) == {}
    assert await contribution_ids(session) == set()


async def test_a_removal_without_contribution_is_fine(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)

    outcome = await handle(envelope(deleted_event(observation, was_verified=False)), deps=map_deps)

    assert outcome is MapOutcome.SKIPPED


async def test_a_deletion_processed_before_the_verification_leaves_nothing(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)
    verified = envelope(verified_event(observation))
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()

    assert await handle(envelope(deleted_event(observation)), deps=map_deps) is MapOutcome.SKIPPED
    assert await handle(verified, deps=map_deps) is MapOutcome.SKIPPED
    assert await heatmap_snapshot(session) == {}


async def test_redelivered_events_change_nothing(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)
    verified = envelope(verified_event(observation))
    deleted = envelope(deleted_event(observation))

    assert await handle(verified, deps=map_deps) is MapOutcome.COUNTED
    assert await handle(verified, deps=map_deps) is MapOutcome.DUPLICATE
    counted = await heatmap_snapshot(session)
    assert {row.observation_count for row in counted.values()} == {1}
    assert await handle(deleted, deps=map_deps) is MapOutcome.REMOVED
    assert await handle(deleted, deps=map_deps) is MapOutcome.DUPLICATE
    # A late redelivery of the verification after the removal is still a duplicate.
    assert await handle(verified, deps=map_deps) is MapOutcome.DUPLICATE
    assert await heatmap_snapshot(session) == {}


async def test_concurrent_deliveries_of_one_event_count_it_once(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)
    delivery = envelope(verified_event(observation))

    outcomes = await asyncio.gather(*(handle(delivery, deps=map_deps) for _ in range(4)))

    assert sorted(outcomes) == sorted(
        [MapOutcome.COUNTED, MapOutcome.DUPLICATE, MapOutcome.DUPLICATE, MapOutcome.DUPLICATE]
    )
    assert {row.observation_count for row in (await heatmap_snapshot(session)).values()} == {1}


async def test_concurrent_consumers_on_one_area_keep_exact_counts(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    # Twelve observations in the same res-6 cell, plus three in a neighbouring
    # res-6 cell of the same res-4 group: every recompute touches the same rows.
    same_cell = [await _verified(session, user_id, species_id) for _ in range(12)]
    neighbour = [
        await _verified(
            session,
            user_id,
            species_id,
            latitude=SPIL_LATITUDE + 0.0712,
            longitude=SPIL_LONGITUDE + 0.0533,
        )
        for _ in range(3)
    ]
    observations = same_cell + neighbour

    outcomes = await asyncio.gather(
        *(handle(envelope(verified_event(item)), deps=map_deps) for item in observations)
    )

    assert set(outcomes) == {MapOutcome.COUNTED}
    snapshot = await heatmap_snapshot(session)
    assert snapshot == await expected_heatmap(session)
    cell = _ancestors(same_cell[0].generalized_grid_id)
    assert snapshot[(4, cell[4], species_id, 4)].observation_count == 15
    assert snapshot[(6, cell[6], species_id, 4)].observation_count == 12

    # Concurrent removals of a third of them, interleaved with nothing else.
    await asyncio.gather(
        *(handle(envelope(deleted_event(item)), deps=map_deps) for item in observations[::3])
    )

    snapshot = await heatmap_snapshot(session)
    assert snapshot == await expected_heatmap(session)
    assert snapshot[(4, cell[4], species_id, 4)].observation_count == 10


async def test_months_and_species_are_counted_separately(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    other = await create_species(session, category_code="tree")
    april = await _verified(session, user_id, species_id)
    may = await _verified(
        session, user_id, species_id, observed_at=datetime(2026, 5, 3, 8, 0, tzinfo=UTC)
    )
    other_species = await _verified(session, user_id, other.id)

    for observation in (april, may, other_species):
        await handle(envelope(verified_event(observation)), deps=map_deps)

    snapshot = await heatmap_snapshot(session)
    assert len(snapshot) == 9
    assert {(key[2], key[3]) for key in snapshot} == {
        (species_id, 4),
        (species_id, 5),
        (other.id, 4),
    }
    assert all(row.observation_count == 1 for row in snapshot.values())


async def test_the_celery_task_runs_the_handler(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    user_id, species_id = await _species_and_user(session, fast_security)
    observation = await _verified(session, user_id, species_id)

    await update_heatmap(envelope=envelope(verified_event(observation)))

    assert await contribution_ids(session) == {observation.id}
