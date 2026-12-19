"""Map additions (contract 16.3): the heatmap sensitivity filter, the point
visibility and cell, and the split map and feed read limits."""

from __future__ import annotations

from typing import Any

import h3
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.core.geo import MAX_SENSITIVE_H3_RESOLUTION
from app.modules.map.consumers import MapDeps
from app.modules.map.service import HEATMAP_CACHE_NAMESPACE
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.api4.helpers import API, AccountFactory
from tests.integration.map.helpers import (
    MANISA_BBOX,
    SPIL_BBOX,
    map_cache_keys,
    verified_observation,
    with_map_settings,
)
from tests.privacy import assert_no_raw_location


async def _heatmap(client: httpx.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{API}/map/heatmap", params={"bbox": MANISA_BBOX, **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _mixed_heatmap(session: AsyncSession, map_deps: MapDeps, account: AccountFactory) -> None:
    """Two observations of a common species and one of a location-sensitive one."""
    observer = await account()
    common = await create_species(session)
    anemone = await create_anemone_coronaria(session)
    for _ in range(2):
        await verified_observation(session, map_deps, user_id=observer.id, species_id=common.id)
    await verified_observation(
        session, map_deps, user_id=observer.id, species_id=anemone.id, is_location_sensitive=True
    )


async def test_the_sensitivity_filter_selects_the_cells_of_sensitive_species(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    account: AccountFactory,
    api_settings: Settings,
) -> None:
    await _mixed_heatmap(session, map_deps, account)

    async def total(**params: Any) -> int:
        body = await _heatmap(client, resolution=5, **params)
        return sum(cell["count"] for cell in body["cells"])

    assert await total() == 3
    assert await total(sensitivity="all") == 3
    assert await total(sensitivity="sensitive") == 1
    assert await total(sensitivity="non_sensitive") == 2

    keys = await map_cache_keys(api_settings, HEATMAP_CACHE_NAMESPACE)
    suffixes = {key.rsplit(":", 1)[1] for key in keys}
    assert suffixes == {"all", "sensitive", "non_sensitive"}
    tiles = {key.rsplit(":", 1)[0] for key in keys}
    assert len(keys) == len(tiles) * len(suffixes)

    rejected = await client.get(
        f"{API}/map/heatmap", params={"bbox": MANISA_BBOX, "zoom": 8, "sensitivity": "exact"}
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "request_validation_failed"


@pytest.mark.parametrize("sensitivity", ["all", "sensitive", "non_sensitive"])
async def test_no_filter_serves_cells_finer_than_the_sensitive_resolution(
    client: httpx.AsyncClient,
    *,
    session: AsyncSession,
    map_deps: MapDeps,
    account: AccountFactory,
    api_settings: Settings,
    sensitivity: str,
) -> None:
    await _mixed_heatmap(session, map_deps, account)
    ceiling = min(api_settings.geo.sensitive_h3_resolution, MAX_SENSITIVE_H3_RESOLUTION)

    body = await _heatmap(client, zoom=22, sensitivity=sensitivity)
    assert body["resolution"] <= ceiling
    assert body["cells"]
    for cell in body["cells"]:
        assert h3.get_resolution(cell["h3"]) <= ceiling
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )

    finer = await client.get(
        f"{API}/map/heatmap",
        params={"bbox": MANISA_BBOX, "resolution": ceiling + 1, "sensitivity": sensitivity},
    )
    assert finer.status_code == 422
    assert finer.json()["code"] == "invalid_resolution"


async def test_points_carry_their_location_visibility_and_cell(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    account: AccountFactory,
) -> None:
    observer = await account()
    species = await create_species(session)
    exact = await verified_observation(
        session,
        map_deps,
        user_id=observer.id,
        species_id=species.id,
        requested=LocationVisibility.EXACT,
    )
    generalized = await verified_observation(
        session,
        map_deps,
        user_id=observer.id,
        species_id=species.id,
        requested=LocationVisibility.GENERALIZED,
    )

    response = await client.get(f"{API}/map/observations", params={"bbox": SPIL_BBOX, "zoom": 18})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "points"
    points = {point["observation_id"]: point for point in body["points"]}
    assert set(points) == {str(exact.id), str(generalized.id)}

    exact_point = points[str(exact.id)]
    assert exact_point["location_visibility"] == "exact"
    assert exact_point["cell"] is None
    assert exact_point["species"]["is_location_sensitive"] is False

    general = points[str(generalized.id)]
    assert general["location_visibility"] == "generalized"
    assert general["cell"] == h3.int_to_str(generalized.generalized_grid_id)
    assert (general["latitude"], general["longitude"]) == pytest.approx(
        h3.cell_to_latlng(general["cell"])
    )
    assert_no_raw_location(
        general, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


def _assert_limited(response: httpx.Response, window_seconds: int) -> None:
    assert response.status_code == 429, response.text
    assert response.json()["code"] == "rate_limited"
    assert 1 <= int(response.headers["retry-after"]) <= window_seconds


async def test_map_and_feed_reads_have_separate_limits(
    app: FastAPI, client: httpx.AsyncClient, account: AccountFactory
) -> None:
    reader = await account()
    settings: Settings = app.state.settings
    settings = with_map_settings(settings, requests_per_window=2)
    app.state.settings = settings.model_copy(
        update={"feed": settings.feed.model_copy(update={"requests_per_window": 3})}
    )
    heatmap = {"bbox": MANISA_BBOX, "zoom": 8}

    for _ in range(2):
        assert (await client.get(f"{API}/map/heatmap", params=heatmap)).status_code == 200
    _assert_limited(
        await client.get(f"{API}/map/heatmap", params=heatmap), settings.map.window_seconds
    )
    # The species observation list shares the map budget.
    _assert_limited(
        await client.get(f"{API}/species/{reader.id}/observations"), settings.map.window_seconds
    )

    for _ in range(3):
        assert (await client.get(f"{API}/feed/explore")).status_code == 200
    _assert_limited(await client.get(f"{API}/feed/explore"), settings.feed.window_seconds)

    # An authenticated caller is counted under its own identifier, in both windows.
    assert (
        await client.get(f"{API}/map/heatmap", params=heatmap, headers=reader.headers)
    ).status_code == 200
    assert (await client.get(f"{API}/feed/explore", headers=reader.headers)).status_code == 200
