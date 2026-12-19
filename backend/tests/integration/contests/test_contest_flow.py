"""From the outbox to the contest and on: the relay's real envelopes end to end.

``observation.verified`` reaches the ``contests`` consumer as its subscription
says and becomes an entry; the finalisation's ``contest.finalized`` is relayed
to the ``badges`` consumer (the winner gets the prize badge) and to the
``notifications`` consumer (every participant learns their result).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import OutboxSettings, SecuritySettings, Settings
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope, relay_once
from app.events.subscriptions import Subscription
from app.modules.badges.consumers import BadgeDeps, BadgeOutcome
from app.modules.badges.consumers import handle as handle_badges
from app.modules.badges.models import UserBadge
from app.modules.badges.rules import BadgeRuleRegistry, builtin_rules
from app.modules.contests.consumers import ContestDeps, ContestOutcome, handle
from app.modules.contests.enums import ContestStatus
from app.modules.contests.lifecycle import run_lifecycle
from app.modules.notifications import consumers as notification_consumers
from app.modules.notifications.enums import NotificationKind
from tests.factories.auth import create_user
from tests.factories.badges import create_badge, default_badge_id
from tests.factories.events import RecordingKick, verified_event
from tests.factories.notifications import notifications_of
from tests.factories.species import create_anemone_coronaria
from tests.integration.contests.helpers import (
    contest,
    joined,
    observe,
    standing,
)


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


async def test_a_relayed_verification_wins_the_contest_and_its_prize(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    winner = await create_user(session, settings=fast_security)
    runner_up = await create_user(session, settings=fast_security)
    anemone = await create_anemone_coronaria(session)
    prize = await create_badge(session, rule_type="contest_prize", rule_params={})
    flora_week = await contest(
        session, status=ContestStatus.FINISHED, endemic_only=True, prize_badge_id=prize.id
    )
    await joined(session, flora_week.id, winner.id)
    await joined(session, flora_week.id, runner_up.id)
    observation = await observe(session, winner.id, anemone.id, sensitive=True)
    record_event(session, verified_event(observation))
    await session.commit()
    dispatcher = _CollectingDispatcher()

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())
    task_names = {(name, task) for name, task, _ in dispatcher.deliveries}
    assert ("contests", "circuif.default.contests") in task_names
    (entry_delivery,) = dispatcher.take("contests")
    assert await handle(entry_delivery, deps=deps) is ContestOutcome.APPLIED

    kicks = RecordingKick()
    report = await run_lifecycle(
        session_factory,
        settings=api_settings,
        now=flora_week.ends_at + timedelta(hours=api_settings.contests.finalize_grace_hours),
        kick=kicks,
    )
    assert report.finalized == 1
    assert len(kicks.calls) == 1
    winner_row = await standing(session, flora_week.id, winner.id)
    assert winner_row is not None
    assert (winner_row.final_rank, winner_row.is_winner) == (1, True)

    assert await relay_once(session_factory, dispatcher, batch_size=10, settings=OutboxSettings())
    deliveries = list(dispatcher.deliveries)
    (badge_delivery,) = [envelope for name, _, envelope in deliveries if name == "badges"]
    (notice_delivery,) = [envelope for name, _, envelope in deliveries if name == "notifications"]
    dispatcher.deliveries.clear()
    badge_deps = BadgeDeps(
        session_factory=session_factory,
        settings=api_settings,
        rules=BadgeRuleRegistry(builtin_rules()),
        kick_relay=RecordingKick(),
    )
    assert await handle_badges(badge_delivery, deps=badge_deps) is BadgeOutcome.AWARDED
    notification_deps = notification_consumers.NotificationDeps(
        session_factory=session_factory, settings=api_settings
    )
    await notification_consumers.handle(notice_delivery, deps=notification_deps)

    results = {
        member: [
            item.payload
            for item in await notifications_of(session, member)
            if item.kind is NotificationKind.CONTEST_RESULT
        ]
        for member in (winner.id, runner_up.id)
    }
    assert results[winner.id] == [
        {
            "contest_id": str(flora_week.id),
            "slug": flora_week.slug,
            "rank": 1,
            "score": 1.0,
            "is_winner": True,
        }
    ]
    assert results[runner_up.id][0]["rank"] == 2
    assert results[runner_up.id][0]["is_winner"] is False
    # The prize and the default contest_champion / contest_podium went to the winner.
    assert await _awards(session, winner.id) == {
        (prize.id, "", flora_week.id),
        (default_badge_id("contest_champion"), str(flora_week.id), flora_week.id),
        (default_badge_id("contest_podium"), str(flora_week.id), flora_week.id),
    }
    assert await _awards(session, runner_up.id) == set()


async def _awards(
    session: AsyncSession, user_id: uuid.UUID
) -> set[tuple[uuid.UUID, str, uuid.UUID | None]]:
    await session.commit()
    rows = await session.execute(
        sa.select(UserBadge.badge_id, UserBadge.context_key, UserBadge.contest_id).where(
            UserBadge.user_id == user_id
        )
    )
    awards = {(row.badge_id, row.context_key, row.contest_id) for row in rows}
    await session.commit()
    return awards
