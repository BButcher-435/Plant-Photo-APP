"""Feed ranking: ``score = sum(weight * feature)`` over pluggable score features.

:class:`FeedScorer` combines :class:`ScoreFeature` values, each in ``[0, 1]``
(values outside are clamped, ``NaN`` counts as 0), with the weights of
``settings.feed.weights`` (spec 4: ``w1*recency_decay + w2*affinity +
w3*species_rarity_bonus + w4*verification_confidence +
w5*engagement_velocity + w6*geo_proximity``). Built-in features:

======================== ==============================================================
``recency_decay``        ``0.5 ** (max(0, age_hours) / recency_half_life_hours)``
``affinity``             author is the viewer 1.0; mutual follow 0.85; the viewer
                         follows the author 0.7; else 0
``species_rarity_bonus`` the candidate's species rarity (``species.rarity_of``), 0 if none
``verification_confidence`` the candidate's confidence, 0.5 if none
``engagement_velocity``  ``1 - exp(-v / engagement_scale)`` with
                         ``v = (likes + 2*comments + bookmarks) / (max(0, age_hours) + 2) ** 1.5``
``geo_proximity``        ``exp(-haversine_km(near, location) / proximity_scale_km)``,
                         0 if either is missing
======================== ==============================================================

Open/Closed: a new feature is a class with a ``name`` and a ``value``
method, named in ``settings.feed.feature_plugins`` (``package.module:Class``,
loaded by :func:`app.core.plugins.instantiate_plugin`) and given a weight in
``settings.feed.weights``; no existing code changes. Every weight key must
name a registered feature (:class:`ValueError` otherwise). A feature may also
offer ``values(candidates, viewer)``, the values of many candidates at once
(:class:`BatchScoreFeature`); :meth:`FeedScorer.score_many` uses it to rank
hundreds of candidates without one method call per candidate and feature.
The built-in features do, and their ``values`` equal their ``value`` exactly.

Everything here is pure (no I/O) and sees only public data: a candidate's
location is the public representation of its observation's location, the
viewer's position is the centre of the cell the client sent (``near``).
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar, Final, Protocol, runtime_checkable

from app.core.config import Settings
from app.core.geo import PublicPoint
from app.core.plugins import PluginLoadError, instantiate_plugin
from app.modules.social.enums import PostKind

# Mean Earth radius (IUGG), kilometres.
EARTH_RADIUS_KM: Final = 6371.0088
SECONDS_PER_HOUR: Final = 3600.0

# Affinity of the viewer to a candidate's author.
OWN_POST_AFFINITY: Final = 1.0
MUTUAL_FOLLOW_AFFINITY: Final = 0.85
FOLLOWED_AUTHOR_AFFINITY: Final = 0.7
# Verification confidence of a candidate without one (posts without an
# automatic confidence, e.g. community decisions and Phase 4 photo posts).
UNKNOWN_CONFIDENCE: Final = 0.5
# Comments weigh twice as much as likes and bookmarks in the engagement velocity.
COMMENT_ENGAGEMENT_WEIGHT: Final = 2.0
# Hours added to a post's age in the engagement velocity (fresh posts do not
# get an infinite velocity) and the exponent of the age.
ENGAGEMENT_AGE_OFFSET_HOURS: Final = 2.0
ENGAGEMENT_AGE_EXPONENT: Final = 1.5


@dataclass(frozen=True, slots=True)
class FeedCandidate:
    """A post as the scorer sees it (public data only).

    ``species_rarity`` is in ``[0, 1]`` (``None`` for posts without a
    species); ``verification_confidence`` is 1.0 for an expert decision, the
    automatic confidence score, or ``None``; ``location`` is the public
    representation of the observation's location (``None`` when hidden or
    for posts without an observation).
    """

    post_id: uuid.UUID
    author_id: uuid.UUID
    kind: PostKind
    created_at: datetime
    species_rarity: float | None
    verification_confidence: float | None
    like_count: int
    comment_count: int
    bookmark_count: int
    location: PublicPoint | None


@dataclass(frozen=True, slots=True)
class ViewerContext:
    """Who reads the feed: ``viewer_id`` is ``None`` for anonymous explore readers.

    ``followee_ids``/``mutual_ids`` are accepted follows only; ``near`` is the
    centre of the client's ``near`` cell (or of its resolution-4 ancestor for
    the shared anonymous explore ranking), never a raw position.
    """

    viewer_id: uuid.UUID | None
    followee_ids: frozenset[uuid.UUID]
    mutual_ids: frozenset[uuid.UUID]
    near: PublicPoint | None
    now: datetime


@runtime_checkable
class ScoreFeature(Protocol):
    """One ranking signal; ``name`` is its weight key in ``settings.feed.weights``."""

    name: ClassVar[str]

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        """The signal in ``[0, 1]`` (the scorer clamps anything else)."""
        ...


@runtime_checkable
class BatchScoreFeature(Protocol):
    """Optional extension of :class:`ScoreFeature`: the values of many candidates
    in one call, each exactly what ``value`` returns for it."""

    name: ClassVar[str]

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        """``[value(candidate, viewer) for candidate in candidates]``."""
        ...


BatchValues = Callable[[Sequence[FeedCandidate], ViewerContext], list[float]]


def clamp_unit(value: float) -> float:
    """``value`` clamped to ``[0, 1]``; ``NaN`` is 0."""
    if math.isnan(value):
        return 0.0
    return min(1.0, max(0.0, value))


def age_hours(candidate: FeedCandidate, viewer: ViewerContext) -> float:
    """Hours since the post was created, never negative (clock skew)."""
    return max(0.0, (viewer.now - candidate.created_at).total_seconds() / SECONDS_PER_HOUR)


def haversine_km(a: PublicPoint, b: PublicPoint) -> float:
    """Great-circle distance in kilometres (mean Earth radius)."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(b.longitude - a.longitude)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


class RecencyDecay:
    """Halves every ``half_life_hours``."""

    name: ClassVar[str] = "recency_decay"

    def __init__(self, half_life_hours: float) -> None:
        if not (math.isfinite(half_life_hours) and half_life_hours > 0):
            msg = "half_life_hours must be a finite positive number"
            raise ValueError(msg)
        self.half_life_hours = half_life_hours

    @classmethod
    def from_settings(cls, settings: Settings) -> RecencyDecay:
        return cls(settings.feed.recency_half_life_hours)

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        return float(0.5 ** (age_hours(candidate, viewer) / self.half_life_hours))

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        now, half_life = viewer.now, self.half_life_hours
        return [
            float(
                0.5
                ** (
                    max(0.0, (now - candidate.created_at).total_seconds() / SECONDS_PER_HOUR)
                    / half_life
                )
            )
            for candidate in candidates
        ]


class Affinity:
    """How close the viewer is to the author (own post, mutual follow, follow)."""

    name: ClassVar[str] = "affinity"

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        author = candidate.author_id
        if viewer.viewer_id is not None and author == viewer.viewer_id:
            return OWN_POST_AFFINITY
        if author in viewer.mutual_ids:
            return MUTUAL_FOLLOW_AFFINITY
        if author in viewer.followee_ids:
            return FOLLOWED_AUTHOR_AFFINITY
        return 0.0

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        return [self.value(candidate, viewer) for candidate in candidates]


class SpeciesRarityBonus:
    """The rarity of the observed species (0 without a species)."""

    name: ClassVar[str] = "species_rarity_bonus"

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        return candidate.species_rarity if candidate.species_rarity is not None else 0.0

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        return [
            candidate.species_rarity if candidate.species_rarity is not None else 0.0
            for candidate in candidates
        ]


class VerificationConfidence:
    """How sure the verification was (0.5 when unknown)."""

    name: ClassVar[str] = "verification_confidence"

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        confidence = candidate.verification_confidence
        return confidence if confidence is not None else UNKNOWN_CONFIDENCE

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        return [
            candidate.verification_confidence
            if candidate.verification_confidence is not None
            else UNKNOWN_CONFIDENCE
            for candidate in candidates
        ]


class EngagementVelocity:
    """Weighted interactions per (age + 2 h) ** 1.5, saturating at 1."""

    name: ClassVar[str] = "engagement_velocity"

    def __init__(self, scale: float) -> None:
        if not (math.isfinite(scale) and scale > 0):
            msg = "scale must be a finite positive number"
            raise ValueError(msg)
        self.scale = scale

    @classmethod
    def from_settings(cls, settings: Settings) -> EngagementVelocity:
        return cls(settings.feed.engagement_scale)

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        interactions = (
            candidate.like_count
            + COMMENT_ENGAGEMENT_WEIGHT * candidate.comment_count
            + candidate.bookmark_count
        )
        velocity = interactions / (
            (age_hours(candidate, viewer) + ENGAGEMENT_AGE_OFFSET_HOURS) ** ENGAGEMENT_AGE_EXPONENT
        )
        return 1.0 - math.exp(-velocity / self.scale)

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        # Most posts have no interactions yet: their value is exactly 0.0.
        return [
            self.value(candidate, viewer)
            if candidate.like_count or candidate.comment_count or candidate.bookmark_count
            else 0.0
            for candidate in candidates
        ]


class GeoProximity:
    """Closeness of the post's public location to the viewer's ``near`` cell centre."""

    name: ClassVar[str] = "geo_proximity"

    def __init__(self, scale_km: float) -> None:
        if not (math.isfinite(scale_km) and scale_km > 0):
            msg = "scale_km must be a finite positive number"
            raise ValueError(msg)
        self.scale_km = scale_km

    @classmethod
    def from_settings(cls, settings: Settings) -> GeoProximity:
        return cls(settings.feed.proximity_scale_km)

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        if viewer.near is None or candidate.location is None:
            return 0.0
        return math.exp(-haversine_km(viewer.near, candidate.location) / self.scale_km)

    def values(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        if viewer.near is None:
            return [0.0] * len(candidates)
        return [self.value(candidate, viewer) for candidate in candidates]


class FeedScorer:
    """``score = sum(weight * clamp(feature))`` (see the module docstring).

    Features without a weight contribute nothing (weight 0). A weight key
    that names no feature, a negative or non-finite weight, weights without
    a positive sum or two features of one name raise :class:`ValueError`.
    """

    def __init__(self, weights: Mapping[str, float], features: Sequence[ScoreFeature]) -> None:
        names = [feature.name for feature in features]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            msg = f"two score features share a name: {', '.join(duplicates)}"
            raise ValueError(msg)
        unknown = sorted(set(weights) - set(names))
        if unknown:
            msg = f"feed weights name unregistered score features: {', '.join(unknown)}"
            raise ValueError(msg)
        invalid = sorted(
            name for name, weight in weights.items() if not math.isfinite(weight) or weight < 0
        )
        if invalid:
            msg = f"feed weights must be finite and non-negative: {', '.join(invalid)}"
            raise ValueError(msg)
        if not sum(weights.values()) > 0:
            msg = "feed weights must have a positive sum"
            raise ValueError(msg)
        # Only weighted features are evaluated, in registration order.
        self._weighted: tuple[tuple[ScoreFeature, float], ...] = tuple(
            (feature, float(weights[feature.name]))
            for feature in features
            if weights.get(feature.name, 0.0) > 0
        )
        self._names = tuple(names)
        # The batch form of each weighted feature, if it has one (BatchScoreFeature).
        self._batches: tuple[BatchValues | None, ...] = tuple(
            feature.values if isinstance(feature, BatchScoreFeature) else None
            for feature, _ in self._weighted
        )
        self._signature = repr(
            (self._names, tuple((feature.name, weight) for feature, weight in self._weighted))
        )

    @property
    def signature(self) -> str:
        """The registered features and the weights, as text: two scorers with the
        same signature built from the same settings rank alike (a reused ranking
        must have been made by an equal scorer)."""
        return self._signature

    @property
    def feature_names(self) -> tuple[str, ...]:
        """Every registered feature, weighted or not, in registration order."""
        return self._names

    @property
    def weights(self) -> dict[str, float]:
        """The positive weights by feature name."""
        return {feature.name: weight for feature, weight in self._weighted}

    def explain(self, candidate: FeedCandidate, viewer: ViewerContext) -> dict[str, float]:
        """Each weighted feature's contribution ``weight * clamp(value)``.

        The contributions sum to :meth:`score`.
        """
        return {
            feature.name: weight * clamp_unit(feature.value(candidate, viewer))
            for feature, weight in self._weighted
        }

    def score_many(self, candidates: Sequence[FeedCandidate], viewer: ViewerContext) -> list[float]:
        """``[score(candidate, viewer) for candidate in candidates]``, exactly (the same
        contributions summed in the same order), feature by feature: a feature that
        offers ``values`` (:class:`BatchScoreFeature`) is asked once for all."""
        if not candidates:
            return []
        columns: list[list[float]] = []
        for (feature, weight), batch in zip(self._weighted, self._batches, strict=True):
            raw = (
                batch(candidates, viewer)
                if batch is not None
                else [feature.value(candidate, viewer) for candidate in candidates]
            )
            # min/max clamp exactly like clamp_unit, NaN included (max(0.0, nan) is 0.0).
            columns.append([weight * min(1.0, max(0.0, value)) for value in raw])
        return [math.fsum(parts) for parts in zip(*columns, strict=True)]

    def score(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        """The candidate's rank score for ``viewer`` (higher ranks first): the
        :data:`math.fsum` of the :meth:`explain` contributions, computed without
        building their mapping (it runs for every candidate of every ranking)."""
        return math.fsum(
            [
                weight * clamp_unit(feature.value(candidate, viewer))
                for feature, weight in self._weighted
            ]
        )


def builtin_features(settings: Settings) -> list[ScoreFeature]:
    """The six built-in features configured from ``settings.feed``."""
    return [
        RecencyDecay.from_settings(settings),
        Affinity(),
        SpeciesRarityBonus(),
        VerificationConfidence(),
        EngagementVelocity.from_settings(settings),
        GeoProximity.from_settings(settings),
    ]


def load_feature_plugin(path: str, settings: Settings) -> ScoreFeature:
    """The score feature named by ``path`` (:class:`PluginLoadError` if it is none)."""
    feature = instantiate_plugin(path, settings)
    if (
        not isinstance(feature, ScoreFeature)
        or not isinstance(feature.name, str)
        or not feature.name
        or not callable(feature.value)
    ):
        msg = f"{path!r} is not a score feature (it needs a 'name' and a 'value' method)"
        raise PluginLoadError(msg)
    return feature


def build_scorer(settings: Settings) -> FeedScorer:
    """The scorer of ``settings``: built-ins plus ``feed.feature_plugins``, ``feed.weights``."""
    features = builtin_features(settings)
    features.extend(load_feature_plugin(path, settings) for path in settings.feed.feature_plugins)
    return FeedScorer(settings.feed.weights, features)
