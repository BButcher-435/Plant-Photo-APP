"""Concurrent decisions and changes: 409 ``not_reviewable``, 409 ``stale_version``, 404.

The decision checks the scope on the committed row, then locks the row
``FOR UPDATE`` and reads it again. These tests hold the row lock in another
transaction (``locker``), wait until the API request waits for it
(``pg_stat_activity``), change the row and commit, and check what the
request answers once it gets the lock.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings
from app.core.db import create_engine
from app.events.models import OutboxEvent
from app.modules.observations import review_service
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus, VerificationStep
from app.modules.observations.models import Observation, VerificationLog
from tests.factories.review import create_review_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation

URL = "/api/v1/review/observations"
_LOCK_WAIT_TIMEOUT_SECONDS = 10.0


@pytest.fixture
async def locker(api_settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session on its own connection, to hold the row lock while the API waits."""
    engine = create_engine(
        api_settings.database, application_name="circuif-tests-locker", null_pool=True
    )
    try:
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as active:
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
    pytest.fail("the decision request never waited for the row lock")


def _decide(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID, **body: Any
) -> asyncio.Task[httpx.Response]:
    return asyncio.create_task(
        client.post(f"{URL}/{observation_id}/decision", headers=account.headers, json=body)
    )


async def _counts(session: AsyncSession, observation_id: uuid.UUID) -> tuple[int, int]:
    logs = await session.scalar(
        sa.select(sa.func.count())
        .select_from(VerificationLog)
        .where(
            VerificationLog.observation_id == observation_id,
            VerificationLog.step == VerificationStep.EXPERT_DECISION,
        )
    )
    events = await session.scalar(sa.select(sa.func.count()).select_from(OutboxEvent))
    await session.commit()
    return int(logs or 0), int(events or 0)


async def test_a_decision_racing_another_expert_is_not_reviewable(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    *,
    api_settings: Settings,
    observer: Account,
    expert: Account,
    other_expert: Account,
) -> None:
    species = await create_species(session)
    observation = await create_review_observation(
        session, user_id=observer.id, predicted_species_id=species.id
    )
    version = (await load_observation(session, observation.id)).version_id
    # The other expert's decision holds the row lock (not committed yet).
    scope = await review_service.load_scope(locker, other_expert.id)
    first = await review_service.decide(
        locker,
        scope,
        observation.id,
        review_service.DecisionInput(
            action=review_service.ReviewAction.APPROVE, version_id=version
        ),
        geo=api_settings.geo,
        now=datetime.now(UTC),
    )
    assert first.observation.status is ObservationStatus.VERIFIED

    pending = _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        version_id=version,
    )
    await _wait_for_api_lock_wait(session)
    assert not pending.done()
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 409
    assert response.json()["code"] == "not_reviewable"
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.VERIFIED
    assert stored.verified_by_id == other_expert.id
    assert await _counts(session, observation.id) == (1, 1)


async def test_a_decision_racing_the_owners_deletion_is_stale(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    *,
    observer: Account,
    expert: Account,
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = (await load_observation(session, observation.id)).version_id
    # Like DELETE /observations/{id}: lock the row and soft-delete through the ORM.
    locked = await observations_service.lock_own_observation(
        locker, observation.id, user_id=observer.id
    )
    assert observations_service.soft_delete(locker, locked, now=datetime.now(UTC))
    await locker.flush()

    pending = _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        version_id=version,
    )
    await _wait_for_api_lock_wait(session)
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 409
    assert response.json()["code"] == "stale_version"
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.EXPERT_REVIEW
    assert stored.deleted_at is not None
    assert stored.version_id == version + 1
    # Only the deletion's event; no decision was recorded.
    assert await _counts(session, observation.id) == (0, 1)


async def test_a_deletion_that_did_not_bump_the_version_is_still_not_decided(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    *,
    observer: Account,
    expert: Account,
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = (await load_observation(session, observation.id)).version_id
    await locker.execute(
        sa.select(Observation.id).where(Observation.id == observation.id).with_for_update()
    )
    # A raw UPDATE outside the ORM keeps version_id: the re-check still catches it.
    await locker.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )

    pending = _decide(
        client,
        expert,
        observation.id,
        action="reject",
        rejection_reason="other",
        version_id=version,
    )
    await _wait_for_api_lock_wait(session)
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 404
    assert response.json()["code"] == "observation_not_found"
    assert await _counts(session, observation.id) == (0, 0)


@pytest.mark.parametrize("offset", [-1, 1])
async def test_a_version_mismatch_is_stale(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    expert: Account,
    offset: int,
) -> None:
    observation = await create_review_observation(session, user_id=observer.id)
    version = (await load_observation(session, observation.id)).version_id

    response = await client.post(
        f"{URL}/{observation.id}/decision",
        headers=expert.headers,
        json={"action": "reject", "rejection_reason": "other", "version_id": version + offset},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "stale_version"
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.EXPERT_REVIEW
    assert stored.version_id == version
    assert await _counts(session, observation.id) == (0, 0)


async def test_an_update_lost_to_a_concurrent_writer_is_stale(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    *,
    observer: Account,
    expert: Account,
) -> None:
    """Without the row lock, the optimistic lock (``version_id``) still wins.

    The decision reads the row without locking it, then a concurrent writer
    bumps the version and commits before the decision flushes: the ORM's
    versioned UPDATE matches no row (``StaleDataError``) -> 409.
    """
    observation = await create_review_observation(session, user_id=observer.id)
    version = (await load_observation(session, observation.id)).version_id
    engine = create_engine(api_settings.database, application_name="circuif-tests-writer")

    async def read_without_lock(
        active: AsyncSession, observation_id: uuid.UUID
    ) -> Observation | None:
        row: Observation | None = await active.scalar(
            sa.select(Observation)
            .where(Observation.id == observation_id)
            .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
            .execution_options(populate_existing=True)
        )
        async with engine.begin() as connection:
            await connection.execute(
                sa.update(Observation)
                .where(Observation.id == observation_id)
                .values(version_id=Observation.version_id + 1)
            )
        return row

    monkeypatch.setattr(review_service, "_lock_for_decision", read_without_lock)
    try:
        response = await client.post(
            f"{URL}/{observation.id}/decision",
            headers=expert.headers,
            json={"action": "reject", "rejection_reason": "other", "version_id": version},
        )
    finally:
        await engine.dispose()

    assert response.status_code == 409
    assert response.json()["code"] == "stale_version"
    stored = await load_observation(session, observation.id)
    assert stored.status is ObservationStatus.EXPERT_REVIEW
    assert stored.version_id == version + 1
    # The whole decision rolled back: no log row, no event.
    assert await _counts(session, observation.id) == (0, 0)


async def test_simultaneous_decisions_decide_once(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    observer: Account,
    expert: Account,
    other_expert: Account,
) -> None:
    species = await create_species(session)
    observation = await create_review_observation(
        session, user_id=observer.id, predicted_species_id=species.id
    )
    version = (await load_observation(session, observation.id)).version_id

    responses = await asyncio.gather(
        _decide(client, expert, observation.id, action="approve", version_id=version),
        _decide(
            client,
            other_expert,
            observation.id,
            action="reject",
            rejection_reason="other",
            version_id=version,
        ),
    )

    codes = sorted((response.status_code, response.json().get("code")) for response in responses)
    assert codes[0][0] == 200
    # The loser either waited for the lock (409) or arrived after the commit (404).
    assert codes[1] in {(409, "not_reviewable"), (404, "observation_not_found")}
    assert await _counts(session, observation.id) == (1, 1)
