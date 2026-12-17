"""Location generalisation (pure): the rule table, H3 helpers and input validation.

The property tests against the database CHECK constraints live in
``tests/integration/observations/test_geo_constraints.py``.
"""

from __future__ import annotations

import math
import random
from typing import Any

import h3
import pytest
from geoalchemy2.shape import to_shape

from app.core.config import GeoSettings
from app.core.enums import LocationVisibility
from app.core.errors import AppError
from app.modules.observations.geo import (
    GeneralizedLocation,
    InvalidCoordinatesError,
    cell_center,
    cell_from_str,
    cell_resolution,
    cell_resolution_for,
    cell_to_str,
    effective_visibility,
    generalize_location,
    latlng_to_cell,
    parent_cell,
    point_wkb,
    validate_coordinates,
)

# Spil Dagi, Manisa.
_LAT, _LON, _ALT = 38.5612, 27.4213, 1340.0
_GEO = GeoSettings()

EXACT, GENERALIZED, HIDDEN = (
    LocationVisibility.EXACT,
    LocationVisibility.GENERALIZED,
    LocationVisibility.HIDDEN,
)


def _generalize(requested: LocationVisibility, *, sensitive: bool) -> GeneralizedLocation:
    return generalize_location(
        latitude=_LAT,
        longitude=_LON,
        altitude_m=_ALT,
        requested=requested,
        is_sensitive=sensitive,
        geo=_GEO,
    )


@pytest.mark.parametrize(
    ("requested", "sensitive", "effective"),
    [
        (EXACT, False, EXACT),
        (GENERALIZED, False, GENERALIZED),
        (HIDDEN, False, HIDDEN),
        (EXACT, True, GENERALIZED),
        (GENERALIZED, True, GENERALIZED),
        (HIDDEN, True, HIDDEN),
    ],
)
def test_effective_visibility_is_never_less_private(
    requested: LocationVisibility, sensitive: bool, effective: LocationVisibility
) -> None:
    assert effective_visibility(requested, is_sensitive=sensitive) is effective
    assert _generalize(requested, sensitive=sensitive).location_visibility is effective
    # A plain string (e.g. from a Literal request field) is treated the same way.
    plain: Any = requested.value
    assert effective_visibility(plain, is_sensitive=sensitive) is effective
    assert _generalize(plain, sensitive=sensitive).location_visibility is effective
    if sensitive:
        assert _generalize(plain, sensitive=True).public_latitude != _LAT


def test_exact_location_publishes_the_raw_point_and_altitude() -> None:
    location = _generalize(EXACT, sensitive=False)

    assert (location.public_latitude, location.public_longitude) == (_LAT, _LON)
    assert location.public_altitude_m == _ALT
    assert location.grid_resolution == _GEO.generalized_h3_resolution
    assert location.grid_id == latlng_to_cell(_LAT, _LON, _GEO.generalized_h3_resolution)


def test_generalized_location_publishes_the_cell_centre_without_altitude() -> None:
    location = _generalize(GENERALIZED, sensitive=False)

    assert (location.public_latitude, location.public_longitude) == cell_center(location.grid_id)
    assert location.public_altitude_m is None
    assert location.grid_resolution == 7


def test_sensitive_location_uses_the_coarse_cell() -> None:
    location = _generalize(EXACT, sensitive=True)

    assert location.grid_resolution == _GEO.sensitive_h3_resolution == 6
    assert cell_resolution(location.grid_id) == 6
    assert (location.public_latitude, location.public_longitude) == cell_center(location.grid_id)
    assert location.public_altitude_m is None
    # The published point is far from the raw one (privacy helper precondition).
    assert location.public_latitude is not None
    assert location.public_longitude is not None
    assert abs(location.public_latitude - _LAT) > 0.005
    assert abs(location.public_longitude - _LON) > 0.005


@pytest.mark.parametrize("sensitive", [True, False])
def test_hidden_location_has_a_cell_but_no_public_point(sensitive: bool) -> None:
    location = _generalize(HIDDEN, sensitive=sensitive)

    assert location.public_latitude is None
    assert location.public_longitude is None
    assert location.public_altitude_m is None
    assert h3.is_valid_cell(cell_to_str(location.grid_id))


def test_exact_location_without_altitude() -> None:
    location = generalize_location(
        latitude=_LAT,
        longitude=_LON,
        altitude_m=None,
        requested=EXACT,
        is_sensitive=False,
        geo=_GEO,
    )

    assert location.public_altitude_m is None


def test_resolutions_follow_the_settings() -> None:
    geo = GeoSettings(
        sensitive_h3_resolution=4, generalized_h3_resolution=9, heatmap_h3_resolutions=(3, 4)
    )

    assert cell_resolution_for(is_sensitive=True, geo=geo) == 4
    assert cell_resolution_for(is_sensitive=False, geo=geo) == 9


def test_unvalidated_settings_cannot_weaken_the_sensitive_bound() -> None:
    weak = GeoSettings.model_construct(sensitive_h3_resolution=9, generalized_h3_resolution=9)

    with pytest.raises(ValueError, match="resolution 6"):
        cell_resolution_for(is_sensitive=True, geo=weak)


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (90.0001, 0.0),
        (-90.5, 0.0),
        (0.0, 180.0001),
        (0.0, -181.0),
        (math.nan, 0.0),
        (0.0, math.inf),
        (True, 0.0),
        ("38.5", 27.4),
    ],
)
def test_invalid_coordinates_are_rejected_without_echoing_them(
    latitude: float, longitude: float
) -> None:
    with pytest.raises(InvalidCoordinatesError) as exc_info:
        validate_coordinates(latitude, longitude)

    error = exc_info.value
    assert isinstance(error, ValueError)
    assert isinstance(error, AppError)
    assert error.status_code == 422
    assert error.code == "invalid_coordinates"
    # Fixed texts: the rejected values are never echoed.
    assert error.detail in {
        "latitude must be a finite number between -90 and 90",
        "longitude must be a finite number between -180 and 180",
    }


@pytest.mark.parametrize(("latitude", "longitude"), [(90.0, 180.0), (-90.0, -180.0), (0.0, 0.0)])
def test_range_bounds_are_valid(latitude: float, longitude: float) -> None:
    validate_coordinates(latitude, longitude)
    location = generalize_location(
        latitude=latitude,
        longitude=longitude,
        altitude_m=None,
        requested=GENERALIZED,
        is_sensitive=True,
        geo=_GEO,
    )
    assert cell_resolution(location.grid_id) == 6


@pytest.mark.parametrize("altitude", [math.nan, math.inf, -math.inf])
def test_non_finite_altitude_is_rejected(altitude: float) -> None:
    with pytest.raises(InvalidCoordinatesError, match="altitude"):
        generalize_location(
            latitude=_LAT,
            longitude=_LON,
            altitude_m=altitude,
            requested=EXACT,
            is_sensitive=False,
            geo=_GEO,
        )


def test_cells_are_signed_int64_and_round_trip_through_hex() -> None:
    rng = random.Random(7)
    for _ in range(200):
        latitude, longitude = rng.uniform(-90, 90), rng.uniform(-180, 180)
        resolution = rng.randint(0, 15)
        cell = latlng_to_cell(latitude, longitude, resolution)

        assert 0 < cell < 2**63
        text = cell_to_str(cell)
        assert text == text.lower()
        assert cell_from_str(text) == cell
        assert cell_resolution(cell) == resolution


@pytest.mark.parametrize("value", ["", "zz", "8f2830828052d25-", "0"])
def test_cell_from_str_rejects_garbage(value: str) -> None:
    with pytest.raises(ValueError, match="H3"):
        cell_from_str(value)


@pytest.mark.parametrize("value", [0, -1, 2**64, 12345])
def test_cell_helpers_reject_non_cells(value: int) -> None:
    for helper in (cell_to_str, cell_center, cell_resolution):
        with pytest.raises(ValueError, match="H3"):
            helper(value)


def test_parent_cell_coarsens_and_never_refines() -> None:
    fine = latlng_to_cell(_LAT, _LON, 9)

    parent = parent_cell(fine, 6)
    assert cell_resolution(parent) == 6
    assert parent == latlng_to_cell(_LAT, _LON, 6)
    assert parent_cell(parent, 6) == parent
    coarse = latlng_to_cell(_LAT, _LON, 4)
    assert parent_cell(coarse, 6) == coarse
    with pytest.raises(ValueError, match="resolution"):
        parent_cell(fine, 16)


def test_point_wkb_is_lon_lat_in_wgs84() -> None:
    element = point_wkb(_LAT, _LON)

    assert element.srid == 4326
    # Bound as hex EWKB (exact), never as rounded WKT text.
    assert element.extended is True
    point = to_shape(element)
    assert (point.x, point.y) == (_LON, _LAT)
    with pytest.raises(InvalidCoordinatesError):
        point_wkb(91.0, 0.0)
