"""Phase 3 settings: feed, map, contests, badges, notifications and the heatmap resolutions."""

from __future__ import annotations

import math
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.core.config import (
    MIN_CONTEST_REGION_AREA_KM2,
    BadgeSettings,
    ContestSettings,
    FeedSettings,
    GeoSettings,
    MapSettings,
    NotificationSettings,
    Settings,
)
from app.core.geo import DISCOVERABLE_H3_RESOLUTION, HEATMAP_H3_RESOLUTIONS


def _settings(**values: Any) -> Settings:
    # Never read a developer's .env file from inside the test-suite.
    return Settings(_env_file=None, **values)


# --- Defaults -----------------------------------------------------------------


def test_feed_defaults_match_the_contract() -> None:
    feed = _settings().feed

    assert feed.weights == {
        "recency_decay": 0.35,
        "affinity": 0.25,
        "species_rarity_bonus": 0.15,
        "verification_confidence": 0.10,
        "engagement_velocity": 0.10,
        "geo_proximity": 0.05,
    }
    assert math.isclose(sum(feed.weights.values()), 1.0)
    assert feed.feature_plugins == []
    assert feed.recency_half_life_hours == 18.0
    assert feed.engagement_scale == 0.5
    assert feed.proximity_scale_km == 50.0
    assert feed.home_timeline_max == 800
    assert feed.home_timeline_ttl_seconds == 604_800
    assert feed.author_timeline_max == 200
    assert feed.explore_max == 5000
    assert feed.rebuild_lookback_days == 30
    assert feed.candidate_limit == 300
    assert feed.celebrity_candidates == 50
    assert feed.explore_fill_min == 100
    assert feed.celebrity_follower_threshold == 10_000
    assert feed.fanout_batch_size == 500
    assert feed.snapshot_ttl_seconds == 900
    assert feed.explore_snapshot_ttl_seconds == 30
    assert feed.post_meta_ttl_seconds == 2_592_000
    assert (feed.page_size_default, feed.page_size_max) == (20, 50)


def test_map_defaults_match_the_contract() -> None:
    map_settings = _settings().map

    assert map_settings.max_cells_per_query == 4000
    assert map_settings.heatmap_cache_seconds == 120
    assert map_settings.points_cache_seconds == 60
    assert map_settings.points_max == 500
    assert map_settings.points_scan_max == 5000
    assert map_settings.cluster_max_zoom == 13
    assert map_settings.discoverable_ring == 1
    assert map_settings.discoverable_month_window == 1
    assert map_settings.recent_radius_km == 25.0
    assert map_settings.recent_days == 30
    # Raised from 120 in Phase 4 (contract 16.3: the map read limit has its own window).
    assert (map_settings.requests_per_window, map_settings.window_seconds) == (240, 60)


def test_map_has_no_heatmap_resolutions_of_its_own() -> None:
    # The heatmap resolutions are geo.heatmap_h3_resolutions (one source of truth).
    assert "heatmap_resolutions" not in MapSettings.model_fields
    assert _settings().geo.heatmap_h3_resolutions == (4, 5, 6)


def test_contest_badge_and_notification_defaults_match_the_contract() -> None:
    settings = _settings()

    contests = settings.contests
    assert contests.finalize_grace_hours == 48
    assert contests.winners_count == 3
    assert contests.leaderboard_cache_seconds == 5
    assert contests.leaderboard_max == 100
    assert contests.region_min_area_km2 == 100.0
    assert contests.region_max_area_km2 == 200_000.0
    assert contests.region_max_vertices == 5000
    assert contests.lifecycle_interval_seconds == 60.0
    assert settings.badges.rule_plugins == []
    assert settings.notifications.retention_days == 180
    assert settings.notifications.contest_batch_size == 500


def test_mutable_defaults_are_not_shared() -> None:
    first, second = FeedSettings(), FeedSettings()
    first.weights["affinity"] = 1.0
    first.feature_plugins.append("acme.feed:Freshness")
    badges_first, badges_second = BadgeSettings(), BadgeSettings()
    badges_first.rule_plugins.append("acme.badges:Streak")

    assert second.weights["affinity"] == 0.25
    assert second.feature_plugins == []
    assert badges_second.rule_plugins == []


def test_phase3_values_are_read_from_prefixed_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CIRCUIF_FEED__WEIGHTS", '{"recency_decay": 1}')
    monkeypatch.setenv("CIRCUIF_FEED__FEATURE_PLUGINS", '["acme.feed:Freshness"]')
    monkeypatch.setenv("CIRCUIF_FEED__CELEBRITY_FOLLOWER_THRESHOLD", "25")
    monkeypatch.setenv("CIRCUIF_MAP__REQUESTS_PER_WINDOW", "1000000")
    monkeypatch.setenv("CIRCUIF_MAP__RECENT_RADIUS_KM", "12.5")
    monkeypatch.setenv("CIRCUIF_CONTESTS__WINNERS_COUNT", "5")
    monkeypatch.setenv("CIRCUIF_BADGES__RULE_PLUGINS", '["acme.badges:Streak"]')
    monkeypatch.setenv("CIRCUIF_NOTIFICATIONS__RETENTION_DAYS", "30")
    monkeypatch.setenv("CIRCUIF_GEO__HEATMAP_H3_RESOLUTIONS", "[6, 5]")

    settings = _settings()

    assert settings.feed.weights == {"recency_decay": 1.0}
    assert settings.feed.feature_plugins == ["acme.feed:Freshness"]
    assert settings.feed.celebrity_follower_threshold == 25
    assert settings.map.requests_per_window == 1_000_000
    assert settings.map.recent_radius_km == 12.5
    assert settings.contests.winners_count == 5
    assert settings.badges.rule_plugins == ["acme.badges:Streak"]
    assert settings.notifications.retention_days == 30
    assert settings.geo.heatmap_h3_resolutions == (5, 6)


# --- Bounds -------------------------------------------------------------------

_FEED_BOUNDS = [
    ("recency_half_life_hours", 0),
    ("engagement_scale", 0),
    ("proximity_scale_km", -1),
    ("home_timeline_max", 49),
    ("home_timeline_max", 5001),
    ("home_timeline_ttl_seconds", 3599),
    ("author_timeline_max", 19),
    ("author_timeline_max", 2001),
    ("explore_max", 99),
    ("explore_max", 50_001),
    ("rebuild_lookback_days", 0),
    ("rebuild_lookback_days", 366),
    ("candidate_limit", 19),
    ("candidate_limit", 2001),
    ("celebrity_candidates", 0),
    ("celebrity_candidates", 501),
    ("explore_fill_min", -1),
    ("celebrity_follower_threshold", 1),
    ("fanout_batch_size", 49),
    ("fanout_batch_size", 5001),
    ("snapshot_ttl_seconds", 59),
    ("snapshot_ttl_seconds", 7201),
    ("explore_snapshot_ttl_seconds", 4),
    ("explore_snapshot_ttl_seconds", 601),
    ("post_meta_ttl_seconds", 3599),
    ("page_size_default", 0),
    ("page_size_max", 101),
]
_MAP_BOUNDS = [
    ("max_cells_per_query", 99),
    ("max_cells_per_query", 20_001),
    ("heatmap_cache_seconds", 0),
    ("points_cache_seconds", 0),
    ("points_max", 0),
    ("points_scan_max", 0),
    ("cluster_max_zoom", 23),
    ("cluster_max_zoom", -1),
    ("discoverable_ring", -1),
    ("discoverable_ring", 4),
    ("discoverable_month_window", 7),
    ("recent_radius_km", 0),
    ("recent_radius_km", 501),
    ("recent_days", 0),
    ("recent_days", 366),
    ("requests_per_window", 0),
    ("window_seconds", 0),
]
_CONTEST_BOUNDS = [
    ("finalize_grace_hours", -1),
    ("finalize_grace_hours", 337),
    ("winners_count", 0),
    ("winners_count", 51),
    ("leaderboard_cache_seconds", 0),
    ("leaderboard_cache_seconds", 301),
    ("leaderboard_max", 0),
    ("region_min_area_km2", 36.1),
    ("region_max_area_km2", 0),
    ("region_max_vertices", 3),
    ("lifecycle_interval_seconds", 0),
]
_NOTIFICATION_BOUNDS = [
    ("retention_days", 0),
    ("contest_batch_size", 0),
    ("contest_batch_size", 10_001),
]


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        *((FeedSettings, field, value) for field, value in _FEED_BOUNDS),
        *((MapSettings, field, value) for field, value in _MAP_BOUNDS),
        *((ContestSettings, field, value) for field, value in _CONTEST_BOUNDS),
        *((NotificationSettings, field, value) for field, value in _NOTIFICATION_BOUNDS),
    ],
)
def test_values_outside_the_documented_ranges_are_rejected(
    section: type[BaseModel], field: str, value: float
) -> None:
    with pytest.raises(ValidationError, match=field):
        section.model_validate({field: value})


@pytest.mark.parametrize(
    ("section", "field"),
    [
        (FeedSettings, "recency_half_life_hours"),
        (FeedSettings, "engagement_scale"),
        (FeedSettings, "proximity_scale_km"),
        (MapSettings, "recent_radius_km"),
        (ContestSettings, "region_min_area_km2"),
        (ContestSettings, "region_max_area_km2"),
        (ContestSettings, "lifecycle_interval_seconds"),
    ],
)
@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_float_settings_must_be_finite(section: type[BaseModel], field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        section.model_validate({field: value})


@pytest.mark.parametrize(
    "weights",
    [
        {"recency_decay": -0.1, "affinity": 1.0},
        {"recency_decay": math.nan},
        {"affinity": math.inf},
    ],
)
def test_feed_weights_must_be_finite_and_non_negative(weights: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match=r"feed\.weights must be finite and non-negative"):
        FeedSettings(weights=weights)


@pytest.mark.parametrize("weights", [{}, {"recency_decay": 0.0, "affinity": 0.0}])
def test_feed_weights_must_have_a_positive_sum(weights: dict[str, float]) -> None:
    with pytest.raises(ValidationError, match=r"feed\.weights must have a positive sum"):
        FeedSettings(weights=weights)


def test_feed_weight_keys_are_checked_by_the_scorer_not_the_settings() -> None:
    # Feature names are only known once plugins are loaded (FeedScorer).
    assert FeedSettings(weights={"freshness": 1.0}).weights == {"freshness": 1.0}


def test_feed_page_size_default_must_not_exceed_the_maximum() -> None:
    FeedSettings(page_size_default=50, page_size_max=50)
    with pytest.raises(ValidationError, match="page_size_default must not exceed"):
        FeedSettings(page_size_default=51, page_size_max=50)


def test_map_scan_limit_must_cover_the_point_limit() -> None:
    MapSettings(points_max=500, points_scan_max=500)
    with pytest.raises(ValidationError, match="points_scan_max must not be smaller"):
        MapSettings(points_max=600, points_scan_max=500)


def test_contest_region_area_bounds() -> None:
    assert MIN_CONTEST_REGION_AREA_KM2 == 36.2
    ContestSettings(region_min_area_km2=36.2, region_max_area_km2=36.2)
    with pytest.raises(ValidationError, match="region_min_area_km2 must not exceed"):
        ContestSettings(region_min_area_km2=1000, region_max_area_km2=999)


@pytest.mark.parametrize(
    ("section", "field"),
    [(FeedSettings, "feature_plugins"), (BadgeSettings, "rule_plugins")],
)
@pytest.mark.parametrize(
    "paths",
    [["acme.feed"], ["acme.feed:"], [":Feature"], ["acme feed:Feature"], ["1acme:Feature"]],
)
def test_plugin_lists_take_import_paths_only(
    section: type[BaseModel], field: str, paths: list[str]
) -> None:
    with pytest.raises(ValidationError, match=r"must look like 'package\.module:Name'"):
        section.model_validate({field: paths})


@pytest.mark.parametrize(
    ("section", "field"),
    [(FeedSettings, "feature_plugins"), (BadgeSettings, "rule_plugins")],
)
def test_plugin_lists_reject_duplicates_and_accept_dotted_names(
    section: type[BaseModel], field: str
) -> None:
    accepted = section.model_validate({field: ["acme.plugins:Outer.Inner", "acme.plugins:Other"]})
    assert getattr(accepted, field) == ["acme.plugins:Outer.Inner", "acme.plugins:Other"]
    with pytest.raises(ValidationError, match="must not list an import path twice"):
        section.model_validate({field: ["acme.plugins:Other", "acme.plugins:Other"]})


# --- Heatmap resolutions (geo) ------------------------------------------------


def test_heatmap_resolution_constants() -> None:
    assert HEATMAP_H3_RESOLUTIONS == (4, 5, 6)
    assert DISCOVERABLE_H3_RESOLUTION == 5


@pytest.mark.parametrize(
    ("resolutions", "expected"),
    [
        ((4, 5, 6), (4, 5, 6)),
        ((5,), (5,)),
        ((6, 5, 5), (5, 6)),
        ((5, 4), (4, 5)),
    ],
)
def test_heatmap_resolutions_are_sorted_unique_subsets_containing_5(
    resolutions: tuple[int, ...], expected: tuple[int, ...]
) -> None:
    assert GeoSettings(heatmap_h3_resolutions=resolutions).heatmap_h3_resolutions == expected


@pytest.mark.parametrize("resolutions", [(), (4, 6), (6,), (3, 4, 5), (5, 7), (4, 5, 6, 7)])
def test_heatmap_resolutions_outside_the_allowed_set_are_rejected(
    resolutions: tuple[int, ...],
) -> None:
    with pytest.raises(ValidationError, match="heatmap_h3_resolutions must be a non-empty subset"):
        GeoSettings(heatmap_h3_resolutions=resolutions)


def test_heatmap_resolutions_follow_a_coarser_sensitive_resolution() -> None:
    geo = GeoSettings(sensitive_h3_resolution=5, heatmap_h3_resolutions=(4, 5))

    assert geo.heatmap_h3_resolutions == (4, 5)
    with pytest.raises(ValidationError, match="must not be finer than sensitive_h3_resolution"):
        GeoSettings(sensitive_h3_resolution=5)
