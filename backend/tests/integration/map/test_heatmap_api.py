"""``GET /api/v1/map/heatmap``: guarded resolutions, filters, viewport limits and tile caching."""

from __future__ import annotations

from datetime import UTC, datetime

import h3
import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.modules.map.consumers import MapDeps
from app.modules.map.service import HEATMAP_CACHE_NAMESPACE
from tests.factories.auth import create_user
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.map.helpers import (
    MANISA_BBOX,
    MAP_API,
    clear_map_caches,
    map_cache_keys,
    verified_observation,
    with_map_settings,
)
from tests.privacy import assert_no_raw_location


def _parent(cell: int, resolution: int) -> str:
    return str(h3.cell_to_parent(h3.int_to_str(cell), resolution))


async def _heatmap(client: httpx.AsyncClient, **params: object) -> httpx.Response:
    return await client.get(f"{MAP_API}/heatmap", params={"bbox": MANISA_BBOX, **params})


async def test_a_sensitive_species_is_served_only_at_coarse_resolutions(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    anemone = await create_anemone_coronaria(session)
    observation = await verified_observation(
        session, map_deps, user_id=user.id, species_id=anemone.id, is_location_sensitive=True
    )

    for resolution in (4, 5, 6):
        response = await _heatmap(client, resolution=resolution)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["resolution"] == resolution
        expected = _parent(observation.generalized_grid_id, resolution)
        (cell,) = body["cells"]
        assert cell["h3"] == expected
        assert cell["count"] == 1
        latitude, longitude = h3.cell_to_latlng(expected)
        assert cell["center"] == pytest.approx({"latitude": latitude, "longitude": longitude})
        assert body["max_count"] == 1
        assert_no_raw_location(
            body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
        )

    finer = await _heatmap(client, resolution=7)
    assert finer.status_code == 422
    assert finer.json()["code"] == "invalid_resolution"
    zoomed = await _heatmap(client, zoom=18)
    assert zoomed.json()["resolution"] == 6


async def test_zoom_levels_map_to_resolutions(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    for zoom, resolution in ((3, 4), (6, 4), (7, 5), (8, 5), (9, 6), (22, 6)):
        response = await _heatmap(client, zoom=zoom)
        assert response.status_code == 200, response.text
        assert response.json() == {"resolution": resolution, "cells": [], "max_count": 0}


async def test_filters_select_category_species_and_month(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    tree = await create_species(session, category_code="tree")
    rock = await create_species(session, category_code="rock")
    await verified_observation(session, map_deps, user_id=user.id, species_id=tree.id)
    await verified_observation(session, map_deps, user_id=user.id, species_id=tree.id)
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=rock.id,
        observed_at=datetime(2026, 5, 2, 7, 0, tzinfo=UTC),
    )

    async def total(**params: object) -> int:
        response = await _heatmap(client, resolution=5, **params)
        assert response.status_code == 200, response.text
        return sum(cell["count"] for cell in response.json()["cells"])

    assert await total() == 3
    assert await total(category="tree") == 2
    assert await total(category="rock") == 1
    assert await total(species_id=str(rock.id)) == 1
    assert await total(month=4) == 2
    assert await total(month=5) == 1
    assert await total(month=5, category="tree") == 0
    assert await total(category="insect") == 0


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"bbox": "1,2,3", "zoom": 5}, "invalid_bbox"),
        ({"bbox": "28,38,27,39", "zoom": 5}, "invalid_bbox"),
        ({"bbox": "-170,-10,170,10", "zoom": 5}, "invalid_bbox"),
        ({"bbox": "27,38,nan,39", "zoom": 5}, "invalid_bbox"),
        ({"bbox": "-179.99,-85,0,85", "zoom": 20}, "bbox_too_large"),
        ({"bbox": "-179.99,-85,0,85", "resolution": 4}, "bbox_too_large"),
        ({"bbox": MANISA_BBOX}, "zoom_or_resolution_required"),
        ({"bbox": MANISA_BBOX, "resolution": 3}, "invalid_resolution"),
        # Out-of-range values are unserved resolutions too, not a generic validation error.
        ({"bbox": MANISA_BBOX, "resolution": 16}, "invalid_resolution"),
        ({"bbox": MANISA_BBOX, "resolution": -1}, "invalid_resolution"),
        # An over-long viewport is a malformed viewport.
        ({"bbox": "27.2," * 50 + "38.4", "zoom": 5}, "invalid_bbox"),
        ({"bbox": MANISA_BBOX, "zoom": 23}, "request_validation_failed"),
        ({"zoom": 5}, "request_validation_failed"),
        ({"bbox": MANISA_BBOX, "zoom": 5, "category": "Not A Code"}, "request_validation_failed"),
        ({"bbox": MANISA_BBOX, "zoom": 5, "month": 13}, "request_validation_failed"),
    ],
)
async def test_invalid_requests_are_422(
    client: httpx.AsyncClient, params: dict[str, object], code: str
) -> None:
    response = await client.get(f"{MAP_API}/heatmap", params=params)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


async def test_large_viewports_are_served_at_a_coarser_resolution(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    observation = await verified_observation(
        session, map_deps, user_id=user.id, species_id=species.id
    )

    response = await client.get(f"{MAP_API}/heatmap", params={"bbox": "24,35,34,43", "zoom": 12})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["resolution"] == 5
    assert body["cells"] == [
        {
            "h3": _parent(observation.generalized_grid_id, 5),
            "count": 1,
            "center": pytest.approx(
                dict(
                    zip(
                        ("latitude", "longitude"),
                        h3.cell_to_latlng(_parent(observation.generalized_grid_id, 5)),
                        strict=True,
                    )
                )
            ),
        }
    ]


async def test_heatmap_tiles_are_cached(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    await verified_observation(session, map_deps, user_id=user.id, species_id=species.id)
    first = await _heatmap(client, resolution=6)
    keys = await map_cache_keys(api_settings, HEATMAP_CACHE_NAMESPACE)
    assert keys
    redis = Redis.from_url(api_settings.redis.url)
    try:
        ttl = await redis.pttl(keys[0])
    finally:
        await redis.aclose()
    assert 0 < ttl <= api_settings.map.heatmap_cache_seconds * 1000

    # A new count is not visible while the tiles are cached, also through
    # another viewport covering the same tiles.
    await verified_observation(session, map_deps, user_id=user.id, species_id=species.id)
    cached = await _heatmap(client, resolution=6)
    shifted = await client.get(
        f"{MAP_API}/heatmap", params={"bbox": "27.25,38.42,27.85,38.88", "resolution": 6}
    )

    assert cached.json() == first.json()
    assert [cell["count"] for cell in shifted.json()["cells"]] == [1]

    await clear_map_caches(api_settings)
    fresh = await _heatmap(client, resolution=6)
    assert [cell["count"] for cell in fresh.json()["cells"]] == [2]


async def test_the_cell_limit_follows_the_settings(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.state.settings = with_map_settings(app.state.settings, max_cells_per_query=100)

    small = await _heatmap(client, resolution=6)
    large = await client.get(f"{MAP_API}/heatmap", params={"bbox": "26,37,30,41", "zoom": 9})

    assert small.json()["resolution"] == 6
    assert large.status_code == 200
    assert large.json()["resolution"] == 4
