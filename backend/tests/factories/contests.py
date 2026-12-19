"""Contests for tests: contests in any lifecycle state and their participants.

Rows are inserted directly and committed unless ``commit=False``. The
default contest is ``active``, scored by unique species, and runs from a
week before to a week after now (UTC).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Final

from geoalchemy2 import WKTElement
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.geo import SRID_WGS84
from app.core.orm import uuid7
from app.modules.contests.enums import ContestScoring, ContestStatus
from app.modules.contests.models import Contest, ContestCategory, ContestParticipant

DEFAULT_CONTEST_SPAN: Final = timedelta(days=7)


async def create_contest(
    session: AsyncSession,
    *,
    slug: str | None = None,
    title: str = "Manisa Endemic Flora Week",
    status: ContestStatus = ContestStatus.ACTIVE,
    scoring_rule: ContestScoring = ContestScoring.UNIQUE_SPECIES,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    region_wkt: str | None = None,
    endemic_only: bool = False,
    categories: Iterable[str] = (),
    prize_badge_id: uuid.UUID | None = None,
    max_entries_per_user: int | None = None,
    finalized_at: datetime | None = None,
    commit: bool = True,
) -> Contest:
    """Insert a contest (``region_wkt``: lon/lat ``MULTIPOLYGON`` WKT)."""
    now = datetime.now(UTC)
    contest = Contest(
        id=uuid7(),
        slug=slug or f"contest-{uuid.uuid4().hex[:12]}",
        title=title,
        scoring_rule=scoring_rule,
        status=status,
        starts_at=starts_at or now - DEFAULT_CONTEST_SPAN,
        ends_at=ends_at or now + DEFAULT_CONTEST_SPAN,
        region=WKTElement(region_wkt, srid=SRID_WGS84) if region_wkt is not None else None,
        region_name="Test bölgesi" if region_wkt is not None else None,
        endemic_only=endemic_only,
        prize_badge_id=prize_badge_id,
        max_entries_per_user=max_entries_per_user,
        finalized_at=finalized_at,
    )
    session.add(contest)
    await session.flush()
    session.add_all(
        ContestCategory(contest_id=contest.id, category_code=code)
        for code in dict.fromkeys(categories)
    )
    await session.flush()
    if commit:
        await session.commit()
    return contest


async def add_participant(
    session: AsyncSession,
    *,
    contest_id: uuid.UUID,
    user_id: uuid.UUID,
    score: float = 0.0,
    entry_count: int = 0,
    final_rank: int | None = None,
    is_winner: bool = False,
    last_scored_at: datetime | None = None,
    commit: bool = True,
) -> ContestParticipant:
    """Insert a participation with the given standing."""
    participant = ContestParticipant(
        contest_id=contest_id,
        user_id=user_id,
        score=score,
        entry_count=entry_count,
        final_rank=final_rank,
        is_winner=is_winner,
        last_scored_at=last_scored_at,
    )
    session.add(participant)
    await session.flush()
    if commit:
        await session.commit()
    return participant
