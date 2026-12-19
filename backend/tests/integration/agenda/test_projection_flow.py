"""From the outbox to the journal and the inbox: the relay's real envelopes, delivered
to the ``agenda`` and ``notifications`` consumers as their subscriptions say."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import OutboxSettings, Settings
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope, relay_once
from app.events.subscriptions import Subscription
from app.modules.agenda import consumers as agenda_consumers
from app.modules.auth.models import User
from app.modules.notifications import consumers as notification_consumers
from app.modules.notifications.enums import NotificationKind
from app.modules.species.service import SpeciesBrief
from tests.factories.agenda import create_verified_observation, journal_entries
from tests.factories.events import deleted_event, verified_event
from tests.factories.notifications import notifications_of
from tests.factories.verification import set_observation


class _CollectingDispatcher:
    """Keeps the envelope of every dispatch, by consumer."""

    def __init__(self) -> None:
        self.deliveries: list[tuple[str, dict[str, Any]]] = []

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        self.deliveries.append((subscription.consumer, build_envelope(row)))


async def test_relayed_events_reach_the_journal_and_the_inbox(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    observer: User,
    flower: SpeciesBrief,
) -> None:
    agenda_deps = agenda_consumers.AgendaDeps(session_factory=session_factory, settings=settings)
    notification_deps = notification_consumers.NotificationDeps(
        session_factory=session_factory, settings=settings
    )
    handlers = {
        "agenda": lambda envelope: agenda_consumers.handle(envelope, deps=agenda_deps),
        "notifications": lambda envelope: notification_consumers.handle(
            envelope, deps=notification_deps
        ),
    }
    observation = await create_verified_observation(
        session, user_id=observer.id, species_id=flower.id
    )
    record_event(session, verified_event(observation))
    await session.commit()
    dispatcher = _CollectingDispatcher()

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())

    delivered = {consumer for consumer, _ in dispatcher.deliveries}
    assert {"agenda", "notifications"} <= delivered
    for consumer, envelope in dispatcher.deliveries:
        if consumer in handlers:
            await handlers[consumer](envelope)
    (entry,) = await journal_entries(session, observer.id)
    assert entry.is_first_of_species is True
    (notification,) = await notifications_of(session, observer.id)
    assert notification.kind is NotificationKind.OBSERVATION_VERIFIED

    # The owner deletes it: only the journal consumer listens to the deletion.
    await set_observation(session, observation.id, deleted_at=datetime.now(UTC))
    record_event(session, deleted_event(observation))
    await session.commit()
    dispatcher.deliveries.clear()
    await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())

    assert "notifications" not in {consumer for consumer, _ in dispatcher.deliveries}
    for consumer, envelope in dispatcher.deliveries:
        if consumer in handlers:
            await handlers[consumer](envelope)
    assert await journal_entries(session, observer.id) == []
    assert len(await notifications_of(session, observer.id)) == 1
