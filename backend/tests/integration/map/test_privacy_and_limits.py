"""Every map endpoint: the shared public read limit (per user, per client network) and a
privacy sweep over the responses and everything the map wrote to Redis."""

from __future__ import annotations

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings
from app.core.enums import LocationVisibility
from app.modules.map.consumers import MapDeps
from tests.factories.auth import auth_headers, create_user
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.map.helpers import (
    MANISA_BBOX,
    MAP_API,
    SPIL_BBOX,
    near_cell,
    verified_observation,
    with_map_settings,
)
from tests.privacy import RawPoint, assert_no_raw_location, assert_no_raw_location_in_redis

NEAR = near_cell()
REQUESTS = (
    ("heatmap", {"bbox": MANISA_BBOX, "zoom": 8}),
    ("observations", {"bbox": SPIL_BBOX, "zoom": 12}),
    ("discoverable", {"near": NEAR, "month": 4}),
    ("recent", {"near": NEAR}),
)


async def _get(
    client: httpx.AsyncClient, index: int, headers: dict[str, str] | None = None
) -> httpx.Response:
    path, params = REQUESTS[index % len(REQUESTS)]
    return await client.get(f"{MAP_API}/{path}", params=params, headers=headers or {})


async def test_anonymous_clients_share_one_limit_across_the_map_endpoints(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.state.settings = with_map_settings(app.state.settings, requests_per_window=4)

    allowed = [await _get(client, index) for index in range(4)]
    refused = await _get(client, 4)
    transport = httpx.ASGITransport(app=app, client=("10.20.30.40", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
        elsewhere = await _get(other, 0)

    assert [response.status_code for response in allowed] == [200] * 4
    assert refused.status_code == 429
    assert refused.json()["code"] == "rate_limited"
    assert int(refused.headers["Retry-After"]) >= 1
    assert elsewhere.status_code == 200


async def test_authenticated_callers_have_a_budget_of_their_own(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    app.state.settings = with_map_settings(app.state.settings, requests_per_window=2)
    first = await create_user(session, settings=fast_security)
    second = await create_user(session, settings=fast_security)
    first_headers = auth_headers(api_settings, first)

    statuses = [(await _get(client, index, first_headers)).status_code for index in range(3)]
    other_user = await _get(client, 1, auth_headers(api_settings, second))
    anonymous = await _get(client, 2)

    assert statuses == [200, 200, 429]
    assert other_user.status_code == 200
    assert anonymous.status_code == 200


async def test_no_map_response_or_cache_entry_reveals_a_raw_location(
    client: httpx.AsyncClient,
    session: AsyncSession,
    map_deps: MapDeps,
    fast_security: SecuritySettings,
    api_settings: Settings,
) -> None:
    user = await create_user(session, settings=fast_security)
    anemone = await create_anemone_coronaria(session)
    common = await create_species(session, habitat_wkt=None)
    await verified_observation(
        session, map_deps, user_id=user.id, species_id=anemone.id, is_location_sensitive=True
    )
    await verified_observation(
        session,
        map_deps,
        user_id=user.id,
        species_id=common.id,
        requested=LocationVisibility.GENERALIZED,
    )
    headers = auth_headers(api_settings, user)

    bodies = []
    for path, params in (
        *REQUESTS,
        ("heatmap", {"bbox": MANISA_BBOX, "resolution": 6}),
        ("observations", {"bbox": MANISA_BBOX, "zoom": 4}),
        ("observations", {"bbox": SPIL_BBOX, "zoom": 18}),
    ):
        for request_headers in ({}, headers):
            response = await client.get(f"{MAP_API}/{path}", params=params, headers=request_headers)
            assert response.status_code == 200, response.text
            bodies.append(response.json())

    for body in bodies:
        assert_no_raw_location(
            body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
        )
    # The sensitive observation is counted in the heatmap and nowhere else.
    assert any(body.get("cells") for body in bodies)
    assert str(anemone.id) not in str([body for body in bodies if "points" in body])
    redis = Redis.from_url(api_settings.redis.url)
    try:
        await assert_no_raw_location_in_redis(
            redis,
            [RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)],
            match=f"{api_settings.redis.key_prefix}:*",
        )
        assert [key async for key in redis.scan_iter(match="*map:version*")] == []
    finally:
        await redis.aclose()
