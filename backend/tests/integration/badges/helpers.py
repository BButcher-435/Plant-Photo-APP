"""Test data and probes of the badges integration tests.

``verified_observation`` stores a verified observation of a species;
``finalized_event`` builds the ``contest.finalized`` event of a contest;
``awards_of`` and ``badge_events`` read the committed awards and the
recorded ``badge.awarded`` outbox rows. The relay kick
(``BadgeDeps.kick_relay``) is :class:`tests.factories.events.RecordingKick`.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.events.events import ContestFinalized, ContestWinner
from app.events.models import OutboxEvent
from app.modules.badges.models import UserBadge
from app.modules.contests.models import Contest
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.observations import DEFAULT_OBSERVED_AT, create_observation


async def verified_observation(
    session: AsyncSession,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    *,
    days: int = 0,
    status: ObservationStatus = ObservationStatus.VERIFIED,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    deleted: bool = False,
) -> Observation:
    """A stored observation of ``species_id`` (verified and public unless said otherwise)."""
    return await create_observation(
        session,
        user_id=user_id,
        species_id=species_id if status is not ObservationStatus.PENDING else None,
        status=status,
        visibility=visibility,
        observed_at=DEFAULT_OBSERVED_AT + timedelta(days=days),
        deleted=deleted,
    )


def finalized_event(
    contest: Contest,
    winners: Sequence[tuple[uuid.UUID, int]],
    *,
    prize_badge_id: uuid.UUID | None = None,
    participant_count: int | None = None,
) -> ContestFinalized:
    """``contest.finalized`` of ``contest`` with ``(user_id, rank)`` winners in rank order."""
    return ContestFinalized(
        contest_id=contest.id,
        slug=contest.slug,
        prize_badge_id=prize_badge_id,
        winners=[
            ContestWinner(user_id=user_id, rank=rank, score=float(10 - rank))
            for user_id, rank in winners
        ],
        participant_count=participant_count if participant_count is not None else len(winners),
        finalized_at=datetime.now(UTC),
    )


async def awards_of(session: AsyncSession, user_id: uuid.UUID) -> list[UserBadge]:
    """The user's award rows (revoked ones included) as committed now, oldest first."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(UserBadge)
            .where(UserBadge.user_id == user_id)
            .order_by(UserBadge.awarded_at, UserBadge.id)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


async def badge_events(session: AsyncSession) -> list[OutboxEvent]:
    """Every recorded ``badge.awarded`` outbox row, in recording order."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.event_type == "badge.awarded")
            .order_by(OutboxEvent.id)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


def awarded_codes(events: Sequence[OutboxEvent], user_id: uuid.UUID | None = None) -> list[str]:
    """The badge codes of ``events`` (optionally of one user), sorted."""
    return sorted(
        str(event.payload["badge_code"])
        for event in events
        if user_id is None or event.payload["user_id"] == str(user_id)
    )
