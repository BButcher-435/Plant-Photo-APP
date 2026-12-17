"""``GET /api/v1/map/recent``: recent public observations of non-sensitive species near
``near``, user objects per viewer, and the per-``near`` cache."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import h3
import httpx
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.modules.auth.enums import UserStatus
from app.modules.map.consumers import MapDeps
from app.modules.map.service import RECENT_CACHE_NAMESPACE
from app.modules.observations.models import Observation
from tests.factories.auth import auth_headers, create_user
from tests.factories.observations import ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE, SPIL_LATITUDE
from tests.factories.social import block
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.map.helpers import (
    MAP_API,
    clear_map_caches,
    map_cache_keys,
    near_cell,
    verified_observation,
)

NEAR = near_cell()


async def _recent(
    client: httpx.AsyncClient, headers: dict[str, str] | None = None, **params: object
) -> httpx.Response:
    return await client.get(
        f"{MAP_API}/recent", params={"near": NEAR, **params}, headers=headers or {}
    )


async def _set_verified_at(session: AsyncSession, observation: Observation, when: datetime) -> None:
    await session.execute(
        sa.update(Observation).where(Observation.id == observation.id).values(verified_at=when)
    )
    await session.commit()


async def test_recent_public_observations_of_non_sensitive_species_are_listed(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    owner = await create_user(session, settings=fast_security, display_name="Ayşe")
    species = await create_species(session, category_code="tree")
    anemone = await create_anemone_coronaria(session)
    now = datetime.now(UTC)
    older = await verified_observation(
        session,
        map_deps,
        user_id=owner.id,
        species_id=species.id,
        requested=LocationVisibility.GENERALIZED,
    )
    newer = await verified_observation(
        session,
        map_deps,
        user_id=owner.id,
        species_id=species.id,
        requested=LocationVisibility.GENERALIZED,
        latitude=SPIL_LATITUDE + 0.03,
    )
    await _set_verified_at(session, older, now - timedelta(days=2))
    await _set_verified_at(session, newer, now - timedelta(hours=1))
    excluded = [
        await verified_observation(
            session, map_deps, user_id=owner.id, species_id=anemone.id, is_location_sensitive=True
        ),
        await verified_observation(
            session,
            map_deps,
            user_id=owner.id,
            species_id=species.id,
            latitude=ISTANBUL_LATITUDE,
            longitude=ISTANBUL_LONGITUDE,
        ),
        await verified_observation(
            session,
            map_deps,
            user_id=owner.id,
            species_id=species.id,
            visibility=ContentVisibility.FOLLOWERS,
        ),
        await verified_observation(
            session, map_deps, user_id=owner.id, species_id=species.id, deleted=True
        ),
        await verified_observation(
            session,
            map_deps,
            user_id=owner.id,
            species_id=species.id,
            requested=LocationVisibility.HIDDEN,
        ),
    ]
    stale = await verified_observation(session, map_deps, user_id=owner.id, species_id=species.id)
    await _set_verified_at(session, stale, now - timedelta(days=40))
    excluded.append(stale)

    response = await _recent(client)

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["observation_id"] for item in items] == [str(newer.id), str(older.id)]
    first = items[0]
    assert first["user"] == {
        "id": str(owner.id),
        "username": first["user"]["username"],
        "display_name": "Ayşe",
        "avatar_url": None,
    }
    assert first["species"]["id"] == str(species.id)
    assert first["category_code"] == "tree"
    cell = h3.int_to_str(newer.generalized_grid_id)
    latitude, longitude = h3.cell_to_latlng(cell)
    assert first["location"] == {
        "visibility": "generalized",
        "latitude": pytest.approx(latitude),
        "longitude": pytest.approx(longitude),
        "public_altitude_m": None,
        "cell": {"h3": cell, "resolution": 7},
    }
    assert first["media"] == {"thumb_url": None, "display_url": None}
    assert first["verified_at"] is not None
    for observation in excluded:
        assert str(observation.id) not in response.text


async def test_user_objects_respect_blocks_and_account_status_per_viewer(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    owner = await create_user(session, settings=fast_security)
    banned = await create_user(session, settings=fast_security, status=UserStatus.BANNED)
    viewer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    mine = await verified_observation(session, map_deps, user_id=owner.id, species_id=species.id)
    theirs = await verified_observation(
        session, map_deps, user_id=banned.id, species_id=species.id, latitude=SPIL_LATITUDE + 0.02
    )

    anonymous = await _recent(client)
    await block(session, viewer.id, owner.id)
    blocked = await _recent(client, auth_headers(api_settings, viewer))

    users = {item["observation_id"]: item["user"] for item in anonymous.json()["items"]}
    assert users[str(mine.id)]["id"] == str(owner.id)
    assert users[str(theirs.id)] is None
    # The same cached cards, but the viewer is in a block relation with the owner.
    users = {item["observation_id"]: item["user"] for item in blocked.json()["items"]}
    assert users == {str(mine.id): None, str(theirs.id): None}


async def test_recent_cards_are_cached_per_near_cell_and_limit(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    owner = await create_user(session, settings=fast_security)
    species = await create_species(session)
    first = await verified_observation(session, map_deps, user_id=owner.id, species_id=species.id)
    before = await _recent(client)
    keys = await map_cache_keys(api_settings, RECENT_CACHE_NAMESPACE)
    assert len(keys) == 1
    assert NEAR not in keys[0]

    second = await verified_observation(
        session, map_deps, user_id=owner.id, species_id=species.id, latitude=SPIL_LATITUDE + 0.02
    )
    cached = await _recent(client)
    other_limit = await _recent(client, limit=5)
    await clear_map_caches(api_settings)
    fresh = await _recent(client)

    assert [item["observation_id"] for item in before.json()["items"]] == [str(first.id)]
    assert cached.json() == before.json()
    assert {item["observation_id"] for item in other_limit.json()["items"]} == {
        str(first.id),
        str(second.id),
    }
    assert len(fresh.json()["items"]) == 2


async def test_a_species_that_became_sensitive_disappears_from_recent(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
) -> None:
    owner = await create_user(session, settings=fast_security)
    species = await create_species(session)
    await verified_observation(session, map_deps, user_id=owner.id, species_id=species.id)
    assert len((await _recent(client)).json()["items"]) == 1

    await session.execute(
        sa.text("UPDATE species_encyclopedia SET is_endemic = true WHERE id = :id"),
        {"id": species.id},
    )
    await session.commit()

    assert (await _recent(client)).json() == {"items": []}


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"near": "zz"}, "invalid_cell"),
        ({"near": h3.latlng_to_cell(38.61, 27.45, 3)}, "invalid_cell"),
        ({"near": h3.latlng_to_cell(38.61, 27.45, 9)}, "invalid_cell"),
        # Over-long values (padding included) are not cells either.
        ({"near": f" {NEAR} "}, "invalid_cell"),
        ({"near": "x" * 17}, "invalid_cell"),
        ({}, "request_validation_failed"),
        ({"near": NEAR, "limit": 0}, "request_validation_failed"),
        ({"near": NEAR, "limit": 101}, "request_validation_failed"),
    ],
)
async def test_invalid_requests_are_422(
    client: httpx.AsyncClient, params: dict[str, object], code: str
) -> None:
    response = await client.get(f"{MAP_API}/recent", params=params)

    assert response.status_code == 422
    assert response.json()["code"] == code


async def test_a_malformed_cache_entry_is_replaced(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    owner = await create_user(session, settings=fast_security)
    species = await create_species(session)
    observation = await verified_observation(
        session, map_deps, user_id=owner.id, species_id=species.id
    )
    await _recent(client)
    (key,) = await map_cache_keys(api_settings, RECENT_CACHE_NAMESPACE)
    redis = Redis.from_url(api_settings.redis.url)
    try:
        await redis.set(key, b'[{"id": "only an id"}]', px=60_000)
        response = await _recent(client)
        repaired = await redis.get(key)
    finally:
        await redis.aclose()

    assert [item["observation_id"] for item in response.json()["items"]] == [str(observation.id)]
    assert repaired is not None and str(observation.id).encode() in repaired
