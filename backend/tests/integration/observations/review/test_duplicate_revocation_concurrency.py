"""Duplicate revocation racing other decisions: one lock order, never a deadlock.

An approval locks its own row first, then the later copies in one
``SELECT ... ORDER BY created_at, id FOR UPDATE``. The duplicate check
orders copies by ``(created_at, id)`` as well, so every decision takes its
locks in one global order. These tests hold row locks in another
transaction (``locker``), wait until the API request waits for a lock
(``pg_stat_activity``), and check what happens once the lock is released.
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

from app.core.config import Settings
from app.core.db import create_engine
from app.modules.observations import review_service
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.models import Observation
from tests.factories.review import create_review_observation
from tests.factories.species import create_species
from tests.integration.observations.conftest import Account
from tests.integration.observations.helpers import load_observation
from tests.integration.observations.review.duplicates import (
    at,
    conflict_match,
    create_original,
    create_verified_copy,
    events_of,
    logs_of,
)

URL = "/api/v1/review/observations"
_LOCK_WAIT_TIMEOUT_SECONDS = 10.0


@pytest.fixture
async def locker(api_settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session on its own connection, to hold row locks while the API waits."""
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
    pytest.fail("the decision request never waited for a row lock")


def _decide(
    client: httpx.AsyncClient, account: Account, observation_id: uuid.UUID, **body: Any
) -> asyncio.Task[httpx.Response]:
    return asyncio.create_task(
        client.post(f"{URL}/{observation_id}/decision", headers=account.headers, json=body)
    )


async def _decide_in(
    active: AsyncSession,
    expert: Account,
    observation_id: uuid.UUID,
    *,
    action: review_service.ReviewAction,
    settings: Settings,
    rejection_reason: RejectionReason | None = None,
) -> review_service.DecisionOutcome:
    """A decision made (not committed) in ``active``: it holds its row locks."""
    version = await active.scalar(
        sa.select(Observation.version_id).where(Observation.id == observation_id)
    )
    assert version is not None
    scope = await review_service.load_scope(active, expert.id)
    return await review_service.decide(
        active,
        scope,
        observation_id,
        review_service.DecisionInput(
            action=action, version_id=version, rejection_reason=rejection_reason
        ),
        geo=settings.geo,
        now=datetime.now(UTC),
    )


@pytest.mark.parametrize(
    ("action", "copy_status", "settled"),
    [
        (review_service.ReviewAction.APPROVE, ObservationStatus.VERIFIED, "revoked"),
        (review_service.ReviewAction.REJECT, ObservationStatus.REJECTED, None),
    ],
)
async def test_a_copy_decided_meanwhile_is_settled_by_its_new_state(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
    other_expert: Account,
    action: review_service.ReviewAction,
    copy_status: ObservationStatus,
    settled: str | None,
) -> None:
    species = await create_species(session)
    copy = await create_review_observation(
        session, user_id=stranger.id, predicted_species_id=species.id, created_at=at(5)
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(copy)],
        predicted_species_id=species.id,
    )
    original_version = (await load_observation(session, original.id)).version_id
    # Another expert's decision on the copy holds the copy's row lock.
    first = await _decide_in(
        locker,
        other_expert,
        copy.id,
        action=action,
        settings=api_settings,
        rejection_reason=RejectionReason.OTHER,
    )
    assert first.observation.status is copy_status

    pending = _decide(client, expert, original.id, action="approve", version_id=original_version)
    await _wait_for_api_lock_wait(session)
    assert not pending.done()
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 200, response.text
    expected = [] if settled is None else [{"observation_id": str(copy.id), "action": settled}]
    assert response.json()["duplicate_copies"] == expected
    stored = await load_observation(session, copy.id)
    copy_events = [event.event_type for event in await events_of(session, copy.id)]
    if settled is None:
        # Already rejected by the other expert: left alone.
        assert stored.status is ObservationStatus.REJECTED
        assert stored.rejection_reason is RejectionReason.OTHER
        assert stored.verified_by_id == other_expert.id
        assert copy_events == ["observation.rejected"]
    else:
        # Verified by the other expert first, then revoked as a later copy.
        assert stored.status is ObservationStatus.REJECTED
        assert stored.rejection_reason is RejectionReason.DUPLICATE
        assert stored.duplicate_of_id == original.id
        assert stored.verified_by_id == expert.id
        assert copy_events == ["observation.verified", "observation.verification_revoked"]
    assert (await load_observation(session, original.id)).status is ObservationStatus.VERIFIED


async def test_a_decision_on_a_copy_waits_for_the_approval_of_its_original(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    api_settings: Settings,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
    other_expert: Account,
) -> None:
    species = await create_species(session)
    copy = await create_review_observation(
        session, user_id=stranger.id, predicted_species_id=species.id, created_at=at(5)
    )
    copy_version = (await load_observation(session, copy.id)).version_id
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(copy)],
        predicted_species_id=species.id,
    )
    # The approval of the original holds its own lock and the copy's.
    approval = await _decide_in(
        locker,
        expert,
        original.id,
        action=review_service.ReviewAction.APPROVE,
        settings=api_settings,
    )
    assert [item.observation_id for item in approval.copies] == [copy.id]

    pending = _decide(client, other_expert, copy.id, action="approve", version_id=copy_version)
    await _wait_for_api_lock_wait(session)
    assert not pending.done()
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 409
    assert response.json()["code"] == "not_reviewable"
    stored = await load_observation(session, copy.id)
    assert stored.status is ObservationStatus.REJECTED
    assert stored.rejection_reason is RejectionReason.DUPLICATE
    assert stored.verified_by_id == expert.id
    assert [event.event_type for event in await events_of(session, copy.id)] == [
        "observation.rejected"
    ]
    assert (await logs_of(session, copy.id))[-1].rule_name == "duplicate_revocation"


async def test_a_copy_deleted_meanwhile_by_its_owner_is_left_alone(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    species = await create_species(session)
    copy = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(5)
    )
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(copy)],
        predicted_species_id=species.id,
    )
    original_version = (await load_observation(session, original.id)).version_id
    # Like DELETE /observations/{id}: lock the row and soft-delete through the ORM.
    locked = await observations_service.lock_own_observation(locker, copy.id, user_id=stranger.id)
    assert observations_service.soft_delete(locker, locked, now=datetime.now(UTC))
    await locker.flush()

    pending = _decide(client, expert, original.id, action="approve", version_id=original_version)
    await _wait_for_api_lock_wait(session)
    await locker.commit()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == []
    stored = await load_observation(session, copy.id)
    assert stored.deleted_at is not None
    assert stored.status is ObservationStatus.VERIFIED
    assert await logs_of(session, copy.id) == []


async def test_copies_are_locked_in_creation_order_not_id_order(
    client: httpx.AsyncClient,
    session: AsyncSession,
    locker: AsyncSession,
    *,
    observer: Account,
    stranger: Account,
    expert: Account,
) -> None:
    """Locking copies by id could deadlock with a decision that holds a copy.

    ``late`` is created first (smaller UUIDv7 id) but stamped later than
    ``waiting``. A decision on ``waiting`` (simulated by the locker) holds
    ``waiting`` and would next lock its own later copies, such as ``late``.
    The approval of ``original`` must wait for ``waiting`` before it touches
    ``late``; locking by id it would hold ``late`` and wait for ``waiting``:
    a cycle.
    """
    species = await create_species(session)
    late = await create_verified_copy(
        session, user_id=stranger.id, species_id=species.id, created_at=at(20)
    )
    waiting = await create_review_observation(
        session, user_id=stranger.id, predicted_species_id=species.id, created_at=at(10)
    )
    assert late.id < waiting.id
    assert waiting.created_at < late.created_at
    original = await create_original(
        session,
        user_id=observer.id,
        matches=[conflict_match(late), conflict_match(waiting)],
        predicted_species_id=species.id,
        created_at=at(0),
    )
    original_version = (await load_observation(session, original.id)).version_id
    await locker.execute(
        sa.select(Observation.id).where(Observation.id == waiting.id).with_for_update()
    )

    pending = _decide(client, expert, original.id, action="approve", version_id=original_version)
    await _wait_for_api_lock_wait(session)
    # The approval waits for ``waiting`` and has not locked ``late``: the
    # holder of ``waiting`` gets ``late`` at once (no cycle).
    await locker.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
    locked = await locker.scalar(
        sa.select(Observation.id).where(Observation.id == late.id).with_for_update()
    )
    assert locked == late.id
    assert not pending.done()
    await locker.rollback()
    response = await asyncio.wait_for(pending, timeout=10)

    assert response.status_code == 200, response.text
    assert response.json()["duplicate_copies"] == [
        {"observation_id": str(waiting.id), "action": "rejected"},
        {"observation_id": str(late.id), "action": "revoked"},
    ]
