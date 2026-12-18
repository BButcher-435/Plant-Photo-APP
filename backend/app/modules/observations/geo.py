"""Location generalisation on the H3 grid (FOG-6): the single implementation.

The API (observation create), the verification workers (re-generalisation
once the species is decided), the expert review endpoints and later the map
module all call these functions; nothing else computes public locations.

Rule (docs/architecture.md 7.4):

* A location-sensitive observation (endemic, protected or threatened
  species, or species not yet known: fail closed) is at least
  ``generalized``: ``exact`` is raised to ``generalized``, ``hidden`` stays
  hidden. Its cell resolution is ``geo.sensitive_h3_resolution`` (6 at most).
* Otherwise the requested visibility applies, with cells at
  ``geo.generalized_h3_resolution``.
* ``exact``: the public point is the raw point and the altitude is public.
  ``generalized``: the public point is the centre of the H3 cell, no
  altitude. ``hidden``: no public point and no altitude.

The H3 cell is computed for every visibility (aggregation never needs the
raw point) and stored as a signed 64-bit integer; H3 indexes fit because
their top bit is reserved (always 0). Serialisers output cells as the
standard lowercase hex string (:func:`cell_to_str`) and never output the cell
of a hidden location.

Everything here is pure (no I/O). Errors never quote coordinates.
:func:`regeneralize` applies the rule to a loaded observation (verification,
expert decisions and visibility changes).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import h3
from geoalchemy2.elements import WKBElement
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import Point

from app.core.config import GeoSettings
from app.core.enums import LocationVisibility
from app.core.errors import ValidationError
from app.core.geo import H3_MAX_RESOLUTION, MAX_SENSITIVE_H3_RESOLUTION, SRID_WGS84

if TYPE_CHECKING:
    from app.modules.observations.models import Observation

MIN_LATITUDE: Final = -90.0
MAX_LATITUDE: Final = 90.0
MIN_LONGITUDE: Final = -180.0
MAX_LONGITUDE: Final = 180.0


class InvalidCoordinatesError(ValidationError, ValueError):
    """Coordinates outside the WGS84 range or not finite (422 ``invalid_coordinates``)."""

    default_code = "invalid_coordinates"
    default_detail = "The coordinates are not a valid WGS84 position."


@dataclass(frozen=True, slots=True)
class GeneralizedLocation:
    """What may be stored as public about a raw position.

    ``location_visibility`` is the effective visibility; ``grid_id`` the H3
    cell (int64) at ``grid_resolution``; the public point/altitude follow the
    rule in the module docstring.
    """

    location_visibility: LocationVisibility
    grid_id: int
    grid_resolution: int
    public_latitude: float | None
    public_longitude: float | None
    public_altitude_m: float | None


def _is_finite_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def validate_coordinates(latitude: float, longitude: float) -> None:
    """Raise :class:`InvalidCoordinatesError` unless both are finite and in range."""
    if not (_is_finite_number(latitude) and MIN_LATITUDE <= latitude <= MAX_LATITUDE):
        msg = "latitude must be a finite number between -90 and 90"
        raise InvalidCoordinatesError(msg)
    if not (_is_finite_number(longitude) and MIN_LONGITUDE <= longitude <= MAX_LONGITUDE):
        msg = "longitude must be a finite number between -180 and 180"
        raise InvalidCoordinatesError(msg)


def _validate_altitude(altitude_m: float | None) -> None:
    if altitude_m is not None and not _is_finite_number(altitude_m):
        msg = "altitude must be a finite number of metres"
        raise InvalidCoordinatesError(msg)


def effective_visibility(
    requested: LocationVisibility, *, is_sensitive: bool
) -> LocationVisibility:
    """The visibility applied for ``requested``: never less private than asked.

    ``requested`` is normalised first, so a plain string (``"exact"``) is
    treated exactly like the enum member.
    """
    visibility = LocationVisibility(requested)
    if is_sensitive and visibility is LocationVisibility.EXACT:
        return LocationVisibility.GENERALIZED
    return visibility


def cell_resolution_for(*, is_sensitive: bool, geo: GeoSettings) -> int:
    """The H3 resolution an observation's cell is stored at."""
    resolution = geo.sensitive_h3_resolution if is_sensitive else geo.generalized_h3_resolution
    if is_sensitive and resolution > MAX_SENSITIVE_H3_RESOLUTION:
        # GeoSettings validation already prevents this; settings built
        # without validation (model_construct) must not weaken the bound.
        msg = (
            "sensitive locations must not be finer than H3 resolution "
            f"{MAX_SENSITIVE_H3_RESOLUTION}"
        )
        raise ValueError(msg)
    if not 0 <= resolution <= H3_MAX_RESOLUTION:
        msg = f"H3 resolution must be within 0..{H3_MAX_RESOLUTION}"
        raise ValueError(msg)
    return resolution


def latlng_to_cell(latitude: float, longitude: float, resolution: int) -> int:
    """The H3 cell (int64) containing the point at ``resolution``."""
    validate_coordinates(latitude, longitude)
    return int(h3.str_to_int(h3.latlng_to_cell(latitude, longitude, resolution)))


def generalize_location(
    *,
    latitude: float,
    longitude: float,
    altitude_m: float | None,
    requested: LocationVisibility,
    is_sensitive: bool,
    geo: GeoSettings,
) -> GeneralizedLocation:
    """Apply the generalisation rule (module docstring) to a raw position."""
    validate_coordinates(latitude, longitude)
    _validate_altitude(altitude_m)
    visibility = effective_visibility(requested, is_sensitive=is_sensitive)
    resolution = cell_resolution_for(is_sensitive=is_sensitive, geo=geo)
    grid_id = latlng_to_cell(latitude, longitude, resolution)
    if visibility is LocationVisibility.EXACT:
        public_latitude: float | None = float(latitude)
        public_longitude: float | None = float(longitude)
        public_altitude = float(altitude_m) if altitude_m is not None else None
    elif visibility is LocationVisibility.GENERALIZED:
        public_latitude, public_longitude = cell_center(grid_id)
        public_altitude = None
    else:
        public_latitude = public_longitude = public_altitude = None
    return GeneralizedLocation(
        location_visibility=visibility,
        grid_id=grid_id,
        grid_resolution=resolution,
        public_latitude=public_latitude,
        public_longitude=public_longitude,
        public_altitude_m=public_altitude,
    )


def _require_cell(grid_id: int) -> str:
    try:
        cell = h3.int_to_str(grid_id)
    except (TypeError, ValueError, OverflowError) as exc:
        msg = "not an H3 cell index"
        raise ValueError(msg) from exc
    if not h3.is_valid_cell(cell):
        msg = "not an H3 cell index"
        raise ValueError(msg)
    return str(cell)


def cell_to_str(grid_id: int) -> str:
    """The standard lowercase hex string of an H3 cell (what the API outputs)."""
    return _require_cell(grid_id)


def cell_from_str(value: str) -> int:
    """Parse an H3 hex string (e.g. from a query parameter) into the int64 cell."""
    try:
        valid = h3.is_valid_cell(value)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        msg = "not an H3 cell index"
        raise ValueError(msg)
    return int(h3.str_to_int(value))


def cell_resolution(grid_id: int) -> int:
    """The resolution of an H3 cell."""
    return int(h3.get_resolution(_require_cell(grid_id)))


def cell_center(grid_id: int) -> tuple[float, float]:
    """``(latitude, longitude)`` of the centre of an H3 cell."""
    latitude, longitude = h3.cell_to_latlng(_require_cell(grid_id))
    return float(latitude), float(longitude)


def parent_cell(grid_id: int, resolution: int) -> int:
    """The ancestor of ``grid_id`` at ``resolution``.

    A cell already at ``resolution`` or coarser is returned unchanged, so the
    result is never finer than ``resolution`` (or than the input).
    """
    cell = _require_cell(grid_id)
    if not 0 <= resolution <= H3_MAX_RESOLUTION:
        msg = f"H3 resolution must be within 0..{H3_MAX_RESOLUTION}"
        raise ValueError(msg)
    if h3.get_resolution(cell) <= resolution:
        return grid_id
    return int(h3.str_to_int(h3.cell_to_parent(cell, resolution)))


def point_wkb(latitude: float, longitude: float) -> WKBElement:
    """A PostGIS ``POINT(longitude latitude)`` with SRID 4326 for a geometry column.

    Extended WKB: GeoAlchemy2 binds it as hex EWKB, which PostGIS stores bit
    for bit. (Plain WKB would be bound as WKT text, rounding the coordinates.)
    """
    validate_coordinates(latitude, longitude)
    return from_shape(Point(float(longitude), float(latitude)), srid=SRID_WGS84, extended=True)


def _raw_point(observation: Observation) -> tuple[float, float]:
    """``(latitude, longitude)`` of the raw point (``raw_location`` must be undeferred)."""
    point = to_shape(observation.raw_location)
    return float(point.y), float(point.x)


def regeneralize(observation: Observation, *, sensitive: bool, geo: GeoSettings) -> None:
    """Set the sensitivity snapshot and recompute the public location from the raw point.

    The observation must be loaded with ``raw_location`` and ``altitude_m``
    undeferred.
    """
    latitude, longitude = _raw_point(observation)
    location = generalize_location(
        latitude=latitude,
        longitude=longitude,
        altitude_m=observation.altitude_m,
        requested=observation.requested_location_visibility,
        is_sensitive=sensitive,
        geo=geo,
    )
    observation.is_location_sensitive = sensitive
    observation.location_visibility = location.location_visibility
    observation.generalized_grid_id = location.grid_id
    observation.grid_resolution = location.grid_resolution
    if location.public_latitude is None or location.public_longitude is None:
        observation.public_location = None
    else:
        observation.public_location = point_wkb(location.public_latitude, location.public_longitude)
    observation.public_altitude_m = location.public_altitude_m
