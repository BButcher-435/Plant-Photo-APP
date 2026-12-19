"""``GET /review/queue``: order, keyset cursor, filters and the item content."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.pagination import cursor_codec
from app.modules.observations.enums import VerificationStep
from app.modules.observations.models import VerificationLog
from app.modules.observations.service import MINE_CURSOR_SCOPE
from tests.factories.media import create_processed_media
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.review import TrailPrediction, create_review_observation, retry_trail
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.review.conftest import MakeExpert
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review/queue"
BASE_TIME = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)


async def _all_pages(
    client: httpx.AsyncClient, account: Account, *, limit: int, **params: str
) -> list[list[uuid.UUID]]:
    pages: list[list[uuid.UUID]] = []
    cursor: str | None = None
    while True:
        query: dict[str, str | int] = {"limit": limit, **params}
        if cursor is not None:
            query["cursor"] = cursor
        response = await client.get(URL, headers=account.headers, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append([uuid.UUID(item["observation_id"]) for item in body["items"]])
        cursor = body["next_cursor"]
        if cursor is None:
            return pages


async def test_the_queue_is_oldest_first_with_ties_broken_by_id(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    newest = await create_review_observation(
        session, user_id=observer.id, created_at=BASE_TIME + timedelta(hours=2)
    )
    tied = [
        await create_review_observation(session, user_id=observer.id, created_at=BASE_TIME)
        for _ in range(3)
    ]
    oldest = await create_review_observation(
        session, user_id=observer.id, created_at=BASE_TIME - timedelta(days=1)
    )

    pages = await _all_pages(client, expert, limit=2)

    expected = [oldest.id, *sorted(item.id for item in tied), newest.id]
    assert [observation_id for page in pages for observation_id in page] == expected
    assert [len(page) for page in pages] == [2, 2, 1]


async def test_the_category_filter_narrows_within_the_scope(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, make_expert: MakeExpert
) -> None:
    expert = await make_expert(specialties=("flower", "tree"))
    flower = await create_review_observation(session, user_id=observer.id, category_code="flower")
    await create_review_observation(session, user_id=observer.id, category_code="tree")
    await create_review_observation(session, user_id=observer.id, category_code=None)
    insect = await create_review_observation(session, user_id=observer.id, category_code="insect")

    assert await _all_pages(client, expert, limit=20, category="flower") == [[flower.id]]
    # A category outside the specialties stays invisible.
    assert await _all_pages(client, expert, limit=20, category="insect") == [[]]
    assert insect.id not in (await _all_pages(client, expert, limit=20))[0]


async def test_queue_items_carry_what_the_list_screen_needs(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    observer: Account,
    expert: Account,
) -> None:
    anemone = await create_anemone_coronaria(session)
    predicted = await create_species(session, scientific_name="Tulipa sylvestris")
    photo = await create_processed_media(
        session, owner_id=observer.id, seed=11, settings=api_settings
    )
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        media_id=photo.media_id,
        suggested_species_id=anemone.id,
        predicted_species_id=predicted.id,
        predictions=[TrailPrediction(predicted.id, 0.55), TrailPrediction(anemone.id, 0.31)],
        confidence_score=0.47,
        reasons=("conflict", "low_confidence"),
    )

    response = await client.get(URL, headers=expert.headers)

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] is None
    (item,) = body["items"]
    assert item["observation_id"] == str(observation.id)
    assert item["category_code"] == "flower"
    assert item["predicted_species"]["id"] == str(predicted.id)
    assert item["predicted_species"]["scientific_name"] == "Tulipa sylvestris"
    assert item["predicted_confidence"] == pytest.approx(0.55)
    assert item["suggested_species"]["id"] == str(anemone.id)
    assert item["suggested_species"]["common_name_tr"] == "Anemon lalesi"
    assert item["confidence_score"] == pytest.approx(0.47)
    assert item["reasons"] == ["conflict", "low_confidence"]
    assert item["is_location_sensitive"] is True
    # The photo is private until verified: a presigned link to the derivative.
    thumb = item["thumb_url"]
    assert api_settings.storage.originals_bucket in thumb
    assert "derived/" in thumb
    assert "X-Amz-Signature=" in thumb
    assert set(item) == {
        "observation_id",
        "created_at",
        "category_code",
        "thumb_url",
        "predicted_species",
        "predicted_confidence",
        "suggested_species",
        "confidence_score",
        "reasons",
        "exif_distance_km",
        "is_location_sensitive",
    }
    assert_no_raw_location(
        body, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


async def test_items_without_a_trail_or_a_processed_photo_have_empty_summaries(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    await create_review_observation(
        session, user_id=observer.id, confidence_score=None, with_trail=False
    )

    (item,) = (await client.get(URL, headers=expert.headers)).json()["items"]

    assert item["thumb_url"] is None
    assert item["predicted_species"] is None
    assert item["predicted_confidence"] is None
    assert item["suggested_species"] is None
    assert item["confidence_score"] is None
    assert item["reasons"] == []


async def test_reasons_and_confidence_come_from_the_last_attempt(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    species = await create_species(session)
    await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=species.id,
        predictions=[TrailPrediction(species.id, 0.71)],
        reasons=("retries_exhausted",),
        attempts=3,
    )

    (item,) = (await client.get(URL, headers=expert.headers)).json()["items"]

    # Attempts 1 and 2 ended in ERROR rows (retries); they are not summaries.
    assert item["reasons"] == ["retries_exhausted"]
    assert item["predicted_confidence"] == pytest.approx(0.71)


async def test_the_confidence_is_shown_only_for_the_stored_prediction(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    stored = await create_species(session)
    other = await create_species(session)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=stored.id,
        predictions=[TrailPrediction(other.id, 0.66)],
    )
    # The recognition row resolved to another species than the stored one.
    row = await session.scalar(
        sa.select(VerificationLog).where(
            VerificationLog.observation_id == observation.id,
            VerificationLog.step == VerificationStep.VISUAL_RECOGNITION,
        )
    )
    assert row is not None
    row.details = {**row.details, "predicted_species_id": str(other.id)}
    await session.commit()

    (item,) = (await client.get(URL, headers=expert.headers)).json()["items"]

    assert item["predicted_species"]["id"] == str(stored.id)
    assert item["predicted_confidence"] is None


async def test_retry_rows_alone_give_no_reasons(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, expert: Account
) -> None:
    observation = await create_review_observation(session, user_id=observer.id, with_trail=False)
    session.add_all(retry_trail(observation.id, 1))
    await session.commit()

    (item,) = (await client.get(URL, headers=expert.headers)).json()["items"]

    assert item["reasons"] == []


@pytest.mark.parametrize("params", [{"limit": "0"}, {"limit": "101"}, {"category": ""}])
async def test_invalid_query_parameters_are_rejected(
    client: httpx.AsyncClient, expert: Account, params: dict[str, str]
) -> None:
    response = await client.get(URL, headers=expert.headers, params=params)

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


async def test_tampered_and_foreign_cursors_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, expert: Account
) -> None:
    codec = cursor_codec(api_settings.security)
    foreign = codec.encode(MINE_CURSOR_SCOPE, [BASE_TIME, uuid.uuid4()])
    valid = codec.encode("review.queue", [BASE_TIME, uuid.uuid4()])
    tampered = valid[:5] + ("A" if valid[5] != "A" else "B") + valid[6:]

    for cursor in (foreign, tampered, "not-a-cursor"):
        response = await client.get(URL, headers=expert.headers, params={"cursor": cursor})
        assert response.status_code == 422, cursor
        assert response.json()["code"] == "invalid_cursor"
