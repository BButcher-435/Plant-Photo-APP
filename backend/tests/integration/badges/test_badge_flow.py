"""From the outbox to the badge engine and on to the inbox: the relay's real envelopes.

``observation.verified`` reaches the ``badges`` consumer as its subscription
says; the awards it records as ``badge.awarded`` are relayed in turn to the
``notifications`` consumer, which tells the user.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import OutboxSettings
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope, relay_once
from app.events.subscriptions import Subscription
from app.modules.auth.models import User
from app.modules.badges.consumers import BadgeDeps, BadgeOutcome, handle
from app.modules.notifications import consumers as notification_consumers
from app.modules.notifications.enums import NotificationKind
from tests.factories.events import RecordingKick, verified_event
from tests.factories.notifications import notifications_of
from tests.factories.species import create_anemone_coronaria
from tests.integration.badges.helpers import awards_of, badge_events, verified_observation


class _CollectingDispatcher:
    """Keeps the envelope of every dispatch, by consumer."""

    def __init__(self) -> None:
        self.deliveries: list[tuple[str, str, dict[str, Any]]] = []

    async def dispatch(self, row: OutboxEvent, subscription: Subscription) -> None:
        self.deliveries.append((subscription.consumer, subscription.task_name, build_envelope(row)))

    def take(self, consumer: str) -> list[dict[str, Any]]:
        taken = [envelope for name, _, envelope in self.deliveries if name == consumer]
        self.deliveries.clear()
        return taken


async def test_relayed_verifications_award_badges_and_notify_the_user(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    deps: BadgeDeps,
    kicks: RecordingKick,
    observer: User,
) -> None:
    anemone = await create_anemone_coronaria(session)
    observation = await verified_observation(session, observer.id, anemone.id)
    verified_id = record_event(session, verified_event(observation))
    await session.commit()
    dispatcher = _CollectingDispatcher()

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())

    task_names = {(name, task) for name, task, _ in dispatcher.deliveries}
    assert ("badges", "circuif.badges.award") in task_names
    (badge_delivery,) = dispatcher.take("badges")
    assert await handle(badge_delivery, deps=deps) is BadgeOutcome.AWARDED
    assert len(kicks.calls) == 1

    events = await badge_events(session)
    assert len(events) == len(await awards_of(session, observer.id)) == 2
    assert all(event.headers["causation_id"] == str(verified_id) for event in events)

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())

    awarded = dispatcher.take("notifications")
    assert sorted(envelope["payload"]["badge_code"] for envelope in awarded) == [
        "endemic_hunter",
        "first_discovery",
    ]
    notification_deps = notification_consumers.NotificationDeps(
        session_factory=session_factory, settings=deps.settings
    )
    for envelope in awarded:
        await notification_consumers.handle(envelope, deps=notification_deps)
    notifications = await notifications_of(session, observer.id)
    assert [item.kind for item in notifications] == [NotificationKind.BADGE_AWARDED] * 2
    assert sorted(item.payload["badge_code"] for item in notifications) == [
        "endemic_hunter",
        "first_discovery",
    ]
