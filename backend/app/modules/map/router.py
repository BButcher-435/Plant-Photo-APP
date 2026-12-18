"""Map API (``/api/v1/map``): public reads, anonymous callers allowed.

* ``GET /map/heatmap?bbox&zoom|resolution&category&species_id&month&sensitivity`` -
  verified observation counts per H3 cell of the viewport. ``month`` is the
  UTC month of ``observed_at`` (the contribution ledger's key);
  ``sensitivity`` (``all``, ``sensitive``, ``non_sensitive``) keeps every
  cell or only the cells of location-sensitive species or of the others (it
  is part of the tile cache key and never makes a cell finer). ``resolution``
  (one of ``geo.heatmap_h3_resolutions``, never finer than
  ``geo.sensitive_h3_resolution``; else 422 ``invalid_resolution``) or
  ``zoom`` (mapped to a resolution) is required (422
  ``zoom_or_resolution_required``; ``resolution`` wins when both are given);
  the resolution is a maximum and steps coarser for large viewports, 422
  ``bbox_too_large`` when even the coarsest is too fine.
* ``GET /map/observations?bbox&zoom&category&species_id`` - points of
  verified, public observations of non-sensitive species (each with its
  ``location_visibility`` and, for a generalized point, the H3 ``cell`` it is
  the centre of), or clusters of them per H3 cell when the viewport holds too
  many.
* ``GET /map/discoverable?near&month&limit`` - species likely to be found
  around ``near`` this season (``month`` defaults to the current month in
  Europe/Istanbul).
* ``GET /map/recent?near&limit`` - recently verified public observations of
  non-sensitive species near ``near``.

``bbox`` is ``min_lon,min_lat,max_lon,max_lat`` (any malformed value,
including an over-long one, is 422 ``invalid_bbox``); ``near`` is an H3
cell at resolution 5..7 computed by the client (anything else, including an
over-long value, is 422 ``invalid_cell``): the server uses its centre (or
its resolution-5 ancestor), never stores or logs it. Both are validated by
``app.core.public_read`` alone (no query-parameter length limit that would
answer with another code). Every route counts against the map read limit
(``map-read``, ``app.core.public_read.map_read_rate_limit``, separate from
the feed's; 429 with ``Retry-After``). The privacy rules are applied by
:class:`~app.modules.map.privacy.SensitiveLocationGuard`.

Points and recent cards are re-checked against PostgreSQL after every cache
read (a deleted, revoked or no longer public observation is never served
from a cache) and carry public-bucket photo URLs only, never a presigned
URL.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_read_db_session
from app.core.geo import PublicPoint
from app.core.public_read import map_read_rate_limit, parse_bbox, parse_near
from app.core.redis import JsonCache, redis_manager
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import OptionalPrincipal
from app.modules.map import service
from app.modules.map.privacy import MAX_ZOOM, MIN_ZOOM, SensitiveLocationGuard
from app.modules.map.schemas import (
    DiscoverableOut,
    DiscoverableSpeciesOut,
    HeatmapOut,
    MapClustersOut,
    MapObservationsOut,
    MapPointsOut,
    MapUserOut,
    RecentObservationOut,
    RecentObservationsOut,
)
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.observations.service import PublicLocation
from app.modules.species import service as species_service

router = APIRouter(prefix="/map", tags=["map"], dependencies=[Depends(map_read_rate_limit)])

# Read-only routes: no BEGIN/ROLLBACK round trips (app.core.db.get_read_db_session).
SessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]

DEFAULT_LIMIT: Final = 20
MAX_LIMIT: Final = 100
# Category codes are lower-case identifiers (taxon_categories.code, at most 32 chars).
CATEGORY_PATTERN: Final = r"^[a-z0-9_]{1,32}$"

# No ``max_length`` on bbox/near: parse_bbox/parse_near reject over-long values
# before parsing them and answer with the documented codes (invalid_bbox/invalid_cell).
BBoxParam = Annotated[str, Query(description="min_lon,min_lat,max_lon,max_lat (WGS84 degrees)")]
NearParam = Annotated[str, Query(description="H3 cell (hex) at resolution 5..7 computed locally")]
CategoryParam = Annotated[
    str | None, Query(pattern=CATEGORY_PATTERN, description="Only species of this category")
]
SpeciesParam = Annotated[uuid.UUID | None, Query(description="Only this species")]
LimitParam = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
HeatmapMonthParam = Annotated[
    int | None,
    Query(
        ge=1,
        le=12,
        description=(
            "Only observations made in this month: the UTC month of observed_at "
            "(the heatmap's aggregation key); all months when omitted"
        ),
    ),
]
DiscoverableMonthParam = Annotated[
    int | None,
    Query(
        ge=1,
        le=12,
        description="The season to rank for; defaults to the current month in Europe/Istanbul",
    ),
]
SensitivityParam = Annotated[
    service.HeatmapSensitivity,
    Query(
        description=(
            "all: every cell; sensitive: only cells of location-sensitive species; "
            "non_sensitive: only the others. Never changes the resolution."
        )
    ),
]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _guard(settings: Settings) -> SensitiveLocationGuard:
    return SensitiveLocationGuard(settings.geo)


def _tile_cache(namespace: str) -> service.TileCache:
    return service.TileCache(
        redis_manager.client, key_prefix=redis_manager.key_prefix, namespace=namespace
    )


def _near(value: str) -> tuple[str, PublicPoint]:
    """The validated ``near`` cell (normalised hex) and its centre; 422 ``invalid_cell``."""
    centre = parse_near(value)
    return value.strip().lower(), centre


# --- Presentation ---------------------------------------------------------------------------


def _species_out(brief: species_service.SpeciesBrief) -> ObservationSpeciesOut:
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


def _media_out(photo: service.PublicPhoto | None) -> ObservationMediaOut:
    """Public-bucket URLs only (never presigned: the map is public)."""
    if photo is None:
        return ObservationMediaOut(thumb_url=None, display_url=None)
    return ObservationMediaOut(thumb_url=photo.thumb_url, display_url=photo.display_url)


def _location_out(location: PublicLocation) -> ObservationLocationOut:
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ObservationLocationOut(
        visibility=location.visibility,
        latitude=location.latitude,
        longitude=location.longitude,
        public_altitude_m=location.public_altitude_m,
        cell=cell,
    )


def _user_out(brief: auth_service.UserBrief | None) -> MapUserOut | None:
    if brief is None or not brief.is_active or brief.username is None:
        return None
    return MapUserOut(
        id=brief.id,
        username=brief.username,
        display_name=brief.display_name,
        avatar_url=brief.avatar_url,
    )


# --- Routes ---------------------------------------------------------------------------------


@router.get("/heatmap", response_model=HeatmapOut)
async def get_heatmap(
    request: Request,
    session: SessionDep,
    *,
    bbox: BBoxParam,
    zoom: Annotated[int | None, Query(ge=MIN_ZOOM, le=MAX_ZOOM)] = None,
    # Unbounded on purpose: every unserved resolution is 422 invalid_resolution (the guard).
    resolution: Annotated[int | None, Query()] = None,
    category: CategoryParam = None,
    species_id: SpeciesParam = None,
    month: HeatmapMonthParam = None,
    sensitivity: SensitivityParam = "all",
) -> HeatmapOut:
    """Verified observation counts per H3 cell (cells, centres and counts only)."""
    settings = _settings(request)
    viewport = parse_bbox(bbox)
    guard = _guard(settings)
    if resolution is not None:
        start = guard.check_heatmap_resolution(resolution)
    elif zoom is not None:
        start = guard.heatmap_resolution_for_zoom(zoom)
    else:
        raise service.ZoomOrResolutionRequiredError
    result = await service.heatmap(
        session,
        _tile_cache(service.HEATMAP_CACHE_NAMESPACE),
        service.HeatmapQuery(
            bbox=viewport,
            resolution=start,
            category_code=category,
            species_id=species_id,
            month=month,
            sensitivity=sensitivity,
        ),
        guard=guard,
        settings=settings.map,
    )
    # Validated from plain dicts in one call (pydantic-core): a viewport holds up to
    # map.max_cells_per_query cells, and one model per cell costs several times more.
    return HeatmapOut.model_validate(
        {
            "resolution": result.resolution,
            "cells": [
                {
                    "h3": cell.cell,
                    "count": cell.count,
                    "center": {"latitude": cell.latitude, "longitude": cell.longitude},
                }
                for cell in result.cells
            ],
            "max_count": result.max_count,
        }
    )


@router.get("/observations", response_model=MapObservationsOut)
async def get_map_observations(
    request: Request,
    session: SessionDep,
    *,
    bbox: BBoxParam,
    zoom: Annotated[int, Query(ge=MIN_ZOOM, le=MAX_ZOOM)],
    category: CategoryParam = None,
    species_id: SpeciesParam = None,
) -> MapPointsOut | MapClustersOut:
    """Points of public observations of non-sensitive species, or clusters of them."""
    settings = _settings(request)
    viewport = parse_bbox(bbox)
    result = await service.map_observations(
        session,
        _tile_cache(service.POINTS_CACHE_NAMESPACE),
        service.PointsQuery(
            bbox=viewport, zoom=zoom, category_code=category, species_id=species_id
        ),
        guard=_guard(settings),
        settings=settings.map,
    )
    # Validated from plain dicts in one call (see get_heatmap).
    if result.mode == "clusters":
        return MapClustersOut.model_validate(
            {
                "mode": "clusters",
                "clusters": [
                    {
                        "h3": cluster.cell,
                        "count": cluster.count,
                        "center": {"latitude": cluster.latitude, "longitude": cluster.longitude},
                    }
                    for cluster in result.clusters
                ],
            }
        )
    # One response object per species and per photo state, shared by the points
    # (a viewport holds up to map.points_max points of a few dozen species).
    species_out: dict[uuid.UUID, ObservationSpeciesOut] = {}
    no_photo = _media_out(None)
    points: list[dict[str, object]] = []
    for point in result.points:
        species = species_out.get(point.species.id)
        if species is None:
            species = species_out[point.species.id] = _species_out(point.species)
        points.append(
            {
                "observation_id": point.row.observation_id,
                "species": species,
                "latitude": point.row.latitude,
                "longitude": point.row.longitude,
                "location_visibility": point.row.location_visibility.value,
                "cell": point.row.cell,
                "observed_at": point.row.observed_at,
                "media": no_photo if point.photo is None else _media_out(point.photo),
            }
        )
    return MapPointsOut.model_validate({"mode": "points", "points": points})


@router.get("/discoverable", response_model=DiscoverableOut)
async def get_discoverable(
    request: Request,
    session: SessionDep,
    near: NearParam,
    month: DiscoverableMonthParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> DiscoverableOut:
    """Species likely to be found around ``near`` this season, best first."""
    settings = _settings(request)
    near_cell, _ = _near(near)
    result = await service.discoverable(
        session,
        near_cell=near_cell,
        month=month if month is not None else service.current_month(),
        limit=limit,
        guard=_guard(settings),
        settings=settings.map,
    )
    return DiscoverableOut(
        month=result.month,
        items=[
            DiscoverableSpeciesOut(
                species=_species_out(item.species),
                score=item.score,
                nearby_observations=item.nearby_observations,
                in_habitat=item.in_habitat,
            )
            for item in result.items
        ],
    )


@router.get("/recent", response_model=RecentObservationsOut)
async def get_recent(
    request: Request,
    session: SessionDep,
    principal: OptionalPrincipal,
    near: NearParam,
    limit: LimitParam = DEFAULT_LIMIT,
) -> RecentObservationsOut:
    """Recently verified public observations of non-sensitive species near ``near``."""
    settings = _settings(request)
    near_cell, centre = _near(near)
    cache = JsonCache(
        redis_manager.client,
        key_prefix=redis_manager.key_prefix,
        namespace=service.RECENT_CACHE_NAMESPACE,
    )
    items = await service.recent_nearby(
        session,
        cache,
        near_cell=near_cell,
        centre=centre,
        limit=limit,
        viewer_id=principal.user_id if principal is not None else None,
        guard=_guard(settings),
        settings=settings.map,
        security=settings.security,
    )
    return RecentObservationsOut(
        items=[
            RecentObservationOut(
                observation_id=item.card.observation_id,
                user=_user_out(item.user),
                species=_species_out(item.species),
                category_code=item.card.category_code,
                observed_at=item.card.observed_at,
                verified_at=item.card.verified_at,
                location=_location_out(item.card.location),
                media=_media_out(item.photo),
            )
            for item in items
        ]
    )
