"""``POST /observations``: 202 with an outbox event, fail-closed sensitivity,
generalisation per visibility, validation and media ownership."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import h3
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.events.enums import OutboxStatus
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.observations import router, service
from app.modules.observations.enums import LocationSource, ObservationStatus
from app.modules.observations.geo import cell_center, cell_to_str
from app.modules.settings.models import UserSettings
from tests.factories.media import create_uploaded_media, image_bytes
from tests.factories.observations import (
    ISTANBUL_LATITUDE,
    ISTANBUL_LONGITUDE,
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    submission_body,
)
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.conftest import UploadToPresigned
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import (
    count_observations,
    load_media,
    load_observation,
    outbox_events,
    raw_point,
)
from tests.logs import capture_module_logs
from tests.privacy import assert_no_raw_location

URL = "/api/v1/observations"


def _assert_private(document: object) -> None:
    assert_no_raw_location(
        document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def test_a_submission_through_the_presigned_upload_is_accepted_as_pending(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    upload_to_presigned: UploadToPresigned,
) -> None:
    data = image_bytes(3, gps=(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M))
    upload = await client.post(
        "/api/v1/media/uploads",
        json={"purpose": "observation", "content_type": "image/jpeg", "byte_size": len(data)},
        headers=observer.headers,
    )
    assert upload.status_code == 201, upload.text
    await upload_to_presigned(upload.json()["upload"], data, "image/jpeg")
    media_id = uuid.UUID(upload.json()["media_id"])

    response = await client.post(URL, json=submission_body(media_id), headers=observer.headers)

    assert response.status_code == 202, response.text
    body = response.json()
    observation_id = uuid.UUID(body["id"])
    assert response.headers["Location"] == f"http://test{URL}/{observation_id}"
    assert body["status"] == "pending"
    assert body["user"] == {
        "id": str(observer.id),
        "username": observer.username,
        "display_name": "Gözlemci",
        "avatar_url": None,
    }
    assert body["media"] == {"thumb_url": None, "display_url": None}
    assert body["note"] == "Sabah yürüyüşünde görüldü."
    assert body["visibility"] == "public"
    assert body["requested_location_visibility"] == "exact"
    _assert_private(body)

    # The upload was confirmed (promoted to the server-only copy).
    media = await load_media(session, media_id)
    assert media.status is MediaStatus.UPLOADED
    assert media.object_key.startswith("ingested/")

    stored = await load_observation(session, observation_id)
    assert stored.status is ObservationStatus.PENDING
    assert stored.user_id == observer.id
    assert stored.media_id == media_id
    assert raw_point(stored) == (SPIL_LATITUDE, SPIL_LONGITUDE)
    assert stored.altitude_m == SPIL_ALTITUDE_M
    assert stored.coordinate_uncertainty_m == 8.0
    assert stored.location_source is LocationSource.DEVICE_GPS
    assert stored.observed_at == datetime(2026, 4, 12, 9, 30, tzinfo=UTC)
    assert stored.verification_attempts == 0

    (event,) = await outbox_events(session)
    assert event.event_type == "observation.submitted"
    assert event.status is OutboxStatus.PENDING
    assert event.aggregate_type == "observation"
    assert event.aggregate_id == str(observation_id)
    assert event.payload == {
        "observation_id": str(observation_id),
        "user_id": str(observer.id),
        "media_id": str(media_id),
    }
    _assert_private(event.payload)


async def test_without_a_species_the_location_is_sensitive_fail_closed(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
    api_settings: Settings,
) -> None:
    response = await client.post(
        URL,
        json=submission_body(uploaded_media, location_visibility="exact"),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    resolution = api_settings.geo.sensitive_h3_resolution
    assert stored.is_location_sensitive is True
    assert stored.requested_location_visibility is LocationVisibility.EXACT
    assert stored.location_visibility is LocationVisibility.GENERALIZED
    assert stored.grid_resolution == resolution
    assert stored.public_altitude_m is None
    cell = int(h3.str_to_int(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, resolution)))
    assert stored.generalized_grid_id == cell
    location = response.json()["location"]
    centre_latitude, centre_longitude = cell_center(cell)
    assert location == {
        "visibility": "generalized",
        "latitude": centre_latitude,
        "longitude": centre_longitude,
        "public_altitude_m": None,
        "cell": {"h3": cell_to_str(cell), "resolution": resolution},
    }
    _assert_private(response.json())


async def test_a_sensitive_suggested_species_keeps_the_location_generalised(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    anemone = await create_anemone_coronaria(session)

    response = await client.post(
        URL,
        json=submission_body(
            uploaded_media,
            category_code="flower",
            suggested_species_id=str(anemone.id),
            location_visibility="exact",
        ),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["suggested_species"]["id"] == str(anemone.id)
    assert body["suggested_species"]["scientific_name"] == "Anemone coronaria"
    assert body["species"] is None
    assert body["category_code"] == "flower"
    assert body["location"]["visibility"] == "generalized"
    assert body["location"]["cell"]["resolution"] == 6
    stored = await load_observation(session, uuid.UUID(body["id"]))
    assert stored.is_location_sensitive is True
    assert stored.user_suggested_species_id == anemone.id
    _assert_private(body)


async def test_a_suggested_species_categorises_an_uncategorised_observation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    species = await create_species(session, category_code="tree")

    response = await client.post(
        URL,
        json=submission_body(uploaded_media, suggested_species_id=str(species.id)),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["category_code"] == "tree"
    stored = await load_observation(session, uuid.UUID(body["id"]))
    assert stored.category_code == "tree"


async def test_an_observation_without_category_or_species_stays_uncategorised(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=observer.headers
    )

    assert response.status_code == 202, response.text
    assert response.json()["category_code"] is None
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.category_code is None


@pytest.mark.parametrize(
    ("requested", "expected_resolution"),
    [("exact", 7), ("generalized", 7), ("hidden", 7)],
)
async def test_a_non_sensitive_species_honours_the_requested_visibility(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
    *,
    requested: str,
    expected_resolution: int,
) -> None:
    species = await create_species(session, category_code="tree")

    response = await client.post(
        URL,
        json=submission_body(
            uploaded_media, suggested_species_id=str(species.id), location_visibility=requested
        ),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.is_location_sensitive is False
    assert stored.location_visibility is LocationVisibility(requested)
    assert stored.grid_resolution == expected_resolution
    cell = int(h3.str_to_int(h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, expected_resolution)))
    location = response.json()["location"]
    if requested == "exact":
        assert location == {
            "visibility": "exact",
            "latitude": SPIL_LATITUDE,
            "longitude": SPIL_LONGITUDE,
            "public_altitude_m": SPIL_ALTITUDE_M,
            "cell": {"h3": cell_to_str(cell), "resolution": expected_resolution},
        }
        assert stored.public_altitude_m == SPIL_ALTITUDE_M
    elif requested == "generalized":
        centre_latitude, centre_longitude = cell_center(cell)
        assert location == {
            "visibility": "generalized",
            "latitude": centre_latitude,
            "longitude": centre_longitude,
            "public_altitude_m": None,
            "cell": {"h3": cell_to_str(cell), "resolution": expected_resolution},
        }
        _assert_private(response.json())
    else:
        assert location == {
            "visibility": "hidden",
            "latitude": None,
            "longitude": None,
            "public_altitude_m": None,
            "cell": None,
        }
        # The cell is stored for aggregation, but never shown.
        assert stored.generalized_grid_id == cell
        assert stored.public_location is None
        assert cell_to_str(cell) not in response.text
        _assert_private(response.json())


async def test_a_sensitive_species_with_a_hidden_request_stays_hidden(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
) -> None:
    response = await client.post(
        URL,
        json=submission_body(uploaded_media, location_visibility="hidden"),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.location_visibility is LocationVisibility.HIDDEN
    assert stored.grid_resolution == 6
    assert response.json()["location"]["cell"] is None
    assert cell_to_str(stored.generalized_grid_id) not in response.text


@pytest.mark.parametrize(
    ("preference", "expected"),
    [(None, LocationVisibility.EXACT), (LocationVisibility.HIDDEN, LocationVisibility.HIDDEN)],
)
async def test_without_a_requested_visibility_the_user_default_applies(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
    *,
    preference: LocationVisibility | None,
    expected: LocationVisibility,
) -> None:
    if preference is not None:
        session.add(UserSettings(user_id=observer.id, location_precision=preference))
        await session.commit()
    species = await create_species(session)

    response = await client.post(
        URL,
        json=submission_body(uploaded_media, suggested_species_id=str(species.id)),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.requested_location_visibility is expected
    assert stored.location_visibility is expected
    assert response.json()["requested_location_visibility"] == expected.value


async def test_the_content_visibility_is_stored(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    response = await client.post(
        URL,
        json=submission_body(uploaded_media, visibility="followers", note="  \n "),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    assert response.json()["visibility"] == "followers"
    assert response.json()["note"] is None
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.visibility is ContentVisibility.FOLLOWERS
    assert stored.note is None


async def test_the_observation_time_is_stored_in_utc(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    response = await client.post(
        URL,
        json=submission_body(uploaded_media, observed_at="2026-04-12T12:30:00+03:00"),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text
    assert response.json()["observed_at"] == "2026-04-12T09:30:00Z"
    stored = await load_observation(session, uuid.UUID(response.json()["id"]))
    assert stored.observed_at == datetime(2026, 4, 12, 9, 30, tzinfo=UTC)


# --- Validation -----------------------------------------------------------------


async def test_validation_failures_have_no_side_effect(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    # A pending upload that a successful submission would have promoted.
    ticket = await media_service.create_upload(
        session,
        owner_id=observer.id,
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        byte_size=1000,
    )
    await session.commit()
    future = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()

    response = await client.post(
        URL, json=submission_body(ticket.media_id, observed_at=future), headers=observer.headers
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_observed_at"
    assert (await load_media(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD
    assert await count_observations(session) == 0
    assert await outbox_events(session) == []


@pytest.mark.parametrize(
    "observed_at",
    [
        lambda now: now + timedelta(minutes=6),
        lambda now: datetime(1899, 12, 31, 23, 59, tzinfo=UTC),
    ],
    ids=["future", "before-1900"],
)
async def test_observed_at_outside_the_window_is_rejected(
    client: httpx.AsyncClient,
    observer: Account,
    uploaded_media: uuid.UUID,
    observed_at: object,
) -> None:
    assert callable(observed_at)
    moment: datetime = observed_at(datetime.now(UTC))

    response = await client.post(
        URL,
        json=submission_body(uploaded_media, observed_at=moment.isoformat()),
        headers=observer.headers,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_observed_at"


async def test_an_observation_time_just_now_is_accepted(
    client: httpx.AsyncClient, observer: Account, uploaded_media: uuid.UUID
) -> None:
    moment = datetime.now(UTC) + timedelta(minutes=4)

    response = await client.post(
        URL,
        json=submission_body(uploaded_media, observed_at=moment.isoformat()),
        headers=observer.headers,
    )

    assert response.status_code == 202, response.text


@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"latitude": 90.5}, "latitude"),
        ({"longitude": -180.01}, "longitude"),
        ({"altitude_m": 12_000.0}, "altitude_m"),
        ({"coordinate_uncertainty_m": -1.0}, "coordinate_uncertainty_m"),
        ({"observed_at": "2026-04-12T09:30:00"}, "observed_at"),
        ({"location_source": "satellite"}, "location_source"),
        ({"location_visibility": "approximate"}, "location_visibility"),
        ({"visibility": "everyone"}, "visibility"),
        ({"note": "x" * 2001}, "note"),
        ({"note": "bad\x00byte"}, "note"),
        ({"note": "spoof \u202etxt.exe"}, "note"),
        ({"raw_location": "POINT(27 38)"}, "raw_location"),
        ({"latitude": None}, "latitude"),
    ],
)
async def test_malformed_bodies_are_rejected(
    client: httpx.AsyncClient,
    observer: Account,
    uploaded_media: uuid.UUID,
    overrides: dict[str, object],
    loc: str,
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media, **overrides), headers=observer.headers
    )

    assert response.status_code == 422
    problem = response.json()
    assert problem["code"] == "request_validation_failed"
    assert any(error["loc"][-1] == loc for error in problem["errors"])
    # Submitted values are never echoed back.
    assert "bad\\u0000byte" not in response.text
    assert "POINT(27 38)" not in response.text


async def test_non_finite_coordinates_are_rejected(
    client: httpx.AsyncClient, observer: Account, uploaded_media: uuid.UUID
) -> None:
    # json.dumps writes the non-standard NaN token, which Python's parser accepts.
    content = json.dumps(submission_body(uploaded_media, latitude=float("nan")))
    assert "NaN" in content

    response = await client.post(
        URL,
        content=content,
        headers={**observer.headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


async def test_an_unknown_category_is_rejected(
    client: httpx.AsyncClient, observer: Account, uploaded_media: uuid.UUID
) -> None:
    response = await client.post(
        URL,
        json=submission_body(uploaded_media, category_code="dragon"),
        headers=observer.headers,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_category"


async def test_an_unknown_or_inactive_suggested_species_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    retired = await create_species(session, is_active=False)

    for species_id in (uuid.uuid4(), retired.id):
        response = await client.post(
            URL,
            json=submission_body(uploaded_media, suggested_species_id=str(species_id)),
            headers=observer.headers,
        )
        assert response.status_code == 422
        assert response.json()["code"] == "unknown_species"
    assert await count_observations(session) == 0


async def test_a_species_of_another_category_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    anemone = await create_anemone_coronaria(session)

    response = await client.post(
        URL,
        json=submission_body(
            uploaded_media, category_code="insect", suggested_species_id=str(anemone.id)
        ),
        headers=observer.headers,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "species_category_mismatch"


# --- Authentication and media ownership -----------------------------------------


async def test_a_submission_needs_a_bearer_token(
    client: httpx.AsyncClient, session: AsyncSession, uploaded_media: uuid.UUID
) -> None:
    response = await client.post(URL, json=submission_body(uploaded_media))

    assert response.status_code == 401
    assert response.json()["code"] == "authentication_required"
    assert await count_observations(session) == 0


async def test_another_users_upload_is_not_found(
    client: httpx.AsyncClient,
    session: AsyncSession,
    stranger: Account,
    uploaded_media: uuid.UUID,
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=stranger.headers
    )

    assert response.status_code == 404
    assert response.json()["code"] == "media_not_found"
    assert await count_observations(session) == 0
    assert await outbox_events(session) == []


async def test_another_users_submitted_upload_is_not_found(
    client: httpx.AsyncClient,
    observer: Account,
    stranger: Account,
    uploaded_media: uuid.UUID,
) -> None:
    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    assert first.status_code == 202

    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=stranger.headers
    )

    assert response.status_code == 404
    assert response.json()["code"] == "media_not_found"


async def test_unknown_media_and_media_of_another_purpose_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    post_media = await create_uploaded_media(
        session, owner_id=observer.id, purpose=MediaPurpose.POST
    )

    for media_id in (uuid.uuid4(), post_media):
        response = await client.post(URL, json=submission_body(media_id), headers=observer.headers)
        assert response.status_code == 404
        assert response.json()["code"] == "media_not_found"


async def test_a_missing_upload_is_reported(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    ticket = await media_service.create_upload(
        session,
        owner_id=observer.id,
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        byte_size=1000,
    )
    await session.commit()

    response = await client.post(
        URL, json=submission_body(ticket.media_id), headers=observer.headers
    )

    assert response.status_code == 422
    assert response.json()["code"] == "upload_missing"
    assert await count_observations(session) == 0


async def test_a_second_place_is_accepted_for_a_second_upload(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    other_media = await create_uploaded_media(session, owner_id=observer.id, data=image_bytes(8))

    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    second = await client.post(
        URL,
        json=submission_body(other_media, latitude=ISTANBUL_LATITUDE, longitude=ISTANBUL_LONGITUDE),
        headers=observer.headers,
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["id"] != second.json()["id"]
    assert await count_observations(session) == 2
    assert len(await outbox_events(session, "observation.submitted")) == 2


async def test_neither_logs_nor_errors_carry_the_raw_position(
    client: httpx.AsyncClient, observer: Account, uploaded_media: uuid.UUID
) -> None:
    with capture_module_logs(router) as router_logs, capture_module_logs(service) as service_logs:
        accepted = await client.post(
            URL, json=submission_body(uploaded_media), headers=observer.headers
        )
        repeated = await client.post(
            URL,
            json=submission_body(uploaded_media, category_code="dragon", latitude=38.61015),
            headers=observer.headers,
        )

    assert accepted.status_code == 202
    assert repeated.status_code == 202  # the same upload: answered idempotently
    assert [entry["event"] for entry in router_logs] == ["observation_submitted"]
    entries = [{key: str(value) for key, value in entry.items()} for entry in router_logs]
    entries += [{key: str(value) for key, value in entry.items()} for entry in service_logs]
    _assert_private(entries)
    out_of_range = await client.post(
        URL,
        json=submission_body(uploaded_media, latitude=91.25, altitude_m=1043.7),
        headers=observer.headers,
    )
    assert out_of_range.status_code == 422
    assert "91.25" not in out_of_range.text
    assert "1043.7" not in out_of_range.text
