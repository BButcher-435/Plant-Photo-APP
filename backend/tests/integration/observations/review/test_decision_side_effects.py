"""After a decision is committed: the photo moves to the right bucket, the relay is kicked.

Photos stay private until verified (15.3): an approval of public content
makes the derivatives public, a rejection (or non-public content) keeps or
makes them private. A failed move is logged; the decision stands.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.storage import Bucket
from app.events import publisher
from app.modules.media.processing import ProcessedMedia
from app.modules.observations import review_router
from tests.factories.media import create_processed_media
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.review import create_review_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_media, load_observation
from tests.logs import capture_module_logs
from tests.privacy import assert_no_raw_location

URL = "/api/v1/review/observations"


async def _buckets(session: AsyncSession, media_id: uuid.UUID) -> set[str]:
    asset = await load_media(session, media_id)
    return {location["bucket"] for location in asset.variants.values()}


async def _decide(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: Account,
    observation_id: uuid.UUID,
    **body: object,
) -> httpx.Response:
    version = (await load_observation(session, observation_id)).version_id
    return await client.post(
        f"{URL}/{observation_id}/decision",
        headers=account.headers,
        json={"version_id": version, **body},
    )


async def _photo(
    session: AsyncSession,
    settings: Settings,
    owner: Account,
    *,
    seed: int,
    visibility: ContentVisibility = ContentVisibility.PRIVATE,
) -> ProcessedMedia:
    return await create_processed_media(
        session, owner_id=owner.id, seed=seed, visibility=visibility, settings=settings
    )


async def test_approving_public_content_publishes_the_photo(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    photo = await _photo(session, api_settings, observer, seed=31)
    observation = await create_review_observation(
        session, user_id=observer.id, media_id=photo.media_id, predicted_species_id=species.id
    )
    assert await _buckets(session, photo.media_id) == {Bucket.ORIGINALS.value}

    response = await _decide(client, session, expert, observation.id, action="approve")

    assert response.status_code == 200, response.text
    assert await _buckets(session, photo.media_id) == {Bucket.PUBLIC.value}
    # Everyone can now see the verified observation, with public derivatives.
    public = await client.get(f"/api/v1/observations/{observation.id}", headers=stranger.headers)
    assert public.status_code == 200
    assert api_settings.storage.public_bucket in public.json()["media"]["display_url"]
    assert "X-Amz-Signature=" not in public.json()["media"]["display_url"]


@pytest.mark.parametrize("visibility", [ContentVisibility.FOLLOWERS, ContentVisibility.PRIVATE])
async def test_approving_non_public_content_keeps_the_photo_private(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    expert: Account,
    visibility: ContentVisibility,
) -> None:
    species = await create_species(session)
    photo = await _photo(session, api_settings, observer, seed=32)
    observation = await create_review_observation(
        session,
        user_id=observer.id,
        media_id=photo.media_id,
        predicted_species_id=species.id,
        visibility=visibility,
    )

    response = await _decide(client, session, expert, observation.id, action="approve")

    assert response.status_code == 200, response.text
    assert await _buckets(session, photo.media_id) == {Bucket.ORIGINALS.value}


async def test_rejecting_makes_a_public_photo_private(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    expert: Account,
) -> None:
    # A photo left in the public bucket (e.g. by an interrupted earlier move).
    photo = await _photo(
        session, api_settings, observer, seed=33, visibility=ContentVisibility.PUBLIC
    )
    observation = await create_review_observation(
        session, user_id=observer.id, media_id=photo.media_id
    )
    assert await _buckets(session, photo.media_id) == {Bucket.PUBLIC.value}

    response = await _decide(
        client, session, expert, observation.id, action="reject", rejection_reason="other"
    )

    assert response.status_code == 200, response.text
    assert await _buckets(session, photo.media_id) == {Bucket.ORIGINALS.value}


async def test_a_failed_photo_move_is_logged_and_the_decision_stands(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    *,
    observer: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    photo = await _photo(session, api_settings, observer, seed=34)
    observation = await create_review_observation(
        session, user_id=observer.id, media_id=photo.media_id, predicted_species_id=species.id
    )

    async def storage_down(*_: object, **__: object) -> bool:
        raise ConnectionError

    monkeypatch.setattr(review_router, "sync_media_visibility", storage_down)
    with capture_module_logs(review_router) as logs:
        response = await _decide(client, session, expert, observation.id, action="approve")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "verified"
    assert await _buckets(session, photo.media_id) == {Bucket.ORIGINALS.value}
    (warning,) = [entry for entry in logs if entry["log_level"] == "warning"]
    assert warning["event"] == "review_media_visibility_failed"
    assert warning["observation_id"] == str(observation.id)
    assert warning["error_type"] == "ConnectionError"
    (info,) = [entry for entry in logs if entry["event"] == "observation_reviewed"]
    assert info["action"] == "approve"
    assert info["status"] == "verified"
    assert info["expert_id"] == str(expert.id)
    assert_no_raw_location(
        logs, latitude=SPIL_LATITUDE, longitude=SPIL_LONGITUDE, altitude_m=SPIL_ALTITUDE_M
    )


class TestRelayKicks:
    @pytest.fixture
    def api_settings(self, api_settings: Settings) -> Settings:
        return api_settings.model_copy(
            update={"outbox": api_settings.outbox.model_copy(update={"kick_on_commit": True})}
        )

    @pytest.fixture
    def kicks(self, monkeypatch: pytest.MonkeyPatch) -> list[Settings | None]:
        """Relay requests made after responses (the broker is never contacted)."""
        requested: list[Settings | None] = []

        async def record(settings: Settings | None = None, **_: object) -> bool:
            requested.append(settings)
            return True

        monkeypatch.setattr(publisher, "request_relay", record)
        return requested

    async def test_a_decision_kicks_the_relay_once(
        self,
        client: httpx.AsyncClient,
        session: AsyncSession,
        *,
        observer: Account,
        expert: Account,
        kicks: list[Settings | None],
    ) -> None:
        observation = await create_review_observation(session, user_id=observer.id)

        response = await _decide(
            client, session, expert, observation.id, action="reject", rejection_reason="other"
        )

        assert response.status_code == 200, response.text
        assert len(kicks) == 1

    async def test_a_refused_decision_does_not_kick_the_relay(
        self,
        client: httpx.AsyncClient,
        session: AsyncSession,
        *,
        observer: Account,
        expert: Account,
        kicks: list[Settings | None],
    ) -> None:
        observation = await create_review_observation(session, user_id=observer.id)

        response = await _decide(client, session, expert, observation.id, action="approve")

        assert response.status_code == 422
        assert kicks == []
