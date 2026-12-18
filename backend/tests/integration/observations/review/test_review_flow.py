"""The real pipeline sends an observation to expert review; an expert decides in three calls.

The verification handler runs in the test's event loop on the app's
process-wide resources; the trail the review endpoints read is the one the
built-in rules really write.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.core.storage import Bucket
from app.modules.observations.enums import ObservationStatus, StepOutcome, VerificationMethod
from app.modules.observations.geo import cell_center, cell_to_str, latlng_to_cell
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.observations.verification.rules import Prediction
from tests.factories.species import create_anemone_coronaria
from tests.factories.verification import (
    ANKARA_POINT,
    ScriptedClassifier,
    Submission,
    create_submission,
    load_observation,
    outbox_events,
    verification_logs,
)
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_media
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review"


POINT = ANKARA_POINT


def _assert_private(document: object) -> None:
    assert_no_raw_location(
        document, latitude=POINT.latitude, longitude=POINT.longitude, altitude_m=POINT.altitude_m
    )


def _check_queue(document: dict[str, Any], submission: Submission, anemone_id: str) -> None:
    (item,) = document["items"]
    assert item["observation_id"] == str(submission.observation_id)
    assert item["predicted_species"]["id"] == anemone_id
    assert item["predicted_confidence"] == pytest.approx(0.9)
    assert item["suggested_species"]["id"] == anemone_id
    assert item["reasons"] == ["low_confidence"]
    assert item["confidence_score"] == pytest.approx(0.65)
    assert item["is_location_sensitive"] is True
    assert "X-Amz-Signature=" in item["thumb_url"]
    _assert_private(document)


def _check_detail(body: dict[str, Any], anemone_id: str) -> None:
    (prediction,) = body["predictions"]
    assert prediction["species"]["id"] == anemone_id
    assert prediction["scientific_name"] == "Anemone coronaria"
    assert prediction["confidence"] == pytest.approx(0.9)
    habitat = body["habitat"]
    assert habitat["outcome"] == StepOutcome.FAILED.value
    assert habitat["inside"] is False
    assert habitat["in_season"] is True
    assert habitat["species_id"] == anemone_id
    assert 400 <= habitat["distance_km"] <= 500
    assert body["external_reference"]["source"] == "mock"
    assert body["external_reference"]["matched"] is True
    cell = latlng_to_cell(POINT.latitude, POINT.longitude, 6)
    latitude, longitude = cell_center(cell)
    assert body["location"] == {
        "region": {
            "h3": cell_to_str(cell),
            "resolution": 6,
            "center": {"latitude": latitude, "longitude": longitude},
        },
        "public": None,
    }
    assert [row["rule_name"] for row in body["trail"]] == [
        "content_moderation",
        "duplicate_check",
        "visual_recognition",
        "habitat_match",
        "location_consistency",
        "external_reference",
        "aggregate",
    ]
    assert body["trail"][3]["details"]["distance_km"] == habitat["distance_km"]
    _assert_private(body)


async def _check_decided(
    session: AsyncSession, submission: Submission, *, anemone_id: str, expert: Account
) -> None:
    stored = await load_observation(session, submission.observation_id)
    assert stored.status is ObservationStatus.VERIFIED
    assert str(stored.species_id) == anemone_id
    assert stored.verification_method is VerificationMethod.EXPERT
    assert stored.verified_by_id == expert.id
    assert stored.is_location_sensitive is True
    assert stored.location_visibility is LocationVisibility.GENERALIZED
    assert stored.grid_resolution == 6
    logs = await verification_logs(session, submission.observation_id)
    assert [(log.attempt, log.seq, log.rule_name) for log in logs][-2:] == [
        (1, 6, "aggregate"),
        (1, 7, "expert_decision"),
    ]
    assert logs[-1].details["comment"] == "Çiçek tipik."
    events = await outbox_events(session, submission.observation_id)
    assert [event.event_type for event in events] == [
        "observation.submitted",
        "observation.review_requested",
        "observation.verified",
    ]
    assert events[-1].payload["confidence_score"] == pytest.approx(0.65)
    asset = await load_media(session, submission.media_id)
    assert {location["bucket"] for location in asset.variants.values()} == {Bucket.PUBLIC.value}


async def test_an_out_of_range_observation_is_approved_in_three_calls(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    expert: Account,
) -> None:
    anemone = await create_anemone_coronaria(session)
    submission = await create_submission(
        session, user_id=observer.id, point=POINT, suggested=anemone, seed=41, settings=api_settings
    )
    deps = VerificationDeps.create(
        api_settings, classifier=ScriptedClassifier([Prediction(anemone.id, None, 0.9)])
    )
    # Habitat 0 (about 450 km out), recognition 0.9, external 1.0: 0.65 < 0.8.
    result = await handle_observation_submitted(submission.envelope, deps=deps)
    assert result is HandlingResult.EXPERT_REVIEW

    queue = await client.get(f"{URL}/queue", headers=expert.headers)
    assert queue.status_code == 200, queue.text
    _check_queue(queue.json(), submission, str(anemone.id))

    detail = await client.get(
        f"{URL}/observations/{submission.observation_id}", headers=expert.headers
    )
    assert detail.status_code == 200, detail.text
    _check_detail(detail.json(), str(anemone.id))

    decision = await client.post(
        f"{URL}/observations/{submission.observation_id}/decision",
        headers=expert.headers,
        json={
            "action": "approve",
            "version_id": detail.json()["version_id"],
            "comment": "Çiçek tipik.",
        },
    )
    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "verified"
    _assert_private(decision.json())
    await _check_decided(session, submission, anemone_id=str(anemone.id), expert=expert)
