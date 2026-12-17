"""``GET /api/v1/map/discoverable``: nearby counts, the habitat bonus, and the habitat
privacy of sensitive species."""

from __future__ import annotations

from datetime import UTC, datetime

import h3
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings
from app.core.enums import ContentVisibility
from app.modules.map.consumers import MapDeps
from app.modules.map.service import current_month
from tests.factories.auth import create_user
from tests.factories.species import MANISA_HABITAT_WKT, create_anemone_coronaria, create_species
from tests.integration.map.helpers import MAP_API, near_cell, verified_observation

NEAR = near_cell()
ANCESTOR = h3.cell_to_parent(NEAR, 5)


def _box(latitude: float, longitude: float, half: float) -> str:
    west, east = longitude - half, longitude + half
    south, north = latitude - half, latitude + half
    return (
        f"MULTIPOLYGON((({west} {south}, {east} {south}, {east} {north}, "
        f"{west} {north}, {west} {south})))"
    )


ANCESTOR_BOX = _box(*h3.cell_to_latlng(ANCESTOR), 0.01)
NEAR_ONLY_BOX = _box(*h3.cell_to_latlng(NEAR), 0.005)


async def _discoverable(client: httpx.AsyncClient, **params: object) -> httpx.Response:
    return await client.get(f"{MAP_API}/discoverable", params={"near": NEAR, **params})


async def test_species_are_ranked_by_nearby_counts_and_habitat(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    # The ancestor's centre is far from the near cell's: the habitat test uses it.
    near_lat, near_lon = h3.cell_to_latlng(NEAR)
    ancestor_lat, ancestor_lon = h3.cell_to_latlng(ANCESTOR)
    assert abs(near_lat - ancestor_lat) + abs(near_lon - ancestor_lon) > 0.05
    user = await create_user(session, settings=fast_security)
    seen = await create_species(session, scientific_name="Zelkova seen")
    in_habitat = await create_species(
        session,
        scientific_name="Quercus habitat",
        habitat_wkt=ANCESTOR_BOX,
        active_months=[3, 4, 5],
        rarity_score=0.5,
    )
    anemone = await create_anemone_coronaria(session)
    march = await create_species(session, scientific_name="Crocus march")
    hidden_endemic = await create_species(
        session, scientific_name="Tulipa endemica", is_endemic=True, habitat_wkt=MANISA_HABITAT_WKT
    )
    july = await create_species(session, scientific_name="Lilium july")
    near_only = await create_species(
        session, scientific_name="Iris nearonly", habitat_wkt=NEAR_ONLY_BOX
    )
    out_of_season = await create_species(
        session, scientific_name="Colchicum august", habitat_wkt=ANCESTOR_BOX, active_months=[8]
    )
    retired = await create_species(session, scientific_name="Retired species", is_active=False)
    followers_only = await create_species(session, scientific_name="Silene followers")
    for _ in range(3):
        await verified_observation(session, map_deps, user_id=user.id, species_id=seen.id)
    for _ in range(2):
        await verified_observation(
            session, map_deps, user_id=user.id, species_id=anemone.id, is_location_sensitive=True
        )
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=march.id,
        observed_at=datetime(2026, 3, 20, 9, 0, tzinfo=UTC),
    )
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=july.id,
        observed_at=datetime(2026, 7, 20, 9, 0, tzinfo=UTC),
    )
    await verified_observation(session, map_deps, user_id=user.id, species_id=retired.id)
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=followers_only.id,
        visibility=ContentVisibility.FOLLOWERS,
    )

    response = await _discoverable(client, month=4)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["month"] == 4
    ranked = [
        (item["species"]["id"], item["score"], item["nearby_observations"], item["in_habitat"])
        for item in body["items"]
    ]
    assert ranked == [
        # Tie at 3: the rarer species first.
        (str(in_habitat.id), 3.0, 0, True),
        (str(seen.id), 3.0, 3, False),
        # Sensitive: counts only, never a habitat flag or bonus.
        (str(anemone.id), 2.0, 2, None),
        (str(march.id), 1.0, 1, False),
    ]
    returned = {item["species"]["id"] for item in body["items"]}
    for absent in (hidden_endemic, july, near_only, out_of_season, retired, followers_only):
        assert str(absent.id) not in returned

    limited = await _discoverable(client, month=4, limit=2)
    assert [item["species"]["id"] for item in limited.json()["items"]] == [
        str(in_habitat.id),
        str(seen.id),
    ]


async def test_a_sensitive_species_without_observations_is_never_revealed(
    client: httpx.AsyncClient,
    session: AsyncSession,
    fast_security: SecuritySettings,
) -> None:
    # Its polygon covers the near cell and its centre, and it is in season.
    endemic = await create_anemone_coronaria(session, habitat_wkt=MANISA_HABITAT_WKT)
    common = await create_species(session, habitat_wkt=MANISA_HABITAT_WKT)

    response = await _discoverable(client, month=4)

    items = response.json()["items"]
    assert [item["species"]["id"] for item in items] == [str(common.id)]
    assert items[0] == {
        "species": items[0]["species"],
        "score": 1.0,
        "nearby_observations": 0,
        "in_habitat": True,
    }
    assert str(endemic.id) not in response.text


async def test_the_month_window_wraps_around_the_year(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    december = await create_species(session)
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=december.id,
        observed_at=datetime(2025, 12, 28, 9, 0, tzinfo=UTC),
    )

    january = await _discoverable(client, month=1)
    march = await _discoverable(client, month=3)

    assert [item["species"]["id"] for item in january.json()["items"]] == [str(december.id)]
    assert march.json()["items"] == []


async def test_the_month_defaults_to_the_current_month_in_istanbul(
    client: httpx.AsyncClient,
) -> None:
    response = await _discoverable(client)

    assert response.status_code == 200
    assert response.json() == {"month": current_month(), "items": []}


@pytest.mark.parametrize(
    "near",
    [
        "not-a-cell",
        h3.latlng_to_cell(38.61, 27.45, 4),
        h3.latlng_to_cell(38.61, 27.45, 8),
        "8f3f646e5ffffff0",
        f" {h3.latlng_to_cell(38.61, 27.45, 7)} ",
        "x" * 17,
    ],
)
async def test_near_must_be_a_res_5_to_7_cell(client: httpx.AsyncClient, near: str) -> None:
    response = await client.get(f"{MAP_API}/discoverable", params={"near": near})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_cell"


async def test_every_near_resolution_uses_the_same_res5_ancestor(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    user = await create_user(session, settings=fast_security)
    species = await create_species(session)
    await verified_observation(session, map_deps, user_id=user.id, species_id=species.id)

    bodies = [
        (await client.get(f"{MAP_API}/discoverable", params={"near": near, "month": 4})).json()
        for near in (ANCESTOR, h3.cell_to_parent(NEAR, 6), NEAR, NEAR.upper())
    ]

    assert all(body == bodies[0] for body in bodies)
    assert [item["species"]["id"] for item in bodies[0]["items"]] == [str(species.id)]
