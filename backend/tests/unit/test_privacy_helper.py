"""The shared privacy assertion ``tests.privacy.assert_no_raw_location``."""

from __future__ import annotations

from typing import Any

import h3
import pytest

from tests.privacy import (
    COORDINATE_TOLERANCE_DEGREES,
    assert_no_raw_location,
    cell_centre_offset,
    check_test_point,
)

# Spil Dagi (Manisa), chosen at least 0.005 degrees from its res-6 cell centre in both axes.
LATITUDE, LONGITUDE, ALTITUDE = 38.6101, 27.4512, 1043.5


def _generalised() -> dict[str, Any]:
    cell = h3.latlng_to_cell(LATITUDE, LONGITUDE, 6)
    latitude, longitude = h3.cell_to_latlng(cell)
    return {
        "id": "0193f4c2-8b7a-7c4e-9d2f-1a2b3c4d5e6f",
        "status": "verified",
        "confidence_score": 0.91,
        "location": {
            "visibility": "generalized",
            "latitude": latitude,
            "longitude": longitude,
            "public_altitude_m": None,
            "cell": {"h3": cell, "resolution": 6},
        },
        "media": {"thumb_url": "https://cdn.example/derived/observation/2026/04/x/thumb_256.webp"},
        "observed_at": "2026-04-12T09:30:00.123456+00:00",
    }


def _check(document: Any) -> None:
    assert_no_raw_location(document, latitude=LATITUDE, longitude=LONGITUDE, altitude_m=ALTITUDE)


def test_the_fixture_point_is_far_from_its_cell_centre() -> None:
    dlat, dlon = cell_centre_offset(LATITUDE, LONGITUDE)

    assert dlat >= 0.005
    assert dlon >= 0.005
    check_test_point(LATITUDE, LONGITUDE)


def test_a_generalised_public_document_passes() -> None:
    _check(_generalised())


@pytest.mark.parametrize(
    ("mutate", "problem"),
    [
        (lambda d: d["location"].update(latitude=LATITUDE), "close to a raw coordinate"),
        (
            lambda d: d["location"].update(longitude=LONGITUDE + COORDINATE_TOLERANCE_DEGREES / 2),
            "close to a raw coordinate",
        ),
        (lambda d: d.update(elevation=ALTITUDE), "equals the raw altitude"),
        (lambda d: d.update(raw_location=None), "sensitive key 'raw_location'"),
        (lambda d: d["media"].update(altitude_m=None), "sensitive key 'altitude_m'"),
        (lambda d: d.update(meta=[{"exif": {}}]), "sensitive key 'exif'"),
        (lambda d: d.update(wkt=f"POINT({LONGITUDE} {LATITUDE})"), "text contains a raw"),
        (
            lambda d: d["media"].update(original="https://s3/originals/ingested/observation/a.jpg"),
            "refers to an original",
        ),
        (lambda d: d["media"].update(form="uploads/observation/a.jpg"), "refers to an original"),
    ],
)
def test_leaks_are_reported(mutate: Any, problem: str) -> None:
    document = _generalised()
    mutate(document)

    with pytest.raises(AssertionError, match=problem):
        _check(document)


def test_a_point_too_close_to_its_cell_centre_is_refused() -> None:
    cell = h3.latlng_to_cell(LATITUDE, LONGITUDE, 6)
    latitude, longitude = h3.cell_to_latlng(cell)

    with pytest.raises(AssertionError, match="res-6 cell centre"):
        check_test_point(latitude + 0.001, longitude + 0.001)
    with pytest.raises(AssertionError, match="res-6 cell centre"):
        assert_no_raw_location({}, latitude=latitude, longitude=longitude, altitude_m=None)
