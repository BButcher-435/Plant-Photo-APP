"""Regression tests of the feed's bulk metadata read (performance fix found by the
Phase 3 latency tests).

A ranking loads the ``feed:post`` hashes of hundreds of candidates. The store
used to send one ``HGETALL`` per post; it now reads every hash in ONE scripted
call (``HMGET`` of the known fields) and memoizes the conversion of a hash's
values into the immutable metadata. These tests pin the single round trip and
prove the memoization never serves stale metadata: any change of a hash
changes the values it is keyed by.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from redis.asyncio import Redis

from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.modules.feed.timeline import PostMeta, PostTombstone, TimelineStore
from app.modules.social.enums import PostKind


def _meta(**overrides: Any) -> PostMeta:
    values: dict[str, Any] = {
        "post_id": uuid7(),
        "author_id": uuid7(),
        "kind": PostKind.OBSERVATION,
        "observation_id": uuid7(),
        "created_ms": 1_778_400_000_000,
        "visibility": ContentVisibility.PUBLIC,
        "species_id": uuid7(),
        "rarity": 0.25,
        "confidence": 0.9,
        "latitude": 40.11,
        "longitude": 29.07,
        "deleted": False,
        "eligible": True,
        "revision": 0,
    }
    values.update(overrides)
    return PostMeta(**values)


async def test_hundreds_of_hashes_are_read_in_one_command(
    store: TimelineStore, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    metas = [_meta() for _ in range(300)]
    for meta in metas:
        await store.write_live(meta, [])
    missing = uuid7()
    # The first call may load the script into Redis; count a warm call.
    await store.load([metas[0].post_id])
    sent: list[Any] = []
    execute = store.redis.execute_command

    async def counting(*args: Any, **options: Any) -> Any:
        sent.append(args[0])
        return await execute(*args, **options)

    monkeypatch.setattr(store.redis, "execute_command", counting)

    loaded = await store.load([*(meta.post_id for meta in metas), missing])

    assert sent == ["EVALSHA"]
    assert loaded == {meta.post_id: meta for meta in metas}


async def test_a_changed_hash_is_never_served_from_the_parse_cache(store: TimelineStore) -> None:
    meta = _meta()
    await store.write_live(meta, [])
    assert (await store.load([meta.post_id]))[meta.post_id] == meta

    held = replace(meta, eligible=False, revision=2)
    await store.write_live(held, [])
    assert (await store.load([meta.post_id]))[meta.post_id] == held

    await store.tombstone(meta.post_id, fields={"author_id": str(meta.author_id)})
    assert (await store.load([meta.post_id]))[meta.post_id] == PostTombstone(
        post_id=meta.post_id, author_id=meta.author_id
    )


async def test_optional_and_unknown_fields_keep_their_meaning(
    store: TimelineStore, redis: Redis
) -> None:
    hidden = _meta(latitude=None, longitude=None, species_id=None, rarity=None)
    await store.write_live(hidden, [])
    # A field the store does not know (an older or newer writer: the Phase 3
    # counters) is ignored.
    await redis.hset(
        store.post_key(hidden.post_id), mapping={"legacy": "1", "likes": "3", "comments": "1"}
    )

    loaded = (await store.load([hidden.post_id]))[hidden.post_id]

    assert loaded == hidden
    assert isinstance(loaded, PostMeta)
    assert loaded.location is None
