"""``app.workers.inline.drain_outbox`` against PostgreSQL with the real consumers:
every subscribed consumer runs in process, events recorded by consumers are
relayed by later rounds, and a failed delivery is reported, not hidden."""

from __future__ import annotations

from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.events.enums import OutboxStatus
from app.events.events import FollowCreated
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.modules.notifications.enums import NotificationKind
from app.modules.observations.enums import ObservationStatus
from app.workers.celery_app import NOTIFICATIONS_TASK_NAME
from app.workers.inline import (
    DrainReport,
    OutboxNotDrainedError,
    consumer_handlers,
    drain_outbox,
)
from app.workers.runtime import PermanentTaskError
from tests.factories.auth import create_user
from tests.factories.events import verified_event
from tests.factories.notifications import notifications_of
from tests.factories.observations import create_observation
from tests.factories.species import create_species

pytestmark = pytest.mark.usefixtures("worker_resources")


async def _statuses(session: AsyncSession) -> list[OutboxStatus]:
    rows = list(await session.scalars(sa.select(OutboxEvent.status).order_by(OutboxEvent.id)))
    await session.commit()
    return rows


async def test_the_outbox_is_drained_through_the_real_consumers(
    session: AsyncSession, worker_resources: Settings
) -> None:
    follower = await create_user(session)
    followee = await create_user(session)
    record_event(
        session, FollowCreated(follower_id=follower.id, followee_id=followee.id, status="accepted")
    )
    await session.commit()

    report = await drain_outbox(
        db.sessionmaker, settings=worker_resources, handlers=consumer_handlers(worker_resources)
    )
    again = await drain_outbox(
        db.sessionmaker, settings=worker_resources, handlers=consumer_handlers(worker_resources)
    )

    assert report == DrainReport(published=1, rounds=2)
    assert again == DrainReport(published=0, rounds=1)
    assert await _statuses(session) == [OutboxStatus.PUBLISHED]
    (row,) = await notifications_of(session, followee.id)
    assert (row.kind, row.actor_id) == (NotificationKind.NEW_FOLLOWER, follower.id)


async def test_a_rejected_delivery_is_reported_by_event_type(
    session: AsyncSession, worker_resources: Settings
) -> None:
    follower = await create_user(session)
    followee = await create_user(session)
    record_event(
        session, FollowCreated(follower_id=follower.id, followee_id=followee.id, status="pending")
    )
    await session.commit()

    async def reject(envelope: dict[str, Any]) -> object:
        raise PermanentTaskError("rejected in a test")

    handlers = {**consumer_handlers(worker_resources), NOTIFICATIONS_TASK_NAME: reject}
    with pytest.raises(OutboxNotDrainedError) as caught:
        await drain_outbox(db.sessionmaker, settings=worker_resources, handlers=handlers)

    message = str(caught.value)
    assert "follow.created" in message
    assert str(follower.id) not in message
    assert await _statuses(session) != [OutboxStatus.PUBLISHED]
    assert await notifications_of(session, followee.id) == []


async def test_events_recorded_by_consumers_are_relayed_by_later_rounds(
    session: AsyncSession, worker_resources: Settings
) -> None:
    observer = await create_user(session)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=observer.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        is_location_sensitive=False,
    )
    record_event(session, verified_event(observation))
    await session.commit()

    report = await drain_outbox(
        db.sessionmaker, settings=worker_resources, handlers=consumer_handlers(worker_resources)
    )

    statuses = await _statuses(session)
    assert set(statuses) == {OutboxStatus.PUBLISHED}
    # observation.verified, then what its consumers recorded (badge.awarded ...).
    assert report.published == len(statuses) > 1
    assert report.rounds >= 3
    kinds = {row.kind for row in await notifications_of(session, observer.id)}
    assert {NotificationKind.OBSERVATION_VERIFIED, NotificationKind.BADGE_AWARDED} <= kinds
