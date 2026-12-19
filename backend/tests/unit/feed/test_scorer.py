"""FeedScorer: every built-in feature with exact values, the weighted sum and plugin loading."""

from __future__ import annotations

import math
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest

from app.core.config import FeedSettings, Settings
from app.core.geo import PublicPoint
from app.core.plugins import PluginLoadError
from app.modules.feed.scorer import (
    EARTH_RADIUS_KM,
    Affinity,
    EngagementVelocity,
    FeedCandidate,
    FeedScorer,
    GeoProximity,
    RecencyDecay,
    ScoreFeature,
    SpeciesRarityBonus,
    VerificationConfidence,
    ViewerContext,
    build_scorer,
    builtin_features,
    clamp_unit,
    haversine_km,
)
from app.modules.social.enums import PostKind
from tests.unit.feed.plugins import ConstantFeature, OutOfRangeFeature

NOW = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
VIEWER = uuid.UUID("0190a000-0000-7000-8000-000000000001")
AUTHOR = uuid.UUID("0190a000-0000-7000-8000-000000000002")
NEAR = PublicPoint(latitude=38.0, longitude=27.0)


def _candidate(**overrides: Any) -> FeedCandidate:
    values: dict[str, Any] = {
        "post_id": uuid.UUID("0190a000-0000-7000-8000-0000000000aa"),
        "author_id": AUTHOR,
        "kind": PostKind.OBSERVATION,
        "created_at": NOW - timedelta(hours=2),
        "species_rarity": 0.8,
        "verification_confidence": 0.91,
        "like_count": 3,
        "comment_count": 1,
        "bookmark_count": 1,
        "location": PublicPoint(latitude=39.0, longitude=27.0),
    }
    values.update(overrides)
    return FeedCandidate(**values)


def _viewer(**overrides: Any) -> ViewerContext:
    values: dict[str, Any] = {
        "viewer_id": VIEWER,
        "followee_ids": frozenset(),
        "mutual_ids": frozenset(),
        "near": NEAR,
        "now": NOW,
    }
    values.update(overrides)
    return ViewerContext(**values)


# --- recency_decay ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("age_hours", "expected"),
    [(0, 1.0), (18, 0.5), (36, 0.25), (54, 0.125), (9, 0.5**0.5)],
)
def test_recency_halves_every_half_life(age_hours: float, expected: float) -> None:
    feature = RecencyDecay(18.0)
    candidate = _candidate(created_at=NOW - timedelta(hours=age_hours))

    assert feature.value(candidate, _viewer()) == pytest.approx(expected, rel=1e-15)


def test_recency_of_a_post_from_the_future_is_one() -> None:
    feature = RecencyDecay(18.0)

    assert feature.value(_candidate(created_at=NOW + timedelta(hours=3)), _viewer()) == 1.0


def test_recency_reads_its_half_life_from_the_settings(settings: Settings) -> None:
    feed = FeedSettings(recency_half_life_hours=6.0)

    feature = RecencyDecay.from_settings(settings.model_copy(update={"feed": feed}))

    assert feature.half_life_hours == 6.0
    assert feature.value(_candidate(created_at=NOW - timedelta(hours=12)), _viewer()) == 0.25


@pytest.mark.parametrize("half_life", [0.0, -1.0, math.inf, math.nan])
def test_recency_needs_a_finite_positive_half_life(half_life: float) -> None:
    with pytest.raises(ValueError, match="half_life_hours"):
        RecencyDecay(half_life)


# --- affinity --------------------------------------------------------------------------------


def test_affinity_of_the_viewers_own_post_is_one() -> None:
    assert Affinity().value(_candidate(author_id=VIEWER), _viewer()) == 1.0


def test_affinity_of_a_mutual_follow_is_085() -> None:
    viewer = _viewer(followee_ids=frozenset({AUTHOR}), mutual_ids=frozenset({AUTHOR}))

    assert Affinity().value(_candidate(), viewer) == 0.85


def test_affinity_of_a_followed_author_is_07() -> None:
    assert Affinity().value(_candidate(), _viewer(followee_ids=frozenset({AUTHOR}))) == 0.7


def test_affinity_of_a_stranger_is_zero() -> None:
    assert Affinity().value(_candidate(), _viewer()) == 0.0


def test_an_anonymous_viewer_has_no_affinity() -> None:
    assert Affinity().value(_candidate(), _viewer(viewer_id=None)) == 0.0


# --- species_rarity_bonus and verification_confidence ---------------------------------------


def test_rarity_bonus_is_the_species_rarity() -> None:
    assert SpeciesRarityBonus().value(_candidate(species_rarity=0.8), _viewer()) == 0.8
    assert SpeciesRarityBonus().value(_candidate(species_rarity=None), _viewer()) == 0.0


def test_verification_confidence_defaults_to_one_half() -> None:
    feature = VerificationConfidence()

    assert feature.value(_candidate(verification_confidence=0.91), _viewer()) == 0.91
    assert feature.value(_candidate(verification_confidence=1.0), _viewer()) == 1.0
    assert feature.value(_candidate(verification_confidence=None), _viewer()) == 0.5


# --- engagement_velocity ---------------------------------------------------------------------


def test_engagement_velocity_weighs_comments_twice_over_the_aged_window() -> None:
    feature = EngagementVelocity(0.5)
    # (3 likes + 2 * 1 comment + 1 bookmark) / (2 h + 2) ** 1.5 = 6 / 8 = 0.75
    expected = 1 - math.exp(-0.75 / 0.5)

    assert feature.value(_candidate(), _viewer()) == pytest.approx(expected, rel=1e-15)


def test_engagement_velocity_without_interactions_is_zero() -> None:
    candidate = _candidate(like_count=0, comment_count=0, bookmark_count=0)

    assert EngagementVelocity(0.5).value(candidate, _viewer()) == 0.0


def test_engagement_velocity_of_a_future_post_uses_age_zero() -> None:
    feature = EngagementVelocity(2.0)
    candidate = _candidate(created_at=NOW + timedelta(hours=5), like_count=8, comment_count=0)
    # (8 + 0 + 1) / (0 + 2) ** 1.5
    velocity = 9 / 2**1.5

    assert feature.value(candidate, _viewer()) == pytest.approx(
        1 - math.exp(-velocity / 2.0), rel=1e-15
    )


def test_engagement_velocity_saturates_below_one() -> None:
    candidate = _candidate(like_count=10_000_000, created_at=NOW)

    value = EngagementVelocity(0.5).value(candidate, _viewer())

    assert 0.999 < value <= 1.0


# --- geo_proximity ---------------------------------------------------------------------------


def test_haversine_of_one_degree_of_latitude() -> None:
    distance = haversine_km(PublicPoint(38.0, 27.0), PublicPoint(39.0, 27.0))

    assert distance == pytest.approx(EARTH_RADIUS_KM * math.pi / 180, rel=1e-12)
    assert distance == pytest.approx(111.19508, abs=1e-5)


def test_haversine_is_symmetric_and_zero_on_the_same_point() -> None:
    a, b = PublicPoint(38.61, 27.45), PublicPoint(41.01, 28.97)

    assert haversine_km(a, a) == 0.0
    assert haversine_km(a, b) == pytest.approx(haversine_km(b, a), rel=1e-15)


def test_geo_proximity_decays_with_the_distance() -> None:
    feature = GeoProximity(50.0)
    expected = math.exp(-(EARTH_RADIUS_KM * math.pi / 180) / 50.0)

    assert feature.value(_candidate(), _viewer()) == pytest.approx(expected, rel=1e-12)
    assert feature.value(_candidate(location=NEAR), _viewer()) == 1.0


def test_geo_proximity_is_zero_without_a_location_or_a_near_cell() -> None:
    feature = GeoProximity(50.0)

    assert feature.value(_candidate(location=None), _viewer()) == 0.0
    assert feature.value(_candidate(), _viewer(near=None)) == 0.0


# --- FeedScorer --------------------------------------------------------------------------------


def test_the_score_is_the_weighted_sum_of_the_default_features(settings: Settings) -> None:
    scorer = build_scorer(settings)
    candidate = _candidate()
    viewer = _viewer(followee_ids=frozenset({AUTHOR}))
    values = {
        "recency_decay": 0.5 ** (2 / 18),
        "affinity": 0.7,
        "species_rarity_bonus": 0.8,
        "verification_confidence": 0.91,
        "engagement_velocity": 1 - math.exp(-0.75 / 0.5),
        "geo_proximity": math.exp(-(EARTH_RADIUS_KM * math.pi / 180) / 50.0),
    }
    weights = settings.feed.weights
    expected = sum(weights[name] * value for name, value in values.items())

    assert scorer.score(candidate, viewer) == pytest.approx(expected, rel=1e-12)
    explained = scorer.explain(candidate, viewer)
    assert set(explained) == set(values)
    for name, value in values.items():
        assert explained[name] == pytest.approx(weights[name] * value, rel=1e-12)
    assert math.fsum(explained.values()) == scorer.score(candidate, viewer)


def test_unweighted_features_contribute_nothing() -> None:
    features: list[ScoreFeature] = [Affinity(), SpeciesRarityBonus()]
    scorer = FeedScorer({"species_rarity_bonus": 2.0}, features)

    assert scorer.feature_names == ("affinity", "species_rarity_bonus")
    assert scorer.weights == {"species_rarity_bonus": 2.0}
    assert scorer.explain(_candidate(author_id=VIEWER), _viewer()) == {"species_rarity_bonus": 1.6}
    assert scorer.score(_candidate(author_id=VIEWER), _viewer()) == 1.6


def test_feature_values_are_clamped_to_the_unit_interval() -> None:
    class Negative:
        name: ClassVar[str] = "negative"

        def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
            return -3.0

    class NotANumber:
        name: ClassVar[str] = "nan"

        def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
            return math.nan

    scorer = FeedScorer(
        {"out_of_range": 1.0, "negative": 1.0, "nan": 1.0},
        [OutOfRangeFeature(), Negative(), NotANumber()],
    )

    assert scorer.explain(_candidate(), _viewer()) == {
        "out_of_range": 1.0,
        "negative": 0.0,
        "nan": 0.0,
    }
    assert scorer.score(_candidate(), _viewer()) == 1.0


@pytest.mark.parametrize(
    ("value", "expected"),
    [(-0.1, 0.0), (0.0, 0.0), (0.3, 0.3), (1.0, 1.0), (1.2, 1.0), (math.inf, 1.0), (math.nan, 0.0)],
)
def test_clamp_unit(value: float, expected: float) -> None:
    assert clamp_unit(value) == expected


def test_a_weight_for_an_unregistered_feature_is_rejected() -> None:
    with pytest.raises(ValueError, match="unregistered score features: popularity"):
        FeedScorer({"affinity": 1.0, "popularity": 0.5}, [Affinity()])


@pytest.mark.parametrize("weight", [-0.1, math.inf, math.nan])
def test_weights_must_be_finite_and_non_negative(weight: float) -> None:
    with pytest.raises(ValueError, match="finite and non-negative"):
        FeedScorer(
            {"affinity": 1.0, "species_rarity_bonus": weight},
            [
                Affinity(),
                SpeciesRarityBonus(),
            ],
        )


def test_weights_need_a_positive_sum() -> None:
    with pytest.raises(ValueError, match="positive sum"):
        FeedScorer({"affinity": 0.0}, [Affinity()])


def test_two_features_of_one_name_are_rejected() -> None:
    with pytest.raises(ValueError, match="share a name: affinity"):
        FeedScorer({"affinity": 1.0}, [Affinity(), Affinity()])


def test_the_builtins_are_configured_from_the_settings(settings: Settings) -> None:
    feed = FeedSettings(engagement_scale=2.0, proximity_scale_km=10.0, recency_half_life_hours=3.0)

    features = builtin_features(settings.model_copy(update={"feed": feed}))

    assert [feature.name for feature in features] == [
        "recency_decay",
        "affinity",
        "species_rarity_bonus",
        "verification_confidence",
        "engagement_velocity",
        "geo_proximity",
    ]
    by_name = {feature.name: feature for feature in features}
    assert isinstance(by_name["engagement_velocity"], EngagementVelocity)
    assert by_name["engagement_velocity"].scale == 2.0
    assert isinstance(by_name["geo_proximity"], GeoProximity)
    assert by_name["geo_proximity"].scale_km == 10.0
    assert isinstance(by_name["recency_decay"], RecencyDecay)
    assert by_name["recency_decay"].half_life_hours == 3.0


# --- Plugins ---------------------------------------------------------------------------------


def _with_feed(settings: Settings, **values: Any) -> Settings:
    return settings.model_copy(update={"feed": FeedSettings(**values)})


def test_a_plugin_feature_is_loaded_by_path_and_weighted(settings: Settings) -> None:
    configured = _with_feed(
        settings,
        weights={"affinity": 0.5, "constant": 0.5},
        feature_plugins=["tests.unit.feed.plugins:ConstantFeature"],
    )

    scorer = build_scorer(configured)

    assert scorer.feature_names[-1] == "constant"
    assert scorer.explain(_candidate(author_id=VIEWER), _viewer()) == {
        "affinity": 0.5,
        "constant": 0.2,
    }


def test_a_plugin_gets_the_full_settings_through_from_settings(settings: Settings) -> None:
    configured = _with_feed(
        settings,
        weights={"half_life_echo": 1.0},
        feature_plugins=["tests.unit.feed.plugins:SettingsEchoFeature"],
        recency_half_life_hours=40.0,
    )

    assert build_scorer(configured).score(_candidate(), _viewer()) == pytest.approx(0.4)


def test_a_ready_plugin_instance_is_used_as_it_is(settings: Settings) -> None:
    configured = _with_feed(
        settings,
        weights={"constant": 1.0},
        feature_plugins=["tests.unit.feed.plugins:READY_INSTANCE"],
    )

    assert build_scorer(configured).score(_candidate(), _viewer()) == 0.9


def test_a_weight_without_its_plugin_is_rejected_when_the_scorer_is_built(
    settings: Settings,
) -> None:
    configured = _with_feed(settings, weights={"affinity": 0.5, "constant": 0.5})

    with pytest.raises(ValueError, match="unregistered score features: constant"):
        build_scorer(configured)


def test_a_plugin_that_is_no_feature_fails_to_load(settings: Settings) -> None:
    configured = _with_feed(settings, feature_plugins=["tests.unit.feed.plugins:NotAFeature"])

    with pytest.raises(PluginLoadError, match="is not a score feature"):
        build_scorer(configured)


def test_a_missing_plugin_fails_to_load(settings: Settings) -> None:
    configured = _with_feed(settings, feature_plugins=["tests.unit.feed.plugins:Missing"])

    with pytest.raises(PluginLoadError, match="does not exist"):
        build_scorer(configured)


def test_a_plugin_named_like_a_builtin_is_rejected(settings: Settings) -> None:
    class Shadow(ConstantFeature):
        name: ClassVar[str] = "affinity"

    with pytest.raises(ValueError, match="share a name: affinity"):
        FeedScorer(settings.feed.weights, [*builtin_features(settings), Shadow()])


def test_candidates_are_immutable_values() -> None:
    candidate = _candidate()

    assert replace(candidate, like_count=4).like_count == 4
    with pytest.raises(AttributeError):
        candidate.like_count = 9  # type: ignore[misc]


# --- Batch scoring (score_many) -----------------------------------------------------------


def _many_candidates(count: int) -> list[FeedCandidate]:
    """Candidates covering every branch: own, mutual, followed and stranger authors, no
    species, no confidence, no location, no interactions, future posts."""
    authors = [VIEWER, AUTHOR, uuid.uuid4(), uuid.uuid4()]
    candidates = []
    for index in range(count):
        candidates.append(
            _candidate(
                post_id=uuid.uuid4(),
                author_id=authors[index % len(authors)],
                created_at=NOW - timedelta(minutes=37 * index - 90),
                species_rarity=None if index % 5 == 0 else (index % 7) / 7,
                verification_confidence=None if index % 3 == 0 else 0.5 + (index % 4) / 10,
                like_count=index % 4,
                comment_count=index % 3 if index % 2 else 0,
                bookmark_count=index % 2,
                location=None
                if index % 6 == 0
                else PublicPoint(latitude=37.5 + index / 100, longitude=26.5 + index / 50),
            )
        )
    return candidates


@pytest.mark.parametrize("near", [NEAR, None])
def test_score_many_equals_score_exactly(settings: Settings, near: PublicPoint | None) -> None:
    scorer = build_scorer(settings)
    viewer = _viewer(followee_ids=frozenset({AUTHOR}), mutual_ids=frozenset({AUTHOR}), near=near)
    candidates = _many_candidates(60)

    assert scorer.score_many(candidates, viewer) == [
        scorer.score(candidate, viewer) for candidate in candidates
    ]
    assert scorer.score_many([], viewer) == []


def test_score_many_uses_value_for_features_without_a_batch_form() -> None:
    """A plugin with ``value`` only (and out-of-range values) is scored per candidate,
    clamped exactly like ``score`` does."""
    features: list[ScoreFeature] = [RecencyDecay(18.0), ConstantFeature(), OutOfRangeFeature()]
    scorer = FeedScorer({"recency_decay": 0.5, "constant": 0.3, "out_of_range": 0.2}, features)
    viewer = _viewer()
    candidates = _many_candidates(12)

    assert scorer.score_many(candidates, viewer) == [
        scorer.score(candidate, viewer) for candidate in candidates
    ]


def test_the_builtin_batch_values_equal_their_single_values() -> None:
    viewer = _viewer(followee_ids=frozenset({AUTHOR}), mutual_ids=frozenset(), near=NEAR)
    candidates = _many_candidates(40)
    for feature in builtin_features(Settings()):
        assert hasattr(feature, "values"), feature.name
        assert feature.values(candidates, viewer) == [  # type: ignore[attr-defined]
            feature.value(candidate, viewer) for candidate in candidates
        ], feature.name


def test_the_signature_tells_scorers_of_other_weights_apart() -> None:
    features: list[ScoreFeature] = [RecencyDecay(18.0), Affinity()]
    first = FeedScorer({"recency_decay": 0.5, "affinity": 0.5}, features)
    same = FeedScorer({"recency_decay": 0.5, "affinity": 0.5}, features)
    other = FeedScorer({"recency_decay": 0.6, "affinity": 0.4}, features)

    assert first.signature == same.signature
    assert first.signature != other.signature
