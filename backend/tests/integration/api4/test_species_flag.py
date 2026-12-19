"""Every observation species object carries ``is_location_sensitive`` (contract 16.5).

The feed, journal, map and species list endpoints are asserted in their own
tests (``tests/integration/feed``, ``tests/integration/agenda``,
``test_map_additions`` and ``test_species_observations``); this module covers
the review queue and the contest entries.
"""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.modules.contests.consumers import ContestDeps, handle
from tests.factories.review import create_review_observation
from tests.factories.species import create_anemone_coronaria, create_species
from tests.integration.api4.helpers import API, AccountFactory
from tests.integration.contests.helpers import contest, joined, observe, verified


async def test_the_review_queue_flags_each_species(
    client: httpx.AsyncClient, session: AsyncSession, account: AccountFactory
) -> None:
    observer = await account()
    expert = await account(role=UserRole.EXPERT, specialties=("flower",))
    anemone = await create_anemone_coronaria(session)
    common = await create_species(session)
    await create_review_observation(
        session,
        user_id=observer.id,
        predicted_species_id=anemone.id,
        suggested_species_id=common.id,
    )

    response = await client.get(f"{API}/review/queue", headers=expert.headers)

    assert response.status_code == 200, response.text
    (item,) = response.json()["items"]
    assert item["predicted_species"]["id"] == str(anemone.id)
    assert item["predicted_species"]["is_location_sensitive"] is True
    assert item["suggested_species"]["id"] == str(common.id)
    assert item["suggested_species"]["is_location_sensitive"] is False


async def test_contest_entries_flag_their_species(
    client: httpx.AsyncClient,
    session: AsyncSession,
    account: AccountFactory,
    worker_resources: Settings,
) -> None:
    participant = await account()
    anemone = await create_anemone_coronaria(session)
    running = await contest(session, slug="isaretli-yarisma")
    await joined(session, running.id, participant.id)
    observation = await observe(session, participant.id, anemone.id, sensitive=True)
    deps = ContestDeps(session_factory=db.sessionmaker, settings=worker_resources)
    await handle(verified(observation), deps=deps)

    response = await client.get(
        f"{API}/contests/isaretli-yarisma/entries/mine", headers=participant.headers
    )

    assert response.status_code == 200, response.text
    (entry,) = response.json()["items"]
    species = entry["observation"]["species"]
    assert species["id"] == str(anemone.id)
    assert species["is_location_sensitive"] is True
