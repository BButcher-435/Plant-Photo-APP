"""Reuse of a viewer's ranking by the next first page (``feed.snapshot_reuse_seconds``).

An authenticated first page without ``near`` reuses the viewer's previous
ranking of the same feed while its fingerprint holds: the viewer's follows,
mutual follows and blocks, and the state of every timeline its candidates
came from. These tests pin what may and may not be reused:

* a repeated first page answers from the same snapshot (no new ranking);
* a post fanned out to the viewer's home timeline (theirs or a followed
  author's), a new post of a followed celebrity (pulled, not pushed), a new
  public post in explore, a new follow or a block: each makes the next first
  page rank afresh and show the change at once;
* a ranking read from an empty timeline (which does not exist in Redis, and
  which fan-out never creates) is never reused, so the first post of a
  followed author or the first public post shows at once too;
* what a reused ranking still holds is checked against PostgreSQL on every
  page: a deleted post, a post that became followers-only, a blocked or
  frozen author never show up;
* rankings made with ``near`` are never reused and nothing derived from
  ``near`` is stored; the window and ``snapshot_reuse_seconds = 0`` bound it.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any, cast

import h3
import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.pagination import cursor_codec
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.feed import service as feed_service
from app.modules.feed.consumers import FeedOutcome, handle
from app.modules.feed.scorer import FeedScorer, ViewerContext, build_scorer
from app.modules.feed.timeline import TimelineStore
from app.modules.observations.models import Observation
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope
from tests.factories.social import block, follow
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import (
    EXPLORE_API,
    FEED_API,
    fetch,
    item_ids,
    seed_timeline,
    share,
    snapshot_of,
    soft_delete_post,
)

# A resolution-7 cell near Manisa (Spil mountain).
NEAR_CELL = h3.latlng_to_cell(38.55, 27.40, 7)


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", rarity_score=0.3)


@pytest.fixture
def rankings(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The number of candidates of every ranking made (one entry per ranking)."""
    made: list[int] = []
    original = FeedScorer.score_many

    def counting(self: FeedScorer, candidates: Any, viewer: Any) -> list[float]:
        made.append(len(candidates))
        return original(self, candidates, viewer)

    monkeypatch.setattr(FeedScorer, "score_many", counting)
    return made


def _snapshot(settings: Settings, response: httpx.Response, scope: str = "feed.home") -> str:
    cursor = response.json()["next_cursor"]
    assert cursor is not None, response.text
    return snapshot_of(settings, cursor, scope)[0]


async def _viewer_with_posts(
    world: FeedWorld, species: SpeciesBrief, *, posts: int = 3
) -> tuple[User, User, list[uuid.UUID]]:
    """A viewer following an author with ``posts`` shared posts (the viewer's home
    timeline is built from PostgreSQL by the first read; fan-out writes into it
    afterwards)."""
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    shared = [
        (await share(world.session, world.deps, user_id=author.id, species_id=species.id))[1]
        for _ in range(posts)
    ]
    return viewer, author, shared


async def test_a_repeated_first_page_reuses_the_ranking(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer, _, shared = await _viewer_with_posts(world, species)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    again = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)

    assert len(rankings) == 1
    assert _snapshot(api_settings, again) == _snapshot(api_settings, first)
    assert item_ids(again) == item_ids(first)
    assert set(item_ids(first)) <= {str(post_id) for post_id in shared}


@pytest.mark.parametrize("by", ["followed_author", "viewer"])
async def test_a_post_fanned_out_to_the_home_timeline_ends_the_reuse(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    *,
    rankings: list[int],
    by: str,
) -> None:
    viewer, author, _ = await _viewer_with_posts(world, species)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    poster = author if by == "followed_author" else viewer
    _, fresh = await share(world.session, world.deps, user_id=poster.id, species_id=species.id)

    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 2
    assert str(fresh) in item_ids(after)
    assert str(fresh) not in item_ids(first)


@pytest.mark.parametrize("feed_overrides", [{"celebrity_follower_threshold": 2}])
async def test_a_new_post_of_a_followed_celebrity_ends_the_reuse(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    celebrity = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    fan = await create_user(world.session, settings=world.security)
    for follower in (viewer, fan):
        await follow(world.session, follower.id, celebrity.id)
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    _, old = await share(world.session, world.deps, user_id=celebrity.id, species_id=species.id)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert item_ids(first) == [str(old)]

    # Pulled, not pushed: only the celebrity's author timeline changes.
    _, fresh = await share(world.session, world.deps, user_id=celebrity.id, species_id=species.id)
    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 2
    assert item_ids(after) == [str(fresh), str(old)]


async def test_a_new_public_post_ends_the_reuse_of_an_explore_ranking(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer = await create_user(world.session, settings=world.security)
    author = await create_user(world.session, settings=world.security)
    _, old = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    first = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)
    again = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)
    assert len(rankings) == 1
    assert item_ids(again) == item_ids(first) == [str(old)]

    _, fresh = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    after = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 2
    assert item_ids(after) == [str(fresh), str(old)]


@pytest.mark.parametrize(
    ("path", "visibility"),
    [
        (FEED_API, ContentVisibility.FOLLOWERS),
        (FEED_API, ContentVisibility.PUBLIC),
        (EXPLORE_API, ContentVisibility.PUBLIC),
    ],
)
async def test_a_ranking_read_from_an_empty_timeline_is_never_reused(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    *,
    path: str,
    visibility: ContentVisibility,
) -> None:
    """An empty timeline does not exist in Redis and fan-out never creates one, so its
    state stays "missing" when a post arrives: a ranking read from it must not be
    reused, or the first post of a followed author (or the first public post) would
    stay hidden for the whole reuse window."""
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    empty = await fetch(client, path, settings=api_settings, viewer=viewer)
    assert item_ids(empty) == []

    _, fresh = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id, visibility=visibility
    )
    after = await fetch(client, path, settings=api_settings, viewer=viewer)

    assert item_ids(after) == [str(fresh)]


@pytest.mark.parametrize("change", ["follow", "block"])
async def test_a_new_follow_or_block_ends_the_reuse(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    *,
    rankings: list[int],
    change: str,
) -> None:
    viewer, author, shared = await _viewer_with_posts(world, species)
    other = await create_user(world.session, settings=world.security)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)

    if change == "follow":
        await follow(world.session, viewer.id, other.id)
    else:
        await block(world.session, viewer.id, author.id)
    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)

    assert len(rankings) == 2
    assert _snapshot(api_settings, first) != (
        _snapshot(api_settings, after) if after.json()["next_cursor"] else None
    )
    if change == "block":
        assert not {str(post_id) for post_id in shared} & set(item_ids(after))


async def test_a_reused_ranking_never_shows_a_post_deleted_since(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer, _, shared = await _viewer_with_posts(world, species)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    newest = shared[-1]
    assert item_ids(first)[0] == str(newest)

    # Deleted in PostgreSQL only: Redis still calls it live, the timeline is unchanged.
    await soft_delete_post(world.session, newest)
    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 1, "the timelines did not change: the ranking is reused"
    assert str(newest) not in item_ids(after)
    assert set(item_ids(after)) == {str(post_id) for post_id in shared[:-1]}


async def test_a_reused_ranking_never_shows_a_post_whose_deletion_was_fanned_out(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
) -> None:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    observation, post_id = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    _, kept = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert set(item_ids(first)) == {str(post_id), str(kept)}

    await world.session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=sa.func.now())
    )
    await world.session.commit()
    outcome = await handle(envelope(deleted_event(observation)), deps=world.deps)
    assert outcome is FeedOutcome.REMOVED
    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(after) == [str(kept)]


@pytest.mark.parametrize("change", ["followers_only", "frozen_author"])
async def test_a_reused_ranking_checks_visibility_and_authors_again(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    *,
    rankings: list[int],
    change: str,
) -> None:
    viewer, _, (kept,) = await _viewer_with_posts(world, species, posts=1)
    author = await create_user(world.session, settings=world.security)
    observation, post_id = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    # The viewer does not follow the author: explore tops the home feed up with the
    # author's public post (the followed author's post keeps the home timeline from
    # being empty: a ranking read from a missing timeline is never reused).
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert set(item_ids(first)) == {str(post_id), str(kept)}

    if change == "followers_only":
        await world.session.execute(
            sa.update(Observation)
            .where(Observation.id == observation.id)
            .values(visibility=ContentVisibility.FOLLOWERS)
        )
    else:
        await world.session.execute(
            sa.update(User).where(User.id == author.id).values(status=UserStatus.FROZEN)
        )
    await world.session.commit()
    after = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 1, "nothing the fingerprint covers changed: the ranking is reused"
    assert item_ids(after) == [str(kept)]


async def test_rankings_made_with_near_are_never_reused_nor_remembered(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer, _, _ = await _viewer_with_posts(world, species)
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, near=NEAR_CELL)
    again = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, near=NEAR_CELL)
    explore = await fetch(client, EXPLORE_API, settings=api_settings, viewer=viewer, near=NEAR_CELL)

    assert len(rankings) == 3
    assert item_ids(first) == item_ids(again)
    assert item_ids(explore)
    pointer_keys = [key async for key in world.redis.scan_iter(match="*feed:snapreuse:*")]
    assert pointer_keys == []

    # A pointer made without near holds no trace of it either.
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    (pointer_key,) = [key async for key in world.redis.scan_iter(match="*feed:snapreuse:*")]
    value = (await world.redis.get(pointer_key)).decode()
    latitude, longitude = h3.cell_to_latlng(NEAR_CELL)
    for trace in (NEAR_CELL, f"{latitude:.3f}", f"{longitude:.3f}"):
        assert trace not in value


@pytest.mark.parametrize("feed_overrides", [{"snapshot_reuse_seconds": 0}])
async def test_no_reuse_when_the_window_is_zero(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer, _, _ = await _viewer_with_posts(world, species)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 2
    assert [key async for key in world.redis.scan_iter(match="*feed:snapreuse:*")] == []


@pytest.mark.parametrize("feed_overrides", [{"snapshot_reuse_seconds": 1}])
async def test_a_ranking_is_reused_within_its_window_only(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    rankings: list[int],
) -> None:
    viewer, _, _ = await _viewer_with_posts(world, species)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert len(rankings) == 1
    await asyncio.sleep(1.2)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert len(rankings) == 2


async def test_the_pages_of_a_reused_ranking_follow_its_cursor(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
) -> None:
    viewer, _, shared = await _viewer_with_posts(world, species, posts=4)
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=2)
    reused = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=2)
    rest = await fetch(
        client,
        FEED_API,
        settings=api_settings,
        viewer=viewer,
        limit=2,
        cursor=reused.json()["next_cursor"],
    )

    assert item_ids(reused) + item_ids(rest) == [str(post_id) for post_id in reversed(shared)]


def test_the_fingerprint_covers_the_scorer_and_the_candidate_settings(
    api_settings: Settings,
) -> None:
    """Two settings that rank differently never share a fingerprint."""
    context = ViewerContext(uuid.uuid4(), frozenset(), frozenset(), None, datetime.now(UTC))
    state = feed_service.ViewerState(context=context, blocked=frozenset())
    states = {"circuif-test:feed:home:x": "3|a|1.0"}

    def fingerprint(settings: Settings) -> str:
        reader = feed_service.FeedReader(
            cast(AsyncSession, None),  # _fingerprint reads neither the session
            cast(TimelineStore, None),  # nor Redis
            settings=settings,
            scorer=build_scorer(settings),
            codec=cursor_codec(settings.security),
        )
        return reader._fingerprint(feed_service.FeedKind.HOME, state, states)

    base = fingerprint(api_settings)
    other_weights = api_settings.model_copy(
        update={
            "feed": api_settings.feed.model_copy(
                update={"weights": {**api_settings.feed.weights, "affinity": 0.5}}
            )
        }
    )
    other_candidates = api_settings.model_copy(
        update={"feed": api_settings.feed.model_copy(update={"candidate_limit": 40})}
    )
    assert fingerprint(api_settings) == base
    assert fingerprint(other_weights) != base
    assert fingerprint(other_candidates) != base
