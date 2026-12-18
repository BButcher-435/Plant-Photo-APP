"""``GET /api/v1/species/{species_id}/observations`` (contract 16.4).

The list applies the observation detail's read rule (public, followers-only
for accepted followers, the caller's own; never a block-related or
non-active observer), orders by verification time, pages by keyset cursor,
leaves out the location of a location-sensitive species and of a hidden
location and never reveals a raw point, the altitude or the observer's id in
a photo URL. Its statement count does not grow with ``limit``.
"""

from __future__ import annotations

import uuid
from typing import Any

import h3
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, LocationVisibility
from app.modules.auth.enums import UserStatus
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.settings.enums import ProfileVisibility
from tests.factories.auth import unique_username
from tests.factories.media import create_processed_media
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.api4.helpers import API, Account, AccountFactory, counted_statements
from tests.privacy import assert_no_raw_location


def _url(species_id: uuid.UUID) -> str:
    return f"{API}/species/{species_id}/observations"


async def _verified(
    session: AsyncSession, user: Account, species_id: uuid.UUID, **overrides: Any
) -> Observation:
    values: dict[str, Any] = {
        "status": ObservationStatus.VERIFIED,
        "species_id": species_id,
        "is_location_sensitive": False,
    }
    values.update(overrides)
    return await create_observation(session, user_id=user.id, **values)


async def _ids(
    client: httpx.AsyncClient, species_id: uuid.UUID, headers: dict[str, str] | None = None
) -> list[str]:
    response = await client.get(_url(species_id), headers=headers or {})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["next_cursor"] is None
    return [item["id"] for item in body["items"]]


async def test_the_list_follows_the_detail_read_rule_newest_verification_first(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observer_username = unique_username("obs")
    observer = await account(username=observer_username, display_name="Spil Gezgini")
    private_profile = await account()
    blocker = await account()
    banned = await account(status=UserStatus.BANNED)
    follower = await account()
    stranger = await account()
    await set_user_settings(
        session, private_profile.id, profile_visibility=ProfileVisibility.PRIVATE
    )
    await follow(session, follower.id, observer.id)
    await block(session, blocker.id, follower.id)
    species = await create_species(session)
    other_species = await create_species(session)

    public = await _verified(session, observer, species.id)
    followers_only = await _verified(
        session, observer, species.id, visibility=ContentVisibility.FOLLOWERS
    )
    private = await _verified(session, observer, species.id, visibility=ContentVisibility.PRIVATE)
    by_private_profile = await _verified(session, private_profile, species.id)
    by_blocker = await _verified(session, blocker, species.id)
    await _verified(session, banned, species.id)
    await _verified(session, observer, species.id, deleted=True)
    await _verified(session, observer, other_species.id)
    await create_observation(
        session, user_id=observer.id, species_id=species.id, status=ObservationStatus.PENDING
    )
    await create_observation(
        session, user_id=observer.id, species_id=species.id, status=ObservationStatus.REJECTED
    )

    def newest_first(*observations: Observation) -> list[str]:
        return [str(observation.id) for observation in reversed(observations)]

    assert await _ids(client, species.id) == newest_first(public, by_private_profile, by_blocker)
    assert await _ids(client, species.id, stranger.headers) == newest_first(
        public, by_private_profile, by_blocker
    )
    assert await _ids(client, species.id, follower.headers) == newest_first(
        public, followers_only, by_private_profile
    )
    assert await _ids(client, species.id, observer.headers) == newest_first(
        public, followers_only, private, by_private_profile, by_blocker
    )

    anonymous = await client.get(_url(species.id))
    observers = {item["id"]: item["observer"] for item in anonymous.json()["items"]}
    assert observers[str(public.id)] == {
        "id": str(observer.id),
        "username": observer_username,
        "display_name": "Spil Gezgini",
        "avatar_url": None,
    }
    assert observers[str(by_private_profile.id)] is None
    assert observers[str(by_blocker.id)] is not None
    (item, *_) = anonymous.json()["items"]
    assert set(item) == {
        "id",
        "species",
        "observed_at",
        "verified_at",
        "media",
        "observer",
        "location",
    }
    assert item["species"]["id"] == str(species.id)
    assert item["species"]["is_location_sensitive"] is False


async def test_pages_follow_the_keyset_cursor(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observer = await account()
    species = await create_species(session)
    observations = [await _verified(session, observer, species.id) for _ in range(5)]
    expected = [str(observation.id) for observation in reversed(observations)]

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        response = await client.get(_url(species.id), params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        seen.extend(item["id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == expected
    assert pages == 3

    tampered = await client.get(_url(species.id), params={"cursor": "not-a-cursor"})
    assert tampered.status_code == 422
    assert tampered.json()["code"] == "invalid_cursor"


@pytest.mark.parametrize("limit", [0, 51])
async def test_the_limit_is_bounded(
    client: httpx.AsyncClient, session: AsyncSession, limit: int
) -> None:
    species = await create_species(session)
    response = await client.get(_url(species.id), params={"limit": limit})
    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


async def test_unknown_and_retired_species_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    retired = await create_species(session, is_active=False)
    for species_id in (uuid.uuid4(), retired.id):
        response = await client.get(_url(species_id))
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "species_not_found"


async def test_locations_follow_the_public_representation(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observer = await account()
    species = await create_species(session)
    exact = await _verified(session, observer, species.id, requested=LocationVisibility.EXACT)
    generalized = await _verified(
        session, observer, species.id, requested=LocationVisibility.GENERALIZED
    )
    hidden = await _verified(session, observer, species.id, requested=LocationVisibility.HIDDEN)

    response = await client.get(_url(species.id))
    assert response.status_code == 200, response.text
    locations = {item["id"]: item["location"] for item in response.json()["items"]}

    assert locations[str(hidden.id)] is None
    for observation in (exact, generalized):
        detail = await client.get(f"{API}/observations/{observation.id}")
        assert detail.status_code == 200, detail.text
        assert locations[str(observation.id)] == detail.json()["location"]
    assert locations[str(exact.id)]["visibility"] == "exact"
    general = locations[str(generalized.id)]
    assert general["visibility"] == "generalized"
    cell = general["cell"]["h3"]
    assert cell == h3.int_to_str(generalized.generalized_grid_id)
    assert (general["latitude"], general["longitude"]) == pytest.approx(h3.cell_to_latlng(cell))
    assert_no_raw_location(
        {key: value for key, value in locations.items() if key != str(exact.id)},
        latitude=SPIL_LATITUDE,
        longitude=SPIL_LONGITUDE,
        altitude_m=SPIL_ALTITUDE_M,
    )


async def test_a_sensitive_species_lists_no_location_and_no_raw_data(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observer = await account()
    anemone = await create_anemone_coronaria(session)
    processed = await create_processed_media(
        session, owner_id=observer.id, seed=41, visibility=ContentVisibility.PUBLIC
    )
    observation = await _verified(
        session,
        observer,
        anemone.id,
        media_id=processed.media_id,
        is_location_sensitive=True,
        requested=LocationVisibility.EXACT,
    )

    response = await client.get(_url(anemone.id))
    assert response.status_code == 200, response.text
    body = response.json()
    (item,) = body["items"]
    assert item["id"] == str(observation.id)
    assert item["species"]["is_location_sensitive"] is True
    assert item["location"] is None
    for url in item["media"].values():
        assert url is not None
        assert str(observer.id) not in url
        assert "X-Amz-Signature=" not in url
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def test_the_statement_count_does_not_depend_on_the_limit(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    viewer = await account()
    observers = [await account() for _ in range(4)]
    species = await create_species(session)
    for index in range(12):
        await _verified(session, observers[index % len(observers)], species.id)

    async def statements(limit: int) -> int:
        with counted_statements() as executed:
            response = await client.get(
                _url(species.id), params={"limit": limit}, headers=viewer.headers
            )
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == limit
        return len(executed)

    await statements(2)
    assert await statements(2) == await statements(10)
