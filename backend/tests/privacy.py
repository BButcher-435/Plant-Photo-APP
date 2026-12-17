"""Assertions that a JSON document reveals nothing of a raw test location (FOG-6).

``assert_no_raw_location`` walks an API response (or any JSON value) and
fails if it contains

* a number within :data:`COORDINATE_TOLERANCE_DEGREES` of the raw latitude or
  longitude (also inside strings, e.g. a WKT text or a URL),
* a number equal to the raw altitude,
* a key named like a sensitive column (``raw_location``, ``altitude_m``,
  ``exif``), or
* a string referring to an original upload (``ingested/`` or ``uploads/``
  object keys: originals may carry EXIF GPS).

Precondition: the raw test point must lie at least
:data:`MIN_CELL_CENTRE_OFFSET_DEGREES` from the centre of its res-6 H3 cell in
both latitude and longitude, otherwise a legitimately generalised location
(the cell centre) would be indistinguishable from the raw point. The helper
checks it and fails with a clear message if a fixture chose a bad point
(:func:`check_test_point` lets fixtures verify their points up front).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from typing import Any, Final

import h3

from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import SENSITIVE_COLUMN_NAMES

COORDINATE_TOLERANCE_DEGREES: Final = 0.0005
MIN_CELL_CENTRE_OFFSET_DEGREES: Final = 0.005
ORIGINAL_KEY_MARKERS: Final = ("ingested/", "uploads/")
# Decimal numbers with at least three fractional digits inside strings.
_DECIMAL_IN_TEXT = re.compile(r"-?\d{1,3}\.\d{3,}")


def cell_centre_offset(latitude: float, longitude: float) -> tuple[float, float]:
    """Absolute ``(dlat, dlon)`` between a point and the centre of its res-6 cell."""
    cell = h3.latlng_to_cell(latitude, longitude, MAX_SENSITIVE_H3_RESOLUTION)
    centre_latitude, centre_longitude = h3.cell_to_latlng(cell)
    return abs(centre_latitude - latitude), abs(centre_longitude - longitude)


def check_test_point(latitude: float, longitude: float) -> None:
    """Fail unless the point is far enough from its res-6 cell centre (see the docstring)."""
    dlat, dlon = cell_centre_offset(latitude, longitude)
    if dlat < MIN_CELL_CENTRE_OFFSET_DEGREES or dlon < MIN_CELL_CENTRE_OFFSET_DEGREES:
        msg = (
            f"test point is only ({dlat:.5f}, {dlon:.5f}) degrees from its res-6 cell centre; "
            f"choose one at least {MIN_CELL_CENTRE_OFFSET_DEGREES} degrees away in both axes"
        )
        raise AssertionError(msg)


def _walk(value: Any, path: str) -> Iterator[tuple[str, bool, Any]]:
    """``(path, is_key, value)`` for every value and every object key, depth first."""
    yield path, False, value
    if isinstance(value, dict):
        for key, item in value.items():
            yield f"{path}.{key}", True, key
            yield from _walk(item, f"{path}.{key}")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from _walk(item, f"{path}[{index}]")


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _close(number: float, target: float) -> bool:
    return math.isfinite(number) and abs(number - target) <= COORDINATE_TOLERANCE_DEGREES


def assert_no_raw_location(
    json_obj: Any, *, latitude: float, longitude: float, altitude_m: float | None
) -> None:
    """Fail if ``json_obj`` reveals the raw point, altitude, EXIF or an original."""
    check_test_point(latitude, longitude)
    problems: list[str] = []
    for path, is_key, value in _walk(json_obj, "$"):
        if is_key:
            if value in SENSITIVE_COLUMN_NAMES:
                problems.append(f"{path}: sensitive key {value!r}")
        elif isinstance(value, str):
            problems.extend(
                f"{path}: refers to an original ({marker!r})"
                for marker in ORIGINAL_KEY_MARKERS
                if marker in value
            )
            for match in _DECIMAL_IN_TEXT.finditer(value):
                number = float(match.group())
                if _close(number, latitude) or _close(number, longitude):
                    problems.append(f"{path}: text contains a raw coordinate")
        elif _is_number(value):
            number = float(value)
            if _close(number, latitude) or _close(number, longitude):
                problems.append(f"{path}: number close to a raw coordinate")
            if altitude_m is not None and number == altitude_m:
                problems.append(f"{path}: number equals the raw altitude")
    if problems:
        raise AssertionError("raw location data in the document:\n" + "\n".join(problems))
