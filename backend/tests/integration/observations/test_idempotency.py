"""``POST /observations`` is idempotent per ``media_id``, also under concurrency."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.observations import router, service
from app.modules.observations.models import Observation
from tests.factories.media import image_bytes
from tests.factories.observations import ISTANBUL_LATITUDE, submission_body
from tests.integration.conftest import UploadToPresigned
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import count_observations, outbox_events
from tests.logs import capture_module_logs

URL = "/api/v1/observations"


async def test_a_repeated_submission_answers_with_the_existing_observation(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    # A retry, even with other values, changes nothing.
    second = await client.post(
        URL,
        json=submission_body(uploaded_media, latitude=ISTANBUL_LATITUDE, note="ikinci"),
        headers=observer.headers,
    )

    assert first.status_code == second.status_code == 202
    assert second.json() == first.json()
    assert second.headers["Location"] == first.headers["Location"]
    assert await count_observations(session) == 1
    assert len(await outbox_events(session)) == 1


async def test_the_upload_of_a_deleted_observation_cannot_be_submitted_again(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    deleted = await client.delete(f"{URL}/{first.json()['id']}", headers=observer.headers)
    assert deleted.status_code == 204

    response = await client.post(
        URL, json=submission_body(uploaded_media), headers=observer.headers
    )

    assert response.status_code == 409
    assert response.json()["code"] == "media_already_used"
    assert await count_observations(session) == 1
    assert [event.event_type for event in await outbox_events(session)] == [
        "observation.submitted",
        "observation.deleted",
    ]


async def test_losing_the_insert_race_answers_with_the_winners_observation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    uploaded_media: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    real_find = service.find_by_media
    calls: list[uuid.UUID] = []

    async def stale_find(session: AsyncSession, media_id: uuid.UUID) -> Observation | None:
        # The first look misses the winner (it committed in between); the
        # look after the unique violation finds it.
        calls.append(media_id)
        if len(calls) == 1:
            return None
        return await real_find(session, media_id)

    monkeypatch.setattr(service, "find_by_media", stale_find)

    with capture_module_logs(router) as logs:
        second = await client.post(
            URL, json=submission_body(uploaded_media), headers=observer.headers
        )

    assert len(calls) == 2
    assert [entry["event"] for entry in logs] == ["observation_submitted_concurrently"]
    assert second.status_code == 202, second.text
    assert second.json()["id"] == first.json()["id"]
    assert await count_observations(session) == 1
    assert len(await outbox_events(session)) == 1


Confirm = Callable[..., Awaitable[media_service.MediaBrief]]


async def test_concurrent_submissions_of_one_upload_create_one_observation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    upload_to_presigned: UploadToPresigned,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A pending upload, so the requests also race through its promotion.
    data = image_bytes(11)
    ticket = await media_service.create_upload(
        session,
        owner_id=observer.id,
        purpose=MediaPurpose.OBSERVATION,
        content_type="image/jpeg",
        byte_size=len(data),
    )
    await session.commit()
    await upload_to_presigned(ticket.upload, data, "image/jpeg")
    requests = 4
    arrived = asyncio.Barrier(requests)
    real_confirm: Confirm = media_service.confirm_upload

    async def confirm_together(*args: Any, **kwargs: Any) -> media_service.MediaBrief:
        # Every request has passed the "already submitted?" check before any
        # of them confirms and inserts: all of them race for the insert.
        await asyncio.wait_for(arrived.wait(), timeout=10)
        return await real_confirm(*args, **kwargs)

    monkeypatch.setattr(media_service, "confirm_upload", confirm_together)

    with capture_module_logs(router) as logs:
        responses = await asyncio.gather(
            *(
                client.post(URL, json=submission_body(ticket.media_id), headers=observer.headers)
                for _ in range(requests)
            )
        )

    assert [response.status_code for response in responses] == [202] * requests, [
        response.text for response in responses
    ]
    events = [entry["event"] for entry in logs]
    assert events.count("observation_submitted") == 1
    # Every loser hit uq_observations_media_id and answered with the winner.
    assert events.count("observation_submitted_concurrently") == requests - 1
    assert len({response.json()["id"] for response in responses}) == 1
    assert await count_observations(session) == 1
    (event,) = await outbox_events(session)
    assert event.event_type == "observation.submitted"
    assert event.aggregate_id == responses[0].json()["id"]


async def test_concurrent_submissions_without_coordination_stay_idempotent(
    client: httpx.AsyncClient, session: AsyncSession, observer: Account, uploaded_media: uuid.UUID
) -> None:
    responses = await asyncio.gather(
        *(
            client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
            for _ in range(6)
        )
    )

    assert {response.status_code for response in responses} == {202}
    assert len({response.json()["id"] for response in responses}) == 1
    assert await count_observations(session) == 1
    assert len(await outbox_events(session)) == 1
