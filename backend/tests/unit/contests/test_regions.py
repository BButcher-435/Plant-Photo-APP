"""Contest region parsing: structure, coordinate ranges and the vertex limit
(validity and area need PostGIS: tests/integration/contests/test_admin_api.py)."""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.contests.regions import InvalidRegionError, parse_region, region_geojson

SQUARE = [[27.2, 38.45], [27.8, 38.45], [27.8, 38.8], [27.2, 38.8], [27.2, 38.45]]
HOLE = [[27.4, 38.5], [27.5, 38.5], [27.5, 38.6], [27.4, 38.6], [27.4, 38.5]]


def test_a_polygon_becomes_a_multipolygon() -> None:
    shape = parse_region({"type": "Polygon", "coordinates": [SQUARE, HOLE]}, max_vertices=20)

    assert shape.geom_type == "MultiPolygon"
    assert len(shape.geoms) == 1
    assert len(shape.geoms[0].interiors) == 1


def test_a_multipolygon_keeps_its_parts() -> None:
    other = [[30.0, 40.0], [30.5, 40.0], [30.5, 40.5], [30.0, 40.0]]

    shape = parse_region(
        {"type": "MultiPolygon", "coordinates": [[SQUARE], [other]]}, max_vertices=20
    )

    assert len(shape.geoms) == 2


def test_a_third_coordinate_is_dropped() -> None:
    ring = [[*position, 120.0] for position in SQUARE]

    shape = parse_region({"type": "Polygon", "coordinates": [ring]}, max_vertices=20)

    assert not shape.has_z


def test_the_geojson_round_trip_uses_lists() -> None:
    shape = parse_region({"type": "Polygon", "coordinates": [SQUARE]}, max_vertices=20)

    geojson = region_geojson(shape)

    assert geojson == {"type": "MultiPolygon", "coordinates": [[SQUARE]]}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"type": "Point", "coordinates": [27.4, 38.6]}, "Polygon or MultiPolygon"),
        ({"type": "Polygon"}, "non-empty list of rings"),
        ({"type": "Polygon", "coordinates": []}, "non-empty list of rings"),
        ({"type": "MultiPolygon", "coordinates": []}, "non-empty list of polygons"),
        ({"type": "Polygon", "coordinates": [SQUARE[:3]]}, "at least 4 positions"),
        ({"type": "Polygon", "coordinates": [SQUARE[:4]]}, "closed"),
        ({"type": "Polygon", "coordinates": ["ring"]}, "list of positions"),
        ({"type": "Polygon", "coordinates": [[[27.2], *SQUARE[1:]]]}, "longitude, latitude"),
        ({"type": "Polygon", "coordinates": [[["27.2", 38.4], *SQUARE[1:]]]}, "numbers"),
        ({"type": "Polygon", "coordinates": [[[True, 38.4], *SQUARE[1:]]]}, "numbers"),
        ({"type": "Polygon", "coordinates": [[[float("nan"), 38.4], *SQUARE[1:]]]}, "finite"),
        ({"type": "Polygon", "coordinates": [[[181.0, 38.4], *SQUARE[1:]]]}, "-180..180"),
        ({"type": "Polygon", "coordinates": [[[27.2, -90.5], *SQUARE[1:]]]}, "-90..90"),
    ],
)
def test_malformed_regions_are_refused(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidRegionError, match=message) as error:
        parse_region(raw, max_vertices=100)

    assert error.value.code == "invalid_region"
    assert error.value.status_code == 422


def test_a_non_mapping_is_refused() -> None:
    with pytest.raises(InvalidRegionError):
        parse_region(["Polygon"], max_vertices=100)  # type: ignore[arg-type]


def test_the_vertex_limit_counts_every_position() -> None:
    parse_region({"type": "Polygon", "coordinates": [SQUARE, HOLE]}, max_vertices=10)

    with pytest.raises(InvalidRegionError, match="more than 9 vertices"):
        parse_region({"type": "Polygon", "coordinates": [SQUARE, HOLE]}, max_vertices=9)


def test_the_vertex_limit_stops_reading_early() -> None:
    # A huge ring is refused as soon as the limit is passed, before the bad
    # value at its end is reached.
    ring = [[27.0 + index * 1e-6, 38.0] for index in range(10_000)] + [["bad", 0]]

    with pytest.raises(InvalidRegionError, match="vertices"):
        parse_region({"type": "Polygon", "coordinates": [ring]}, max_vertices=5000)


def test_errors_never_echo_coordinates() -> None:
    with pytest.raises(InvalidRegionError) as error:
        parse_region(
            {"type": "Polygon", "coordinates": [[[181.123456, 38.654321], *SQUARE[1:]]]},
            max_vertices=100,
        )

    assert "181.12" not in error.value.detail
    assert "38.65" not in error.value.detail
