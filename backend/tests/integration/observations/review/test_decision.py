"""``POST /review/observations/{id}/decision``: the three actions and their effects.

Effects in one transaction: status, species, deciding expert,
``verification_method = expert``, the sensitivity snapshot with the
re-generalised location, an ``expert_decision`` log row and the outbox
event. Concurrency is in ``test_decision_concurrency.py``, photo moves and
relay kicks in ``test_decision_side_effects.py``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LocationVisibility
from app.events.models import OutboxEvent
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.geo import cell_center, latlng_to_cell
from app.modules.observations.models import Observation, VerificationLog
from tests.factories.observations import (
    ISTANBUL_LATITUDE,
    ISTANBUL_LONGITUDE,
    SPIL_ALTITUDE_M,
    SPIL_LATITUDE,
    SPIL_LONGITUDE,
)
from tests.factories.review import TrailPrediction, create_review_observation
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation, outbox_events, raw_point
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review/observations"


async def _decide(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID, **body: Any
) -> httpx.Response:
    return await client.post(f"{URL}/{observation_id}/decision", headers=account.headers, json=body)


async def _version(session: AsyncSession, observation_id: uuid.UUID) -> int:
    return (await load_observation(session, observation_id)).version_id


async def _decision_logs(session: AsyncSession, observation_id: uuid.UUID) -> list[VerificationLog]:
    rows = list(
        await session.scalars(
            sa.select(VerificationLog)
            .where(
                VerificationLog.observation_id == observation_id,
                VerificationLog.step == VerificationStep.EXPERT_DECISION,
            )
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


async def _assert_unchanged(
    session: AsyncSession, observation: Observation, *, version: int
) -> None:
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.EXPERT_REVIEW
    assert stored.version_id == version
    assert stored.species_id is None
    assert await _decision_logs(session, observation.id) == []
    assert await outbox_events(session) == []


async def test_approve_verifies_the_predicted_species(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    suggested = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=anemone.id,
        suggested_species_id=suggested.id,
        confidence_score=0.61,
    )
    version = await _version(session, observation.id)
    before = datetime.now(UTC)

    response = await _decide(client, expert, observation.id, action="approve", version_id=version)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["observation_id"] == str(observation.id)
    assert body["status"] == "verified"
    assert body["species"]["id"] == str(anemone.id)
    assert body["species"]["common_name_tr"] == "Anemon lalesi"
    assert body["rejection_reason"] is None
    assert body["verification_method"] == "expert"
    assert body["is_location_sensitive"] is True
    assert body["version_id"] == version + 1
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.VERIFIED
    assert stored.species_id == anemone.id
    assert stored.verified_by_id == expert.id
    assert stored.verification_method is VerificationMethod.EXPERT
    assert stored.verified_at is not None
    assert stored.verified_at >= before
    assert datetime.fromisoformat(body["verified_at"]) == stored.verified_at
    assert stored.version_id == version + 1
    # Unchanged audit values of the automatic run.
    assert stored.predicted_species_id == anemone.id
    assert stored.confidence_score == pytest.approx(0.61)
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def test_approve_falls_back_to_the_suggested_species(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    suggested = await create_species(session)
    observation = await create_review_observation(
        session, user_id=observer.id, suggested_species_id=suggested.id, reasons=("no_prediction",)
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="approve",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    assert response.json()["species"]["id"] == str(suggested.id)
    assert (await load_observation(session, observation.id)).species_id == suggested.id


async def test_approve_without_a_predicted_or_suggested_species_is_rejected(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(client, expert, observation.id, action="approve", version_id=version)

    assert response.status_code == 422
    assert response.json()["code"] == "species_required"
    await _assert_unchanged(session, observation, version=version)


async def test_approve_refuses_a_retired_predicted_species(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    retired = await create_species(session, is_active=False)
    suggested = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=retired.id,
        suggested_species_id=suggested.id,
    )
    version = await _version(session, observation.id)

    response = await _decide(client, expert, observation.id, action="approve", version_id=version)

    # The expert approved the prediction they saw; no silent fallback.
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_species"
    await _assert_unchanged(session, observation, version=version)


async def test_correct_and_approve_verifies_the_given_species(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    predicted = await create_species(session)
    corrected = await create_species(session, scientific_name="Tulipa orphanidea")
    observation = await create_review_observation(
        session, user_id=observer.id, predicted_species_id=predicted.id
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="correct_and_approve",
        species_id=str(corrected.id),
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    assert response.json()["species"]["scientific_name"] == "Tulipa orphanidea"
    stored = await load_observation(session, observation.id)
    assert stored.species_id == corrected.id
    assert stored.predicted_species_id == predicted.id
    assert stored.verification_method is VerificationMethod.EXPERT


@pytest.mark.parametrize("retired", [True, False])
async def test_correct_and_approve_needs_an_active_existing_species(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    expert: Account,
    retired: bool,
) -> None:
    species_id = (await create_species(session, is_active=False)).id if retired else uuid.uuid4()
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="correct_and_approve",
        species_id=str(species_id),
        version_id=version,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_species"
    await _assert_unchanged(session, observation, version=version)


@pytest.mark.parametrize("action", ["approve", "correct_and_approve"])
async def test_an_expert_confirms_only_species_of_their_specialties(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    expert: Account,
    action: str,
) -> None:
    # An uncategorised observation is visible to every expert, but the flower
    # expert may not confirm an insect: another expert decides it.
    insect = await create_species(session, category_code="insect", scientific_name="Rosalia alpina")
    observation = await create_review_observation(
        session, user_id=observer.id, category_code=None, predicted_species_id=insect.id
    )
    version = await _version(session, observation.id)
    body: dict[str, Any] = {"action": action, "version_id": version}
    if action == "correct_and_approve":
        body["species_id"] = str(insect.id)

    response = await _decide(client, expert, observation.id, **body)

    assert response.status_code == 422
    assert response.json()["code"] == "species_outside_specialty"
    await _assert_unchanged(session, observation, version=version)


async def test_an_expert_can_reject_an_observation_outside_their_specialties(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    insect = await create_species(session, category_code="insect", scientific_name="Rosalia alpina")
    observation = await create_review_observation(
        session, user_id=observer.id, category_code=None, predicted_species_id=insect.id
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="misidentified",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    assert (await load_observation(session, observation.id)).status is ObservationStatus.REJECTED


async def test_reject_records_the_reason(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="misidentified",
        version_id=version,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "rejected"
    assert body["species"] is None
    assert body["rejection_reason"] == "misidentified"
    assert body["verified_at"] is None
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.REJECTED
    assert stored.rejection_reason is RejectionReason.MISIDENTIFIED
    assert stored.verification_method is VerificationMethod.EXPERT
    assert stored.verified_by_id == expert.id
    assert stored.verified_at is None
    assert stored.species_id is None


async def test_approve_accepts_the_contract_body_with_null_members(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await create_review_observation(
        session, user_id=observer.id, predicted_species_id=anemone.id
    )
    version = await _version(session, observation.id)

    # One client DTO for all three buttons: unused members are sent as null.
    response = await _decide(
        client,
        expert,
        observation.id,
        action="approve",
        species_id=None,
        rejection_reason=None,
        comment=None,
        version_id=version,
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "verified"
    assert response.json()["species"]["id"] == str(anemone.id)


async def test_reject_accepts_the_contract_body_with_null_members(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        species_id=None,
        rejection_reason="duplicate",
        comment=None,
        version_id=version,
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    assert response.json()["rejection_reason"] == "duplicate"


async def test_correct_and_approve_accepts_a_null_rejection_reason(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    corrected = await create_species(session)
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="correct_and_approve",
        species_id=str(corrected.id),
        rejection_reason=None,
        comment=None,
        version_id=version,
    )

    assert response.status_code == 200, response.text
    assert response.json()["species"]["id"] == str(corrected.id)


@pytest.mark.parametrize(
    "body",
    [
        {"action": "reject", "version_id": 1},
        {"action": "correct_and_approve", "version_id": 1},
        {
            "action": "reject",
            "version_id": 1,
            "rejection_reason": "other",
            "species_id": str(uuid.UUID(int=1)),
        },
        {"action": "approve"},
        {"action": "approve", "version_id": 0},
        {"action": "approve", "version_id": 1, "species_id": str(uuid.UUID(int=1))},
        {"action": "reject", "version_id": 1, "rejection_reason": "boring"},
        {"action": "promote", "version_id": 1},
        {"action": "approve", "version_id": 1, "comment": "x" * 1001},
        {"action": "approve", "version_id": 1, "comment": "bad\x00byte"},
        {"action": "approve", "version_id": 1, "comment": "spoof\u202eed"},
        {"action": "approve", "version_id": 1, "latitude": 38.61},
    ],
)
async def test_malformed_decisions_are_rejected_without_effect(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    expert: Account,
    body: dict[str, Any],
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)

    response = await _decide(client, expert, observation.id, **body)

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"
    # Validation errors never echo the submitted values.
    assert "38.61" not in response.text
    await _assert_unchanged(session, observation, version=version)


async def test_verification_takes_the_species_sensitivity_and_regeneralises(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    common = await create_species(session)
    assert common.is_location_sensitive is False
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=common.id,
        latitude=ISTANBUL_LATITUDE,
        longitude=ISTANBUL_LONGITUDE,
        altitude_m=41.5,
    )
    before = await load_observation(session, observation.id)
    assert before.location_visibility is LocationVisibility.GENERALIZED
    assert before.grid_resolution == 6

    response = await _decide(
        client, expert, observation.id, action="approve", version_id=before.version_id
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_location_sensitive"] is False
    stored = await load_observation(session, observation.id)
    # Not sensitive: the requested exact location applies, raw point public.
    assert stored.is_location_sensitive is False
    assert stored.location_visibility is LocationVisibility.EXACT
    assert stored.grid_resolution == 7
    assert stored.generalized_grid_id == latlng_to_cell(ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE, 7)
    assert stored.public_altitude_m == 41.5
    assert raw_point(stored) == (ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE)


async def test_verification_of_a_sensitive_species_keeps_the_res6_generalisation(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=anemone.id,
        is_location_sensitive=False,
        requested=LocationVisibility.EXACT,
    )
    before = await load_observation(session, observation.id)
    assert before.grid_resolution == 7

    response = await _decide(
        client, expert, observation.id, action="approve", version_id=before.version_id
    )

    assert response.status_code == 200, response.text
    stored = await load_observation(session, observation.id)
    assert stored.is_location_sensitive is True
    assert stored.location_visibility is LocationVisibility.GENERALIZED
    assert stored.grid_resolution == 6
    assert stored.generalized_grid_id == latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 6)
    assert stored.public_altitude_m is None
    assert stored.public_location is not None


async def test_rejection_fails_closed_on_sensitivity(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        is_location_sensitive=False,
        latitude=ISTANBUL_LATITUDE,
        longitude=ISTANBUL_LONGITUDE,
    )
    before = await load_observation(session, observation.id)
    assert before.location_visibility is LocationVisibility.EXACT

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="not_nature",
        version_id=before.version_id,
    )

    assert response.status_code == 200, response.text
    stored = await load_observation(session, observation.id)
    assert stored.is_location_sensitive is True
    assert stored.location_visibility is LocationVisibility.GENERALIZED
    assert stored.grid_resolution == 6
    assert stored.public_altitude_m is None
    cell = latlng_to_cell(ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE, 6)
    assert stored.generalized_grid_id == cell
    assert stored.requested_location_visibility is LocationVisibility.EXACT
    assert cell_center(cell) != (ISTANBUL_LATITUDE, ISTANBUL_LONGITUDE)


async def test_a_hidden_location_stays_hidden(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    common = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=common.id,
        requested=LocationVisibility.HIDDEN,
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="approve",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    stored = await load_observation(session, observation.id)
    assert stored.location_visibility is LocationVisibility.HIDDEN
    assert stored.public_location is None
    assert stored.grid_resolution == 7


@pytest.mark.parametrize(
    ("attempts", "with_trail", "expected"),
    [(2, True, (2, 6)), (1, True, (1, 6)), (0, False, (1, 0)), (3, False, (3, 0))],
)
async def test_the_decision_log_row_continues_the_last_attempt(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    expert: Account,
    attempts: int,
    with_trail: bool,
    expected: tuple[int, int],
) -> None:
    species = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=species.id,
        attempts=attempts,
        with_trail=with_trail,
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="approve",
        comment="  Leaf veins\r\nlook typical.  ",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    (row,) = await _decision_logs(session, observation.id)
    assert (row.attempt, row.seq) == expected
    assert row.rule_name == "expert_decision"
    assert row.rule_version == "1"
    assert row.outcome is StepOutcome.PASSED
    assert row.actor_id == expert.id
    assert row.score is None
    assert row.weight is None
    assert row.explanation == "approved by an expert"
    assert row.details == {
        "action": "approve",
        "status": "verified",
        "species_id": str(species.id),
        "predicted_species_id": str(species.id),
        "suggested_species_id": None,
        "rejection_reason": None,
        "comment": "Leaf veins\nlook typical.",
        "is_location_sensitive": False,
        "location_visibility": "exact",
        "grid_resolution": 7,
    }


async def test_the_rejection_log_row_records_the_reason_and_a_redacted_comment(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    suggested = await create_species(session)
    observation = await create_review_observation(
        session, user_id=observer.id, suggested_species_id=suggested.id
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="low_quality",
        comment="blurry [parameters: (38.61, 27.45)]",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    (row,) = await _decision_logs(session, observation.id)
    assert row.outcome is StepOutcome.FAILED
    assert row.explanation == "rejected by an expert: low_quality"
    assert row.details["action"] == "reject"
    assert row.details["status"] == "rejected"
    assert row.details["rejection_reason"] == "low_quality"
    assert row.details["species_id"] is None
    assert row.details["suggested_species_id"] == str(suggested.id)
    assert row.details["comment"] == "blurry [parameters: <redacted>]"
    assert row.details["is_location_sensitive"] is True


async def test_a_blank_comment_is_not_stored(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        comment=" \n\t ",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    (row,) = await _decision_logs(session, observation.id)
    assert row.details["comment"] is None


async def test_an_approval_records_observation_verified(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        category_code=None,
        predicted_species_id=anemone.id,
        confidence_score=0.58,
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="approve",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    stored = await load_observation(session, observation.id)
    (event,) = await outbox_events(session)
    assert event.event_type == "observation.verified"
    assert event.aggregate_type == "observation"
    assert event.aggregate_id == str(observation.id)
    assert event.payload == {
        "observation_id": str(observation.id),
        "user_id": str(observer.id),
        "species_id": str(anemone.id),
        # The species' category, not the (missing) category chosen at upload.
        "category_code": "flower",
        "verification_method": "expert",
        "confidence_score": 0.58,
        "is_location_sensitive": True,
        "observed_at": event.payload["observed_at"],
        "verified_at": event.payload["verified_at"],
    }
    assert datetime.fromisoformat(event.payload["observed_at"]) == stored.observed_at
    assert datetime.fromisoformat(event.payload["verified_at"]) == stored.verified_at
    assert_no_raw_location(
        event.payload, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def test_a_correction_does_not_pass_on_the_automatic_score(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    predicted = await create_species(session)
    corrected = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=predicted.id,
        predictions=[TrailPrediction(predicted.id, 0.5)],
        confidence_score=0.5,
    )

    response = await _decide(
        client,
        expert,
        observation.id,
        action="correct_and_approve",
        species_id=str(corrected.id),
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    (event,) = await outbox_events(session, "observation.verified")
    assert event.payload["species_id"] == str(corrected.id)
    assert event.payload["confidence_score"] is None
    assert event.payload["is_location_sensitive"] is False


async def test_a_rejection_records_observation_rejected(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)

    response = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="inappropriate",
        version_id=await _version(session, observation.id),
    )

    assert response.status_code == 200, response.text
    (event,) = await outbox_events(session)
    assert event.event_type == "observation.rejected"
    assert event.payload == {
        "observation_id": str(observation.id),
        "user_id": str(observer.id),
        "rejection_reason": "inappropriate",
        "verification_method": "expert",
    }


async def test_a_decided_observation_leaves_the_scope(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = await _version(session, observation.id)
    first = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        version_id=version,
    )
    assert first.status_code == 200

    again = await _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        version_id=first.json()["version_id"],
    )
    detail = await client.get(f"{URL}/{observation.id}", headers=expert.headers)
    queue = await client.get("/api/v1/review/queue", headers=expert.headers)

    assert (again.status_code, again.json()["code"]) == (404, "observation_not_found")
    assert detail.status_code == 404
    assert queue.json()["items"] == []
    assert len(await _decision_logs(session, observation.id)) == 1
    assert len(list(await session.scalars(sa.select(OutboxEvent)))) == 1
