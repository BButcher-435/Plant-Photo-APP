"""The Phase 4 feed write path (contract 10.1): revision-guarded writes for
``post.state_changed``, ``observation.visibility_changed`` and follows, transient
states that come back, out-of-order deliveries, follow backfills, ranking
counters from PostgreSQL and the erasure of an author's cache."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.pagination import cursor_codec
from app.events.events import (
    FollowAccepted,
    FollowCreated,
    ObservationVisibilityChanged,
    PostStateChanged,
)
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.feed import service as feed_service
from app.modules.feed.consumers import FeedOutcome, handle
from app.modules.feed.router import scorer_for
from app.modules.feed.timeline import TOMBSTONE_FIELDS
from app.modules.observations.models import Observation
from app.modules.social import service as social_service
from app.modules.social.enums import PostKind
from app.modules.social.records import PostRow
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested
from tests.factories.auth import create_user
from tests.factories.events import envelope, verified_event
from tests.factories.observations import SPIL_ALTITUDE_M, SPIL_LATITUDE, SPIL_LONGITUDE
from tests.factories.species import create_species
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import (
    create_post,
    follow,
    members,
    post_hash,
    seed_timeline,
    share,
    share_post_id,
    verified_observation,
)
from tests.privacy import RawPoint, assert_no_raw_location_in_redis

# Contract 15.13: the share-post consumer keeps the profile and post counters exact.
pytestmark = pytest.mark.usefixtures("counters_consistent")


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="flower", rarity_score=0.5)


async def _note(session: AsyncSession, author: User, **values: Any) -> PostRow:
    """A published note created through the service (counter and event included)."""
    post = await social_service.create_post(
        session,
        author_id=author.id,
        kind=PostKind.NOTE,
        body=values.pop("body", "Sabah sisi"),
        visibility=values.pop("visibility", ContentVisibility.PUBLIC),
    )
    await session.commit()
    return post


def _change(post: PostRow, change: str) -> dict[str, Any]:
    return envelope(
        PostStateChanged.model_validate(
            {"post_id": post.id, "author_id": post.author_id, "change": change}
        )
    )


async def _timelines(world: FeedWorld, author: User, follower: User) -> list[str]:
    keys = [
        world.store.home(follower.id).key,
        world.store.home(author.id).key,
        world.store.author(author.id).key,
        world.store.explore().key,
    ]
    for key in keys:
        await seed_timeline(world.redis, key)
    return keys


async def _in(redis: Redis, key: str, post_id: uuid.UUID) -> bool:
    return str(post_id) in await members(redis, key)


async def _moderate(session: AsyncSession, post: PostRow, *, restore: bool) -> PostRow:
    updated = await social_service.set_post_status_by_moderator(
        session, post_id=post.id, moderator_id=post.author_id, restore=restore
    )
    await session.commit()
    return updated


async def test_hold_remove_and_restore_leave_and_rejoin_the_timelines(world: FeedWorld) -> None:
    session, deps, redis = world.session, world.deps, world.redis
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = await _timelines(world, author, follower)
    post = await _note(session, author)

    assert await handle(_change(post, "published"), deps=deps) is FeedOutcome.PUBLISHED
    assert all([await _in(redis, key, post.id) for key in keys])

    removed = await _moderate(session, post, restore=False)
    assert await handle(_change(removed, "removed"), deps=deps) is FeedOutcome.RETRACTED
    stored = await post_hash(redis, world.store.post_key(post.id))
    assert (stored["deleted"], stored["eligible"], stored["rev"]) == ("0", "0", "1")
    assert not any([await _in(redis, key, post.id) for key in keys])

    restored = await _moderate(session, post, restore=True)
    assert await handle(_change(restored, "restored"), deps=deps) is FeedOutcome.PUBLISHED
    stored = await post_hash(redis, world.store.post_key(post.id))
    assert (stored["eligible"], stored["rev"]) == ("1", "2")
    assert all([await _in(redis, key, post.id) for key in keys])


async def test_out_of_order_deliveries_leave_redis_equal_to_postgresql(world: FeedWorld) -> None:
    session, deps, redis = world.session, world.deps, world.redis
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = await _timelines(world, author, follower)
    post = await _note(session, author)
    removed = await _moderate(session, post, restore=False)
    restored = await _moderate(session, post, restore=True)

    # The newest event first, then the older ones: every delivery reads PostgreSQL.
    for delivery in (_change(restored, "restored"), _change(removed, "removed")):
        assert await handle(delivery, deps=deps) is FeedOutcome.PUBLISHED
    assert await handle(_change(post, "published"), deps=deps) is FeedOutcome.PUBLISHED

    stored = await post_hash(redis, world.store.post_key(post.id))
    assert (stored["eligible"], stored["rev"]) == ("1", "2")
    assert all([await _in(redis, key, post.id) for key in keys])


async def test_a_stale_read_path_drop_never_undoes_a_newer_publish(world: FeedWorld) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    explore = store.explore().key
    await seed_timeline(redis, explore)
    post = await _note(session, author)
    removed = await _moderate(session, post, restore=False)
    await _moderate(session, post, restore=True)
    assert await handle(_change(removed, "restored"), deps=deps) is FeedOutcome.PUBLISHED

    # A page check that read the held state (revision 1) drops late.
    await store.drop(post.id, removed.revision, [explore])

    assert await _in(redis, explore, post.id)


async def test_visibility_narrowing_and_widening(world: FeedWorld) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    await _timelines(world, author, follower)
    post = await _note(session, author)
    await handle(_change(post, "published"), deps=deps)

    narrowed = await social_service.edit_post(
        session,
        post_id=post.id,
        author_id=author.id,
        visibility=ContentVisibility.FOLLOWERS,
    )
    await session.commit()
    assert await handle(_change(narrowed, "visibility_changed"), deps=deps) is (
        FeedOutcome.PUBLISHED
    )
    assert not await _in(redis, store.explore().key, post.id)
    assert await _in(redis, store.home(follower.id).key, post.id)
    stored = await post_hash(redis, store.post_key(post.id))
    assert stored["visibility"] == "followers"

    widened = await social_service.edit_post(
        session, post_id=post.id, author_id=author.id, visibility=ContentVisibility.PUBLIC
    )
    await session.commit()
    await handle(_change(widened, "visibility_changed"), deps=deps)
    assert await _in(redis, store.explore().key, post.id)


async def test_a_deleted_post_is_tombstoned_with_the_minimal_fields(world: FeedWorld) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = await _timelines(world, author, follower)
    post = await _note(session, author)
    await handle(_change(post, "published"), deps=deps)
    deleted = await social_service.delete_post(session, post_id=post.id, author_id=author.id)
    await session.commit()
    assert deleted is not None

    assert await handle(_change(deleted, "deleted"), deps=deps) is FeedOutcome.REMOVED

    stored = await post_hash(redis, store.post_key(post.id))
    assert stored["deleted"] == "1"
    assert set(stored) - {"deleted"} <= TOMBSTONE_FIELDS
    assert not any([await _in(redis, key, post.id) for key in keys])


async def test_a_post_that_keeps_changing_is_retried(
    world: FeedWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    post = await _note(session, author)
    # Redis already holds a newer revision than PostgreSQL ever will in this test.
    await redis.hset(store.post_key(post.id), mapping={"rev": "99", "deleted": "0"})

    with pytest.raises(RetryRequested) as retry:
        await handle(_change(post, "published"), deps=deps)

    assert "PostChanged" in retry.value.reason


@pytest.mark.parametrize("restore", [False, True])
async def test_a_state_change_of_a_tombstoned_post_is_final_and_claimed(
    world: FeedWorld, restore: bool
) -> None:
    """A tombstone is sticky: a live post of an author whose cache was erased (erasure
    step E1; the rows stay until step E3) is withdrawn again and claimed, never retried."""
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = await _timelines(world, author, follower)
    post = await _note(session, author)
    assert await handle(_change(post, "published"), deps=deps) is FeedOutcome.PUBLISHED
    await feed_service.erase_author_cache(deps.session_factory, store, author.id, batch_size=10)
    changed = await _moderate(session, post, restore=False)
    change = "removed"
    if restore:
        changed = await _moderate(session, changed, restore=True)
        change = "restored"
    event = _change(changed, change)

    assert await handle(event, deps=deps) is FeedOutcome.REMOVED

    stored = await post_hash(redis, store.post_key(post.id))
    assert stored["deleted"] == "1"
    assert set(stored) - {"deleted"} <= TOMBSTONE_FIELDS
    assert not any([await _in(redis, key, post.id) for key in keys])
    assert await handle(event, deps=deps) is FeedOutcome.DUPLICATE


# --- Observation visibility (decision D20) -----------------------------------------------------


async def _set_observation(session: AsyncSession, observation: Observation, **values: Any) -> None:
    await session.execute(
        sa.update(Observation).where(Observation.id == observation.id).values(**values)
    )
    await session.commit()


def _visibility_event(observation: Observation) -> dict[str, Any]:
    return envelope(
        ObservationVisibilityChanged(
            observation_id=observation.id,
            user_id=observation.user_id,
            changed_at=datetime.now(UTC),
        )
    )


async def test_a_share_post_follows_its_observations_visibility(
    world: FeedWorld, species: SpeciesBrief
) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = await _timelines(world, author, follower)
    observation, post_id = await share(session, deps, user_id=author.id, species_id=species.id)
    assert all([await _in(redis, key, post_id) for key in keys])

    await _set_observation(session, observation, visibility=ContentVisibility.PRIVATE)
    assert await handle(_visibility_event(observation), deps=deps) is FeedOutcome.RETRACTED
    stored = await post_hash(redis, store.post_key(post_id))
    assert (stored["deleted"], stored["visibility"]) == ("0", "private")
    assert not any([await _in(redis, key, post_id) for key in keys])

    await _set_observation(session, observation, visibility=ContentVisibility.FOLLOWERS)
    assert await handle(_visibility_event(observation), deps=deps) is FeedOutcome.PUBLISHED
    assert await _in(redis, store.home(follower.id).key, post_id)
    assert not await _in(redis, store.explore().key, post_id)
    post = (await social_service.get_posts(session, [post_id]))[post_id]
    await session.commit()
    assert (post.visibility, post.revision) == (ContentVisibility.FOLLOWERS, 2)


async def test_a_hidden_location_leaves_no_coordinates_in_redis(
    world: FeedWorld, species: SpeciesBrief
) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    observation, post_id = await share(session, deps, user_id=author.id, species_id=species.id)
    assert "lat" in await post_hash(redis, store.post_key(post_id))

    await _set_observation(
        session,
        observation,
        requested_location_visibility=LocationVisibility.HIDDEN,
        location_visibility=LocationVisibility.HIDDEN,
        public_location=None,
        public_altitude_m=None,
    )
    await handle(_visibility_event(observation), deps=deps)

    stored = await post_hash(redis, store.post_key(post_id))
    assert "lat" not in stored
    assert "lon" not in stored
    await assert_no_raw_location_in_redis(
        redis, [RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)], match=store.key("*")
    )


async def test_a_private_observation_shared_later_gets_its_post(
    world: FeedWorld, species: SpeciesBrief
) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    await seed_timeline(redis, store.explore().key)
    observation = await verified_observation(
        session, user_id=author.id, species_id=species.id, visibility=ContentVisibility.PRIVATE
    )
    assert await handle(envelope(verified_event(observation)), deps=deps) is FeedOutcome.SKIPPED

    await _set_observation(session, observation, visibility=ContentVisibility.PUBLIC)
    assert await handle(_visibility_event(observation), deps=deps) is FeedOutcome.PUBLISHED

    post_id = await share_post_id(session, observation.id)
    assert post_id is not None
    assert await _in(redis, store.explore().key, post_id)


async def test_a_deleted_owners_observation_events_are_claimed_only(
    world: FeedWorld, species: SpeciesBrief
) -> None:
    session, deps = world.session, world.deps
    author = await create_user(session, settings=world.security)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    await session.execute(
        sa.update(User)
        .where(User.id == author.id)
        .values(status=UserStatus.DELETED, email=None, password_hash=None)
    )
    await session.commit()

    assert await handle(envelope(verified_event(observation)), deps=deps) is FeedOutcome.SKIPPED
    assert await handle(_visibility_event(observation), deps=deps) is FeedOutcome.SKIPPED


# --- Follows (decision D21) --------------------------------------------------------------------


async def test_a_new_follow_backfills_the_followers_existing_home(world: FeedWorld) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    newcomer = await create_user(session, settings=world.security)
    posts = [await _note(session, author, body=f"Not {name}") for name in ("bir", "iki")]
    hidden = await _note(session, author, body="Sonra gizlenen")
    await _moderate(session, hidden, restore=False)
    home = store.home(follower.id).key
    seeded = await seed_timeline(redis, home)
    await follow(session, follower.id, author.id)

    accepted = FollowCreated(follower_id=follower.id, followee_id=author.id, status="accepted")
    assert await handle(envelope(accepted), deps=deps) is FeedOutcome.PUBLISHED

    assert await members(redis, home) == [str(posts[1].id), str(posts[0].id), seeded]
    # No timeline yet: nothing is created (its next read rebuilds it).
    await follow(session, newcomer.id, author.id)
    later = FollowAccepted(follower_id=newcomer.id, followee_id=author.id)
    assert await handle(envelope(later), deps=deps) is FeedOutcome.SKIPPED
    assert not await redis.exists(store.home(newcomer.id).key)


async def test_a_pending_or_ended_follow_backfills_nothing(world: FeedWorld) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await _note(session, author)
    home = store.home(follower.id).key
    seeded = await seed_timeline(redis, home)

    pending = FollowCreated(follower_id=follower.id, followee_id=author.id, status="pending")
    ended = FollowCreated(follower_id=follower.id, followee_id=author.id, status="accepted")

    assert await handle(envelope(pending), deps=deps) is FeedOutcome.SKIPPED
    assert await handle(envelope(ended), deps=deps) is FeedOutcome.SKIPPED
    assert await members(redis, home) == [seeded]


# --- Read path ----------------------------------------------------------------------------------


async def test_rankings_read_the_counters_from_postgresql(
    world: FeedWorld, monkeypatch: pytest.MonkeyPatch, api_settings: Settings
) -> None:
    session, store = world.session, world.store
    author = await create_user(session, settings=world.security)
    posts = [await _note(session, author, body=f"Not {name}") for name in ("bir", "iki")]
    calls: list[set[uuid.UUID]] = []
    original = social_service.post_counters

    async def spy(read: AsyncSession, post_ids: Any) -> Any:
        calls.append(set(post_ids))
        return await original(read, post_ids)

    monkeypatch.setattr(social_service, "post_counters", spy)
    reader = feed_service.FeedReader(
        session,
        store,
        settings=api_settings,
        scorer=scorer_for(api_settings),
        codec=cursor_codec(api_settings.security),
    )

    page = await reader.explore(None, near=None, limit=5, cursor=None)

    assert calls == [{post.id for post in posts}]
    assert {item.post.id for item in page.items} == {post.id for post in posts}


async def test_erasing_an_authors_cache_tombstones_every_post_and_deletes_its_keys(
    world: FeedWorld,
) -> None:
    session, deps, redis, store = world.session, world.deps, world.redis, world.store
    author = await create_user(session, settings=world.security)
    explore = store.explore().key
    await seed_timeline(redis, explore)
    for key in (store.home(author.id).key, store.author(author.id).key):
        await seed_timeline(redis, key)
    await store.set_celebrity_flags({author.id: False})
    live = await _note(session, author)
    await handle(_change(live, "published"), deps=deps)
    gone = await create_post(session, author_id=author.id, deleted=True)

    erased = await feed_service.erase_author_cache(
        deps.session_factory, store, author.id, batch_size=1
    )

    assert erased == 2
    for post_id in (live.id, gone.id):
        stored = await post_hash(redis, store.post_key(post_id))
        assert stored["deleted"] == "1"
        assert set(stored) - {"deleted"} <= TOMBSTONE_FIELDS
        assert not await _in(redis, explore, post_id)
    for key in (
        store.home(author.id).key,
        store.author(author.id).key,
        store.celebrity_key(author.id),
    ):
        assert not await redis.exists(key)
    assert (
        await feed_service.erase_author_cache(deps.session_factory, store, author.id, batch_size=10)
        == 2
    )
