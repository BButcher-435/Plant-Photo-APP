"""The ``feed`` consumer against the real database and Redis: sharing, fan-out to
existing timelines, celebrities, removal, crashes, races and redelivery."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import h3
import pytest
import sqlalchemy as sa
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility, LocationVisibility
from app.events.consumer import is_event_claimed
from app.modules.feed import consumers
from app.modules.feed.consumers import FEED_CONSUMER, FeedOutcome, handle
from app.modules.feed.timeline import TimelineStore, created_ms
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.models import Observation
from app.modules.social import service as social_service
from app.modules.social.enums import FollowStatus, PostKind
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested
from tests.factories.auth import create_user
from tests.factories.events import deleted_event, envelope, revoked_event, verified_event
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
    share_posts,
    soft_delete_post,
    verified_observation,
)
from tests.privacy import RawPoint, assert_no_raw_location_in_redis

# Contract 15.13: the share-post consumer keeps the profile and post counters exact.
pytestmark = pytest.mark.usefixtures("counters_consistent")


@pytest.fixture
async def species(session: AsyncSession) -> SpeciesBrief:
    return await create_species(session, category_code="tree", rarity_score=0.4)


async def _claimed(session: AsyncSession, delivery: dict[str, Any]) -> bool:
    return await is_event_claimed(session, FEED_CONSUMER, uuid.UUID(delivery["event_id"]))


async def _delete_observation(session: AsyncSession, observation: Observation) -> None:
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(deleted_at=sa.func.now())
    )
    await session.commit()


async def _feed_keys(redis: Redis, store: TimelineStore) -> list[str]:
    return sorted([key.decode() async for key in redis.scan_iter(match=store.key("*"))])


async def test_a_public_observation_is_shared_and_pushed_to_existing_timelines_only(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    with_home, without_home, stranger, pending = [
        await create_user(session, settings=fast_security) for _ in range(4)
    ]
    await follow(session, with_home.id, author.id)
    await follow(session, without_home.id, author.id)
    await follow(session, pending.id, author.id, status=FollowStatus.PENDING)
    for account in (with_home, stranger, pending, author):
        await seed_timeline(redis, store.home(account.id).key)
    await seed_timeline(redis, store.author(author.id).key)
    await seed_timeline(redis, store.explore().key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))

    outcome = await handle(delivery, deps=feed_deps)

    assert outcome is FeedOutcome.PUBLISHED
    (post,) = await share_posts(session, observation.id)
    assert post.author_id == author.id
    assert post.visibility is ContentVisibility.PUBLIC
    member = str(post.id)
    for timeline in (
        store.home(with_home.id),
        store.home(author.id),
        store.author(author.id),
        store.explore(),
    ):
        assert (await members(redis, timeline.key))[0] == member
    for account in (stranger, pending):
        assert member not in await members(redis, store.home(account.id).key)
    assert not await redis.exists(store.home(without_home.id).key)
    stored = await post_hash(redis, store.post_key(post.id))
    assert stored["author_id"] == str(author.id)
    assert stored["observation_id"] == str(observation.id)
    assert stored["species_id"] == str(species.id)
    assert stored["visibility"] == "public"
    assert stored["deleted"] == "0"
    assert stored["eligible"] == "1"
    assert stored["rarity"] == "0.4"
    assert stored["confidence"] == str(observation.confidence_score)
    assert stored["created_ms"] == str(created_ms(post.created_at))
    assert await store.celebrity_flags([author.id]) == {author.id: False}
    assert await _claimed(session, delivery)


async def test_missing_timelines_are_never_created_by_the_write_path(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)

    _, post_id = await share(session, feed_deps, user_id=author.id, species_id=species.id)

    for timeline in (
        store.home(author.id),
        store.home(follower.id),
        store.author(author.id),
        store.explore(),
    ):
        assert not await redis.exists(timeline.key)
    assert await redis.exists(store.post_key(post_id))


async def test_a_followers_only_post_reaches_followers_and_the_author_but_not_explore(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    stranger = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    for timeline in (
        store.home(author.id),
        store.home(follower.id),
        store.home(stranger.id),
        store.author(author.id),
        store.explore(),
    ):
        await seed_timeline(redis, timeline.key)

    _, post_id = await share(
        session,
        feed_deps,
        user_id=author.id,
        species_id=species.id,
        visibility=ContentVisibility.FOLLOWERS,
    )

    member = str(post_id)
    assert member in await members(redis, store.home(follower.id).key)
    assert member in await members(redis, store.home(author.id).key)
    assert member in await members(redis, store.author(author.id).key)
    assert member not in await members(redis, store.explore().key)
    assert member not in await members(redis, store.home(stranger.id).key)
    assert (await post_hash(redis, store.post_key(post_id)))["visibility"] == "followers"


async def test_a_private_observation_never_reaches_the_feed(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    observation = await verified_observation(
        session, user_id=author.id, species_id=species.id, visibility=ContentVisibility.PRIVATE
    )
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.SKIPPED

    assert await share_posts(session, observation.id) == []
    assert await _feed_keys(redis, store) == []
    assert await _claimed(session, delivery)


@pytest.mark.parametrize("state", ["deleted", "rejected"])
async def test_an_observation_no_longer_verified_is_not_shared(
    world: FeedWorld,
    species: SpeciesBrief,
    state: str,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))
    if state == "deleted":
        await _delete_observation(session, observation)
    else:
        await session.execute(
            sa.update(Observation)
            .where(Observation.id == observation.id)
            .values(status=ObservationStatus.REJECTED, rejection_reason=RejectionReason.DUPLICATE)
        )
        await session.commit()

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.SKIPPED

    assert await share_posts(session, observation.id) == []
    assert await _feed_keys(redis, store) == []


async def test_a_deleted_share_is_never_revived(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    await create_post(
        session,
        author_id=author.id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
        deleted=True,
    )

    assert (
        await handle(envelope(verified_event(observation)), deps=feed_deps) is FeedOutcome.SKIPPED
    )

    (post,) = await share_posts(session, observation.id)
    assert post.deleted_at is not None
    assert await _feed_keys(redis, store) == []


async def test_a_post_hidden_by_moderation_gets_metadata_but_no_timeline_entry(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session, store, redis = world.session, world.store, world.redis
    author = await create_user(session, settings=world.security)
    follower = await create_user(session, settings=world.security)
    await follow(session, follower.id, author.id)
    keys = [store.home(follower.id).key, store.author(author.id).key, store.explore().key]
    for key in keys:
        await seed_timeline(redis, key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    hidden = await create_post(
        session,
        author_id=author.id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
        is_feed_eligible=False,
    )

    outcome = await handle(envelope(verified_event(observation)), deps=world.deps)

    assert outcome is FeedOutcome.PUBLISHED
    assert (await post_hash(redis, store.post_key(hidden.id)))["eligible"] == "0"
    for key in keys:
        assert str(hidden.id) not in await members(redis, key)


async def test_redelivery_changes_nothing(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    seeded = await seed_timeline(redis, store.home(follower.id).key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.PUBLISHED
    snapshot = await post_hash(redis, store.post_key(await _post_id(session, observation)))
    assert await handle(delivery, deps=feed_deps) is FeedOutcome.DUPLICATE

    (post,) = await share_posts(session, observation.id)
    assert await members(redis, store.home(follower.id).key) == [str(post.id), seeded]
    assert await post_hash(redis, store.post_key(post.id)) == snapshot


async def test_concurrent_duplicate_deliveries_share_once(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    seeded = await seed_timeline(redis, store.home(follower.id).key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))

    outcomes = await asyncio.gather(*(handle(delivery, deps=feed_deps) for _ in range(4)))

    assert FeedOutcome.PUBLISHED in outcomes
    (post,) = await share_posts(session, observation.id)
    assert await members(redis, store.home(follower.id).key) == [str(post.id), seeded]
    assert await _claimed(session, delivery)


async def _post_id(session: AsyncSession, observation: Observation) -> uuid.UUID:
    post_id = await share_post_id(session, observation.id)
    assert post_id is not None
    return post_id


# --- Celebrities ----------------------------------------------------------------------------------


@pytest.mark.parametrize("feed_overrides", [{"celebrity_follower_threshold": 3}])
async def test_a_celebrity_is_pulled_not_pushed(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    followers = [await create_user(session, settings=fast_security) for _ in range(4)]
    for follower in followers:
        await follow(session, follower.id, author.id)
        await seed_timeline(redis, store.home(follower.id).key)
    await seed_timeline(redis, store.author(author.id).key)
    caps: list[int] = []
    original = social_service.accepted_follower_count_capped

    async def spy(session: AsyncSession, author_ids: Any, *, cap: int) -> dict[uuid.UUID, int]:
        caps.append(cap)
        return await original(session, author_ids, cap=cap)

    monkeypatch.setattr(social_service, "accepted_follower_count_capped", spy)

    _, post_id = await share(session, feed_deps, user_id=author.id, species_id=species.id)

    assert caps == [3]
    assert await store.celebrity_flags([author.id]) == {author.id: True}
    for follower in followers:
        assert str(post_id) not in await members(redis, store.home(follower.id).key)
    assert (await members(redis, store.author(author.id).key))[0] == str(post_id)


async def test_the_celebrity_flag_is_refreshed_on_every_event(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    await seed_timeline(redis, store.home(follower.id).key)
    # A stale flag from the time the author was famous.
    await store.set_celebrity_flags({author.id: True})

    _, post_id = await share(session, feed_deps, user_id=author.id, species_id=species.id)

    assert await store.celebrity_flags([author.id]) == {author.id: False}
    assert str(post_id) in await members(redis, store.home(follower.id).key)


# --- Removal --------------------------------------------------------------------------------------


async def _shared_everywhere(
    world: FeedWorld, species: SpeciesBrief
) -> tuple[Observation, uuid.UUID, list[str]]:
    session, deps, store = world.session, world.deps, world.store
    redis, security = world.redis, world.security
    author = await create_user(session, settings=security)
    follower = await create_user(session, settings=security)
    await follow(session, follower.id, author.id)
    keys = [
        store.home(author.id).key,
        store.home(follower.id).key,
        store.author(author.id).key,
        store.explore().key,
    ]
    for key in keys:
        await seed_timeline(redis, key)
    observation, post_id = await share(session, deps, user_id=author.id, species_id=species.id)
    for key in keys:
        assert str(post_id) in await members(redis, key)
    return observation, post_id, keys


async def _assert_removed(
    world: FeedWorld, observation: Observation, post_id: uuid.UUID, keys: list[str]
) -> None:
    session, store, redis = world.session, world.store, world.redis
    (post,) = await share_posts(session, observation.id)
    assert post.deleted_at is not None
    for key in keys:
        assert str(post_id) not in await members(redis, key)
    stored = await post_hash(redis, store.post_key(post_id))
    assert stored["deleted"] == "1"
    assert stored["author_id"] == str(observation.user_id)
    assert stored["visibility"] == "public"
    assert stored["created_ms"] == str(created_ms(post.created_at))
    assert await redis.ttl(store.post_key(post_id)) > 0


async def test_a_deletion_removes_the_post_everywhere(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    observation, post_id, keys = await _shared_everywhere(world, species)
    await _delete_observation(session, observation)
    delivery = envelope(deleted_event(observation))

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.REMOVED

    await _assert_removed(world, observation, post_id, keys)
    assert await _claimed(session, delivery)
    assert await handle(delivery, deps=feed_deps) is FeedOutcome.DUPLICATE


async def test_a_revocation_removes_the_post_everywhere(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    observation, post_id, keys = await _shared_everywhere(world, species)
    await session.execute(
        sa.update(Observation)
        .where(Observation.id == observation.id)
        .values(status=ObservationStatus.REJECTED, rejection_reason=RejectionReason.DUPLICATE)
    )
    await session.commit()

    outcome = await handle(
        envelope(revoked_event(observation, original_observation_id=uuid.uuid4())), deps=feed_deps
    )

    assert outcome is FeedOutcome.REMOVED
    await _assert_removed(world, observation, post_id, keys)


async def test_a_deletion_without_a_share_is_skipped(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(deleted_event(observation, was_verified=False))

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.SKIPPED
    assert await _feed_keys(redis, store) == []
    assert await _claimed(session, delivery)


def _fail_once(
    target: Callable[..., Awaitable[Any]], error: BaseException
) -> Callable[..., Awaitable[Any]]:
    calls = {"count": 0}

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 1:
            raise error
        return await target(*args, **kwargs)

    return wrapper


async def test_a_delete_retried_after_a_crash_still_cleans_up(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    observation, post_id, keys = await _shared_everywhere(world, species)
    await _delete_observation(session, observation)
    delivery = envelope(deleted_event(observation))
    monkeypatch.setattr(
        store, "tombstone", _fail_once(store.tombstone, RedisConnectionError("redis down"))
    )

    with pytest.raises(RetryRequested):
        await handle(delivery, deps=feed_deps)

    # The post is deleted in PostgreSQL, Redis was not touched, nothing claimed.
    (post,) = await share_posts(session, observation.id)
    assert post.deleted_at is not None
    assert (await post_hash(redis, store.post_key(post_id)))["deleted"] == "0"
    assert not await _claimed(session, delivery)

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.REMOVED

    await _assert_removed(world, observation, post_id, keys)
    assert await _claimed(session, delivery)


async def test_a_delete_racing_the_verified_handler_leaves_a_sticky_tombstone(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    keys = [store.home(follower.id).key, store.author(author.id).key, store.explore().key]
    for key in keys:
        await seed_timeline(redis, key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    verified = envelope(verified_event(observation))
    deleted = envelope(deleted_event(observation))
    original = store.write_live

    async def delete_first(*args: Any, **kwargs: Any) -> bool:
        # Transaction A has committed the post; the whole deletion runs now.
        await _delete_observation(session, observation)
        assert await handle(deleted, deps=feed_deps) is FeedOutcome.REMOVED
        return await original(*args, **kwargs)

    monkeypatch.setattr(store, "write_live", delete_first)

    assert await handle(verified, deps=feed_deps) is FeedOutcome.SKIPPED

    post_id = await _post_id(session, observation)
    stored = await post_hash(redis, store.post_key(post_id))
    assert stored["deleted"] == "1"
    for key in keys:
        assert str(post_id) not in await members(redis, key)
    assert await _claimed(session, verified)
    assert await _claimed(session, deleted)


async def test_a_delete_seen_only_by_the_re_read_is_cleaned_up_before_the_claim(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    keys = [store.home(follower.id).key, store.author(author.id).key, store.explore().key]
    for key in keys:
        await seed_timeline(redis, key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))
    original = store.push

    async def delete_during_fanout(post_id: uuid.UUID, *args: Any, **kwargs: Any) -> bool:
        # The post is deleted in PostgreSQL while the fan-out runs (its event is later).
        await soft_delete_post(session, post_id)
        return await original(post_id, *args, **kwargs)

    monkeypatch.setattr(store, "push", delete_during_fanout)

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.SKIPPED

    post_id = await _post_id(session, observation)
    assert (await post_hash(redis, store.post_key(post_id)))["deleted"] == "1"
    for key in keys:
        assert str(post_id) not in await members(redis, key)
    assert await _claimed(session, delivery)


async def test_a_crash_before_the_claim_only_repeats_idempotent_work(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    seeded = await seed_timeline(redis, store.home(follower.id).key)
    await seed_timeline(redis, store.explore().key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))
    monkeypatch.setattr(
        consumers, "_claim", _fail_once(consumers._claim, ConnectionRefusedError("db down"))
    )

    with pytest.raises(RetryRequested):
        await handle(delivery, deps=feed_deps)

    post_id = await _post_id(session, observation)
    assert await members(redis, store.home(follower.id).key) == [str(post_id), seeded]
    assert not await _claimed(session, delivery)

    assert await handle(delivery, deps=feed_deps) is FeedOutcome.PUBLISHED

    (post,) = await share_posts(session, observation.id)
    assert post.id == post_id
    assert await members(redis, store.home(follower.id).key) == [str(post_id), seeded]
    assert (await members(redis, store.explore().key)).count(str(post_id)) == 1
    assert await _claimed(session, delivery)


async def test_a_redis_outage_is_retried_and_converges(
    world: FeedWorld,
    species: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    await seed_timeline(redis, store.explore().key)
    observation = await verified_observation(session, user_id=author.id, species_id=species.id)
    delivery = envelope(verified_event(observation))
    monkeypatch.setattr(
        store, "write_live", _fail_once(store.write_live, RedisConnectionError("redis down"))
    )

    with pytest.raises(RetryRequested) as retry:
        await handle(delivery, deps=feed_deps)

    assert retry.value.reason == "ConnectionError: transient infrastructure error"
    assert not await _claimed(session, delivery)
    assert await handle(delivery, deps=feed_deps) is FeedOutcome.PUBLISHED
    post_id = await _post_id(session, observation)
    assert str(post_id) in await members(redis, store.explore().key)


# --- Privacy --------------------------------------------------------------------------------------


async def test_redis_holds_only_the_public_representation_of_a_location(
    world: FeedWorld,
    species: SpeciesBrief,
) -> None:
    session = world.session
    feed_deps = world.deps
    store = world.store
    redis = world.redis
    fast_security = world.security
    author = await create_user(session, settings=fast_security)
    follower = await create_user(session, settings=fast_security)
    await follow(session, follower.id, author.id)
    for key in (store.home(follower.id).key, store.author(author.id).key, store.explore().key):
        await seed_timeline(redis, key)

    observation, post_id = await share(
        session, feed_deps, user_id=author.id, species_id=species.id, sensitive=True
    )
    cell = h3.latlng_to_cell(SPIL_LATITUDE, SPIL_LONGITUDE, 6)
    centre_latitude, centre_longitude = h3.cell_to_latlng(cell)
    stored = await post_hash(redis, store.post_key(post_id))
    assert float(stored["lat"]) == pytest.approx(centre_latitude, abs=1e-9)
    assert float(stored["lon"]) == pytest.approx(centre_longitude, abs=1e-9)
    await handle(envelope(deleted_event(observation)), deps=feed_deps)
    hidden, hidden_post = await share(
        session,
        feed_deps,
        user_id=author.id,
        species_id=species.id,
        requested=LocationVisibility.HIDDEN,
    )

    # A tombstone keeps the minimal fields only: no location survives it.
    tombstone = await post_hash(redis, store.post_key(post_id))
    assert tombstone["deleted"] == "1"
    assert not {"lat", "lon", "species_id", "rarity", "confidence", "eligible"} & set(tombstone)
    hidden_hash = await post_hash(redis, store.post_key(hidden_post))
    assert "lat" not in hidden_hash
    assert "lon" not in hidden_hash
    assert hidden.location_visibility is LocationVisibility.HIDDEN
    await assert_no_raw_location_in_redis(
        redis, [RawPoint(SPIL_LATITUDE, SPIL_LONGITUDE, SPIL_ALTITUDE_M)], match=store.key("*")
    )
