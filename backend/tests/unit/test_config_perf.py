"""Settings of the read-path performance work: snapshot reuse, ranking caches, the
overload protection and the garbage collector thresholds of the API processes."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import DatabaseSettings, FeedSettings, HttpSettings, Settings


def test_defaults() -> None:
    feed = FeedSettings()
    assert feed.snapshot_reuse_seconds == 30
    assert feed.ranking_meta_cache_seconds == 5.0
    http = HttpSettings()
    assert (http.max_in_flight_requests, http.retry_after_seconds) == (256, 2)
    assert http.gc_thresholds == (10_000, 20, 20)
    # An API request waits seconds, not half a minute, for a pooled connection.
    assert DatabaseSettings().pool_timeout_seconds == 5.0
    assert Settings(_env_file=None).http == http


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (FeedSettings, {"snapshot_reuse_seconds": -1}),
        (FeedSettings, {"snapshot_reuse_seconds": 301}),
        # A reused ranking must outlive its reuse window.
        (FeedSettings, {"snapshot_reuse_seconds": 120, "snapshot_ttl_seconds": 120}),
        (FeedSettings, {"ranking_meta_cache_seconds": -0.5}),
        (FeedSettings, {"ranking_meta_cache_seconds": 61}),
        (FeedSettings, {"ranking_meta_cache_seconds": float("nan")}),
        (HttpSettings, {"max_in_flight_requests": -1}),
        (HttpSettings, {"retry_after_seconds": 0}),
        (HttpSettings, {"retry_after_seconds": 301}),
        # A zero threshold would switch the cyclic garbage collector off.
        (HttpSettings, {"gc_thresholds": (0, 10, 10)}),
        (HttpSettings, {"gc_thresholds": (10_000, 20, 0)}),
        (HttpSettings, {"gc_thresholds": (10_000, 20)}),
    ],
)
def test_out_of_range_values_are_rejected(model: type[Any], values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model(**values)


def test_zero_disables_reuse_caches_and_the_cap() -> None:
    feed = FeedSettings(snapshot_reuse_seconds=0, ranking_meta_cache_seconds=0)
    assert (feed.snapshot_reuse_seconds, feed.ranking_meta_cache_seconds) == (0, 0)
    assert HttpSettings(max_in_flight_requests=0).max_in_flight_requests == 0
    # None keeps the interpreter's thresholds.
    assert HttpSettings(gc_thresholds=None).gc_thresholds is None


def test_values_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CIRCUIF_FEED__SNAPSHOT_REUSE_SECONDS", "45")
    monkeypatch.setenv("CIRCUIF_FEED__RANKING_META_CACHE_SECONDS", "2.5")
    monkeypatch.setenv("CIRCUIF_HTTP__MAX_IN_FLIGHT_REQUESTS", "64")
    monkeypatch.setenv("CIRCUIF_HTTP__RETRY_AFTER_SECONDS", "3")
    monkeypatch.setenv("CIRCUIF_HTTP__GC_THRESHOLDS", "[50000, 10, 10]")
    settings = Settings(_env_file=None)

    assert settings.feed.snapshot_reuse_seconds == 45
    assert settings.feed.ranking_meta_cache_seconds == 2.5
    assert (settings.http.max_in_flight_requests, settings.http.retry_after_seconds) == (64, 3)
    assert settings.http.gc_thresholds == (50_000, 10, 10)
