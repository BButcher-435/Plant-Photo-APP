"""Feed read path consistency: PostgreSQL is authoritative over Redis, missing
metadata and timelines are rebuilt (without losing concurrent fan-outs),
celebrities are pulled, and anonymous explore readers share one ranking."""

from __future__ import annotations

import uuid
from typing import Any

import h3
import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.geo import PublicPoint
from app.modules.auth.models import User
from app.modules.feed.consumers import FeedOutcome, handle
from app.modules.feed.scorer import haversine_km
from app.modules.feed.service import EXPLORE_CURSOR_SCOPE, HOME_CURSOR_SCOPE
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.models import Observation
from app.modules.social import service as social_service
from app.modules.species.service import SpeciesBrief
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope, verified_event
from tests.factories.social import follow
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import (
    EXPLORE_API,
    FEED_API,
    fetch,
    item_ids,
    members,
    post_hash,
    seed_timeline,
    share,
    share_post_id,
    snapshot_of,
    soft_delete_post,
    verified_observation,
)


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", rarity_score=0.6)


async def _author_and_follower(world: FeedWorld) -> tuple[User, User]:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    return author, viewer


# --- PostgreSQL is authoritative ------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    ["post_deleted", "observation_deleted", "observation_private", "observation_rejected"],
)
async def test_a_post_redis_still_calls_live_is_dropped_when_postgresql_says_otherwise(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    change: str,
) -> None:
    author, viewer = await _author_and_follower(world)
    keys = [
        world.store.home(viewer.id).key,
        world.store.author(author.id).key,
        world.store.explore().key,
    ]
    for key in keys:
        await seed_timeline(world.redis, key)
    observation, post_id = await share(
        world.session, world.deps, user_id=author.id, species_id=species.id
    )
    _, kept = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    if change == "post_deleted":
        await soft_delete_post(world.session, post_id)
    else:
        values: dict[str, Any] = {
            "observation_deleted": {"deleted_at": sa.func.now()},
            "observation_private": {"visibility": ContentVisibility.PRIVATE},
            "observation_rejected": {
                "status": ObservationStatus.REJECTED,
                "rejection_reason": RejectionReason.DUPLICATE,
            },
        }[change]
        await world.session.execute(
            sa.update(Observation).where(Observation.id == observation.id).values(**values)
        )
        await world.session.commit()
    assert (await post_hash(world.redis, world.store.post_key(post_id)))["deleted"] == "0"

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(response) == [str(kept)]
    # Permanent states are tombstoned; a private observation is transient (Phase 4
    # 10.1): the post is dropped from the timelines but its hash is no tombstone,
    # so it comes back when the observation is public again.
    expected = "0" if change == "observation_private" else "1"
    assert (await post_hash(world.redis, world.store.post_key(post_id)))["deleted"] == expected
    for key in keys:
        assert str(post_id) not in await members(world.redis, key)
        assert str(kept) in await members(world.redis, key)


async def test_a_cursor_page_skips_posts_deleted_since_the_first_page(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author, viewer = await _author_and_follower(world)
    shared = {
        post_id: observation
        for observation, post_id in [
            await share(world.session, world.deps, user_id=author.id, species_id=species.id)
            for _ in range(4)
        ]
    }
    first = await fetch(client, FEED_API, settings=api_settings, viewer=viewer, limit=1)
    (first_id,) = item_ids(first)
    remaining = [post_id for post_id in shared if str(post_id) != first_id]
    # One post is removed through the consumer (tombstone), one only in PostgreSQL.
    by_event, in_db_only, kept = remaining
    observation = shared[by_event]
    await world.session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=sa.func.now())
    )
    await world.session.commit()
    assert (
        await handle(envelope(deleted_event(observation)), deps=world.deps) is FeedOutcome.REMOVED
    )
    await soft_delete_post(world.session, in_db_only)

    second = await fetch(
        client,
        FEED_API,
        settings=api_settings,
        viewer=viewer,
        limit=3,
        cursor=first.json()["next_cursor"],
    )

    assert item_ids(second) == [str(kept)]
    assert second.json()["next_cursor"] is None


# --- Metadata backfill ----------------------------------------------------------------------------


async def test_missing_post_metadata_is_rebuilt_from_postgresql(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    author, viewer = await _author_and_follower(world)
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    _, post_id = await share(
        world.session,
        world.deps,
        user_id=author.id,
        species_id=species.id,
        sensitive=True,
        requested=LocationVisibility.GENERALIZED,
    )
    key = world.store.post_key(post_id)
    written = await post_hash(world.redis, key)
    await world.redis.delete(key)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(response) == [str(post_id)]
    assert await post_hash(world.redis, key) == written
    assert written["rarity"] == "0.6"
    assert 0 < await world.redis.ttl(key) <= api_settings.feed.post_meta_ttl_seconds


async def test_a_post_that_vanished_from_postgresql_is_tombstoned(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings
) -> None:
    viewer = await create_user(world.session, settings=world.security)
    ghost = uuid.uuid4()
    home = world.store.home(viewer.id).key
    await world.redis.zadd(home, {str(ghost): 1})

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(response) == []
    assert (await post_hash(world.redis, world.store.post_key(ghost)))["deleted"] == "1"
    assert not await world.redis.exists(home)


# --- Celebrities ----------------------------------------------------------------------------------


@pytest.mark.parametrize("feed_overrides", [{"celebrity_follower_threshold": 2}])
async def test_followed_celebrities_are_pulled_with_capped_flags(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    celebrity, viewer = await _author_and_follower(world)
    fan = await create_user(world.session, settings=world.security)
    await follow(world.session, fan.id, celebrity.id)
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    _, post_id = await share(world.session, world.deps, user_id=celebrity.id, species_id=species.id)
    assert str(post_id) not in await members(world.redis, world.store.home(viewer.id).key)
    assert not await world.redis.exists(world.store.author(celebrity.id).key)
    await world.redis.delete(world.store.celebrity_key(celebrity.id))
    caps: list[tuple[set[uuid.UUID], int]] = []
    original = social_service.accepted_follower_count_capped

    async def spy(session: AsyncSession, author_ids: Any, *, cap: int) -> dict[uuid.UUID, int]:
        caps.append((set(author_ids), cap))
        return await original(session, author_ids, cap=cap)

    monkeypatch.setattr(social_service, "accepted_follower_count_capped", spy)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    assert item_ids(response) == [str(post_id)]
    assert caps == [({celebrity.id}, 2)]
    assert await world.store.celebrity_flags([celebrity.id]) == {celebrity.id: True}
    assert await members(world.redis, world.store.author(celebrity.id).key) == [str(post_id)]
    # The flag is cached: the next read counts nothing.
    await fetch(client, FEED_API, settings=api_settings, viewer=viewer)
    assert len(caps) == 1


# --- Cold rebuilds with a concurrent fan-out ------------------------------------------------------


async def test_a_cold_home_rebuild_keeps_a_post_fanned_out_meanwhile(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author, viewer = await _author_and_follower(world)
    _, old_post = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    fresh = await verified_observation(world.session, user_id=author.id, species_id=species.id)
    home = world.store.home(viewer.id)
    assert not await world.redis.exists(home.key)
    original = social_service.recent_post_keys_of_authors
    seen: list[set[uuid.UUID]] = []

    async def fan_out_during_rebuild(session: AsyncSession, author_ids: Any, **kw: Any) -> Any:
        rows = await original(session, author_ids, **kw)
        if not seen and viewer.id in set(author_ids):
            seen.append({post_id for post_id, _ in rows})
            assert await world.redis.exists(home.key)
            outcome = await handle(envelope(verified_event(fresh)), deps=world.deps)
            assert outcome is FeedOutcome.PUBLISHED
        return rows

    monkeypatch.setattr(social_service, "recent_post_keys_of_authors", fan_out_during_rebuild)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    fresh_post = await share_post_id(world.session, fresh.id)
    assert fresh_post is not None
    assert seen == [{old_post}]
    assert set(item_ids(response)) == {str(old_post), str(fresh_post)}
    assert set(await members(world.redis, home.key)) == {str(old_post), str(fresh_post)}
    assert await world.store.is_ready(home)


@pytest.mark.parametrize("feed_overrides", [{"celebrity_follower_threshold": 2}])
async def test_a_cold_author_rebuild_keeps_a_post_published_meanwhile(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    celebrity, viewer = await _author_and_follower(world)
    fan = await create_user(world.session, settings=world.security)
    await follow(world.session, fan.id, celebrity.id)
    await seed_timeline(world.redis, world.store.home(viewer.id).key)
    _, old_post = await share(
        world.session, world.deps, user_id=celebrity.id, species_id=species.id
    )
    fresh = await verified_observation(world.session, user_id=celebrity.id, species_id=species.id)
    timeline = world.store.author(celebrity.id)
    assert not await world.redis.exists(timeline.key)
    original = social_service.recent_post_keys_of_authors
    published: list[FeedOutcome] = []

    async def publish_during_rebuild(session: AsyncSession, author_ids: Any, **kw: Any) -> Any:
        rows = await original(session, author_ids, **kw)
        if not published and list(author_ids) == [celebrity.id]:
            published.append(await handle(envelope(verified_event(fresh)), deps=world.deps))
        return rows

    monkeypatch.setattr(social_service, "recent_post_keys_of_authors", publish_during_rebuild)

    response = await fetch(client, FEED_API, settings=api_settings, viewer=viewer)

    fresh_post = await share_post_id(world.session, fresh.id)
    assert published == [FeedOutcome.PUBLISHED]
    assert set(item_ids(response)) == {str(old_post), str(fresh_post)}
    assert set(await members(world.redis, timeline.key)) == {str(old_post), str(fresh_post)}


async def test_a_cold_explore_rebuild_keeps_a_post_published_meanwhile(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    author = await create_user(world.session, settings=world.security)
    _, old_post = await share(world.session, world.deps, user_id=author.id, species_id=species.id)
    fresh = await verified_observation(world.session, user_id=author.id, species_id=species.id)
    explore = world.store.explore()
    assert not await world.redis.exists(explore.key)
    original = social_service.recent_public_post_keys
    published: list[FeedOutcome] = []

    async def publish_during_rebuild(session: AsyncSession, **kw: Any) -> Any:
        rows = await original(session, **kw)
        if not published:
            published.append(await handle(envelope(verified_event(fresh)), deps=world.deps))
        return rows

    monkeypatch.setattr(social_service, "recent_public_post_keys", publish_during_rebuild)

    response = await fetch(client, EXPLORE_API, settings=api_settings)

    fresh_post = await share_post_id(world.session, fresh.id)
    assert published == [FeedOutcome.PUBLISHED]
    assert set(item_ids(response)) == {str(old_post), str(fresh_post)}
    assert set(await members(world.redis, explore.key)) == {str(old_post), str(fresh_post)}


# --- Explore rankings -----------------------------------------------------------------------------


async def _stored_scores(world: FeedWorld, snapshot_id: str) -> dict[str, float]:
    """The raw ZSET scores of a snapshot as Redis holds them."""
    pairs = await world.redis.zrange(world.store.snapshot_key(snapshot_id), 0, -1, withscores=True)
    return {
        (member.decode() if isinstance(member, bytes) else str(member)): float(score)
        for member, score in pairs
    }


GEO_ONLY = {"weights": {"geo_proximity": 1.0}, "proximity_scale_km": 50.0}


def _farthest_child(parent: str, resolution: int) -> str:
    centre = PublicPoint(*h3.cell_to_latlng(parent))
    children = sorted(h3.cell_to_children(parent, resolution))
    return max(
        children,
        key=lambda child: haversine_km(centre, PublicPoint(*h3.cell_to_latlng(child))),
    )


async def _posts_at(
    world: FeedWorld, species: SpeciesBrief, points: list[tuple[float, float]]
) -> list[uuid.UUID]:
    author = await create_user(world.session, settings=world.security)
    post_ids = []
    for latitude, longitude in points:
        _, post_id = await share(
            world.session,
            world.deps,
            user_id=author.id,
            species_id=species.id,
            latitude=latitude,
            longitude=longitude,
            altitude_m=None,
            requested=LocationVisibility.EXACT,
        )
        post_ids.append(post_id)
    return post_ids


@pytest.mark.parametrize("feed_overrides", [GEO_ONLY])
async def test_anonymous_readers_share_one_ranking_per_resolution_4_area(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    area = h3.latlng_to_cell(38.6101, 27.4512, 4)
    area_centre = PublicPoint(*h3.cell_to_latlng(area))
    near = _farthest_child(area, 7)
    near_centre = PublicPoint(*h3.cell_to_latlng(near))
    assert haversine_km(area_centre, near_centre) > 10
    at_area_centre, at_near_centre = await _posts_at(
        world,
        species,
        [
            (area_centre.latitude, area_centre.longitude),
            (near_centre.latitude, near_centre.longitude),
        ],
    )

    first = await fetch(client, EXPLORE_API, settings=api_settings, near=near, limit=1)

    # Ranked from the area centre, not from the reader's own cell.
    assert item_ids(first) == [str(at_area_centre)]
    snapshot_id, _ = snapshot_of(api_settings, first.json()["next_cursor"], EXPLORE_CURSOR_SCOPE)
    assert await world.store.shared_explore_snapshot(area) == snapshot_id
    assert await world.store.snapshot_ranking(snapshot_id) == [at_area_centre, at_near_centre]
    assert await _stored_scores(world, snapshot_id) == {
        str(at_area_centre): 0.0,
        str(at_near_centre): 1.0,
    }
    assert await world.store.snapshot_meta(snapshot_id) == {"viewer": "anon", "kind": "explore"}

    # Another reader elsewhere in the same area gets the same snapshot.
    sibling = sorted(h3.cell_to_children(area, 7))[0]
    assert sibling != near
    second = await fetch(client, EXPLORE_API, settings=api_settings, near=sibling, limit=1)
    assert snapshot_of(api_settings, second.json()["next_cursor"], EXPLORE_CURSOR_SCOPE)[0] == (
        snapshot_id
    )
    keys = [key.decode() async for key in world.redis.scan_iter(match=world.store.key("*"))]
    assert world.store.shared_explore_key(area) in keys
    assert not any(near in key or sibling in key for key in keys)

    # Without near, anonymous readers share the "none" ranking.
    plain = await fetch(client, EXPLORE_API, settings=api_settings, limit=1)
    plain_id = snapshot_of(api_settings, plain.json()["next_cursor"], EXPLORE_CURSOR_SCOPE)[0]
    assert plain_id != snapshot_id
    assert await world.store.shared_explore_snapshot(None) == plain_id


@pytest.mark.parametrize("feed_overrides", [GEO_ONLY])
async def test_an_authenticated_explore_ranking_uses_the_readers_own_cell(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    area = h3.latlng_to_cell(38.6101, 27.4512, 4)
    area_centre = PublicPoint(*h3.cell_to_latlng(area))
    near = _farthest_child(area, 7)
    near_centre = PublicPoint(*h3.cell_to_latlng(near))
    at_area_centre, at_near_centre = await _posts_at(
        world,
        species,
        [
            (area_centre.latitude, area_centre.longitude),
            (near_centre.latitude, near_centre.longitude),
        ],
    )
    viewer = await create_user(world.session, settings=world.security)

    response = await fetch(
        client, EXPLORE_API, settings=api_settings, viewer=viewer, near=near, limit=1
    )

    assert item_ids(response) == [str(at_near_centre)]
    snapshot_id, _ = snapshot_of(api_settings, response.json()["next_cursor"], EXPLORE_CURSOR_SCOPE)
    assert await world.store.snapshot_ranking(snapshot_id) == [at_near_centre, at_area_centre]
    assert await world.store.snapshot_meta(snapshot_id) == {
        "viewer": str(viewer.id),
        "kind": "explore",
    }
    assert await world.store.shared_explore_snapshot(area) is None


@pytest.mark.parametrize("feed_overrides", [{}, GEO_ONLY])
async def test_a_snapshot_stores_rank_positions_not_scores(
    client: httpx.AsyncClient, world: FeedWorld, api_settings: Settings, species: SpeciesBrief
) -> None:
    # The scores hold the viewer's proximity to every post (geo_proximity); the
    # other terms can be recomputed from Redis and PostgreSQL, so raw scores
    # next to the viewer's id would reveal where the viewer is. Only the order
    # may be stored: the same posts ranked from two places store the same
    # numbers, 0..n-1.
    area = h3.latlng_to_cell(38.6101, 27.4512, 4)
    children = sorted(h3.cell_to_children(area, 7))
    near_a, near_b = children[0], _farthest_child(area, 7)
    points = [
        PublicPoint(*h3.cell_to_latlng(cell))
        for cell in (near_a, near_b, children[len(children) // 2])
    ]
    post_ids = await _posts_at(
        world, species, [(point.latitude, point.longitude) for point in points]
    )
    viewer = await create_user(world.session, settings=world.security)

    for near in (near_a, near_b):
        for path in (EXPLORE_API, FEED_API):
            response = await fetch(
                client, path, settings=api_settings, viewer=viewer, near=near, limit=1
            )
            assert response.status_code == 200, response.text
            scope = EXPLORE_CURSOR_SCOPE if path == EXPLORE_API else HOME_CURSOR_SCOPE
            snapshot_id, _ = snapshot_of(api_settings, response.json()["next_cursor"], scope)
            scores = await _stored_scores(world, snapshot_id)
            assert set(scores) == {str(post_id) for post_id in post_ids}
            assert sorted(scores.values()) == [0.0, 1.0, 2.0]
            # Position 0 is the best post: the one the first page shows.
            assert item_ids(response) == [min(scores, key=scores.__getitem__)]
