"""``reuse_ttl_seconds``: the per-viewer jitter of ``feed:snapreuse`` pointers (contract 17.2)."""

from __future__ import annotations

import uuid

from app.core.config import FeedSettings
from app.modules.feed.timeline import REUSE_TTL_JITTER, reuse_ttl_seconds

VIEWERS = [str(uuid.UUID(int=index * 7919 + 1)) for index in range(500)]


def test_the_jitter_stays_within_twenty_percent() -> None:
    settings = FeedSettings(snapshot_reuse_seconds=100, snapshot_ttl_seconds=900)
    ttls = [reuse_ttl_seconds(settings, viewer) for viewer in VIEWERS]
    assert REUSE_TTL_JITTER == 0.2
    assert all(80 <= ttl <= 120 for ttl in ttls)
    # Spread over the range, not one value for everybody.
    assert len(set(ttls)) > 20
    assert min(ttls) < 90
    assert max(ttls) > 110


def test_a_viewer_always_gets_the_same_lifetime() -> None:
    settings = FeedSettings(snapshot_reuse_seconds=30)
    first = [reuse_ttl_seconds(settings, viewer) for viewer in VIEWERS]
    again = [reuse_ttl_seconds(settings, viewer) for viewer in VIEWERS]
    assert first == again


def test_the_lifetime_stays_below_the_snapshot_ttl() -> None:
    settings = FeedSettings(snapshot_reuse_seconds=290, snapshot_ttl_seconds=300)
    assert all(reuse_ttl_seconds(settings, viewer) <= 299 for viewer in VIEWERS)
    assert max(reuse_ttl_seconds(settings, viewer) for viewer in VIEWERS) == 299


def test_the_lifetime_is_at_least_one_second() -> None:
    settings = FeedSettings(snapshot_reuse_seconds=1)
    assert {reuse_ttl_seconds(settings, viewer) for viewer in VIEWERS} == {1}
