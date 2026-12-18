"""Contest lifecycle: time transitions, finalisation, idempotency, races and the CLI command."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import cli
from app.core.config import SecuritySettings, Settings
from app.modules.contests import service
from app.modules.contests.consumers import ContestDeps, ContestOutcome, handle
from app.modules.contests.enums import ContestStatus, EventKind
from app.modules.contests.lifecycle import (
    FinalizeOutcome,
    apply_time_transitions,
    finalize_by_slug,
    finalize_contest,
    run_lifecycle,
)
from app.modules.contests.models import CommunityEvent, Contest
from tests.factories.auth import create_user
from tests.factories.badges import default_badge_id
from tests.factories.contests import add_participant, create_contest
from tests.factories.events import RecordingKick
from tests.factories.species import create_species
from tests.integration.contests.helpers import (
    contest,
    deleted,
    entries_of,
    finalized_events,
    joined,
    observe,
    standing,
    verified,
)

# The lifecycle runs at an explicit instant; factory defaults are relative to the real clock.
NOW = datetime.now(UTC).replace(microsecond=0)
GRACE = timedelta(hours=48)
BLOCKED_FOR = 0.3


async def _status(
    session: AsyncSession, contest_id: uuid.UUID
) -> tuple[ContestStatus, datetime | None]:
    await session.commit()
    row = (
        await session.execute(
            sa.select(Contest.status, Contest.finalized_at).where(Contest.id == contest_id)
        )
    ).one()
    await session.commit()
    return ContestStatus(row.status), row.finalized_at


async def _event(session: AsyncSession, slug: str, contest_id: uuid.UUID | None) -> CommunityEvent:
    event = CommunityEvent(
        slug=slug,
        title="Ödül töreni",
        kind=EventKind.CEREMONY,
        starts_at=NOW,
        ends_at=NOW + timedelta(hours=2),
        contest_id=contest_id,
    )
    session.add(event)
    await session.commit()
    return event


async def _summary(session: AsyncSession, event_id: uuid.UUID) -> dict[str, object]:
    await session.commit()
    summary = await session.scalar(
        sa.select(CommunityEvent.winners_summary).where(CommunityEvent.id == event_id)
    )
    await session.commit()
    return dict(summary or {})


async def test_time_transitions_follow_starts_and_ends(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    kicks: RecordingKick,
) -> None:
    started = await create_contest(
        session, status=ContestStatus.SCHEDULED, starts_at=NOW - timedelta(minutes=1)
    )
    upcoming = await create_contest(
        session, status=ContestStatus.SCHEDULED, starts_at=NOW + timedelta(hours=1)
    )
    ended = await create_contest(
        session,
        status=ContestStatus.ACTIVE,
        starts_at=NOW - timedelta(days=3),
        ends_at=NOW - timedelta(seconds=1),
    )
    skipped_over = await create_contest(
        session,
        status=ContestStatus.SCHEDULED,
        starts_at=NOW - timedelta(days=3),
        ends_at=NOW - timedelta(hours=1),
    )
    running = await create_contest(session, status=ContestStatus.ACTIVE)
    draft = await create_contest(
        session,
        status=ContestStatus.DRAFT,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - GRACE * 2,
    )

    report = await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks)

    assert (report.activated, report.finished, report.finalized) == (1, 2, 0)
    assert (await _status(session, started.id))[0] is ContestStatus.ACTIVE
    assert (await _status(session, upcoming.id))[0] is ContestStatus.SCHEDULED
    assert (await _status(session, ended.id))[0] is ContestStatus.FINISHED
    assert (await _status(session, skipped_over.id))[0] is ContestStatus.FINISHED
    assert (await _status(session, running.id))[0] is ContestStatus.ACTIVE
    assert (await _status(session, draft.id))[0] is ContestStatus.DRAFT
    assert kicks.calls == []


async def _wait_until_waiting_for_a_lock(session: AsyncSession, pid: int) -> None:
    """Return once the backend ``pid`` waits for a row lock (fails after 10 s)."""
    for _ in range(500):
        waiting = await session.scalar(
            sa.text("SELECT cardinality(pg_blocking_pids(:pid)) > 0").bindparams(pid=pid)
        )
        await session.commit()
        if waiting:
            return
        await asyncio.sleep(0.02)
    pytest.fail(f"backend {pid} never waited for a lock")


async def test_transitions_lock_in_id_order_like_entry_writers(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    fast_security: SecuritySettings,
) -> None:
    """One run finishing a contest and activating a later one (the weekly hand-over)
    takes its locks in id order, so an entry writer of a user who joined both (it
    locks them FOR SHARE in id order) only waits for it, never deadlocks with it."""
    observer = await create_user(session, settings=fast_security)
    ending = await create_contest(
        session,
        status=ContestStatus.ACTIVE,
        starts_at=NOW - timedelta(days=7),
        ends_at=NOW - timedelta(seconds=1),
    )
    starting = await create_contest(
        session,
        status=ContestStatus.SCHEDULED,
        starts_at=NOW - timedelta(seconds=1),
        ends_at=NOW + timedelta(days=7),
    )
    assert ending.id < starting.id
    for item in (ending, starting):
        await joined(session, item.id, observer.id)

    writer = session_factory()
    lifecycle = session_factory()
    try:
        # The writer holds the lower id (an observation inside its window only) ...
        held = await service.lock_open_contests_of(
            writer, observer.id, observed_at=NOW - timedelta(days=1)
        )
        assert [item.id for item in held] == [ending.id]
        pid = await lifecycle.scalar(sa.text("SELECT pg_backend_pid()"))
        assert isinstance(pid, int)
        transitions = asyncio.create_task(apply_time_transitions(lifecycle, now=NOW))
        await _wait_until_waiting_for_a_lock(session, pid)
        # ... and then needs every open contest of the user, in id order. The run
        # waits for the lower id, so it holds nothing the writer needs.
        both = await asyncio.wait_for(
            service.lock_open_contests_of(writer, observer.id), timeout=10
        )
        assert [item.id for item in both] == [ending.id, starting.id]
        await writer.commit()

        assert await asyncio.wait_for(transitions, timeout=10) == (1, 1)
        await lifecycle.commit()
    finally:
        await writer.close()
        await lifecycle.close()

    assert (await _status(session, ending.id))[0] is ContestStatus.FINISHED
    assert (await _status(session, starting.id))[0] is ContestStatus.ACTIVE


async def test_finished_contests_are_finalised_after_the_grace_period(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    prize = default_badge_id("contest_champion")
    due = await create_contest(
        session,
        slug="kayac-mineral-avi",
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=10),
        ends_at=NOW - GRACE,
        prize_badge_id=prize,
    )
    in_grace = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=10),
        ends_at=NOW - GRACE + timedelta(minutes=1),
    )
    reached = NOW - timedelta(days=4)
    users = sorted([(await create_user(session, settings=fast_security)).id for _ in range(5)])
    # u0: 3 points; u1 and u2: 2 points, u2 reached them first; u3: 2 points
    # at the same time as u2 (user id decides); u4: no points.
    scores = [
        (users[0], 3.0, reached),
        (users[1], 2.0, reached + timedelta(hours=1)),
        (users[2], 2.0, reached),
        (users[3], 2.0, reached),
        (users[4], 0.0, None),
    ]
    for user_id, score, last in scores:
        await add_participant(
            session, contest_id=due.id, user_id=user_id, score=score, last_scored_at=last
        )
    linked = await _event(session, "award-ceremony", due.id)
    other_link = await _event(session, "field-trip", due.id)
    unlinked = await _event(session, "workshop", None)

    report = await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks)

    assert report.finalized == 1
    status, finalized_at = await _status(session, due.id)
    assert status is ContestStatus.FINISHED
    assert finalized_at == NOW
    assert (await _status(session, in_grace.id))[1] is None
    ranks = {user_id: await standing(session, due.id, user_id) for user_id in users}
    order = [users[0], users[2], users[3], users[1], users[4]]
    assert [ranks[user_id].final_rank for user_id in order] == [1, 2, 3, 4, 5]  # type: ignore[union-attr]
    assert [ranks[user_id].is_winner for user_id in order] == [True, True, True, False, False]  # type: ignore[union-attr]
    expected_winners = [
        {"rank": 1, "user_id": str(users[0]), "score": 3.0},
        {"rank": 2, "user_id": str(users[2]), "score": 2.0},
        {"rank": 3, "user_id": str(users[3]), "score": 2.0},
    ]
    summary = await _summary(session, linked.id)
    assert summary == {
        "contest_id": str(due.id),
        "finalized_at": NOW.isoformat(),
        "winners": expected_winners,
    }
    assert await _summary(session, other_link.id) == summary
    assert await _summary(session, unlinked.id) == {}
    (payload,) = await finalized_events(session)
    assert payload == {
        "contest_id": str(due.id),
        "slug": "kayac-mineral-avi",
        "prize_badge_id": str(prize),
        "winners": expected_winners,
        "participant_count": 5,
        "finalized_at": payload["finalized_at"],
    }
    assert datetime.fromisoformat(payload["finalized_at"]) == NOW
    assert len(kicks.calls) == 1
    # Wins count for badge rules once finalised.
    assert await service.count_wins(session, users[0]) == 1
    assert await service.count_wins(session, users[1]) == 0


async def test_a_contest_without_points_has_no_winners(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    empty = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - GRACE,
    )
    nobody_scored = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - GRACE,
    )
    participant = await create_user(session, settings=fast_security)
    await add_participant(session, contest_id=nobody_scored.id, user_id=participant.id)

    report = await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks)

    assert report.finalized == 2
    payloads = {payload["contest_id"]: payload for payload in await finalized_events(session)}
    assert payloads[str(empty.id)]["winners"] == []
    assert payloads[str(empty.id)]["participant_count"] == 0
    assert payloads[str(nobody_scored.id)]["winners"] == []
    row = await standing(session, nobody_scored.id, participant.id)
    assert row is not None
    assert (row.final_rank, row.is_winner) == (1, False)


async def test_two_concurrent_runs_finalise_once(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    contests = [
        await create_contest(
            session,
            status=ContestStatus.FINISHED,
            starts_at=NOW - timedelta(days=9),
            ends_at=NOW - GRACE - timedelta(minutes=index),
        )
        for index in range(3)
    ]
    winner = await create_user(session, settings=fast_security)
    for item in contests:
        await add_participant(
            session, contest_id=item.id, user_id=winner.id, score=1.0, last_scored_at=NOW
        )

    first, second = await asyncio.gather(
        run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks),
        run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks),
    )
    third = await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks)

    assert first.finalized + second.finalized == 3
    assert third.finalized == 0
    events = await finalized_events(session)
    assert sorted(payload["contest_id"] for payload in events) == sorted(
        str(item.id) for item in contests
    )
    assert len(kicks.calls) == 3
    assert await service.count_wins(session, winner.id) == 3


async def test_a_failing_relay_kick_changes_nothing(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
) -> None:
    due = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - GRACE,
    )
    failing = RecordingKick(error=ConnectionError("broker down"))

    report = await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=failing)

    assert report.finalized == 1
    assert (await _status(session, due.id))[1] == NOW
    assert len(failing.calls) == 1


async def test_an_entry_in_progress_delays_the_beat_finalisation(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    due = await contest(session, status=ContestStatus.FINISHED)
    await joined(session, due.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    now = due.ends_at + GRACE
    # An entry writer holds the contest FOR SHARE (consumer mid-transaction).
    entering = session_factory()
    facts = (await service.observations_service.get_projection_facts(entering, [observation.id]))[
        observation.id
    ]
    assert await service.record_verified_observation(entering, facts) == [due.id]

    busy = await run_lifecycle(session_factory, settings=api_settings, now=now, kick=kicks)

    assert (busy.finalized, busy.skipped) == (0, 1)
    await entering.commit()
    await entering.close()
    done = await run_lifecycle(session_factory, settings=api_settings, now=now, kick=kicks)

    assert done.finalized == 1
    row = await standing(session, due.id, observer.id)
    assert row is not None
    assert (row.score, row.final_rank, row.is_winner) == (1.0, 1, True)
    (payload,) = await finalized_events(session)
    assert payload["winners"] == [{"rank": 1, "user_id": str(observer.id), "score": 1.0}]


async def test_the_cli_finalisation_waits_for_an_entry_in_progress(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    due = await contest(session, slug="cli-race", status=ContestStatus.FINISHED)
    await joined(session, due.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    entering = session_factory()
    facts = (await service.observations_service.get_projection_facts(entering, [observation.id]))[
        observation.id
    ]
    await service.record_verified_observation(entering, facts)

    finalizing = asyncio.create_task(
        finalize_by_slug(session_factory, "cli-race", settings=api_settings, now=NOW, kick=kicks)
    )
    await asyncio.sleep(BLOCKED_FOR)
    assert not finalizing.done()  # waiting for the contest lock
    await entering.commit()
    await entering.close()

    result = await finalizing
    assert result.outcome is FinalizeOutcome.FINALIZED
    assert result.contest is not None
    assert [winner.user_id for winner in result.contest.winners] == [observer.id]


async def test_an_entry_after_finalisation_started_is_not_taken(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    due = await contest(session, status=ContestStatus.FINISHED)
    await joined(session, due.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    finalizing = session_factory()
    result = await finalize_contest(
        finalizing,
        due.id,
        now=NOW,
        settings=api_settings.contests,
        skip_locked=False,
        require_grace=True,
    )
    assert result.outcome is FinalizeOutcome.FINALIZED

    consumer = asyncio.create_task(handle(verified(observation), deps=deps))
    await asyncio.sleep(BLOCKED_FOR)
    assert not consumer.done()  # waiting for the finalisation's lock
    await finalizing.commit()
    await finalizing.close()

    assert await consumer is ContestOutcome.SKIPPED
    assert await entries_of(session, due.id) == {}
    row = await standing(session, due.id, observer.id)
    assert row is not None
    assert (row.score, row.final_rank, row.is_winner) == (0.0, 1, False)


async def test_removals_after_finalisation_leave_the_results(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    *,
    deps: ContestDeps,
    fast_security: SecuritySettings,
    kicks: RecordingKick,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    due = await contest(session, status=ContestStatus.FINISHED)
    await joined(session, due.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    await handle(verified(observation), deps=deps)
    await run_lifecycle(session_factory, settings=api_settings, now=due.ends_at + GRACE, kick=kicks)

    assert await handle(deleted(observation), deps=deps) is ContestOutcome.SKIPPED

    assert list(await entries_of(session, due.id)) == [observation.id]
    row = await standing(session, due.id, observer.id)
    assert row is not None
    assert (row.score, row.final_rank, row.is_winner) == (1.0, 1, True)


async def test_finalising_by_slug_skips_the_grace_period(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    kicks: RecordingKick,
) -> None:
    ended = await create_contest(
        session,
        slug="just-ended",
        status=ContestStatus.ACTIVE,
        starts_at=NOW - timedelta(days=2),
        ends_at=NOW - timedelta(minutes=5),
    )
    await create_contest(session, slug="still-running", status=ContestStatus.ACTIVE)
    await create_contest(
        session,
        slug="draft-ended",
        status=ContestStatus.DRAFT,
        starts_at=NOW - timedelta(days=2),
        ends_at=NOW - timedelta(days=1),
    )

    finalized = await finalize_by_slug(
        session_factory, "just-ended", settings=api_settings, now=NOW, kick=kicks
    )
    again = await finalize_by_slug(
        session_factory, "just-ended", settings=api_settings, now=NOW, kick=kicks
    )
    running = await finalize_by_slug(
        session_factory, "still-running", settings=api_settings, now=NOW, kick=kicks
    )
    draft = await finalize_by_slug(
        session_factory, "draft-ended", settings=api_settings, now=NOW, kick=kicks
    )
    unknown = await finalize_by_slug(
        session_factory, "no-such-contest", settings=api_settings, now=NOW, kick=kicks
    )

    assert finalized.outcome is FinalizeOutcome.FINALIZED
    assert again.outcome is FinalizeOutcome.ALREADY_FINALIZED
    assert running.outcome is FinalizeOutcome.NOT_DUE
    assert draft.outcome is FinalizeOutcome.NOT_DUE
    assert unknown.outcome is FinalizeOutcome.NOT_FOUND
    assert await _status(session, ended.id) == (ContestStatus.FINISHED, NOW)
    assert len(await finalized_events(session)) == 1
    assert len(kicks.calls) == 1


@pytest.fixture
def cli_settings(settings: Settings) -> Settings:
    """Process settings without relay kicks (no broker traffic from the CLI tests)."""
    return settings.model_copy(
        update={"outbox": settings.outbox.model_copy(update={"kick_on_commit": False})}
    )


async def test_the_cli_command_reports_each_outcome(
    session: AsyncSession, cli_settings: Settings
) -> None:
    now = datetime.now(UTC)
    await create_contest(
        session,
        slug="cli-ended",
        status=ContestStatus.ACTIVE,
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(minutes=1),
    )
    await create_contest(session, slug="cli-running", status=ContestStatus.ACTIVE)

    assert await cli.contest_finalize(cli_settings, slug="cli-ended") == cli.EXIT_OK
    assert await cli.contest_finalize(cli_settings, slug="cli-ended") == cli.EXIT_OK
    assert await cli.contest_finalize(cli_settings, slug="cli-running") == cli.EXIT_NOT_ENDED
    assert await cli.contest_finalize(cli_settings, slug="unknown") == cli.EXIT_NOT_FOUND
    assert len(await finalized_events(session)) == 1


async def test_the_cli_command_reports_database_errors(cli_settings: Settings) -> None:
    broken = cli_settings.model_copy(
        update={
            "database": cli_settings.database.model_copy(
                update={"url": "postgresql+asyncpg://circuif:wrong@127.0.0.1:1/none"}
            )
        }
    )

    assert await cli.contest_finalize(broken, slug="anything") == cli.EXIT_FAILURE


def test_the_cli_command_needs_a_slug() -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["contest-finalize"])

    assert exit_info.value.code == 2


async def test_linking_an_event_before_finalisation_gets_the_summary_later(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    api_settings: Settings,
    kicks: RecordingKick,
) -> None:
    due = await create_contest(
        session,
        status=ContestStatus.FINISHED,
        starts_at=NOW - timedelta(days=9),
        ends_at=NOW - GRACE,
    )
    event = await _event(session, "ceremony-before", due.id)
    assert await _summary(session, event.id) == {}

    await run_lifecycle(session_factory, settings=api_settings, now=NOW, kick=kicks)

    assert (await _summary(session, event.id))["contest_id"] == str(due.id)
