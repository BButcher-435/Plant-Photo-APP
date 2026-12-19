"""Contest regions: validation of the GeoJSON a moderator submits.

A region is a GeoJSON ``Polygon`` or ``MultiPolygon`` (RFC 7946) in WGS84
degrees. It is accepted only if

* its structure is a polygon / multipolygon: rings of at least four
  positions, each ring closed (last position equal to the first), each
  position ``[longitude, latitude]`` (an optional third value, an altitude,
  is dropped) of finite numbers with longitudes in -180..180 and latitudes
  in -90..90;
* it has at most ``contests.region_max_vertices`` positions in total
  (checked while reading, before anything is built from it);
* PostGIS considers it valid as submitted (``ST_IsValid``; never repaired
  with ``ST_MakeValid``: a moderator sees exactly the area that is stored);
* its geodesic area lies between ``contests.region_min_area_km2`` (at
  least one resolution-6 H3 cell, so membership never pins a sensitive
  observation's cell) and ``contests.region_max_area_km2``.

Anything else is 422 ``invalid_region`` (the detail names the rule, never
echoes coordinates). The accepted region is stored as an SRID 4326
``MULTIPOLYGON``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
from geoalchemy2 import Geography, WKBElement
from geoalchemy2.shape import from_shape
from shapely.geometry import MultiPolygon, Polygon, mapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ContestSettings
from app.core.errors import ValidationError
from app.core.geo import SRID_WGS84

POLYGON: Final = "Polygon"
MULTI_POLYGON: Final = "MultiPolygon"
MIN_RING_POSITIONS: Final = 4
MAX_LONGITUDE: Final = 180.0
MAX_LATITUDE: Final = 90.0
_POSITION_SIZES: Final = (2, 3)
_SQUARE_METRES_PER_KM2: Final = 1_000_000.0


class InvalidRegionError(ValidationError):
    default_code = "invalid_region"
    default_detail = "The contest region is not an acceptable GeoJSON polygon."


@dataclass(frozen=True, slots=True)
class CheckedRegion:
    """An accepted region: the value to store and its geodesic area."""

    element: WKBElement
    area_km2: float


class _VertexBudget:
    """Counts positions while a region is read; raises past the limit."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0

    def take(self) -> None:
        self.used += 1
        if self.used > self.limit:
            msg = f"The region has more than {self.limit} vertices."
            raise InvalidRegionError(msg)


def _number(value: Any) -> float:
    # bool is an int subclass and never a coordinate.
    if isinstance(value, bool) or not isinstance(value, int | float):
        msg = "Every position must hold numbers."
        raise InvalidRegionError(msg)
    number = float(value)
    if not math.isfinite(number):
        msg = "Coordinates must be finite numbers."
        raise InvalidRegionError(msg)
    return number


def _position(value: Any, budget: _VertexBudget) -> tuple[float, float]:
    budget.take()
    if not isinstance(value, list | tuple) or len(value) not in _POSITION_SIZES:
        msg = "Every position must be [longitude, latitude]."
        raise InvalidRegionError(msg)
    longitude, latitude = _number(value[0]), _number(value[1])
    if len(value) == max(_POSITION_SIZES):
        _number(value[2])
    if not (
        -MAX_LONGITUDE <= longitude <= MAX_LONGITUDE and -MAX_LATITUDE <= latitude <= MAX_LATITUDE
    ):
        msg = "Longitudes must lie within -180..180 and latitudes within -90..90."
        raise InvalidRegionError(msg)
    return longitude, latitude


def _ring(value: Any, budget: _VertexBudget) -> list[tuple[float, float]]:
    if not isinstance(value, list | tuple):
        msg = "A polygon ring must be a list of positions."
        raise InvalidRegionError(msg)
    positions = [_position(item, budget) for item in value]
    if len(positions) < MIN_RING_POSITIONS:
        msg = f"A polygon ring needs at least {MIN_RING_POSITIONS} positions."
        raise InvalidRegionError(msg)
    if positions[0] != positions[-1]:
        msg = "Every polygon ring must be closed (last position equal to the first)."
        raise InvalidRegionError(msg)
    return positions


def _polygon(value: Any, budget: _VertexBudget) -> Polygon:
    if not isinstance(value, list | tuple) or not value:
        msg = "A polygon must be a non-empty list of rings."
        raise InvalidRegionError(msg)
    shell, *holes = (_ring(ring, budget) for ring in value)
    return Polygon(shell, holes)


def parse_region(raw: Mapping[str, Any], *, max_vertices: int) -> MultiPolygon:
    """The region ``raw`` (a GeoJSON geometry object) as a multipolygon.

    Checks the structure, the coordinate ranges and the vertex limit
    (module docstring); validity and area are checked by :func:`check_region`.
    """
    if not isinstance(raw, Mapping):
        msg = "The region must be a GeoJSON geometry object."
        raise InvalidRegionError(msg)
    kind = raw.get("type")
    coordinates = raw.get("coordinates")
    budget = _VertexBudget(max_vertices)
    if kind == POLYGON:
        return MultiPolygon([_polygon(coordinates, budget)])
    if kind == MULTI_POLYGON:
        if not isinstance(coordinates, list | tuple) or not coordinates:
            msg = "A multipolygon must be a non-empty list of polygons."
            raise InvalidRegionError(msg)
        return MultiPolygon([_polygon(polygon, budget) for polygon in coordinates])
    msg = "The region must be a GeoJSON Polygon or MultiPolygon."
    raise InvalidRegionError(msg)


async def check_region(
    session: AsyncSession, raw: Mapping[str, Any], *, settings: ContestSettings
) -> CheckedRegion:
    """Validate ``raw`` completely (module docstring) and return what to store."""
    shape = parse_region(raw, max_vertices=settings.region_max_vertices)
    element = from_shape(shape, srid=SRID_WGS84, extended=True)
    geometry = sa.func.ST_SetSRID(
        sa.func.ST_GeomFromEWKB(sa.bindparam(None, bytes(element.data), type_=sa.LargeBinary())),
        SRID_WGS84,
    )
    valid = sa.func.ST_IsValid(geometry)
    area = sa.case(
        (valid, sa.func.ST_Area(sa.cast(geometry, Geography(srid=SRID_WGS84)))), else_=None
    )
    row = (await session.execute(sa.select(valid.label("valid"), area.label("area")))).one()
    if not row.valid:
        msg = "The region is not a valid polygon (self-intersecting or malformed rings)."
        raise InvalidRegionError(msg)
    area_km2 = float(row.area) / _SQUARE_METRES_PER_KM2
    if not settings.region_min_area_km2 <= area_km2 <= settings.region_max_area_km2:
        msg = (
            f"The region's area must lie between {settings.region_min_area_km2:g} and "
            f"{settings.region_max_area_km2:g} km²."
        )
        raise InvalidRegionError(msg)
    return CheckedRegion(element=element, area_km2=area_km2)


def region_geojson(shape: MultiPolygon) -> dict[str, Any]:
    """The GeoJSON ``MultiPolygon`` of a stored region (lists, not tuples)."""
    geometry = mapping(shape)
    return {
        "type": MULTI_POLYGON,
        "coordinates": [
            [[list(position) for position in ring] for ring in polygon]
            for polygon in geometry["coordinates"]
        ],
    }
