"""What rankings take from the process (``feed.ranking_meta_cache_seconds``) and how a
cold start's concurrent first pages share work.

A ranking may use post metadata and author facts read by an earlier ranking a
few seconds ago; pages never do: a post deleted or an author hidden since is
still caught by the page check (Redis tombstones, PostgreSQL). Concurrent
first pages of one process rebuild a shared cold timeline once and count the
followees' followers once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.feed import service as feed_service
from app.modules.feed.consumers import FeedOutcome, handle
from app.modules.observations.models import Observation
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service as social_service
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope
from tests.factories.settings import set_user_settings
from tests.factories.social import follow
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import EXPLORE_API, FEED_API, fetch, item_ids, share


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", rarity_score=0.3)


@pytest.fixture(autouse=True)
def fresh_process_caches() -> Iterator[None]:
    """Each test starts without metadata or author facts kept by earlier tests."""
    for cache in (feed_service.ranking_metas, feed_service.ranking_authors):
        cache.clear()
    yield
    for cache in (feed_service.ranking_metas, feed_service.ranking_authors):
        cache.clear()


@pytest.mark.parametrize(
    "feed_overrides", [{"snapshot_reuse_seconds": 0, "ranking_meta_cache_seconds": 60}]
)
async def test_a_post_deleted_since_the_cached_ranking_read_is_never_shown(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    observation, deleted = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    _, kept = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    first = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)
    assert set(item_ids(first)) == {str(deleted), str(kept)}
    assert feed_service.ranking_metas.get_many([deleted], ttl_seconds=60)[0]

    await world.session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=sa.func.now())
    )
    await world.session.commit()
    outcome = await handle(envelope(deleted_event(observation)), deps=world.deps)
    assert outcome is FeedOutcome.REMOVED
    # The process still holds the live metadata: the next ranking may rank the post...
    assert feed_service.ranking_metas.get_many([deleted], ttl_seconds=60)[0]
    after = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)

    # ...but the page check reads the tombstone and PostgreSQL.
    assert item_ids(after) == [str(kept)]


@pytest.mark.parametrize("change", ["frozen", "private_profile"])
@pytest.mark.parametrize(
    "feed_overrides", [{"snapshot_reuse_seconds": 0, "ranking_meta_cache_seconds": 60}]
)
async def test_an_author_hidden_since_the_cached_ranking_read_is_never_shown(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    change: str,
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    _, post_id = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    first = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)
    assert item_ids(first) == [str(post_id)]
    assert feed_service.ranking_authors.get_many([author.id], ttl_seconds=60)[0]

    if change == "frozen":
        await world.session.execute(
            sa.update(User).where(User.id == author.id).values(status=UserStatus.FROZEN)
        )
        await world.session.commit()
    else:
        await set_user_settings(
            world.session, author.id, profile_visibility=ProfileVisibility.PRIVATE
        )
    after = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)

    assert item_ids(after) == []


@pytest.mark.parametrize("feed_overrides", [{"ranking_meta_cache_seconds": 0}])
async def test_without_the_cache_every_ranking_reads_redis(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    response = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)

    assert item_ids(response)
    assert feed_service.ranking_metas.get_many([author.id], ttl_seconds=60) == ({}, [author.id])


@pytest.mark.parametrize("feed_overrides", [{"celebrity_follower_threshold": 2}])
async def test_concurrent_cold_first_pages_share_the_shared_work(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    celebrity = await create_user(world.session, settings=world.security)
    viewers = [await create_user(world.session, settings=world.security) for _ in range(6)]
    for viewer in viewers:
        await follow(world.session, viewer.id, celebrity.id)
    posts = [
        (await share(world.session, world.deps, user_id=celebrity.id, species_id=species.id))[1]
        for _ in range(2)
    ]
    # Cold: the fan-out flagged the celebrity; forget the flag, the author timeline
    # does not exist yet (fan-out never creates one).
    await world.redis.delete(world.store.celebrity_key(celebrity.id))
    assert not await world.redis.exists(world.store.author(celebrity.id).key)
    rebuilds: list[list[Any]] = []
    counts: list[list[Any]] = []
    original_keys = social_service.recent_post_keys_of_authors
    original_counts = social_service.accepted_follower_count_capped

    async def counting_keys(session: AsyncSession, author_ids: Any, **kw: Any) -> Any:
        authors = sorted(set(author_ids))
        if authors == [celebrity.id]:
            rebuilds.append(authors)
            await asyncio.sleep(0.05)  # the other first pages arrive meanwhile
        return await original_keys(session, author_ids, **kw)

    async def counting_counts(session: AsyncSession, author_ids: Any, **kw: Any) -> Any:
        counts.append(sorted(set(author_ids)))
        await asyncio.sleep(0.05)
        return await original_counts(session, author_ids, **kw)

    monkeypatch.setattr(social_service, "recent_post_keys_of_authors", counting_keys)
    monkeypatch.setattr(social_service, "accepted_follower_count_capped", counting_counts)

    responses = await asyncio.gather(
        *(fetch(client, FEED_API, settings=api_settings, viewer=viewer) for viewer in viewers)
    )

    expected = [str(post_id) for post_id in reversed(posts)]
    assert [item_ids(response) for response in responses] == [expected] * len(viewers)
    assert len(rebuilds) == 1, "the celebrity's cold author timeline is rebuilt once"
    assert counts == [[celebrity.id]], "the followees' followers are counted once"
