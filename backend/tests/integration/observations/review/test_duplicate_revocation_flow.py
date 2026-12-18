"""The real pipeline verifies a later copy first; approving the original revokes it.

The later copy is processed before the earlier photo has hashes, so it
passes its duplicate check and is verified; the earlier observation then
sees the accepted copy and goes to expert review (``duplicate_conflict``).
The expert approves the earlier one through the review API: the copy is
revoked in the same transaction and its photo leaves the public bucket.
"""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.events.consumer import parse_envelope
from app.events.events import ObservationVerificationRevoked
from app.events.publisher import build_envelope
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.observations.verification.rules import Prediction
from tests.factories.species import create_anemone_coronaria
from tests.factories.verification import (
    SPIL_POINT,
    ScriptedClassifier,
    create_submission,
    load_observation,
)
from tests.integration.observations.conftest import Account
from tests.integration.observations.review.duplicates import (
    PRIVATE_BUCKET,
    PUBLIC_BUCKET,
    at,
    buckets,
    events_of,
)
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review"


def _assert_private(document: object) -> None:
    assert_no_raw_location(
        document,
        latitude=SPIL_POINT.latitude,
        longitude=SPIL_POINT.longitude,
        altitude_m=SPIL_POINT.altitude_m,
    )


async def test_approving_the_original_revokes_the_copy_the_pipeline_verified_first(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    anemone = await create_anemone_coronaria(session)
    original = await create_submission(
        session,
        user_id=observer.id,
        suggested=anemone,
        seed=71,
        created_at=at(0),
        settings=api_settings,
    )
    copy = await create_submission(
        session,
        user_id=stranger.id,
        suggested=anemone,
        seed=71,
        created_at=at(5),
        settings=api_settings,
    )
    deps = VerificationDeps.create(
        api_settings, classifier=ScriptedClassifier([Prediction(anemone.id, None, 0.9)])
    )
    # The copy is processed first: the original photo has no hashes yet.
    assert await handle_observation_submitted(copy.envelope, deps=deps) is (HandlingResult.VERIFIED)
    assert await handle_observation_submitted(original.envelope, deps=deps) is (
        HandlingResult.EXPERT_REVIEW
    )
    assert await buckets(session, copy.media_id) == PUBLIC_BUCKET

    detail = await client.get(
        f"{URL}/observations/{original.observation_id}", headers=expert.headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["reasons"] == ["duplicate_conflict"]
    assert {
        (item["observation_id"], item["observation_status"]) for item in detail.json()["similar"]
    } >= {(str(copy.observation_id), "verified")}

    decision = await client.post(
        f"{URL}/observations/{original.observation_id}/decision",
        headers=expert.headers,
        json={"action": "approve", "version_id": detail.json()["version_id"]},
    )

    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "verified"
    assert decision.json()["duplicate_copies"] == [
        {"observation_id": str(copy.observation_id), "action": "revoked"}
    ]
    _assert_private(decision.json())

    approved = await load_observation(session, original.observation_id)
    assert approved.status is ObservationStatus.VERIFIED
    assert approved.species_id == anemone.id
    revoked = await load_observation(session, copy.observation_id)
    assert revoked.status is ObservationStatus.REJECTED
    assert revoked.rejection_reason is RejectionReason.DUPLICATE
    assert revoked.duplicate_of_id == original.observation_id
    assert revoked.species_id is None
    assert revoked.is_location_sensitive is True
    assert revoked.location_visibility is LocationVisibility.GENERALIZED
    assert revoked.grid_resolution == 6

    events = await events_of(session, copy.observation_id)
    assert [event.event_type for event in events] == [
        "observation.submitted",
        "observation.verified",
        "observation.verification_revoked",
    ]
    _, event = parse_envelope(build_envelope(events[-1]))
    assert isinstance(event, ObservationVerificationRevoked)
    assert event.original_observation_id == original.observation_id
    assert event.species_id == anemone.id
    assert event.user_id == stranger.id
    _assert_private([row.payload for row in events])

    assert await buckets(session, copy.media_id) == PRIVATE_BUCKET
    assert await buckets(session, original.media_id) == PUBLIC_BUCKET
    hidden = await client.get(f"/api/v1/observations/{copy.observation_id}")
    assert hidden.status_code == 404
    shown = await client.get(f"/api/v1/observations/{original.observation_id}")
    assert shown.status_code == 200
    _assert_private(shown.json())
