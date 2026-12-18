"""``GET /observations/{id}``: visibility for the observer, other users and
anonymous callers, the response shape and location privacy."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.storage import Bucket
from app.modules.auth.enums import UserStatus
from app.modules.media import service as media_service
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.geo import cell_center, cell_to_str, parent_cell
from tests.factories.auth import create_user
from tests.factories.media import create_processed_media
from tests.factories.observations import (
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation
from tests.privacy import assert_no_raw_location

URL = "/api/v1/observations"


def _assert_private(document: object) -> None:
    assert_no_raw_location(
        document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def _statuses(
    client: httpx.AsyncClient, observation_id: uuid.UUID, *accounts: Account | None
) -> list[int]:
    codes = []
    for account in accounts:
        headers = account.headers if account is not None else {}
        response = await client.get(f"{URL}/{observation_id}", headers=headers)
        if response.status_code == 404:
            assert response.json()["code"] == "observation_not_found"
        codes.append(response.status_code)
    return codes


@pytest.mark.parametrize(
    "status",
    [
        ObservationStatus.PENDING,
        ObservationStatus.PROCESSING,
        ObservationStatus.EXPERT_REVIEW,
        ObservationStatus.REJECTED,
    ],
)
async def test_undecided_and_rejected_observations_are_owner_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    stranger: Account,
    status: ObservationStatus,
) -> None:
    observation = await create_observation(session, user_id=observer.id, status=status)

    assert await _statuses(client, observation.id, observer, stranger, None) == [200, 404, 404]
    response = await client.get(f"{URL}/{observation.id}", headers=observer.headers)
    assert response.json()["status"] == status.value


async def test_a_verified_public_observation_is_visible_to_everyone(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=anemone.id,
        suggested_species_id=anemone.id,
        category_code="flower",
        note="Spil eteklerinde, sabah.",
    )

    assert await _statuses(client, observation.id, observer, stranger, None) == [200, 200, 200]
    anonymous = (await client.get(f"{URL}/{observation.id}")).json()
    as_owner = (await client.get(f"{URL}/{observation.id}", headers=observer.headers)).json()
    as_stranger = (await client.get(f"{URL}/{observation.id}", headers=stranger.headers)).json()

    species = {
        "id": str(anemone.id),
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "is_endemic": True,
        "is_protected": False,
        "is_location_sensitive": True,
    }
    assert anonymous["species"] == species
    assert anonymous["suggested_species"] == species
    assert anonymous["status"] == "verified"
    assert anonymous["verification_method"] == "automatic"
    assert anonymous["confidence_score"] == 0.91
    assert anonymous["verified_at"] is not None
    assert anonymous["note"] == "Spil eteklerinde, sabah."
    assert anonymous["user"] == {
        "id": str(observer.id),
        "username": observer.username,
        "display_name": "Gözlemci",
        "avatar_url": None,
    }
    # The requested visibility is the observer's own business.
    assert anonymous["requested_location_visibility"] is None
    assert as_stranger["requested_location_visibility"] is None
    assert as_owner["requested_location_visibility"] == "exact"
    assert {**as_owner, "requested_location_visibility": None} == anonymous == as_stranger
    for document in (anonymous, as_owner, as_stranger):
        _assert_private(document)


@pytest.mark.parametrize("visibility", [ContentVisibility.FOLLOWERS, ContentVisibility.PRIVATE])
async def test_followers_only_and_private_observations_are_owner_only(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    stranger: Account,
    visibility: ContentVisibility,
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=visibility,
    )

    assert await _statuses(client, observation.id, observer, stranger, None) == [200, 404, 404]


async def test_a_deleted_observation_is_invisible_even_to_its_observer(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        deleted=True,
    )

    assert await _statuses(client, observation.id, observer, stranger, None) == [404, 404, 404]


async def test_an_unknown_observation_is_not_found(
    client: httpx.AsyncClient, observer: Account
) -> None:
    assert await _statuses(client, uuid.uuid4(), observer, None) == [404, 404]


async def test_a_malformed_id_is_a_validation_error(
    client: httpx.AsyncClient, observer: Account
) -> None:
    response = await client.get(f"{URL}/not-a-uuid", headers=observer.headers)

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


@pytest.mark.parametrize("header", ["Bearer not-a-token", "Basic abc", "Bearer"])
async def test_a_present_but_invalid_token_is_never_treated_as_anonymous(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, header: str
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )

    response = await client.get(f"{URL}/{observation.id}", headers={"Authorization": header})

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_token"


async def test_a_token_of_a_banned_account_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    observer.user.status = UserStatus.BANNED
    session.add(observer.user)
    await session.commit()

    response = await client.get(f"{URL}/{observation.id}", headers=observer.headers)

    assert response.status_code == 401
    assert response.json()["code"] == "token_revoked"


async def test_an_anonymised_observer_is_shown_as_null(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    tombstone = await create_user(
        session, status=UserStatus.DELETED, settings=api_settings.security
    )
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=tombstone.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )

    response = await client.get(f"{URL}/{observation.id}")

    assert response.status_code == 200
    assert response.json()["user"] is None


# --- Location privacy -----------------------------------------------------------


async def test_a_sensitive_observation_shows_only_its_resolution_6_cell_centre(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=anemone.id,
        is_location_sensitive=True,
        requested=LocationVisibility.EXACT,
    )
    stored = await load_observation(session, observation.id)
    cell = stored.generalized_grid_id
    assert stored.grid_resolution == 6
    centre_latitude, centre_longitude = cell_center(cell)

    for account in (observer, stranger, None):
        headers = account.headers if account is not None else {}
        response = await client.get(f"{URL}/{observation.id}", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["location"] == {
            "visibility": "generalized",
            "latitude": centre_latitude,
            "longitude": centre_longitude,
            "public_altitude_m": None,
            "cell": {"h3": cell_to_str(cell), "resolution": 6},
        }
        _assert_private(body)
        assert "altitude_m" not in response.text.replace("public_altitude_m", "")


async def test_a_user_generalised_location_shows_the_resolution_7_cell_centre(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
        requested=LocationVisibility.GENERALIZED,
    )

    body = (await client.get(f"{URL}/{observation.id}")).json()

    cell = observation.generalized_grid_id
    assert body["location"]["visibility"] == "generalized"
    assert body["location"]["cell"] == {"h3": cell_to_str(cell), "resolution": 7}
    assert (body["location"]["latitude"], body["location"]["longitude"]) == cell_center(cell)
    assert parent_cell(cell, 6) != cell
    _assert_private(body)


async def test_a_hidden_location_shows_neither_coordinates_nor_a_cell(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
        requested=LocationVisibility.HIDDEN,
    )

    for headers in ({}, observer.headers):
        response = await client.get(f"{URL}/{observation.id}", headers=headers)
        assert response.json()["location"] == {
            "visibility": "hidden",
            "latitude": None,
            "longitude": None,
            "public_altitude_m": None,
            "cell": None,
        }
        assert cell_to_str(observation.generalized_grid_id) not in response.text
        assert cell_to_str(parent_cell(observation.generalized_grid_id, 6)) not in response.text
        _assert_private(response.json())


async def test_an_exact_location_shows_the_point_the_observer_chose_to_publish(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
        requested=LocationVisibility.EXACT,
    )

    body = (await client.get(f"{URL}/{observation.id}")).json()

    assert body["location"] == {
        "visibility": "exact",
        "latitude": SPIL_LATITUDE,
        "longitude": SPIL_LONGITUDE,
        "public_altitude_m": SPIL_ALTITUDE_M,
        "cell": {"h3": cell_to_str(observation.generalized_grid_id), "resolution": 7},
    }
    assert "altitude_m" not in body
    assert "raw_location" not in body


# --- Photos ---------------------------------------------------------------------


async def test_photo_urls_follow_the_bucket_of_the_derivatives(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    processed = await create_processed_media(session, owner_id=observer.id, seed=21)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
    )

    # Verified but not moved yet: short-lived presigned links to the private copies.
    private = (await client.get(f"{URL}/{observation.id}", headers=stranger.headers)).json()
    for url in private["media"].values():
        assert url is not None
        assert "X-Amz-Signature=" in url
        assert "/derived/" in url
    _assert_private(private)

    assert await media_service.set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)

    public = (await client.get(f"{URL}/{observation.id}", headers=stranger.headers)).json()
    brief = await media_service.get_media_brief(session, processed.media_id)
    await session.commit()
    assert brief is not None
    assert brief.variant_buckets == {Bucket.PUBLIC}
    assert public["media"] == {
        "thumb_url": await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        "display_url": await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
    }
    for url in public["media"].values():
        assert "X-Amz-Signature=" not in url
    _assert_private(public)
