"""``GET /review/observations/{id}``: the decision screen and its location rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import ObservationStatus, StepOutcome, VerificationStep
from app.modules.observations.geo import cell_center, cell_to_str, parent_cell
from app.modules.observations.models import VerificationLog
from app.modules.observations.service import public_location
from tests.factories.media import create_processed_media, image_bytes, reencoded
from tests.factories.observations import (
    ISTANBUL_LATITUDE,
    ISTANBUL_LONGITUDE,
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
    create_observation,
)
from tests.factories.review import TrailPrediction, create_review_observation
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review/observations"


def _assert_private(document: Any) -> None:
    assert_no_raw_location(
        document, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def _detail(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID
) -> dict[str, Any]:
    response = await client.get(f"{URL}/{observation_id}", headers=account.headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_detail_shows_everything_needed_to_decide(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    expert: Account,
) -> None:
    anemone = await create_anemone_coronaria(session)
    predicted = await create_species(session, scientific_name="Tulipa sylvestris")
    photo = await create_processed_media(
        session, owner_id=observer.id, seed=21, settings=api_settings
    )
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        media_id=photo.media_id,
        suggested_species_id=anemone.id,
        predicted_species_id=predicted.id,
        predictions=[
            TrailPrediction(predicted.id, 0.55),
            TrailPrediction(None, 0.21, scientific_name="Anemone blanda"),
        ],
        confidence_score=0.47,
        reasons=("conflict", "low_confidence"),
        attempts=2,
        habitat={
            "species_id": str(predicted.id),
            "inside": False,
            "distance_km": 87,
            "in_season": True,
            "max_distance_km": 50.0,
            "score": 0.0,
        },
        external={
            "source": "mock",
            "source_version": "1",
            "species_id": str(predicted.id),
            "matched": True,
            "skipped": False,
            "reference": {"refs": ["gbif_key"]},
        },
    )
    stored = await load_observation(session, observation.id)

    body = await _detail(client, expert, observation.id)

    assert body["observation_id"] == str(observation.id)
    assert body["status"] == "expert_review"
    assert body["version_id"] == stored.version_id
    assert body["category_code"] == "flower"
    assert datetime.fromisoformat(body["observed_at"]) == stored.observed_at
    assert datetime.fromisoformat(body["created_at"]) == stored.created_at
    assert body["suggested_species"]["id"] == str(anemone.id)
    assert body["predicted_species"]["id"] == str(predicted.id)
    assert body["predicted_confidence"] == pytest.approx(0.55)
    assert body["confidence_score"] == pytest.approx(0.47)
    assert body["reasons"] == ["conflict", "low_confidence"]
    assert body["is_location_sensitive"] is True
    # EXIF-free derivatives, presigned while the observation is unverified.
    for key in ("display_url", "thumb_url"):
        assert api_settings.storage.originals_bucket in body[key]
        assert "derived/" in body[key]
        assert "X-Amz-Signature=" in body[key]
    assert "display_1280" in body["display_url"]
    assert body["predictions"] == [
        {
            "species": {
                "id": str(predicted.id),
                "scientific_name": "Tulipa sylvestris",
                "common_name_tr": None,
                "common_name_en": None,
                "category_code": "flower",
                "is_endemic": False,
                "is_protected": False,
                "is_location_sensitive": False,
            },
            "scientific_name": "Tulipa sylvestris",
            "confidence": 0.55,
        },
        {"species": None, "scientific_name": "Anemone blanda", "confidence": 0.21},
    ]
    assert body["habitat"] == {
        "outcome": "inconclusive",
        "score": 0.0,
        "explanation": "the location is outside the range",
        "species_id": str(predicted.id),
        "inside": False,
        "distance_km": 87,
        "in_season": True,
    }
    assert body["external_reference"] == {
        "outcome": "passed",
        "score": 1.0,
        "explanation": "mock confirms the species here",
        "source": "mock",
        "matched": True,
    }
    # Attempt 1 retried (classifier error), attempt 2 went to expert review.
    assert [(row["attempt"], row["seq"], row["step"]) for row in body["trail"]] == [
        (1, 0, "content_moderation"),
        (1, 1, "visual_recognition"),
        (1, 2, "aggregate"),
        (2, 0, "content_moderation"),
        (2, 1, "duplicate_check"),
        (2, 2, "visual_recognition"),
        (2, 3, "habitat_match"),
        (2, 4, "external_reference"),
        (2, 5, "aggregate"),
    ]
    assert body["trail"][1]["outcome"] == "error"
    assert body["trail"][1]["explanation"] == "ClassifierUnavailableError: classifier unavailable"
    assert body["trail"][-1]["details"]["reasons"] == ["conflict", "low_confidence"]
    _assert_private(body)


async def test_the_trail_is_ordered_by_attempt_and_seq_and_sanitised(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id, with_trail=False)
    # Inserted out of order; a plugin rule that ignored the details convention.
    rows = [
        (2, 1, StepOutcome.INCONCLUSIVE, "second attempt, second step", {"ok": True}),
        (
            1,
            1,
            StepOutcome.PASSED,
            "first attempt, second step",
            {
                "latitude": SPIL_LATITUDE,
                "Longitude": SPIL_LONGITUDE,
                "altitude_m": SPIL_ALTITUDE_M,
                "cell": "861ec9a2fffffff",
                "nested": {"lon": SPIL_LONGITUDE, "kept": 3, "path": "ingested/x/y.jpg"},
                "items": [{"exif": {"GPS": 1}, "score": 0.5}, "uploads/a/b.jpg", "plain"],
                "ingested/key": 1,
            },
        ),
        (2, 0, StepOutcome.PASSED, "see uploads/observation/u/x.jpg", {}),
        (1, 0, StepOutcome.PASSED, "first attempt, first step", {}),
    ]
    session.add_all(
        VerificationLog(
            observation_id=observation.id,
            attempt=attempt,
            seq=seq,
            step=VerificationStep.CONTENT_MODERATION,
            rule_name="plugin_rule",
            rule_version="7",
            outcome=outcome,
            explanation=explanation,
            details=details,
            duration_ms=5,
        )
        for attempt, seq, outcome, explanation, details in rows
    )
    await session.commit()

    body = await _detail(client, expert, observation.id)

    trail = body["trail"]
    assert [(row["attempt"], row["seq"]) for row in trail] == [(1, 0), (1, 1), (2, 0), (2, 1)]
    assert trail[1]["details"] == {
        "nested": {"kept": 3, "path": None},
        "items": [{"score": 0.5}, None, "plain"],
    }
    assert trail[2]["explanation"] is None
    assert trail[3]["details"] == {"ok": True}
    assert trail[0]["rule_name"] == "plugin_rule"
    assert trail[0]["rule_version"] == "7"
    assert trail[0]["duration_ms"] == 5
    _assert_private(body)


async def test_a_sensitive_observation_shows_only_the_res6_region(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    assert observation.grid_resolution == 6

    body = await _detail(client, expert, observation.id)

    latitude, longitude = cell_center(observation.generalized_grid_id)
    assert body["location"] == {
        "region": {
            "h3": cell_to_str(observation.generalized_grid_id),
            "resolution": 6,
            "center": {"latitude": latitude, "longitude": longitude},
        },
        "public": None,
    }
    # The dedicated privacy proof: no number near the raw point, no altitude,
    # no EXIF and no original anywhere in the document.
    _assert_private(body)


@pytest.mark.parametrize(
    ("requested", "is_sensitive", "with_species"),
    [
        # No species yet (every expert_review row): region, even for an exact,
        # non-sensitive request stored at the finer resolution 7.
        (LocationVisibility.EXACT, False, False),
        (LocationVisibility.GENERALIZED, False, False),
        # Hidden: only the region, whatever the species.
        (LocationVisibility.HIDDEN, False, True),
        (LocationVisibility.HIDDEN, True, False),
        # Sensitive with a species: region.
        (LocationVisibility.EXACT, True, True),
    ],
)
async def test_unidentified_hidden_or_sensitive_locations_show_the_region(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    expert: Account,
    requested: LocationVisibility,
    is_sensitive: bool,
    with_species: bool,
) -> None:
    species_id = (await create_species(session)).id if with_species else None
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        requested=requested,
        is_location_sensitive=is_sensitive,
        species_id=species_id,
    )

    body = await _detail(client, expert, observation.id)

    region_cell = parent_cell(observation.generalized_grid_id, 6)
    assert body["location"]["public"] is None
    assert body["location"]["region"]["h3"] == cell_to_str(region_cell)
    assert body["location"]["region"]["resolution"] == 6
    latitude, longitude = cell_center(region_cell)
    assert body["location"]["region"]["center"] == {"latitude": latitude, "longitude": longitude}
    _assert_private(body)


@pytest.mark.parametrize("requested", [LocationVisibility.EXACT, LocationVisibility.GENERALIZED])
async def test_an_identified_non_sensitive_location_shows_the_public_representation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    expert: Account,
    requested: LocationVisibility,
) -> None:
    species = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        requested=requested,
        is_location_sensitive=False,
        species_id=species.id,
        latitude=ISTANBUL_LATITUDE,
        longitude=ISTANBUL_LONGITUDE,
    )

    body = await _detail(client, expert, observation.id)

    expected = public_location(await load_observation(session, observation.id))
    assert body["location"] == {
        "region": None,
        "public": {
            "visibility": requested.value,
            "latitude": expected.latitude,
            "longitude": expected.longitude,
            "public_altitude_m": expected.public_altitude_m,
            "cell": {"h3": expected.cell, "resolution": expected.cell_resolution},
        },
    }
    assert body["location"]["public"]["cell"]["resolution"] == 7
    if requested is LocationVisibility.GENERALIZED:
        assert body["location"]["public"]["public_altitude_m"] is None


async def test_similar_images_come_with_their_observations(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    api_settings: Settings,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    photo = await create_processed_media(
        session, owner_id=observer.id, seed=3, settings=api_settings
    )
    observation = await create_review_observation(
        session, user_id=observer.id, media_id=photo.media_id
    )
    copy = await create_processed_media(
        session, owner_id=stranger.id, data=reencoded(3), settings=api_settings
    )
    earlier = await create_observation(
        session,
        user_id=stranger.id,
        media_id=copy.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
    )
    reference = await create_processed_media(
        session,
        purpose=MediaPurpose.SPECIES_REFERENCE,
        data=image_bytes(3, fmt="PNG"),
        content_type="image/png",
        settings=api_settings,
    )

    body = await _detail(client, expert, observation.id)

    similar = body["similar"]
    assert 2 <= len(similar) <= 3
    by_purpose = {item["purpose"]: item for item in similar[:2]}
    assert set(by_purpose) == {"observation", "species_reference"}
    near = by_purpose["observation"]
    assert near["observation_id"] == str(earlier.id)
    assert near["observation_status"] == "verified"
    assert near["observation_deleted"] is False
    assert near["phash_distance"] <= 6
    assert near["dhash_distance"] <= 8
    assert near["similarity"] > 0.97
    ref = by_purpose["species_reference"]
    assert ref["observation_id"] is None
    assert ref["observation_status"] is None
    assert ref["observation_deleted"] is None
    assert ref["similarity"] > 0.97
    assert str(reference.media_id) not in str(body)
    assert str(copy.media_id) not in str(body)
    _assert_private(body)


async def test_a_similar_deleted_observation_is_flagged(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    api_settings: Settings,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    photo = await create_processed_media(
        session, owner_id=observer.id, seed=4, settings=api_settings
    )
    observation = await create_review_observation(
        session, user_id=observer.id, media_id=photo.media_id
    )
    copy = await create_processed_media(
        session, owner_id=stranger.id, data=reencoded(4), settings=api_settings
    )
    deleted = await create_observation(
        session, user_id=stranger.id, media_id=copy.media_id, deleted=True
    )

    (item,) = (await _detail(client, expert, observation.id))["similar"]

    assert item["observation_id"] == str(deleted.id)
    assert item["observation_status"] == "pending"
    assert item["observation_deleted"] is True


async def test_an_observation_without_trail_or_processed_photo(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(
        session, user_id=observer.id, with_trail=False, confidence_score=None
    )

    body = await _detail(client, expert, observation.id)

    assert body["display_url"] is None
    assert body["thumb_url"] is None
    assert body["predictions"] == []
    assert body["habitat"] is None
    assert body["external_reference"] is None
    assert body["trail"] == []
    assert body["similar"] == []
    assert body["reasons"] == []


async def test_a_skipped_habitat_check_is_summarised_without_a_result(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)

    body = await _detail(client, expert, observation.id)

    assert body["habitat"] == {
        "outcome": "skipped",
        "score": None,
        "explanation": "no species was decided",
        "species_id": None,
        "inside": None,
        "distance_km": None,
        "in_season": None,
    }
    assert body["external_reference"]["outcome"] == "skipped"
    assert body["external_reference"]["source"] == "mock"
    assert body["external_reference"]["matched"] is None
