"""habitat_relation: PostGIS geography (geodesic) containment and distance.

The Manisa range of the factory spans lon 27.20..27.80, lat 38.45..38.80.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.modules.species import service
from tests.factories.species import create_anemone_coronaria, create_species

# A raw observation point inside the range, with distinctive digits.
RAW_LATITUDE = 38.6123457
RAW_LONGITUDE = 27.4312345


@contextmanager
def recorded_statements(session: AsyncSession) -> Iterator[list[tuple[str, Any]]]:
    """Every SQL statement (text and parameters) the session's engine sends."""
    engine = session.bind
    assert isinstance(engine, AsyncEngine)
    statements: list[tuple[str, Any]] = []

    def record(**event: Any) -> None:
        statements.append((event["statement"], event["parameters"]))

    sa.event.listen(engine.sync_engine, "before_cursor_execute", record, named=True)
    try:
        yield statements
    finally:
        sa.event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_a_point_inside_the_range(session: AsyncSession) -> None:
    anemone = await create_anemone_coronaria(session)

    relation = await service.habitat_relation(
        session, anemone.id, latitude=RAW_LATITUDE, longitude=RAW_LONGITUDE
    )

    assert relation == service.HabitatRelation(has_range=True, inside=True, distance_m=0.0)


async def test_a_vertex_of_the_range_counts_as_inside(session: AsyncSession) -> None:
    anemone = await create_anemone_coronaria(session)

    relation = await service.habitat_relation(session, anemone.id, latitude=38.45, longitude=27.20)

    assert relation.inside is True
    assert relation.distance_m == pytest.approx(0.0, abs=1e-6)


async def test_a_point_outside_the_range_reports_the_geodesic_distance(
    session: AsyncSession,
) -> None:
    anemone = await create_anemone_coronaria(session)

    # One degree of longitude east of the range's eastern edge at 38.6 N:
    # about 87.1 km on the WGS84 ellipsoid (a sphere would give 86.9 km).
    east = await service.habitat_relation(session, anemone.id, latitude=38.60, longitude=28.80)
    # Ankara, far outside the Manisa range.
    ankara = await service.habitat_relation(session, anemone.id, latitude=39.93, longitude=32.85)

    assert east.has_range is True
    assert east.inside is False
    assert east.distance_m == pytest.approx(87_110, rel=0.002)
    assert ankara.inside is False
    assert ankara.distance_m is not None
    assert 400_000 < ankara.distance_m < 500_000


async def test_ranges_are_evaluated_on_the_sphere_not_the_plane(session: AsyncSession) -> None:
    # A two-degree box across the antimeridian (Fiji). In planar geometry the
    # same ring encloses almost the whole globe between lon -179 and 179.
    fiji = await create_species(
        session, habitat_wkt="POLYGON((179 -17, -179 -17, -179 -16, 179 -16, 179 -17))"
    )

    across = await service.habitat_relation(session, fiji.id, latitude=-16.5, longitude=179.5)
    greenwich = await service.habitat_relation(session, fiji.id, latitude=-16.5, longitude=0.0)

    assert across.inside is True
    assert greenwich.inside is False
    assert greenwich.distance_m is not None
    assert greenwich.distance_m > 15_000_000


async def test_species_without_a_range(session: AsyncSession) -> None:
    species = await create_species(session)

    relation = await service.habitat_relation(
        session, species.id, latitude=RAW_LATITUDE, longitude=RAW_LONGITUDE
    )

    assert relation == service.HabitatRelation(has_range=False, inside=None, distance_m=None)


async def test_unknown_species(session: AsyncSession) -> None:
    with pytest.raises(service.SpeciesNotFoundError):
        await service.habitat_relation(
            session, uuid.uuid4(), latitude=RAW_LATITUDE, longitude=RAW_LONGITUDE
        )


async def test_the_point_is_sent_as_bound_parameters_only(session: AsyncSession) -> None:
    anemone = await create_anemone_coronaria(session)

    with recorded_statements(session) as statements:
        await service.habitat_relation(
            session, anemone.id, latitude=RAW_LATITUDE, longitude=RAW_LONGITUDE
        )

    texts = [statement for statement, _ in statements]
    parameters = [value for _, bound in statements for value in bound]
    assert texts
    assert not [text for text in texts if "38.6123" in text or "27.4312" in text]
    assert RAW_LATITUDE in parameters
    assert RAW_LONGITUDE in parameters


async def test_habitat_relation_works_for_inactive_species(session: AsyncSession) -> None:
    # The verification pipeline may hold a species that was retired meanwhile.
    retired = await create_anemone_coronaria(session, is_active=False)

    relation = await service.habitat_relation(
        session, retired.id, latitude=RAW_LATITUDE, longitude=RAW_LONGITUDE
    )

    assert relation.inside is True
