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

``assert_no_raw_location_in_redis`` applies the same rules to everything
Phase 3 code writes to Redis: it scans every key (optionally under a
pattern) and every value of strings, hashes, sorted sets (members and
scores), sets, lists and streams, and fails on a raw coordinate (any decimal
number within the tolerance, and the coordinate rounded to 4..7 decimals),
the raw altitude, EXIF markers (``exif``, ``GPSLatitude``, ...), a sensitive
column name or an original object key (``ingested/``, ``uploads/``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from typing import Any, Final, NamedTuple

import h3
from redis.asyncio import Redis

from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import SENSITIVE_COLUMN_NAMES

COORDINATE_TOLERANCE_DEGREES: Final = 0.0005
MIN_CELL_CENTRE_OFFSET_DEGREES: Final = 0.005
ORIGINAL_KEY_MARKERS: Final = ("ingested/", "uploads/")
# Decimal numbers with at least three fractional digits inside strings.
_DECIMAL_IN_TEXT = re.compile(r"-?\d{1,3}\.\d{3,}")
# Any number inside a string (altitude comparison).
_NUMBER_IN_TEXT = re.compile(r"-?\d+(?:\.\d+)?")
# Lower-case markers of raw EXIF data and of the sensitive columns.
EXIF_MARKERS: Final = ("exif", "gpslatitude", "gpslongitude", "gpsaltitude", "gpsinfo")
ROUNDING_DECIMALS: Final = (4, 5, 6, 7)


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


class RawPoint(NamedTuple):
    """A raw test position whose traces must never reach Redis."""

    latitude: float
    longitude: float
    altitude_m: float | None = None


def _text_problems(text: str, points: list[RawPoint]) -> list[str]:
    problems: list[str] = []
    lowered = text.lower()
    problems.extend(
        f"refers to an original ({marker!r})" for marker in ORIGINAL_KEY_MARKERS if marker in text
    )
    problems.extend(f"EXIF marker {marker!r}" for marker in EXIF_MARKERS if marker in lowered)
    problems.extend(
        f"sensitive column name {name!r}" for name in SENSITIVE_COLUMN_NAMES if name in lowered
    )
    decimals = [float(match.group()) for match in _DECIMAL_IN_TEXT.finditer(text)]
    numbers = [float(match.group()) for match in _NUMBER_IN_TEXT.finditer(text)]
    for point in points:
        for coordinate in (point.latitude, point.longitude):
            if any(_close(number, coordinate) for number in decimals):
                problems.append("contains a number close to a raw coordinate")
            problems.extend(
                f"contains a raw coordinate rounded to {places} decimals"
                for places in ROUNDING_DECIMALS
                if f"{coordinate:.{places}f}" in text
            )
        if point.altitude_m is not None and point.altitude_m in numbers:
            problems.append("contains the raw altitude")
    return problems


def _number_problems(number: float, points: list[RawPoint]) -> list[str]:
    problems: list[str] = []
    for point in points:
        if _close(number, point.latitude) or _close(number, point.longitude):
            problems.append("score close to a raw coordinate")
        if point.altitude_m is not None and number == point.altitude_m:
            problems.append("score equals the raw altitude")
    return problems


def _decode(value: bytes | str) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value


async def _redis_values(redis: Redis, key: bytes) -> tuple[list[str], list[float]]:
    """``(texts, numbers)`` stored under ``key``, whatever its type."""
    kind = _decode(await redis.type(key))
    texts: list[str] = []
    numbers: list[float] = []
    if kind == "string":
        value = await redis.get(key)
        texts.append(_decode(value) if value is not None else "")
    elif kind == "hash":
        for field, value in (await redis.hgetall(key)).items():
            texts.extend((_decode(field), _decode(value)))
    elif kind == "zset":
        for member, score in await redis.zrange(key, 0, -1, withscores=True):
            texts.append(_decode(member))
            numbers.append(float(score))
    elif kind == "set":
        texts.extend(_decode(member) for member in await redis.smembers(key))
    elif kind == "list":
        texts.extend(_decode(item) for item in await redis.lrange(key, 0, -1))
    elif kind == "stream":
        for entry_id, fields in await redis.xrange(key):
            texts.append(_decode(entry_id))
            for field, value in fields.items():
                texts.extend((_decode(field), _decode(value)))
    return texts, numbers


async def assert_no_raw_location_in_redis(
    redis: Redis, points: Iterable[RawPoint | tuple[float, ...]], *, match: str = "*"
) -> None:
    """Fail if any key matching ``match`` (or its value) reveals a raw ``points``
    position, its altitude, EXIF data or an original object key."""
    raw = [RawPoint(*point) for point in points]
    for point in raw:
        check_test_point(point.latitude, point.longitude)
    problems: list[str] = []
    async for key in redis.scan_iter(match=match, count=500):
        name = _decode(key)
        problems.extend(f"key {name!r}: {problem}" for problem in _text_problems(name, raw))
        texts, numbers = await _redis_values(redis, key)
        for text in texts:
            problems.extend(f"{name}: {problem}" for problem in _text_problems(text, raw))
        for number in numbers:
            problems.extend(f"{name}: {problem}" for problem in _number_problems(number, raw))
    if problems:
        raise AssertionError("raw location data in Redis:\n" + "\n".join(sorted(set(problems))))
