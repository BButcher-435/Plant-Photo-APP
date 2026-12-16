"""``GET /observations/mine``: the caller's observations, newest first, keyset pages."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.pagination import cursor_codec
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.service import MINE_CURSOR_SCOPE
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.privacy import assert_no_raw_location

URL = "/api/v1/observations/mine"
BASE = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)


async def _ids(client: httpx.AsyncClient, account: Account, **params: str | int) -> list[str]:
    response = await client.get(URL, params=params, headers=account.headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


async def test_mine_needs_a_bearer_token(client: httpx.AsyncClient) -> None:
    response = await client.get(URL)

    assert response.status_code == 401
    assert response.json()["code"] == "authentication_required"


async def test_mine_lists_the_callers_live_observations_newest_first(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    species = await create_species(session)
    oldest = await create_observation(session, user_id=observer.id, created_at=BASE)
    verified = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        created_at=BASE + timedelta(hours=1),
    )
    await create_observation(
        session, user_id=observer.id, deleted=True, created_at=BASE + timedelta(hours=2)
    )
    newest = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.REJECTED,
        created_at=BASE + timedelta(hours=3),
    )
    await create_observation(session, user_id=stranger.id, created_at=BASE + timedelta(hours=4))

    response = await client.get(URL, headers=observer.headers)

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == [
        str(newest.id),
        str(verified.id),
        str(oldest.id),
    ]
    assert body["next_cursor"] is None
    assert {item["requested_location_visibility"] for item in body["items"]} == {"exact"}
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )
    assert await _ids(client, stranger) != []
    assert str(oldest.id) not in await _ids(client, stranger)


async def test_mine_filters_by_status(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    pending = await create_observation(session, user_id=observer.id)
    verified = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )

    assert await _ids(client, observer, status="verified") == [str(verified.id)]
    assert await _ids(client, observer, status="pending") == [str(pending.id)]
    assert await _ids(client, observer, status="expert_review") == []
    invalid = await client.get(URL, params={"status": "lost"}, headers=observer.headers)
    assert invalid.status_code == 422


async def test_mine_pages_through_every_observation_exactly_once(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    # Two observations share created_at: the id breaks the tie.
    created = [BASE, BASE + timedelta(minutes=1), BASE + timedelta(minutes=1)]
    created += [BASE + timedelta(minutes=minute) for minute in (2, 3, 4, 5)]
    observations = [
        await create_observation(session, user_id=observer.id, created_at=moment)
        for moment in created
    ]
    expected = [
        str(observation.id)
        for observation in sorted(
            observations, key=lambda item: (item.created_at, item.id), reverse=True
        )
    ]

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, str | int] = {"limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        response = await client.get(URL, params=params, headers=observer.headers)
        assert response.status_code == 200, response.text
        page = response.json()
        seen += [item["id"] for item in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == expected
    assert pages == 3


async def test_a_page_of_exactly_limit_items_has_no_next_cursor(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    for minute in range(2):
        await create_observation(
            session, user_id=observer.id, created_at=BASE + timedelta(minutes=minute)
        )

    response = await client.get(URL, params={"limit": 2}, headers=observer.headers)

    assert len(response.json()["items"]) == 2
    assert response.json()["next_cursor"] is None


async def test_a_cursor_cannot_be_tampered_with_or_reused_elsewhere(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, api_settings: Settings
) -> None:
    for minute in range(3):
        await create_observation(
            session, user_id=observer.id, created_at=BASE + timedelta(minutes=minute)
        )
    first = await client.get(URL, params={"limit": 1}, headers=observer.headers)
    cursor = first.json()["next_cursor"]
    assert cursor is not None
    payload, _, tag = cursor.partition(".")
    middle = len(tag) // 2
    flipped = tag[:middle] + ("A" if tag[middle] != "A" else "B") + tag[middle + 1 :]
    codec = cursor_codec(api_settings.security)
    foreign = codec.encode("species.browse", ["Anemone coronaria", uuid.uuid4()])
    wrong_types = codec.encode(MINE_CURSOR_SCOPE, ["2026-05-01", "not-a-uuid"])

    for bad in (f"{payload}.{flipped}", foreign, wrong_types, "garbage"):
        response = await client.get(URL, params={"cursor": bad}, headers=observer.headers)
        assert response.status_code == 422, bad
        assert response.json()["code"] == "invalid_cursor"


@pytest.mark.parametrize("limit", [0, 101])
async def test_the_page_size_is_bounded(
    client: httpx.AsyncClient, observer: Account, limit: int
) -> None:
    response = await client.get(URL, params={"limit": limit}, headers=observer.headers)

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"
