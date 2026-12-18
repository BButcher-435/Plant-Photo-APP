"""Ranking helpers of the feed read path: the rank order, the per-process short-lived
caches, the candidate built once per parsed post hash and the size of a page round."""

from __future__ import annotations

import time
import uuid

import pytest

from app.core.enums import ContentVisibility
from app.modules.feed.service import ShortLivedCache, page_slice, rank_order
from app.modules.feed.timeline import PostMeta
from app.modules.social.enums import PostKind


def test_rank_order_breaks_ties_like_the_post_id_text() -> None:
    """Higher scores first; equal scores by the id's canonical text, descending (the
    order a ZSET of raw scores read from its top gives)."""
    ids = [uuid.uuid4() for _ in range(300)]
    scores = {post_id: (index % 7) / 7 for index, post_id in enumerate(ids)}

    assert rank_order(scores) == sorted(
        scores, key=lambda post_id: (scores[post_id], str(post_id)), reverse=True
    )


@pytest.mark.parametrize(("need", "read"), [(1, 2), (3, 4), (4, 5), (5, 7), (20, 25), (50, 63)])
def test_a_page_round_reads_a_quarter_more_than_it_needs(need: int, read: int) -> None:
    """At least one spare entry, a quarter of the need rounded up: a few skipped
    items are replaced in the same round."""
    assert page_slice(need) == read


def test_a_short_lived_cache_returns_fresh_values_only(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    cache: ShortLivedCache[str, int] = ShortLivedCache(max_entries=10)
    cache.put_many([("a", 1), ("b", 2)])

    assert cache.get_many(["a", "b", "c"], ttl_seconds=5) == ({"a": 1, "b": 2}, ["c"])
    clock[0] += 6
    assert cache.get_many(["a", "b"], ttl_seconds=5) == ({}, ["a", "b"])
    assert cache.get_many(["a"], ttl_seconds=10) == ({"a": 1}, [])


def test_a_zero_ttl_disables_the_cache() -> None:
    cache: ShortLivedCache[str, int] = ShortLivedCache(max_entries=10)
    cache.put_many([("a", 1)])

    assert cache.get_many(["a"], ttl_seconds=0) == ({}, ["a"])


def test_a_short_lived_cache_drops_the_oldest_entries_beyond_its_size() -> None:
    cache: ShortLivedCache[int, int] = ShortLivedCache(max_entries=3)
    cache.put_many((key, key) for key in range(5))

    assert cache.get_many(range(5), ttl_seconds=60) == ({2: 2, 3: 3, 4: 4}, [0, 1])
    cache.clear()
    assert cache.get_many([4], ttl_seconds=60) == ({}, [4])


def test_a_post_meta_builds_its_scoring_candidate_with_the_given_counters() -> None:
    meta = PostMeta(
        post_id=uuid.uuid4(),
        author_id=uuid.uuid4(),
        kind=PostKind.OBSERVATION,
        observation_id=uuid.uuid4(),
        created_ms=1_765_000_000_000,
        visibility=ContentVisibility.PUBLIC,
        species_id=uuid.uuid4(),
        rarity=0.4,
        confidence=0.9,
        latitude=38.5,
        longitude=27.4,
        deleted=False,
        eligible=True,
        revision=5,
    )
    candidate = meta.candidate(likes=3, comments=1, bookmarks=2)

    assert (candidate.post_id, candidate.author_id, candidate.kind) == (
        meta.post_id,
        meta.author_id,
        meta.kind,
    )
    assert candidate.created_at == meta.created_at
    assert (candidate.species_rarity, candidate.verification_confidence) == (0.4, 0.9)
    assert (candidate.like_count, candidate.comment_count, candidate.bookmark_count) == (3, 1, 2)
    assert candidate.location == meta.location
    # Counters are ranking inputs read from PostgreSQL, never stored in the hash.
    assert not {"likes", "comments", "bookmarks", "candidate"} & set(meta.fields())
