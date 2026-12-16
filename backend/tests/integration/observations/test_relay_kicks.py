"""The API asks for an immediate outbox relay run after a commit that recorded events."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events import publisher
from tests.factories.observations import create_observation, submission_body
from tests.integration.observations.conftest import Account

URL = "/api/v1/observations"


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    return api_settings.model_copy(
        update={"outbox": api_settings.outbox.model_copy(update={"kick_on_commit": True})}
    )


@pytest.fixture
def kicks(monkeypatch: pytest.MonkeyPatch) -> list[Settings | None]:
    """Relay requests made after responses (the broker is never contacted)."""
    requested: list[Settings | None] = []

    async def record(settings: Settings | None = None, **_: object) -> bool:
        requested.append(settings)
        return True

    monkeypatch.setattr(publisher, "request_relay", record)
    return requested


async def test_a_submission_kicks_the_relay_once(
    client: httpx.AsyncClient,
    observer: Account,
    uploaded_media: uuid.UUID,
    kicks: list[Settings | None],
    api_settings: Settings,
) -> None:
    first = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    assert first.status_code == 202
    assert kicks == [api_settings]

    # A repeated submission records no event, so nothing needs relaying.
    again = await client.post(URL, json=submission_body(uploaded_media), headers=observer.headers)
    assert again.status_code == 202
    assert kicks == [api_settings]


async def test_a_deletion_kicks_the_relay_only_when_it_recorded_an_event(
    client: httpx.AsyncClient,
    session: AsyncSession,
    observer: Account,
    kicks: list[Settings | None],
) -> None:
    observation = await create_observation(session, user_id=observer.id)

    for _ in range(2):
        response = await client.delete(f"{URL}/{observation.id}", headers=observer.headers)
        assert response.status_code == 204

    assert len(kicks) == 1


async def test_a_rejected_submission_does_not_kick_the_relay(
    client: httpx.AsyncClient,
    observer: Account,
    uploaded_media: uuid.UUID,
    kicks: list[Settings | None],
) -> None:
    response = await client.post(
        URL, json=submission_body(uploaded_media, category_code="dragon"), headers=observer.headers
    )

    assert response.status_code == 422
    assert kicks == []
