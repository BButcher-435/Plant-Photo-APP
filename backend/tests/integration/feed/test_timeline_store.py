"""The feed's Redis layer against a real Redis: the one post script (sticky
tombstones, revision guards, existing timelines only, caps), marker-based rebuilds,
backfills, snapshots and flags."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from redis.asyncio import Redis

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.modules.feed.timeline import (
    CELEBRITY_FLAG_TTL_SECONDS,
    REBUILD_MARKER,
    PostMeta,
    PostTombstone,
    SnapshotSlice,
    TimelineStore,
    WriteResult,
    created_ms,
)
from app.modules.social.enums import PostKind
from tests.integration.feed.helpers import members, post_hash, seed_timeline


def _meta(**overrides: object) -> PostMeta:
    values: dict[str, object] = {
        "post_id": uuid7(),
        "author_id": uuid7(),
        "kind": PostKind.OBSERVATION,
        "observation_id": uuid7(),
        "created_ms": 1_778_400_000_000,
        "visibility": ContentVisibility.PUBLIC,
        "species_id": uuid7(),
        "rarity": 0.5,
        "confidence": 0.9,
        "latitude": 38.62,
        "longitude": 27.44,
        "deleted": False,
        "eligible": True,
        "revision": 0,
    }
    values.update(overrides)
    return PostMeta(**values)  # type: ignore[arg-type]


async def test_a_live_write_reaches_only_existing_timelines(
    store: TimelineStore, redis: Redis, api_settings: Settings
) -> None:
    meta = _meta()
    existing = store.home(uuid7())
    missing = store.home(uuid7())
    seeded = await seed_timeline(redis, existing.key)

    assert await store.write_live(meta, [existing, missing]) is WriteResult.WRITTEN

    assert await members(redis, existing.key) == [str(meta.post_id), seeded]
    assert not await redis.exists(missing.key)
    assert await post_hash(redis, store.post_key(meta.post_id)) == meta.fields()
    ttl = await redis.ttl(store.post_key(meta.post_id))
    assert 0 < ttl <= api_settings.feed.post_meta_ttl_seconds


async def test_capped_timelines_never_grow_past_their_cap(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = replace(store.explore(), cap=3)
    await seed_timeline(redis, timeline.key)
    metas = [_meta(created_ms=1_778_400_000_000 + index) for index in range(6)]

    for meta in metas:
        await store.write_live(meta, [timeline])

    assert await members(redis, timeline.key) == [str(meta.post_id) for meta in metas[::-1][:3]]


async def test_a_tombstone_is_sticky(store: TimelineStore, redis: Redis) -> None:
    meta = _meta()
    home = store.home(uuid7())
    await seed_timeline(redis, home.key)
    await store.write_live(meta, [home])

    await store.tombstone(
        meta.post_id, fields={"author_id": str(meta.author_id)}, remove_from=[home.key]
    )

    assert str(meta.post_id) not in await members(redis, home.key)
    assert await store.write_live(meta, [home]) is WriteResult.TOMBSTONED
    assert await store.push(meta.post_id, meta.created_ms, [home]) is WriteResult.TOMBSTONED
    await store.fill_missing([meta])
    assert str(meta.post_id) not in await members(redis, home.key)
    stored = await post_hash(redis, store.post_key(meta.post_id))
    # The tombstone replaces the hash: nothing of the live hash survives it.
    assert stored == {"author_id": str(meta.author_id), "deleted": "1"}
    assert await store.load([meta.post_id]) == {
        meta.post_id: PostTombstone(post_id=meta.post_id, author_id=meta.author_id)
    }


async def test_a_tombstone_is_written_when_no_hash_existed(
    store: TimelineStore, redis: Redis
) -> None:
    post_id = uuid7()
    explore = store.explore()
    await redis.zadd(explore.key, {str(post_id): 5})

    await store.tombstone(
        post_id,
        fields={"author_id": str(uuid7()), "created_ms": "5", "visibility": "public"},
        remove_from=[explore.key],
    )

    stored = await post_hash(redis, store.post_key(post_id))
    assert stored["deleted"] == "1"
    assert set(stored) == {"author_id", "created_ms", "visibility", "deleted"}
    assert await redis.ttl(store.post_key(post_id)) > 0
    assert not await redis.exists(explore.key)


async def test_read_path_write_backs_only_create_missing_hashes(
    store: TimelineStore, redis: Redis
) -> None:
    written = _meta(revision=7)
    await store.write_live(written, [])

    await store.fill_missing([replace(written, revision=1), (fresh := _meta())])

    assert (await post_hash(redis, store.post_key(written.post_id)))["rev"] == "7"
    assert await post_hash(redis, store.post_key(fresh.post_id)) == fresh.fields()
    assert await redis.ttl(store.post_key(fresh.post_id)) > 0


async def test_a_push_adds_to_existing_timelines_only(store: TimelineStore, redis: Redis) -> None:
    meta = _meta()
    await store.write_live(meta, [])
    homes = [store.home(uuid7()) for _ in range(4)]
    for home in homes[:2]:
        await seed_timeline(redis, home.key)

    assert await store.push(meta.post_id, meta.created_ms, homes) is WriteResult.WRITTEN

    for home in homes[:2]:
        assert (await members(redis, home.key))[0] == str(meta.post_id)
    for home in homes[2:]:
        assert not await redis.exists(home.key)


async def test_load_tells_live_tombstoned_missing_and_malformed_hashes_apart(
    store: TimelineStore, redis: Redis
) -> None:
    live, gone, absent, broken = _meta(), uuid7(), uuid7(), uuid7()
    await store.write_live(live, [])
    await store.tombstone(gone, fields={})
    await redis.hset(store.post_key(broken), mapping={"author_id": "nope"})

    loaded = await store.load([live.post_id, gone, absent, broken])

    assert loaded == {live.post_id: live, gone: PostTombstone(post_id=gone, author_id=None)}


async def test_a_rebuild_keeps_posts_fanned_out_while_it_queries(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = replace(store.home(uuid7()), cap=10)
    concurrent = _meta(created_ms=2_000)
    await store.write_live(concurrent, [])
    old = [(uuid7(), 1_000 + index) for index in range(3)]
    seen_during_load: list[list[str]] = []

    async def loader() -> list[tuple[uuid.UUID, int]]:
        seen_during_load.append(await members(redis, timeline.key))
        # A fan-out arrives while the database is being read: the key exists.
        pushed = await store.push(concurrent.post_id, concurrent.created_ms, [timeline])
        assert pushed is WriteResult.WRITTEN
        return list(reversed(old))

    assert await store.ensure(timeline, loader) is None

    assert seen_during_load == [[REBUILD_MARKER]]
    assert await members(redis, timeline.key) == [
        str(concurrent.post_id),
        *(str(post_id) for post_id, _ in reversed(old)),
    ]
    assert await store.is_ready(timeline)
    assert await redis.ttl(timeline.key) > 0
    assert not await redis.exists(timeline.lock_key)


async def test_a_rebuild_caps_and_skips_tombstoned_posts(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = replace(store.author(uuid7()), cap=2)
    rows = [(uuid7(), 3_000 - index) for index in range(4)]
    await store.tombstone(rows[0][0], fields={})

    async def loader() -> list[tuple[uuid.UUID, int]]:
        return rows

    await store.ensure(timeline, loader)

    assert await members(redis, timeline.key) == [str(rows[1][0]), str(rows[2][0])]


async def test_an_empty_rebuild_leaves_no_timeline(store: TimelineStore, redis: Redis) -> None:
    timeline = store.home(uuid7())

    async def loader() -> list[tuple[uuid.UUID, int]]:
        return []

    assert await store.ensure(timeline, loader) is None
    assert not await redis.exists(timeline.key)


async def test_a_reader_that_loses_the_lock_uses_its_own_rows_without_writing(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = store.home(uuid7())
    await redis.set(timeline.lock_key, "someone-else", px=10_000)
    rows = [(uuid7(), 10)]

    async def loader() -> list[tuple[uuid.UUID, int]]:
        return rows

    assert await store.ensure(timeline, loader) == rows
    assert not await redis.exists(timeline.key)


async def test_a_reader_that_loses_the_lock_waits_for_the_winner(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = store.home(uuid7())
    winner_rows = [(uuid7(), 20)]
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_loader() -> list[tuple[uuid.UUID, int]]:
        started.set()
        await release.wait()
        return winner_rows

    async def loser_loader() -> list[tuple[uuid.UUID, int]]:
        raise AssertionError("the loser must not query the database")

    winner = asyncio.create_task(store.ensure(timeline, slow_loader))
    await started.wait()
    loser = asyncio.create_task(store.ensure(timeline, loser_loader))
    await asyncio.sleep(0.1)
    assert not await store.is_ready(timeline)
    release.set()

    assert await winner is None
    assert await loser is None
    assert await members(redis, timeline.key) == [str(winner_rows[0][0])]


async def test_an_interrupted_rebuild_is_redone(store: TimelineStore, redis: Redis) -> None:
    timeline = store.home(uuid7())
    await redis.zadd(timeline.key, {REBUILD_MARKER: 0})
    rows = [(uuid7(), 30)]

    async def loader() -> list[tuple[uuid.UUID, int]]:
        return rows

    assert not await store.is_ready(timeline)
    await store.ensure(timeline, loader)

    assert await members(redis, timeline.key) == [str(rows[0][0])]


async def test_a_read_returns_the_newest_ids_of_a_ready_timeline_and_refreshes_the_ttl(
    store: TimelineStore, redis: Redis
) -> None:
    timeline = store.home(uuid7())
    ids = [uuid7() for _ in range(3)]
    await redis.zadd(timeline.key, {str(post_id): index + 1 for index, post_id in enumerate(ids)})
    await redis.expire(timeline.key, 5)

    reads = await store.read_many([timeline, timeline], 10)
    newest_two = await store.read(timeline, 2)

    assert [read.ids if read is not None else None for read in reads] == [ids[::-1], ids[::-1]]
    assert newest_two is not None
    assert newest_two.ids == ids[::-1][:2]
    assert reads[0] is not None
    assert newest_two.state == reads[0].state
    assert await redis.ttl(timeline.key) > 5


async def test_a_missing_or_rebuilding_timeline_reads_as_none(
    store: TimelineStore, redis: Redis
) -> None:
    missing, rebuilding = store.home(uuid7()), store.home(uuid7())
    await redis.zadd(rebuilding.key, {REBUILD_MARKER: 0, str(uuid7()): 1})

    assert await store.read_many([missing, rebuilding], 10) == [None, None]


async def test_the_state_of_a_timeline_changes_with_every_add_and_removal(
    store: TimelineStore, redis: Redis
) -> None:
    """What snapshot reuse compares: an add or a removal always changes the state,
    also at the cap, where an add trims the oldest entry in the same call (a post
    older than the newest one keeps the size and the newest entry as they were)."""
    timeline = replace(store.home(uuid7()), cap=3)
    base = 1_778_400_000_000
    await redis.zadd(timeline.key, {str(uuid7()): base + offset for offset in (10, 20, 30)})

    async def state() -> str:
        read = await store.read(timeline, 10)
        assert read is not None
        return read.state

    states = [await state()]
    older = uuid7()
    assert await store.push(older, base + 15, [timeline]) is WriteResult.WRITTEN
    states.append(await state())
    newer = uuid7()
    assert await store.push(newer, base + 40, [timeline]) is WriteResult.WRITTEN
    states.append(await state())
    await store.remove(newer, [timeline.key])
    states.append(await state())

    assert len(set(states)) == len(states)
    assert await redis.zcard(timeline.key) == 2


async def test_snapshots_keep_their_owner_and_ranking(
    store: TimelineStore, redis: Redis, api_settings: Settings
) -> None:
    snapshot_id = store.new_snapshot_id()
    first, second, third = uuid7(), uuid7(), uuid7()

    await store.write_snapshot(
        snapshot_id, viewer="anon", kind="explore", ranking=[first, third, second, first]
    )

    assert await store.snapshot_meta(snapshot_id) == {"viewer": "anon", "kind": "explore"}
    assert await store.snapshot_page(snapshot_id, 0, 2) == SnapshotSlice(
        total=3, ids=[first, third]
    )
    assert await store.snapshot_range(snapshot_id, 0, 2) == [first, third]
    assert await store.snapshot_range(snapshot_id, 2, 5) == [second]
    assert await store.snapshot_ranking(snapshot_id) == [first, third, second]
    # Only rank positions are stored (a duplicate keeps its first position).
    stored = await redis.zrange(store.snapshot_key(snapshot_id), 0, -1, withscores=True)
    assert [(member.decode(), score) for member, score in stored] == [
        (str(first), 0.0),
        (str(third), 1.0),
        (str(second), 2.0),
    ]
    ttl = await redis.ttl(store.snapshot_key(snapshot_id))
    assert 0 < ttl <= api_settings.feed.snapshot_ttl_seconds
    assert await redis.ttl(store.snapshot_meta_key(snapshot_id)) == ttl


async def test_an_empty_snapshot_still_records_its_owner(store: TimelineStore) -> None:
    snapshot_id = store.new_snapshot_id()

    await store.write_snapshot(snapshot_id, viewer=str(uuid7()), kind="home", ranking=[])

    assert (await store.snapshot_meta(snapshot_id) or {})["kind"] == "home"
    assert await store.snapshot_page(snapshot_id, 0, 5) == SnapshotSlice(total=0, ids=[])


async def test_the_first_shared_explore_snapshot_wins(
    store: TimelineStore, redis: Redis, api_settings: Settings
) -> None:
    assert await store.share_explore_snapshot("841ec91ffffffff", "a" * 32) == "a" * 32
    assert await store.share_explore_snapshot("841ec91ffffffff", "b" * 32) == "a" * 32
    assert await store.share_explore_snapshot(None, "c" * 32) == "c" * 32
    assert await store.shared_explore_snapshot("841ec91ffffffff") == "a" * 32
    assert await redis.exists(store.key("explore", "shared", "none"))
    ttl = await redis.ttl(store.shared_explore_key("841ec91ffffffff"))
    assert 0 < ttl <= api_settings.feed.explore_snapshot_ttl_seconds


async def test_celebrity_flags_expire(store: TimelineStore, redis: Redis) -> None:
    famous, regular, unknown = uuid7(), uuid7(), uuid7()

    await store.set_celebrity_flags({famous: True, regular: False})

    assert await store.celebrity_flags([famous, regular, unknown]) == {
        famous: True,
        regular: False,
    }
    assert 0 < await redis.ttl(store.celebrity_key(famous)) <= CELEBRITY_FLAG_TTL_SECONDS


async def test_milliseconds_are_the_timeline_score(store: TimelineStore, redis: Redis) -> None:
    now = datetime.now(UTC)
    meta = _meta(created_ms=created_ms(now))
    timeline = store.explore()
    await seed_timeline(redis, timeline.key)

    await store.write_live(meta, [timeline])

    assert await redis.zscore(timeline.key, str(meta.post_id)) == created_ms(now)


# --- Revision guards (Phase 4, contract 10.1) ---------------------------------------------


async def test_an_older_revision_never_overwrites_a_newer_one(
    store: TimelineStore, redis: Redis
) -> None:
    newer = _meta(revision=5, eligible=False)
    home = store.home(uuid7())
    await seed_timeline(redis, home.key)
    assert await store.write_live(newer, []) is WriteResult.WRITTEN

    older = replace(newer, revision=4, eligible=True)
    assert await store.write_live(older, [home]) is WriteResult.STALE
    assert await store.push(older.post_id, older.created_ms, [home], revision=4) is (
        WriteResult.STALE
    )

    stored = await post_hash(redis, store.post_key(newer.post_id))
    assert (stored["rev"], stored["eligible"]) == ("5", "0")
    assert str(newer.post_id) not in await members(redis, home.key)
    # The same revision may be written again (redeliveries are idempotent).
    assert await store.write_live(newer, []) is WriteResult.WRITTEN


async def test_a_stale_drop_never_undoes_a_newer_publish(
    store: TimelineStore, redis: Redis
) -> None:
    published = _meta(revision=7)
    explore = store.explore()
    await seed_timeline(redis, explore.key)
    assert await store.write_live(published, [explore]) is WriteResult.WRITTEN

    assert await store.drop(published.post_id, 6, [explore.key]) is WriteResult.STALE
    assert str(published.post_id) in await members(redis, explore.key)

    assert await store.drop(published.post_id, 7, [explore.key]) is WriteResult.WRITTEN
    assert str(published.post_id) not in await members(redis, explore.key)
    # A drop leaves the hash as it is: a transient state is no tombstone.
    stored = await post_hash(redis, store.post_key(published.post_id))
    assert stored["deleted"] == "0"


async def test_a_drop_of_a_post_without_a_hash_removes_it(
    store: TimelineStore, redis: Redis
) -> None:
    post_id = uuid7()
    explore = store.explore()
    await redis.zadd(explore.key, {str(post_id): 1, str(uuid7()): 2})

    assert await store.drop(post_id, 0, [explore.key]) is WriteResult.WRITTEN

    assert str(post_id) not in await members(redis, explore.key)
    assert not await redis.exists(store.post_key(post_id))


async def test_a_tombstone_keeps_the_minimal_fields_only(
    store: TimelineStore, redis: Redis
) -> None:
    meta = _meta(revision=3)
    await store.write_live(meta, [])

    await store.tombstone(
        meta.post_id,
        fields={
            "author_id": str(meta.author_id),
            "created_ms": str(meta.created_ms),
            "kind": meta.kind.value,
            "observation_id": str(meta.observation_id),
            "visibility": "public",
            "lat": "38.62",
            "species_id": str(meta.species_id),
        },
    )

    stored = await post_hash(redis, store.post_key(meta.post_id))
    assert set(stored) == {
        "author_id",
        "created_ms",
        "kind",
        "observation_id",
        "visibility",
        "deleted",
    }
    assert stored["deleted"] == "1"


async def test_a_backfill_adds_to_an_existing_timeline_only_and_skips_tombstones(
    store: TimelineStore, redis: Redis
) -> None:
    home = replace(store.home(uuid7()), cap=3)
    missing = store.home(uuid7())
    seeded = await seed_timeline(redis, home.key)
    entries = [(uuid7(), 1_000 + index) for index in range(4)]
    await store.tombstone(entries[1][0], fields={})

    added = await store.backfill(home, entries)

    assert added == 3
    assert await members(redis, home.key) == [
        str(entries[3][0]),
        str(entries[2][0]),
        str(entries[0][0]),
    ]
    assert seeded not in await members(redis, home.key)
    assert await store.backfill(missing, entries) == 0
    assert not await redis.exists(missing.key)


async def test_whole_keys_are_deleted(store: TimelineStore, redis: Redis) -> None:
    author = uuid7()
    keys = [store.home(author).key, store.author(author).key, store.celebrity_key(author)]
    for key in keys[:2]:
        await seed_timeline(redis, key)
    await store.set_celebrity_flags({author: True})

    await store.delete_keys(keys)

    for key in keys:
        assert not await redis.exists(key)
