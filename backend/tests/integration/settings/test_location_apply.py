"""``POST /settings/location-precision/apply`` and the ``observation_privacy`` consumer (9.6, 15.9).

The consumer applies the user's CURRENT preference (never a payload value) to
every live observation in id-ordered batches, one event per changed
observation; requests delivered in any order converge, frozen and banned
owners are applied and deleted owners are skipped.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import LocationVisibility
from app.events.consumer import is_event_claimed
from app.events.events import UserLocationPreferenceApplied
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from app.modules.auth.enums import UserStatus
from app.modules.auth.service import set_account_status
from app.modules.observations import consumers
from app.modules.observations.consumers import (
    OBSERVATION_PRIVACY_CONSUMER,
    ObservationPrivacyDeps,
    PrivacyOutcome,
)
from app.modules.observations.models import Observation
from app.workers.runtime import RetryRequested
from tests.factories.auth import create_user
from tests.factories.observations import create_observation
from tests.factories.settings import set_user_settings
from tests.integration.settings.helpers import API, drain, headers, outbox_payloads


async def _requested(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        sa.select(Observation.id, Observation.requested_location_visibility).where(
            Observation.user_id == user_id
        )
    )
    return {row.id: LocationVisibility(row.requested_location_visibility).value for row in rows}


async def _effective(session: AsyncSession, observation_id: uuid.UUID) -> str:
    value = await session.scalar(
        sa.select(Observation.location_visibility).where(Observation.id == observation_id)
    )
    return LocationVisibility(value).value


async def _apply_rows(session: AsyncSession) -> list[OutboxEvent]:
    rows = await session.scalars(
        sa.select(OutboxEvent)
        .where(OutboxEvent.event_type == "user.location_preference_applied")
        .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
    )
    return list(rows)


def _deps(settings: Settings, budget: float | None = None) -> ObservationPrivacyDeps:
    return ObservationPrivacyDeps(
        session_factory=db.sessionmaker, settings=settings, budget_seconds=budget
    )


async def test_the_current_preference_is_applied_to_every_live_observation(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, owner)
    live = [
        await create_observation(session, user_id=owner.id, is_location_sensitive=False)
        for _ in range(3)
    ]
    already = await create_observation(
        session, user_id=owner.id, requested=LocationVisibility.HIDDEN, is_location_sensitive=False
    )
    deleted = await create_observation(
        session, user_id=owner.id, deleted=True, is_location_sensitive=False
    )
    assert (
        await client.patch(f"{API}/settings", json={"location_precision": "hidden"}, headers=auth)
    ).status_code == 200

    response = await client.post(f"{API}/settings/location-precision/apply", headers=auth)
    await drain(api_settings)

    assert response.status_code == 202
    requested = await _requested(session, owner.id)
    assert {requested[observation.id] for observation in live} == {"hidden"}
    assert requested[already.id] == "hidden"
    assert requested[deleted.id] == "exact"
    for observation in live:
        assert await _effective(session, observation.id) == "hidden"
    changed = await outbox_payloads(session, "observation.visibility_changed")
    assert sorted(event["observation_id"] for event in changed) == sorted(
        str(observation.id) for observation in live
    )


async def test_requests_delivered_in_reverse_order_converge_to_the_current_preference(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, owner)
    observations = [
        await create_observation(session, user_id=owner.id, is_location_sensitive=False)
        for _ in range(2)
    ]
    for preference in ("generalized", "hidden"):
        await client.patch(f"{API}/settings", json={"location_precision": preference}, headers=auth)
        assert (
            await client.post(f"{API}/settings/location-precision/apply", headers=auth)
        ).status_code == 202
    rows = await _apply_rows(session)
    assert len(rows) == 2

    outcomes = [
        await consumers.handle(build_envelope(row), deps=_deps(api_settings))
        for row in reversed(rows)
    ]

    assert outcomes == [PrivacyOutcome.APPLIED, PrivacyOutcome.APPLIED]
    assert set((await _requested(session, owner.id)).values()) == {"hidden"}
    changed = await outbox_payloads(session, "observation.visibility_changed")
    assert len(changed) == len(observations)
    again = await consumers.handle(build_envelope(rows[0]), deps=_deps(api_settings))
    assert again is PrivacyOutcome.DUPLICATE


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED])
async def test_a_request_of_a_frozen_or_banned_owner_is_still_applied(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, status: UserStatus
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    await set_user_settings(session, owner.id, location_precision="generalized")
    observation = await create_observation(session, user_id=owner.id, is_location_sensitive=False)
    response = await client.post(
        f"{API}/settings/location-precision/apply", headers=headers(api_settings, owner)
    )
    assert response.status_code == 202
    await set_account_status(session, owner.id, status)
    await session.commit()

    await drain(api_settings)

    assert (await _requested(session, owner.id))[observation.id] == "generalized"
    assert await _effective(session, observation.id) == "generalized"


async def test_a_deleted_owners_request_is_claimed_without_a_change(
    session: AsyncSession, worker_resources: Settings
) -> None:
    owner = await create_user(session, status=UserStatus.DELETED)
    observation = await create_observation(session, user_id=owner.id, is_location_sensitive=False)
    record_event(
        session,
        UserLocationPreferenceApplied(user_id=owner.id, requested_at=observation.created_at),
    )
    await session.commit()
    (row,) = await _apply_rows(session)

    outcome = await consumers.handle(build_envelope(row), deps=_deps(worker_resources))

    assert outcome is PrivacyOutcome.SKIPPED
    assert (await _requested(session, owner.id))[observation.id] == "exact"
    assert await outbox_payloads(session, "observation.visibility_changed") == []
    assert await is_event_claimed(session, OBSERVATION_PRIVACY_CONSUMER, row.id)


@pytest.mark.parametrize("account_overrides", [{"privacy_batch_size": 10}])
async def test_a_run_cut_by_its_budget_continues_on_the_retry(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await create_user(session, settings=api_settings.security)
    await set_user_settings(session, owner.id, location_precision="hidden")
    for _ in range(15):
        await create_observation(session, user_id=owner.id, is_location_sensitive=False)
    response = await client.post(
        f"{API}/settings/location-precision/apply", headers=headers(api_settings, owner)
    )
    assert response.status_code == 202
    (row,) = await _apply_rows(session)
    # The clock: the start and the first batch's check are in budget, the next check is not.
    ticks: Iterator[float] = itertools.chain([0.0, 0.0], itertools.repeat(1_000.0))
    monkeypatch.setattr(consumers, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    with pytest.raises(RetryRequested) as retry:
        await consumers.handle(build_envelope(row), deps=_deps(api_settings, budget=10.0))

    assert retry.value.countdown == consumers.CONTINUE_COUNTDOWN_SECONDS
    assert sorted((await _requested(session, owner.id)).values()).count("hidden") == 10
    assert not await is_event_claimed(session, OBSERVATION_PRIVACY_CONSUMER, row.id)
    monkeypatch.undo()

    outcome = await consumers.handle(build_envelope(row), deps=_deps(api_settings, budget=10.0))

    assert outcome is PrivacyOutcome.APPLIED
    assert set((await _requested(session, owner.id)).values()) == {"hidden"}
    assert len(await outbox_payloads(session, "observation.visibility_changed")) == 15
    assert await is_event_claimed(session, OBSERVATION_PRIVACY_CONSUMER, row.id)
