"""``heatmap-rebuild``: recomputing from the ledger equals what the consumer maintains,
repairs any drift, and is safe while the consumer keeps running."""

from __future__ import annotations

import asyncio
import uuid

import h3
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.core.config import SecuritySettings, Settings
from app.modules.map import service
from app.modules.map.consumers import MapDeps, MapOutcome, handle
from app.modules.map.models import HeatmapCell
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope, verified_event
from tests.factories.map import contribution_ids, expected_heatmap, heatmap_snapshot
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE, create_observation
from tests.factories.species import create_species

RESOLUTIONS = (4, 5, 6)
# Points spread over several res-4 groups around Manisa.
OFFSETS = [(0.0, 0.0), (0.0712, 0.0533), (0.31, 0.42), (-0.27, 0.61), (0.52, -0.38)]


async def _seed(
    session: AsyncSession, security: SecuritySettings, count: int
) -> tuple[list[uuid.UUID], list[Observation]]:
    user = await create_user(session, settings=security)
    species = [(await create_species(session, category_code=code)).id for code in ("tree", "rock")]
    observations = []
    for index in range(count):
        d_lat, d_lon = OFFSETS[index % len(OFFSETS)]
        observations.append(
            await create_observation(
                session,
                user_id=user.id,
                status=ObservationStatus.VERIFIED,
                species_id=species[index % len(species)],
                is_location_sensitive=index % 3 == 0,
                latitude=SPIL_LATITUDE + d_lat,
                longitude=SPIL_LONGITUDE + d_lon,
                commit=False,
            )
        )
    await session.commit()
    return species, observations


async def _rebuild(map_deps: MapDeps, batch_size: int = 2) -> service.RebuildReport:
    return await service.rebuild_heatmap(
        map_deps.session_factory, resolutions=RESOLUTIONS, batch_size=batch_size
    )


async def test_rebuild_equals_what_the_consumer_maintains(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    _, observations = await _seed(session, fast_security, 12)
    for observation in observations:
        await handle(envelope(verified_event(observation)), deps=map_deps)
    maintained = await heatmap_snapshot(session)
    assert maintained == await expected_heatmap(session)

    report = await _rebuild(map_deps)

    assert await heatmap_snapshot(session) == maintained
    assert report.groups == len({(key[2], key[3], key[1]) for key in maintained if key[0] == 4})
    assert report.rows_written == len(maintained)
    assert report.rows_deleted == report.stale_rows_deleted == report.unserved_rows_deleted == 0
    # Idempotent.
    await _rebuild(map_deps, batch_size=500)
    assert await heatmap_snapshot(session) == maintained


async def test_rebuild_repairs_every_kind_of_drift(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    species, observations = await _seed(session, fast_security, 10)
    for observation in observations:
        await handle(envelope(verified_event(observation)), deps=map_deps)
    maintained = await heatmap_snapshot(session)
    some_key = next(iter(maintained))
    istanbul_r5 = int(h3.str_to_int(h3.latlng_to_cell(41.0151, 28.9796, 5)))
    manisa_r3 = int(h3.str_to_int(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 3)))
    other_species = await create_species(session, category_code="tree")

    # Wrong counts, a missing row, rows nothing backs (even for a species and
    # month without any contribution) and a row at an unserved resolution.
    await session.execute(sa.update(HeatmapCell).values(observation_count=99))
    await session.execute(
        sa.delete(HeatmapCell).where(
            HeatmapCell.resolution == some_key[0],
            HeatmapCell.h3_index == some_key[1],
            HeatmapCell.species_id == some_key[2],
            HeatmapCell.month == some_key[3],
        )
    )
    stale_rows = [
        (5, istanbul_r5, species[0], 4),
        (5, istanbul_r5, other_species.id, 9),
        (3, manisa_r3, species[0], 4),
    ]
    for resolution, cell, species_id, month in stale_rows:
        session.add(
            HeatmapCell(
                resolution=resolution,
                h3_index=cell,
                species_id=species_id,
                month=month,
                category_code="tree",
                observation_count=5,
            )
        )
    await session.commit()

    report = await _rebuild(map_deps, batch_size=1)

    assert await heatmap_snapshot(session) == maintained
    assert report.stale_rows_deleted == 2
    assert report.stale_groups == 2
    assert report.unserved_rows_deleted == 1


async def test_rebuild_runs_safely_beside_the_consumer(
    session: AsyncSession, map_deps: MapDeps, fast_security: SecuritySettings
) -> None:
    _, observations = await _seed(session, fast_security, 30)
    early, late = observations[:15], observations[15:]
    for observation in early:
        await handle(envelope(verified_event(observation)), deps=map_deps)
    removed = early[::4]

    async def consume() -> list[MapOutcome]:
        outcomes = []
        for delivery in [envelope(verified_event(item)) for item in late] + [
            envelope(deleted_event(item)) for item in removed
        ]:
            outcomes.append(await handle(delivery, deps=map_deps))
            await asyncio.sleep(0)
        return outcomes

    outcomes, _ = await asyncio.gather(consume(), _rebuild(map_deps, batch_size=1))

    assert outcomes.count(MapOutcome.COUNTED) == len(late)
    assert outcomes.count(MapOutcome.REMOVED) == len(removed)
    assert await contribution_ids(session) == {item.id for item in observations} - {
        item.id for item in removed
    }
    assert await heatmap_snapshot(session) == await expected_heatmap(session)


async def test_the_cli_command_rebuilds_and_reports(
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    settings: Settings,
) -> None:
    _, observations = await _seed(session, fast_security, 4)
    for observation in observations:
        await handle(envelope(verified_event(observation)), deps=map_deps)
    maintained = await heatmap_snapshot(session)
    await session.execute(sa.delete(HeatmapCell))
    await session.commit()

    exit_code = await cli.heatmap_rebuild(settings, batch_size=3)

    assert exit_code == cli.EXIT_OK
    assert await heatmap_snapshot(session) == maintained


async def test_the_cli_command_reports_database_errors(settings: Settings) -> None:
    broken = settings.model_copy(
        update={
            "database": settings.database.model_copy(
                update={"url": "postgresql+asyncpg://circuif:wrong@127.0.0.1:1/none"}
            )
        }
    )

    assert await cli.heatmap_rebuild(broken, batch_size=10) == cli.EXIT_FAILURE


@pytest.mark.parametrize("value", ["0", "-3", "x"])
def test_the_batch_size_must_be_a_positive_integer(value: str) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["heatmap-rebuild", "--batch-size", value])

    assert exit_info.value.code == 2


async def test_rebuild_rejects_a_non_positive_batch_size(map_deps: MapDeps) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        await service.rebuild_heatmap(
            map_deps.session_factory, resolutions=RESOLUTIONS, batch_size=0
        )
