"""The EXIF location consistency rule end to end (contract 16.7).

A photo whose EXIF GPS position lies about 200 km from the submitted point
is sent to expert review with ``exif_location_mismatch``; the review queue
item and the decision screen show the reason and the distance rounded to
5 km, never a coordinate of either point. A photo taken near the submitted
point is verified automatically.
"""

from __future__ import annotations

from typing import Any, Final

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import UserRole
from app.modules.observations.enums import ObservationStatus, StepOutcome
from app.modules.observations.verification.builtin_rules import (
    LOCATION_CONSISTENCY_RULE,
    REASON_EXIF_LOCATION_MISMATCH,
)
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from tests.factories.media import image_bytes
from tests.factories.species import create_anemone_coronaria
from tests.factories.verification import (
    SPIL_POINT,
    create_submission,
    load_observation,
    verification_logs,
)
from tests.integration.api4.helpers import API, AccountFactory
from tests.privacy import assert_no_raw_location

# About 200 km north of the submitted Spil Dagi point (the Marmara coast).
FAR_GPS: Final = (40.3791, 27.4592)
# About 3 km from the submitted point.
NEAR_GPS: Final = (38.6003, 27.4851)


def _assert_no_point(document: Any) -> None:
    for latitude, longitude in ((SPIL_POINT.latitude, SPIL_POINT.longitude), FAR_GPS):
        assert_no_raw_location(
            document, latitude=latitude, longitude=longitude, altitude_m=SPIL_POINT.altitude_m
        )


@pytest.fixture
def deps(worker_resources: Settings) -> VerificationDeps:
    return VerificationDeps.create(worker_resources)


async def test_a_photo_taken_far_away_goes_to_review_with_a_rounded_distance(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: AccountFactory,
    worker_resources: Settings,
    deps: VerificationDeps,
) -> None:
    author = await account()
    expert = await account(role=UserRole.EXPERT, specialties=("flower",))
    anemone = await create_anemone_coronaria(session)
    submission = await create_submission(
        session,
        user_id=author.id,
        suggested=anemone,
        data=image_bytes(31, gps=FAR_GPS),
        settings=worker_resources,
    )

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.EXPERT_REVIEW
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    (log,) = [
        log
        for log in await verification_logs(session, submission.observation_id)
        if log.rule_name == LOCATION_CONSISTENCY_RULE
    ]
    assert log.outcome is StepOutcome.FAILED
    assert log.score is None
    assert log.details == {
        "distance_km": 200,
        "tolerance_km": worker_resources.verification.exif_location_tolerance_km,
    }

    queue = await client.get(f"{API}/review/queue", headers=expert.headers)
    assert queue.status_code == 200, queue.text
    (item,) = queue.json()["items"]
    assert item["observation_id"] == str(submission.observation_id)
    assert REASON_EXIF_LOCATION_MISMATCH in item["reasons"]
    assert item["exif_distance_km"] == 200
    _assert_no_point(queue.json())

    detail = await client.get(
        f"{API}/review/observations/{submission.observation_id}", headers=expert.headers
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert REASON_EXIF_LOCATION_MISMATCH in body["reasons"]
    assert body["exif_distance_km"] == 200
    (row,) = [entry for entry in body["trail"] if entry["rule_name"] == LOCATION_CONSISTENCY_RULE]
    assert row["outcome"] == "failed"
    assert row["details"] == {
        "distance_km": 200,
        "tolerance_km": worker_resources.verification.exif_location_tolerance_km,
    }
    _assert_no_point(body)


async def test_a_photo_taken_nearby_is_verified_automatically(
    session: AsyncSession,
    account: AccountFactory,
    worker_resources: Settings,
    deps: VerificationDeps,
) -> None:
    author = await account()
    anemone = await create_anemone_coronaria(session)
    submission = await create_submission(
        session,
        user_id=author.id,
        suggested=anemone,
        data=image_bytes(32, gps=NEAR_GPS),
        settings=worker_resources,
    )

    result = await handle_observation_submitted(submission.envelope, deps=deps)

    assert result is HandlingResult.VERIFIED
    (log,) = [
        log
        for log in await verification_logs(session, submission.observation_id)
        if log.rule_name == LOCATION_CONSISTENCY_RULE
    ]
    assert log.outcome is StepOutcome.PASSED
    assert log.details["distance_km"] == 5
