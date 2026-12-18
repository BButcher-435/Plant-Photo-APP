"""``contests.service``: wins, participant iteration and contest briefs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contests import service
from app.modules.contests.enums import ContestStatus
from tests.factories.auth import create_user
from tests.factories.badges import default_badge_id
from tests.factories.contests import add_participant, create_contest

MANISA_REGION_WKT = (
    "MULTIPOLYGON(((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, 27.20 38.45)))"
)


async def test_wins_count_only_finalised_contests(session: AsyncSession) -> None:
    user = (await create_user(session)).id
    finalized = datetime(2026, 6, 1, tzinfo=UTC)
    won = await create_contest(session, status=ContestStatus.FINISHED, finalized_at=finalized)
    also_won = await create_contest(session, status=ContestStatus.ARCHIVED, finalized_at=finalized)
    lost = await create_contest(session, status=ContestStatus.FINISHED, finalized_at=finalized)
    running = await create_contest(session, status=ContestStatus.ACTIVE)
    await add_participant(session, contest_id=won.id, user_id=user, is_winner=True, final_rank=1)
    await add_participant(session, contest_id=also_won.id, user_id=user, is_winner=True)
    await add_participant(session, contest_id=lost.id, user_id=user, final_rank=7)
    # Not finalised yet: a provisional winner flag does not count.
    await add_participant(session, contest_id=running.id, user_id=user, is_winner=True)

    assert await service.count_wins(session, user) == 2
    assert await service.count_wins(session, uuid.uuid4()) == 0


async def test_participants_are_iterated_by_user_id(session: AsyncSession) -> None:
    contest = await create_contest(session, region_wkt=MANISA_REGION_WKT, categories=["flower"])
    other = await create_contest(session)
    users = sorted([(await create_user(session)).id for _ in range(5)])
    for rank, user in enumerate(users, start=1):
        await add_participant(
            session,
            contest_id=contest.id,
            user_id=user,
            score=10.0 - rank,
            final_rank=rank,
            is_winner=rank <= 2,
            last_scored_at=datetime.now(UTC),
        )
    await add_participant(session, contest_id=other.id, user_id=users[0])

    first = await service.participants_of(session, contest.id, after=None, limit=2)
    second = await service.participants_of(session, contest.id, after=first[-1].user_id, limit=2)
    last = await service.participants_of(session, contest.id, after=second[-1].user_id, limit=2)
    done = await service.participants_of(session, contest.id, after=users[-1], limit=2)

    assert [row.user_id for row in first + second + last] == users
    assert first[0] == service.ParticipantRow(users[0], 1, 9.0, True)
    assert last == [service.ParticipantRow(users[4], 5, 5.0, False)]
    assert done == []


async def test_briefs_never_expose_drafts(session: AsyncSession) -> None:
    prize = default_badge_id("contest_champion")
    published = await create_contest(
        session, slug="kayac-mineral-avi", title="Kayaç ve Mineral", prize_badge_id=prize
    )
    draft = await create_contest(session, status=ContestStatus.DRAFT)

    briefs = await service.get_contest_briefs(session, [published.id, draft.id, uuid.uuid4()])

    assert briefs == {
        published.id: service.ContestBrief(
            id=published.id,
            slug="kayac-mineral-avi",
            title="Kayaç ve Mineral",
            status=ContestStatus.ACTIVE,
            finalized_at=None,
        )
    }
    assert await service.get_contest_briefs(session, []) == {}
