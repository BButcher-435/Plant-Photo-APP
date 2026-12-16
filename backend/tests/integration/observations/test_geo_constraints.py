"""Property test: ``generalize_location`` output always satisfies the database.

Many random positions (plus the edge cases: poles, antimeridian, equator,
prime meridian) are generalised for every requested visibility, with and
without location sensitivity and under two grid configurations, and stored
as real ``observations`` rows. No row may violate a CHECK constraint
(visibility honours the request, sensitive locations stay generalised at H3
resolution 6 or coarser, the cell index matches its resolution, the public
point and altitude follow the visibility), the cell must contain the raw
point, and the stored public point must be exactly what the function
computed.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import h3
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GeoSettings
from app.core.enums import LocationVisibility
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import uuid7
from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.observations.enums import LocationSource
from app.modules.observations.geo import (
    GeneralizedLocation,
    cell_resolution,
    generalize_location,
    point_wkb,
)
from app.modules.observations.models import Observation

_RANDOM_POINTS = 150
_EDGE_POINTS = [
    (90.0, 0.0),
    (-90.0, 0.0),
    (0.0, 180.0),
    (0.0, -180.0),
    (0.0, 0.0),
    (89.999999, 179.999999),
    (-89.999999, -179.999999),
    (38.6101, 27.4512),  # Spil Dagi, Manisa
    (41.0082, 28.9784),
]
_GRIDS = [
    GeoSettings(),
    GeoSettings(
        sensitive_h3_resolution=4, generalized_h3_resolution=9, heatmap_h3_resolutions=(3, 4)
    ),
]


@dataclass(frozen=True, slots=True)
class Case:
    latitude: float
    longitude: float
    altitude_m: float | None
    requested: LocationVisibility
    is_sensitive: bool
    grid: GeoSettings
    result: GeneralizedLocation


def _cases() -> list[Case]:
    rng = random.Random(20261216)
    points = [*_EDGE_POINTS]
    points += [(rng.uniform(-90, 90), rng.uniform(-180, 180)) for _ in range(_RANDOM_POINTS)]
    cases = []
    for index, (latitude, longitude) in enumerate(points):
        altitude = None if index % 4 == 0 else round(rng.uniform(-430.0, 8848.0), 2)
        grid = _GRIDS[index % len(_GRIDS)]
        for requested in LocationVisibility:
            for is_sensitive in (False, True):
                result = generalize_location(
                    latitude=latitude,
                    longitude=longitude,
                    altitude_m=altitude,
                    requested=requested,
                    is_sensitive=is_sensitive,
                    geo=grid,
                )
                cases.append(
                    Case(latitude, longitude, altitude, requested, is_sensitive, grid, result)
                )
    return cases


CASES = _cases()


def test_generalisation_properties_hold_without_the_database() -> None:
    for case in CASES:
        result = case.result
        cell = h3.int_to_str(result.grid_id)
        assert cell_resolution(result.grid_id) == result.grid_resolution
        # The cell contains the raw point.
        assert h3.latlng_to_cell(case.latitude, case.longitude, result.grid_resolution) == cell
        if case.is_sensitive:
            assert result.grid_resolution <= MAX_SENSITIVE_H3_RESOLUTION
            assert result.grid_resolution == case.grid.sensitive_h3_resolution
            assert result.location_visibility is not LocationVisibility.EXACT
        else:
            assert result.grid_resolution == case.grid.generalized_h3_resolution
        if result.location_visibility is not LocationVisibility.EXACT:
            assert result.public_altitude_m is None


async def test_no_generalised_location_violates_a_database_constraint(
    session: AsyncSession,
) -> None:
    user = User(email="geo.property@example.com", password_hash="$argon2id$test")
    session.add(user)
    await session.flush()
    observed_at = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)
    violations: list[str] = []
    stored: dict[uuid.UUID, Case] = {}

    for case in CASES:
        media = MediaAsset(
            id=uuid7(),
            owner_id=user.id,
            purpose=MediaPurpose.OBSERVATION,
            status=MediaStatus.PROCESSED,
            bucket="circuif-originals",
            object_key=f"ingested/observation/{uuid.uuid4()}.jpg",
            content_type="image/jpeg",
        )
        result = case.result
        public_location = (
            None
            if result.public_latitude is None or result.public_longitude is None
            else point_wkb(result.public_latitude, result.public_longitude)
        )
        observation = Observation(
            id=uuid7(),
            user_id=user.id,
            media_id=media.id,
            raw_location=point_wkb(case.latitude, case.longitude),
            altitude_m=case.altitude_m,
            location_source=LocationSource.DEVICE_GPS,
            is_location_sensitive=case.is_sensitive,
            requested_location_visibility=case.requested,
            location_visibility=result.location_visibility,
            generalized_grid_id=result.grid_id,
            grid_resolution=result.grid_resolution,
            public_location=public_location,
            public_altitude_m=result.public_altitude_m,
            observed_at=observed_at,
        )
        try:
            async with session.begin_nested():
                session.add_all([media, observation])
        except IntegrityError as exc:
            violations.append(f"{case}: {type(exc.orig).__name__} {exc.orig}")
        else:
            stored[observation.id] = case
    await session.commit()

    assert violations == []
    rows = (
        await session.execute(
            sa.select(
                Observation.id,
                sa.func.ST_Y(Observation.public_location),
                sa.func.ST_X(Observation.public_location),
                Observation.public_altitude_m,
            )
        )
    ).all()
    assert len(rows) == len(CASES)
    for observation_id, latitude, longitude, altitude in rows:
        result = stored[observation_id].result
        assert (latitude, longitude, altitude) == (
            result.public_latitude,
            result.public_longitude,
            result.public_altitude_m,
        )


@pytest.mark.parametrize("requested", list(LocationVisibility))
def test_every_visibility_is_covered(requested: LocationVisibility) -> None:
    effective = {case.result.location_visibility for case in CASES if case.requested is requested}

    expected = {
        LocationVisibility.EXACT: {LocationVisibility.EXACT, LocationVisibility.GENERALIZED},
        LocationVisibility.GENERALIZED: {LocationVisibility.GENERALIZED},
        LocationVisibility.HIDDEN: {LocationVisibility.HIDDEN},
    }[requested]
    assert effective == expected
