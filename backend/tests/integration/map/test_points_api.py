"""``GET /api/v1/map/observations``: only public points of non-sensitive species,
clusters for crowded viewports, and per-tile caching."""

from __future__ import annotations

import h3
import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.modules.map.consumers import MapDeps
from app.modules.map.service import POINTS_CACHE_NAMESPACE
from app.modules.observations.enums import ObservationStatus
from app.modules.species.models import Species
from tests.factories.auth import create_user
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.map.helpers import (
    MANISA_BBOX,
    MAP_API,
    SPIL_BBOX,
    clear_map_caches,
    map_cache_keys,
    verified_observation,
    with_map_settings,
)
from tests.privacy import assert_no_raw_location


async def _points(client: httpx.AsyncClient, **params: object) -> httpx.Response:
    return await client.get(f"{MAP_API}/observations", params=params)


async def test_only_public_verified_observations_of_non_sensitive_species_are_points(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    common = await create_species(session, common_name_tr="Çam")
    anemone = await create_anemone_coronaria(session)
    shown = await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=common.id,
        requested=LocationVisibility.GENERALIZED,
    )
    for overrides in (
        {"species_id": anemone.id, "is_location_sensitive": True},
        {"visibility": ContentVisibility.FOLLOWERS},
        {"visibility": ContentVisibility.PRIVATE},
        {"requested": LocationVisibility.HIDDEN},
        {"deleted": True},
        {"status": ObservationStatus.PENDING},
        {"status": ObservationStatus.REJECTED},
    ):
        values: dict[str, object] = {"species_id": common.id, **overrides}
        await verified_observation(session, map_deps, user_id=user.id, **values)  # type: ignore[arg-type]

    for zoom in (8, 14, 18):
        response = await _points(client, bbox=MANISA_BBOX, zoom=zoom)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "points"
        (point,) = body["points"]
        assert point["observation_id"] == str(shown.id)
        assert point["species"]["id"] == str(common.id)
        assert point["species"]["common_name_tr"] == "Çam"
        centre = h3.cell_to_latlng(h3.int_to_str(shown.generalized_grid_id))
        assert (point["latitude"], point["longitude"]) == pytest.approx(centre)
        assert point["media"] == {"thumb_url": None, "display_url": None}
        assert_no_raw_location(
            body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
        )


async def test_crowded_viewports_return_clusters(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    app.state.settings = with_map_settings(app.state.settings, points_max=2, points_scan_max=50)
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    anemone = await create_anemone_coronaria(session)
    offsets = [(0.0, 0.0), (0.0, 0.0), (0.05, 0.07), (0.11, -0.09), (-0.08, 0.12)]
    for d_lat, d_lon in offsets:
        await verified_observation(
            session,
            map_deps,
            user_id=user.id,
            species_id=species.id,
            latitude=SPIL_LATITUDE + d_lat,
            longitude=SPIL_LONGITUDE + d_lon,
        )
    await verified_observation(
        session, map_deps, user_id=user.id, species_id=anemone.id, is_location_sensitive=True
    )

    clusters = await _points(client, bbox=MANISA_BBOX, zoom=9)
    zoomed_in = await _points(client, bbox=MANISA_BBOX, zoom=13)

    body = clusters.json()
    assert body["mode"] == "clusters"
    assert sum(cluster["count"] for cluster in body["clusters"]) == len(offsets)
    for cluster in body["clusters"]:
        assert h3.get_resolution(cluster["h3"]) == 6
        assert set(cluster) == {"h3", "count", "center"}
    assert body["clusters"][0]["count"] == 2
    points = zoomed_in.json()
    assert points["mode"] == "points"
    assert len(points["points"]) == 2


async def test_point_tiles_are_cached(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    first = await verified_observation(session, map_deps, user_id=user.id, species_id=species.id)
    before = await _points(client, bbox=SPIL_BBOX, zoom=12)
    assert await map_cache_keys(api_settings, POINTS_CACHE_NAMESPACE)

    await verified_observation(
        session, map_deps, user_id=user.id, species_id=species.id, latitude=SPIL_LATITUDE + 0.01
    )
    cached = await _points(client, bbox=SPIL_BBOX, zoom=12)
    await clear_map_caches(api_settings)
    fresh = await _points(client, bbox=SPIL_BBOX, zoom=12)

    assert [point["observation_id"] for point in before.json()["points"]] == [str(first.id)]
    assert cached.json() == before.json()
    assert len(fresh.json()["points"]) == 2


async def test_a_species_that_became_sensitive_disappears_from_the_points(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    await verified_observation(session, map_deps, user_id=user.id, species_id=species.id)
    assert len((await _points(client, bbox=SPIL_BBOX, zoom=14)).json()["points"]) == 1

    # Protected now: the cached tile still holds the row, the guard drops it.
    await session.execute(
        sa.update(Species).where(Species.id == species.id).values(is_protected=True)
    )
    await session.commit()

    points = await _points(client, bbox=SPIL_BBOX, zoom=14)
    clusters = await _points(client, bbox=SPIL_BBOX, zoom=4)

    assert points.json() == {"mode": "points", "points": []}
    assert clusters.json() == {"mode": "points", "points": []}


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"bbox": "nonsense", "zoom": 10}, "invalid_bbox"),
        ({"bbox": "27,85.5,28,86", "zoom": 10}, "invalid_bbox"),
        ({"bbox": " " * 200 + SPIL_BBOX, "zoom": 10}, "invalid_bbox"),
        ({"bbox": SPIL_BBOX}, "request_validation_failed"),
        ({"bbox": SPIL_BBOX, "zoom": -1}, "request_validation_failed"),
        ({"bbox": SPIL_BBOX, "zoom": 10, "species_id": "x"}, "request_validation_failed"),
    ],
)
async def test_invalid_requests_are_422(
    client: httpx.AsyncClient, params: dict[str, object], code: str
) -> None:
    response = await _points(client, **params)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


async def test_filters_select_category_and_species(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    tree = await create_species(session, category_code="tree")
    rock = await create_species(session, category_code="rock")
    tree_point = await verified_observation(session, map_deps, user_id=user.id, species_id=tree.id)
    rock_point = await verified_observation(
        session, map_deps, user_id=user.id, species_id=rock.id, latitude=SPIL_LATITUDE + 0.01
    )

    async def ids(**params: object) -> set[str]:
        response = await _points(client, bbox=SPIL_BBOX, zoom=12, **params)
        return {point["observation_id"] for point in response.json()["points"]}

    assert await ids() == {str(tree_point.id), str(rock_point.id)}
    assert await ids(category="tree") == {str(tree_point.id)}
    assert await ids(species_id=str(rock.id)) == {str(rock_point.id)}
    assert await ids(category="insect") == set()
