"""Joining a contest: the two transactions, the backfill and the races around them."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import SecuritySettings, Settings
from app.core.enums import ContentVisibility
from app.modules.contests import service
from app.modules.contests.consumers import ContestDeps, ContestOutcome, handle
from app.modules.contests.enums import ContestStatus
from app.modules.contests.models import ContestParticipant
from tests.factories.auth import auth_headers, create_user
from tests.factories.observations import DEFAULT_OBSERVED_AT
from tests.factories.species import create_species
from tests.integration.contests.helpers import (
    contest,
    deleted,
    entries_of,
    joined,
    observe,
    soft_delete,
    standing,
    verified,
)

API = "/api/v1"
# How long a task gets to show that it is blocked on a lock.
BLOCKED_FOR = 0.3


async def test_joining_backfills_the_qualifying_verified_observations(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    flower = await create_species(session)
    other = await create_species(session)
    running = await contest(session, slug="manisa-flora-week")
    counted = await observe(session, observer.id, flower.id, hours=1)
    second = await observe(session, observer.id, other.id, hours=2)
    await observe(session, observer.id, flower.id, visibility=ContentVisibility.FOLLOWERS)
    await observe(session, observer.id, flower.id, hours=24 * 30)
    await observe(session, observer.id, other.id, deleted=True)

    response = await client.post(
        f"{API}/contests/manisa-flora-week/join", headers=auth_headers(api_settings, observer)
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "joined": True,
        "score": 2.0,
        "entry_count": 2,
        "rank": 1,
        "is_winner": False,
    }
    assert set(await entries_of(session, running.id)) == {counted.id, second.id}

    again = await client.post(
        f"{API}/contests/manisa-flora-week/join", headers=auth_headers(api_settings, observer)
    )

    assert again.status_code == 200
    assert again.json() == response.json()
    assert len(await entries_of(session, running.id)) == 2


async def test_joining_a_scheduled_contest_is_allowed(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    await contest(session, slug="spring-bioblitz", status=ContestStatus.SCHEDULED)

    response = await client.post(
        f"{API}/contests/spring-bioblitz/join", headers=auth_headers(api_settings, observer)
    )

    assert response.status_code == 200
    assert response.json()["joined"] is True
    assert response.json()["score"] == 0.0


async def test_closed_drafts_and_unknown_contests_cannot_be_joined(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    headers = auth_headers(api_settings, observer)
    await contest(session, slug="finished-one", status=ContestStatus.FINISHED)
    await contest(session, slug="archived-one", status=ContestStatus.ARCHIVED)
    await contest(session, slug="draft-one", status=ContestStatus.DRAFT)

    finished = await client.post(f"{API}/contests/finished-one/join", headers=headers)
    archived = await client.post(f"{API}/contests/archived-one/join", headers=headers)
    draft = await client.post(f"{API}/contests/draft-one/join", headers=headers)
    unknown = await client.post(f"{API}/contests/no-such-contest/join", headers=headers)
    anonymous = await client.post(f"{API}/contests/finished-one/join")

    assert finished.status_code == archived.status_code == 409
    assert finished.json()["code"] == "contest_closed"
    assert draft.status_code == unknown.status_code == 404
    assert draft.json()["code"] == "contest_not_found"
    assert anonymous.status_code == 401
    await session.commit()
    assert not (await session.scalars(sa.select(ContestParticipant))).all()


async def _join_first_transaction(
    session_factory: async_sessionmaker[AsyncSession], slug: str, user_id: object
) -> AsyncSession:
    """Transaction 1 of a join, left uncommitted."""
    joining = session_factory()
    locked = await service.lock_joinable_contest(joining, slug)
    await service.add_participation(joining, locked.id, user_id)  # type: ignore[arg-type]
    return joining


async def test_a_verification_between_the_two_join_transactions_counts_once(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session, slug="race-one")
    observation = await observe(session, observer.id, species.id)
    joining = await _join_first_transaction(session_factory, "race-one", observer.id)
    await joining.commit()

    # The consumer sees the committed participation and enters the observation ...
    assert await handle(verified(observation), deps=deps) is ContestOutcome.APPLIED
    # ... and the backfill finds the entry already there.
    assert await service.backfill_participant(joining, running.id, observer.id) == 0
    await joining.commit()
    await joining.close()

    assert list(await entries_of(session, running.id)) == [observation.id]
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (1.0, 1)


async def test_a_verification_before_the_participation_commits_is_backfilled(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session, slug="race-two")
    observation = await observe(session, observer.id, species.id)
    joining = await _join_first_transaction(session_factory, "race-two", observer.id)

    # The participation is not committed yet: the consumer finds no contest.
    assert await handle(verified(observation), deps=deps) is ContestOutcome.SKIPPED
    await joining.commit()
    assert await service.backfill_participant(joining, running.id, observer.id) == 1
    await joining.commit()
    await joining.close()

    assert list(await entries_of(session, running.id)) == [observation.id]
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert row.score == 1.0


async def test_a_verification_during_the_backfill_waits_for_it(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session, slug="race-three")
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    backfilling = session_factory()
    assert await service.backfill_participant(backfilling, running.id, observer.id) == 1

    consumer = asyncio.create_task(handle(verified(observation), deps=deps))
    await asyncio.sleep(BLOCKED_FOR)
    assert not consumer.done()  # waiting for the participant lock
    await backfilling.commit()
    await backfilling.close()

    assert await consumer is ContestOutcome.SKIPPED
    assert list(await entries_of(session, running.id)) == [observation.id]
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (1.0, 1)


async def test_a_join_and_a_verification_at_the_same_time_count_once(
    session: AsyncSession,
    client: httpx.AsyncClient,
    api_settings: Settings,
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    for attempt in range(5):
        observer = await create_user(session, settings=fast_security)
        species = await create_species(session)
        running = await contest(session, slug=f"race-concurrent-{attempt}")
        observation = await observe(session, observer.id, species.id)

        response, _ = await asyncio.gather(
            client.post(
                f"{API}/contests/{running.slug}/join",
                headers=auth_headers(api_settings, observer),
            ),
            handle(verified(observation), deps=deps),
        )

        assert response.status_code == 200
        assert list(await entries_of(session, running.id)) == [observation.id]
        row = await standing(session, running.id, observer.id)
        assert row is not None
        assert (row.score, row.entry_count) == (1.0, 1)


async def test_a_removal_waits_for_an_entry_being_inserted(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    deps: ContestDeps,
    fast_security: SecuritySettings,
) -> None:
    # The backfill read the observation while it was still verified and is
    # inserting its entry when the deletion's event arrives.
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(session, slug="race-delete")
    await joined(session, running.id, observer.id)
    observation = await observe(session, observer.id, species.id)
    backfilling = session_factory()
    assert await service.backfill_participant(backfilling, running.id, observer.id) == 1
    await soft_delete(session, observation)

    removal = asyncio.create_task(handle(deleted(observation), deps=deps))
    await asyncio.sleep(BLOCKED_FOR)
    assert not removal.done()  # waiting for the participant lock
    await backfilling.commit()
    await backfilling.close()

    assert await removal is ContestOutcome.APPLIED
    assert await entries_of(session, running.id) == {}
    row = await standing(session, running.id, observer.id)
    assert row is not None
    assert (row.score, row.entry_count) == (0.0, 0)


async def test_a_backfill_after_the_window_closed_still_counts_window_observations(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    fast_security: SecuritySettings,
) -> None:
    observer = await create_user(session, settings=fast_security)
    species = await create_species(session)
    running = await contest(
        session,
        status=ContestStatus.FINISHED,
        ends_at=DEFAULT_OBSERVED_AT + timedelta(hours=1),
    )
    await joined(session, running.id, observer.id)
    inside = await observe(session, observer.id, species.id)
    await observe(session, observer.id, species.id, hours=1)

    async with session_factory() as backfilling:
        assert await service.backfill_participant(backfilling, running.id, observer.id) == 1
        await backfilling.commit()

    assert list(await entries_of(session, running.id)) == [inside.id]
