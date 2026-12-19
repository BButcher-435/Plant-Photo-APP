"""Shared helpers of the public read endpoints (map, feed, social and help reads).

Read limits (contract 16.3; decision D87). Each is a FastAPI dependency
admitting a client's requests under its own sliding window, counted per
client: ``user:<uuid>`` for an authenticated caller, the client network
(:func:`~app.modules.auth.dependencies.client_rate_limit_key`) otherwise.
Over the limit: 429 ``rate_limited`` with ``Retry-After``.

* :func:`map_read_rate_limit` (limiter ``map-read``,
  ``map.requests_per_window`` per ``map.window_seconds``): the map routes and
  the species observation list. Panning costs two requests per viewport.
* :func:`feed_read_rate_limit` (limiter ``feed-read``,
  ``feed.requests_per_window`` per ``feed.window_seconds``): the feed routes,
  so feed paging never starves the map.
* :func:`public_read_rate_limit` (limiter ``public-read``, the map numbers):
  the other public reads (posts, comments, profiles and follow lists, help
  pages), in a window of their own.

Parameters:

* :func:`parse_near`: the client's position as an H3 cell at resolution 5, 6
  or 7 that the client computes locally (a client never sends raw
  coordinates); the server uses only the cell centre and never stores or
  logs the cell. 422 ``invalid_cell`` otherwise.
* :func:`parse_bbox`: a map viewport ``min_lon,min_lat,max_lon,max_lat``
  (finite, ``min < max``, longitudes -180..180, latitudes -85..85, narrower
  than 180 degrees: no antimeridian crossing). 422 ``invalid_bbox``
  otherwise. Viewports are not personal data.

Like routers, this module may depend on ``app.modules.auth.dependencies``
(authentication is infrastructure for the API layer); nothing below the API
layer imports it.
"""

from __future__ import annotations

import math
from typing import Final

import h3
from fastapi import Request

from app.core.config import Settings
from app.core.errors import RateLimitedError, ValidationError
from app.core.geo import BBox, PublicPoint
from app.core.redis import SlidingWindowRateLimiter, redis_manager
from app.modules.auth.dependencies import OptionalPrincipal, Principal, client_rate_limit_key

__all__ = [
    "FEED_READ_LIMITER",
    "MAP_READ_LIMITER",
    "MAX_NEAR_RESOLUTION",
    "MIN_NEAR_RESOLUTION",
    "PUBLIC_READ_LIMITER",
    "InvalidBBoxError",
    "InvalidCellError",
    "feed_read_rate_limit",
    "map_read_rate_limit",
    "parse_bbox",
    "parse_near",
    "public_read_identifier",
    "public_read_rate_limit",
]

MAP_READ_LIMITER: Final = "map-read"
FEED_READ_LIMITER: Final = "feed-read"
PUBLIC_READ_LIMITER: Final = "public-read"
# Resolutions a ``near`` cell may have: res 5 ~ 253 km^2 .. res 7 ~ 5.2 km^2.
MIN_NEAR_RESOLUTION: Final = 5
MAX_NEAR_RESOLUTION: Final = 7
MAX_BBOX_LATITUDE: Final = 85.0
MAX_BBOX_LONGITUDE: Final = 180.0
MAX_BBOX_WIDTH_DEGREES: Final = 180.0
# Longer values are not H3 cells or viewports; rejected before any parsing.
_MAX_CELL_LENGTH: Final = 16
_MAX_BBOX_LENGTH: Final = 200
_BBOX_PARTS: Final = 4


class InvalidCellError(ValidationError):
    default_code = "invalid_cell"
    default_detail = "near must be an H3 cell (hex string) at resolution 5, 6 or 7."


class InvalidBBoxError(ValidationError):
    default_code = "invalid_bbox"
    default_detail = (
        "bbox must be min_lon,min_lat,max_lon,max_lat with finite WGS84 degrees, "
        "min < max, longitudes within -180..180, latitudes within -85..85 and a width "
        "below 180 degrees."
    )


def parse_near(value: str) -> PublicPoint:
    """The centre of the H3 cell ``value`` (resolution 5..7); :class:`InvalidCellError`
    otherwise. The error never echoes the value."""
    if not isinstance(value, str) or not value or len(value) > _MAX_CELL_LENGTH:
        raise InvalidCellError
    cell = value.strip().lower()
    try:
        valid = h3.is_valid_cell(cell)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise InvalidCellError
    if not MIN_NEAR_RESOLUTION <= h3.get_resolution(cell) <= MAX_NEAR_RESOLUTION:
        raise InvalidCellError
    latitude, longitude = h3.cell_to_latlng(cell)
    return PublicPoint(latitude=float(latitude), longitude=float(longitude))


def parse_bbox(value: str) -> BBox:
    """The viewport ``min_lon,min_lat,max_lon,max_lat``; :class:`InvalidBBoxError` otherwise."""
    if not isinstance(value, str) or len(value) > _MAX_BBOX_LENGTH:
        raise InvalidBBoxError
    parts = value.split(",")
    if len(parts) != _BBOX_PARTS:
        raise InvalidBBoxError
    try:
        min_lon, min_lat, max_lon, max_lat = (float(part.strip()) for part in parts)
    except ValueError:
        raise InvalidBBoxError from None
    numbers = (min_lon, min_lat, max_lon, max_lat)
    if not all(math.isfinite(number) for number in numbers):
        raise InvalidBBoxError
    if not (
        -MAX_BBOX_LONGITUDE <= min_lon < max_lon <= MAX_BBOX_LONGITUDE
        and -MAX_BBOX_LATITUDE <= min_lat < max_lat <= MAX_BBOX_LATITUDE
        and max_lon - min_lon < MAX_BBOX_WIDTH_DEGREES
    ):
        raise InvalidBBoxError
    return BBox(min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat)


def public_read_identifier(request: Request, principal: Principal | None) -> str:
    """The rate limiting identifier: ``user:<uuid>`` or the client network."""
    if principal is not None:
        return f"user:{principal.user_id}"
    return client_rate_limit_key(request)


async def _admit(
    request: Request, principal: Principal | None, *, name: str, limit: int, window_seconds: int
) -> None:
    """Count the request in the ``name`` window of its client; 429 over ``limit``."""
    limiter = SlidingWindowRateLimiter(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        name=name,
        limit=limit,
        window_seconds=window_seconds,
    )
    result = await limiter.hit(public_read_identifier(request, principal))
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def map_read_rate_limit(request: Request, principal: OptionalPrincipal) -> None:
    """Dependency: admit the request under the map read limit (``map-read``), else 429."""
    map_settings = _settings(request).map
    await _admit(
        request,
        principal,
        name=MAP_READ_LIMITER,
        limit=map_settings.requests_per_window,
        window_seconds=map_settings.window_seconds,
    )


async def feed_read_rate_limit(request: Request, principal: OptionalPrincipal) -> None:
    """Dependency: admit the request under the feed read limit (``feed-read``), else 429."""
    feed_settings = _settings(request).feed
    await _admit(
        request,
        principal,
        name=FEED_READ_LIMITER,
        limit=feed_settings.requests_per_window,
        window_seconds=feed_settings.window_seconds,
    )


async def public_read_rate_limit(request: Request, principal: OptionalPrincipal) -> None:
    """Dependency: admit the request under the limit of the other public reads
    (``public-read``, with the map numbers), else 429."""
    map_settings = _settings(request).map
    await _admit(
        request,
        principal,
        name=PUBLIC_READ_LIMITER,
        limit=map_settings.requests_per_window,
        window_seconds=map_settings.window_seconds,
    )
