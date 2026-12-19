"""Contest lifecycle: time transitions and finalisation.

``draft`` (moderators only) -> publish -> ``scheduled`` -> (``starts_at``)
``active`` -> (``ends_at``) ``finished`` -> (``ends_at +
contests.finalize_grace_hours``) finalised (``finalized_at`` set) ->
``archived`` (manual). The grace period lets observations still in expert
review count: their entries arrive when they are verified.

:func:`run_lifecycle` (beat task ``circuif.maintenance.contest_lifecycle``)
applies the time transitions in one statement that locks every contest it
changes, activated and finished alike, in id order before updating any
(``FOR NO KEY UPDATE``; entry writers lock a user's contests ``FOR SHARE``
in id order too, so the two wait for each other and never deadlock), then
finalises every finished contest whose grace period is over, one
transaction per contest, locking it ``FOR UPDATE SKIP LOCKED`` (a contest
busy with an entry, or finalised by a concurrent run, is left to the next
tick). :func:`finalize_by_slug` (CLI
``contest-finalize``) finalises one contest at once, waiting for its lock.

Finalisation (:func:`finalize_contest`) re-checks ``finalized_at IS NULL``
under the lock, ranks every participant (:func:`app.modules.contests.scoring.rank_standings`:
score DESC, last_scored_at ASC NULLS LAST, user_id) and writes
``final_rank`` and ``is_winner`` (the first ``contests.winners_count`` with
a positive score), the winners summary of every community event linked to
the contest, ``finalized_at`` and the ``contest.finalized`` event, all in one
transaction: a contest is finalised exactly once, and entries never change
afterwards (entry writers proceed only while ``finalized_at`` is NULL). After
each commit that recorded the event, the outbox relay is kicked
(``request_relay_sync``, off the event loop; a failing kick only logs).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import ContestSettings, Settings
from app.events.events import ContestFinalized, ContestWinner
from app.events.outbox import record_event
from app.events.publisher import request_relay_sync
from app.modules.contests import community, scoring
from app.modules.contests import service as contests_service
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import Contest, ContestParticipant

logger = structlog.get_logger(__name__)

# Due contests finalised per lifecycle run (the next tick continues).
DEFAULT_FINALIZE_BATCH: Final = 100

RelayKick = Callable[[Settings], object]


class FinalizeOutcome(StrEnum):
    """What one finalisation attempt did."""

    FINALIZED = "finalized"
    ALREADY_FINALIZED = "already_finalized"
    # Locked by another transaction (SKIP LOCKED): left to the next run.
    SKIPPED = "skipped"
    # Not finished yet (or a draft), or still within the grace period.
    NOT_DUE = "not_due"
    NOT_FOUND = "not_found"


@dataclass(frozen=True, slots=True)
class FinalizedContest:
    """The result of a finalisation."""

    contest_id: uuid.UUID
    slug: str
    finalized_at: datetime
    participant_count: int
    winners: tuple[scoring.RankedStanding, ...]


@dataclass(frozen=True, slots=True)
class FinalizeResult:
    outcome: FinalizeOutcome
    contest: FinalizedContest | None = None


@dataclass(slots=True)
class LifecycleReport:
    """Counts of one lifecycle run."""

    activated: int = 0
    finished: int = 0
    finalized: int = 0
    skipped: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def _status_literal(status: ContestStatus) -> sa.ColumnElement[ContestStatus]:
    return sa.literal(status, type_=Contest.status.type)


async def apply_time_transitions(
    session: AsyncSession, *, now: datetime, contest_id: uuid.UUID | None = None
) -> tuple[int, int]:
    """``scheduled`` -> ``active`` once started, ``scheduled``/``active`` ->
    ``finished`` once ended; returns ``(activated, finished)``. With
    ``contest_id`` only that contest. The caller commits.

    One statement changes both sets: its subquery locks every contest the run
    changes ``FOR NO KEY UPDATE`` in id order before any is updated (two
    statements would lock the activated contests before the finished ones,
    out of id order, and deadlock with an entry writer holding a lower id).
    """
    activates = sa.and_(
        Contest.status == ContestStatus.SCHEDULED,
        Contest.starts_at <= now,
        Contest.ends_at > now,
    )
    finishes = sa.and_(
        Contest.status.in_((ContestStatus.SCHEDULED, ContestStatus.ACTIVE)),
        Contest.ends_at <= now,
    )
    only = [Contest.id == contest_id] if contest_id is not None else []
    locked_in_id_order = (
        sa.select(Contest.id)
        .where(sa.or_(activates, finishes), *only)
        .order_by(Contest.id)
        .with_for_update(key_share=True)
    )
    result = await session.execute(
        sa.update(Contest)
        .where(Contest.id.in_(locked_in_id_order.scalar_subquery()))
        .values(
            status=sa.case(
                (Contest.ends_at <= now, _status_literal(ContestStatus.FINISHED)),
                else_=_status_literal(ContestStatus.ACTIVE),
            )
        )
        .returning(Contest.status)
    )
    statuses = [ContestStatus(status) for status in result.scalars()]
    return statuses.count(ContestStatus.ACTIVE), statuses.count(ContestStatus.FINISHED)


async def finalize_contest(
    session: AsyncSession,
    contest_id: uuid.UUID,
    *,
    now: datetime,
    settings: ContestSettings,
    skip_locked: bool,
    require_grace: bool,
) -> FinalizeResult:
    """Finalise one contest in the caller's transaction (module docstring); the
    caller commits when the outcome is ``FINALIZED``."""
    contest = await session.scalar(
        sa.select(Contest)
        .where(Contest.id == contest_id)
        .with_for_update(skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )
    if contest is None:
        exists = skip_locked and await contests_service.contest_exists(session, contest_id)
        return FinalizeResult(FinalizeOutcome.SKIPPED if exists else FinalizeOutcome.NOT_FOUND)
    if contest.finalized_at is not None:
        return FinalizeResult(FinalizeOutcome.ALREADY_FINALIZED)
    if contest.status is not ContestStatus.FINISHED:
        return FinalizeResult(FinalizeOutcome.NOT_DUE)
    if require_grace and contest.ends_at + contests_service.finalize_grace(settings) > now:
        return FinalizeResult(FinalizeOutcome.NOT_DUE)
    rows = await session.execute(
        sa.select(
            ContestParticipant.user_id, ContestParticipant.score, ContestParticipant.last_scored_at
        ).where(ContestParticipant.contest_id == contest.id)
    )
    ranked = scoring.rank_standings(
        (
            scoring.Standing(
                user_id=row.user_id, score=float(row.score), last_scored_at=row.last_scored_at
            )
            for row in rows
        ),
        winners_count=settings.winners_count,
    )
    if ranked:
        await session.execute(
            sa.update(ContestParticipant),
            [
                {
                    "contest_id": contest.id,
                    "user_id": standing.user_id,
                    "final_rank": standing.rank,
                    "is_winner": standing.is_winner,
                }
                for standing in ranked
            ],
        )
    winners = tuple(standing for standing in ranked if standing.is_winner)
    await community.store_winners_summary(
        session, contest.id, contests_service.winners_summary(contest.id, now, winners)
    )
    contest.finalized_at = now
    await session.flush()
    record_event(
        session,
        ContestFinalized(
            contest_id=contest.id,
            slug=contest.slug,
            prize_badge_id=contest.prize_badge_id,
            winners=[
                ContestWinner(user_id=winner.user_id, rank=winner.rank, score=winner.score)
                for winner in winners
            ],
            participant_count=len(ranked),
            finalized_at=now,
        ),
    )
    return FinalizeResult(
        FinalizeOutcome.FINALIZED,
        FinalizedContest(
            contest_id=contest.id,
            slug=contest.slug,
            finalized_at=now,
            participant_count=len(ranked),
            winners=winners,
        ),
    )


async def kick_relay(kick: RelayKick, settings: Settings) -> None:
    """Ask for an immediate outbox relay run (blocking publish, off the loop); never raises."""
    try:
        await asyncio.to_thread(kick, settings)
    except Exception as exc:
        logger.warning("contest_relay_kick_failed", error_type=type(exc).__name__)


async def _finalize_in_own_transaction(
    session_factory: async_sessionmaker[AsyncSession],
    contest_id: uuid.UUID,
    *,
    now: datetime,
    settings: Settings,
    kick: RelayKick,
    skip_locked: bool,
    require_grace: bool,
) -> FinalizeResult:
    async with session_factory() as session:
        result = await finalize_contest(
            session,
            contest_id,
            now=now,
            settings=settings.contests,
            skip_locked=skip_locked,
            require_grace=require_grace,
        )
        if result.outcome is not FinalizeOutcome.FINALIZED:
            await session.rollback()
            return result
        await session.commit()
    assert result.contest is not None
    logger.info(
        "contest_finalized",
        contest_id=str(contest_id),
        participants=result.contest.participant_count,
        winners=len(result.contest.winners),
    )
    await kick_relay(kick, settings)
    return result


async def due_contest_ids(
    session: AsyncSession, *, now: datetime, settings: ContestSettings, limit: int
) -> list[uuid.UUID]:
    """Finished, unfinalised contests whose grace period is over, oldest end first."""
    rows = await session.scalars(
        sa.select(Contest.id)
        .where(
            Contest.status == ContestStatus.FINISHED,
            Contest.finalized_at.is_(None),
            Contest.ends_at <= now - contests_service.finalize_grace(settings),
        )
        .order_by(Contest.ends_at, Contest.id)
        .limit(limit)
    )
    return list(rows)


async def run_lifecycle(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    now: datetime | None = None,
    kick: RelayKick = request_relay_sync,
    deadline: float | None = None,
    batch_size: int = DEFAULT_FINALIZE_BATCH,
) -> LifecycleReport:
    """One lifecycle run (module docstring). ``deadline`` (``time.monotonic()``
    value) stops starting new finalisations; one failing contest is logged and
    counted without stopping the others."""
    now = now or datetime.now(UTC)
    report = LifecycleReport()
    async with session_factory() as session:
        report.activated, report.finished = await apply_time_transitions(session, now=now)
        await session.commit()
        due = await due_contest_ids(session, now=now, settings=settings.contests, limit=batch_size)
        await session.rollback()
    for contest_id in due:
        if deadline is not None and time.monotonic() >= deadline:
            break
        try:
            result = await _finalize_in_own_transaction(
                session_factory,
                contest_id,
                now=now,
                settings=settings,
                kick=kick,
                skip_locked=True,
                require_grace=True,
            )
        except Exception as exc:
            report.failures += 1
            logger.warning(
                "contest_finalize_failed",
                contest_id=str(contest_id),
                error_type=type(exc).__name__,
            )
            continue
        if result.outcome is FinalizeOutcome.FINALIZED:
            report.finalized += 1
        elif result.outcome is FinalizeOutcome.SKIPPED:
            report.skipped += 1
    return report


async def finalize_by_slug(
    session_factory: async_sessionmaker[AsyncSession],
    slug: str,
    *,
    settings: Settings,
    now: datetime | None = None,
    kick: RelayKick = request_relay_sync,
) -> FinalizeResult:
    """Finalise the contest ``slug`` now, without waiting for the grace period
    (CLI). An active or scheduled contest whose end has passed is moved to
    ``finished`` first; one that has not ended (or a draft) is ``NOT_DUE``."""
    now = now or datetime.now(UTC)
    async with session_factory() as session:
        contest_id = await session.scalar(sa.select(Contest.id).where(Contest.slug == slug))
        if contest_id is None:
            return FinalizeResult(FinalizeOutcome.NOT_FOUND)
        await apply_time_transitions(session, now=now, contest_id=contest_id)
        await session.commit()
    return await _finalize_in_own_transaction(
        session_factory,
        contest_id,
        now=now,
        settings=settings,
        kick=kick,
        skip_locked=False,
        require_grace=False,
    )
