"""``DELETE /observations/{id}``: owner-only soft deletion, ``observation.deleted``,
idempotency, row locking and private photo derivatives."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.core.enums import ContentVisibility
from app.core.storage import Bucket, object_storage
from app.events.enums import OutboxStatus
from app.modules.media import service as media_service
from app.modules.observations import router
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.media import create_processed_media
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_media, load_observation, outbox_events
from tests.logs import capture_module_logs

URL = "/api/v1/observations"
_LOCK_WAIT_TIMEOUT_SECONDS = 10.0


async def test_the_observer_soft_deletes_an_observation(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    observation = await create_observation(session, user_id=observer.id)
    version = observation.version_id

    response = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert response.status_code == 204
    assert response.content == b""
    stored = await load_observation(session, observation.id)
    assert stored.deleted_at is not None
    assert stored.status is ObservationStatus.PENDING
    # Through the ORM: the optimistic lock version moved on.
    assert stored.version_id == version + 1
    (event,) = await outbox_events(session)
    assert event.event_type == "observation.deleted"
    assert event.status is OutboxStatus.PENDING
    assert event.payload == {
        "observation_id": str(observation.id),
        "user_id": str(observer.id),
        "was_verified": False,
    }
    assert (
        await client.get(f"{URL}/{observation.id}", headers=observer.headers)
    ).status_code == 404
    mine = await client.get(f"{URL}/mine", headers=observer.headers)
    assert mine.json()["items"] == []


async def test_deleting_a_verified_observation_says_so_in_the_event(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )

    response = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert response.status_code == 204
    (event,) = await outbox_events(session, "observation.deleted")
    assert event.payload["was_verified"] is True
    assert (await client.get(f"{URL}/{observation.id}")).status_code == 404


async def test_deleting_twice_is_idempotent(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    observation = await create_observation(session, user_id=observer.id)
    first = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)
    deleted_at = (await load_observation(session, observation.id)).deleted_at

    second = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert first.status_code == second.status_code == 204
    stored = await load_observation(session, observation.id)
    assert stored.deleted_at == deleted_at
    assert len(await outbox_events(session, "observation.deleted")) == 1


async def test_only_the_observer_can_delete(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, stranger: Account
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )

    others = await client.delete(f"{URL}/{observation.id}", headers=stranger.headers)
    anonymous = await client.delete(f"{URL}/{observation.id}")
    unknown = await client.delete(f"{URL}/{uuid.uuid4()}", headers=observer.headers)

    # A visible observation of someone else is still "not found" for deletion.
    assert others.status_code == 404
    assert others.json()["code"] == "observation_not_found"
    assert anonymous.status_code == 401
    assert unknown.status_code == 404
    stored = await load_observation(session, observation.id)
    assert stored.deleted_at is None
    assert stored.version_id == observation.version_id
    assert await outbox_events(session) == []


async def test_deletion_makes_the_photo_derivatives_private(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account
) -> None:
    processed = await create_processed_media(session, owner_id=observer.id, seed=31)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
    )
    assert await media_service.set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    keys = [location.key for location in processed.variants.values()]
    for key in keys:
        assert await object_storage.head_object(Bucket.PUBLIC, key) is not None

    response = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert response.status_code == 204
    asset = await load_media(session, processed.media_id)
    assert {location["bucket"] for location in asset.variants.values()} == {"originals"}
    for key in keys:
        assert await object_storage.head_object(Bucket.PUBLIC, key) is None
        assert await object_storage.head_object(Bucket.ORIGINALS, key) is not None


async def test_a_failed_move_does_not_undo_the_deletion_and_a_retry_finishes_it(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processed = await create_processed_media(session, owner_id=observer.id, seed=32)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        media_id=processed.media_id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
    )
    await media_service.set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    real_set_visibility = media_service.set_visibility

    async def storage_down(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("object storage is unreachable")

    monkeypatch.setattr(media_service, "set_visibility", storage_down)
    with capture_module_logs(router) as logs:
        failed = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert failed.status_code == 204
    assert (await load_observation(session, observation.id)).deleted_at is not None
    (warning,) = [entry for entry in logs if entry["log_level"] == "warning"]
    assert warning["event"] == "observation_media_privatise_failed"
    assert warning["error_type"] == "ConnectionError"
    asset = await load_media(session, processed.media_id)
    assert {location["bucket"] for location in asset.variants.values()} == {"public"}

    monkeypatch.setattr(media_service, "set_visibility", real_set_visibility)
    retried = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)

    assert retried.status_code == 204
    asset = await load_media(session, processed.media_id)
    assert {location["bucket"] for location in asset.variants.values()} == {"originals"}
    assert len(await outbox_events(session, "observation.deleted")) == 1


@pytest.fixture
async def locker(api_settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session on its own connection, to hold a row lock while the API waits."""
    engine = create_engine(
        api_settings.database, application_name="circuif-tests-locker", null_pool=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    finally:
        await engine.dispose()


async def _wait_for_api_lock_wait(session: AsyncSession) -> None:
    deadline = time.monotonic() + _LOCK_WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        waiting = await session.scalar(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                " AND application_name = 'circuif-api' AND wait_event_type = 'Lock'"
            )
        )
        await session.commit()
        if waiting:
            return
        await asyncio.sleep(0.02)
    pytest.fail("the DELETE request never waited for the row lock")


async def test_deletion_waits_for_a_concurrent_decision_and_sees_its_result(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    observer: Account,
) -> None:
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=observer.id, status=ObservationStatus.PROCESSING
    )
    version = observation.version_id
    # Like the pipeline's finalise step: lock the row, then decide.
    deciding = await locker.scalar(
        sa.select(Observation).where(Observation.id == observation.id).with_for_update()
    )
    assert deciding is not None

    deletion = asyncio.create_task(
        client.delete(f"{URL}/{observation.id}", headers=observer.headers)
    )
    await _wait_for_api_lock_wait(session)
    assert not deletion.done()
    deciding.status = ObservationStatus.VERIFIED
    deciding.species_id = species.id
    await locker.commit()
    response = await asyncio.wait_for(deletion, timeout=10)

    assert response.status_code == 204
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.VERIFIED
    assert stored.deleted_at is not None
    assert stored.version_id == version + 2
    # The deletion read the row after the lock, i.e. the decided state.
    (event,) = await outbox_events(session, "observation.deleted")
    assert event.payload["was_verified"] is True
