"""``tests.privacy.assert_no_raw_location_in_redis`` finds raw location traces in Redis."""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable

import h3
import pytest

from app.core.config import Settings
from app.core.redis import redis_manager
from app.seed import data as seed_data
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.privacy import RawPoint, assert_no_raw_location_in_redis

POINT = RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)
CENTRE = h3.cell_to_latlng(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 6))

Writer = Callable[[str], Awaitable[object]]


def _key(*parts: str) -> str:
    return redis_manager.key("privacy", *parts)


async def _clean_data() -> None:
    client = redis_manager.client
    await client.hset(
        _key("post", "1"),
        mapping={
            "lat": f"{CENTRE[0]:.7f}",
            "lon": f"{CENTRE[1]:.7f}",
            "created_ms": "1776000000000",
            "deleted": "0",
        },
    )
    await client.zadd(_key("home", "user"), {"post-1": 1776000000000.0, "post-2": 0.42})
    await client.set(_key("explore", "shared", "none"), "snapshot-1")
    await client.sadd(_key("set"), "derived/observation/1/thumb_256.webp")
    await client.rpush(_key("list"), "badge_awarded")
    await client.xadd(_key("stream"), {"kind": "notification", "count": "3"})


async def test_public_representations_pass(worker_resources: Settings) -> None:
    await _clean_data()

    await assert_no_raw_location_in_redis(redis_manager.client, [POINT])
    await assert_no_raw_location_in_redis(
        redis_manager.client, [(SPIL_LATITUDE, SPIL_LONGITUDE)], match=_key("*")
    )


@pytest.mark.parametrize(
    ("write", "problem"),
    [
        (
            lambda key: redis_manager.client.set(key, f"lat={SPIL_LATITUDE:.4f}"),
            "rounded to 4 decimals",
        ),
        (
            lambda key: redis_manager.client.set(key, f"{SPIL_LONGITUDE:.7f}"),
            "close to a raw coordinate",
        ),
        (
            lambda key: redis_manager.client.hset(key, "lat", f"{SPIL_LATITUDE + 0.0003:.5f}"),
            "close to a raw coordinate",
        ),
        (
            lambda key: redis_manager.client.zadd(key, {"post": SPIL_LATITUDE}),
            "score close to a raw coordinate",
        ),
        (
            lambda key: redis_manager.client.zadd(key, {"post": SPIL_ALTITUDE_M}),
            "score equals the raw altitude",
        ),
        (
            lambda key: redis_manager.client.sadd(key, "ingested/observation/2026/12/a.jpg"),
            "refers to an original",
        ),
        (
            lambda key: redis_manager.client.rpush(key, "uploads/observation/x.jpg"),
            "refers to an original",
        ),
        (
            lambda key: redis_manager.client.rpush(key, '{"GPSLatitude": 1}'),
            "EXIF marker",
        ),
        (
            lambda key: redis_manager.client.xadd(key, {"alt": str(SPIL_ALTITUDE_M)}),
            "contains the raw altitude",
        ),
        (
            lambda key: redis_manager.client.hset(key, "raw_location", "x"),
            "sensitive column name",
        ),
    ],
)
async def test_raw_traces_are_reported(
    worker_resources: Settings, write: Writer, problem: str
) -> None:
    await _clean_data()
    await write(_key("leak"))

    with pytest.raises(AssertionError, match=problem):
        await assert_no_raw_location_in_redis(redis_manager.client, [POINT])


async def test_key_names_are_scanned_and_the_pattern_scopes_the_scan(
    worker_resources: Settings,
) -> None:
    await redis_manager.client.set(_key("cell", f"{SPIL_LATITUDE:.6f}"), "1")

    with pytest.raises(AssertionError, match=r"key .*rounded to 6 decimals"):
        await assert_no_raw_location_in_redis(redis_manager.client, [POINT])
    await assert_no_raw_location_in_redis(redis_manager.client, [POINT], match=_key("feed", "*"))


async def test_points_too_close_to_their_cell_centre_are_refused(
    worker_resources: Settings,
) -> None:
    with pytest.raises(AssertionError, match="cell centre"):
        await assert_no_raw_location_in_redis(redis_manager.client, [CENTRE])


def _limiter_member(coordinate: float) -> str:
    """A sliding-window member (``<seconds>.<microseconds>:<hex>``, app.core.redis) whose
    seconds end in the coordinate's integer part and whose microseconds are its fraction."""
    whole, fraction = f"{abs(coordinate):.6f}".split(".")
    return f"1797517{int(whole):03d}.{fraction}:{secrets.token_hex(8)}"


async def test_rate_limiter_windows_never_read_as_raw_coordinates(
    worker_resources: Settings,
) -> None:
    """The seed's privacy sweep scans every key: limiter timestamps are not locations."""
    points = [RawPoint(latitude, longitude) for latitude, longitude in seed_data.RAW_POINTS]
    members = {
        _limiter_member(coordinate): float(index)
        for index, point in enumerate(points)
        for coordinate in (point.latitude, point.longitude)
    }
    await redis_manager.client.zadd(_key("ratelimit", "social-reaction", "user", "x"), members)

    await assert_no_raw_location_in_redis(redis_manager.client, points)

    await redis_manager.client.zadd(
        _key("ratelimit", "social-reaction", "user", "y"), {f"{points[0].latitude:.5f}:a": 1.0}
    )
    with pytest.raises(AssertionError, match="raw coordinate"):
        await assert_no_raw_location_in_redis(redis_manager.client, points)
