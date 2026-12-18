"""Score feature plugins loaded by path in the scorer tests (``feed.feature_plugins``)."""

from __future__ import annotations

from typing import ClassVar

from app.core.config import Settings
from app.modules.feed.scorer import FeedCandidate, ViewerContext


class ConstantFeature:
    """Always the same value (0.4 unless built with another)."""

    name: ClassVar[str] = "constant"

    def __init__(self, constant: float = 0.4) -> None:
        self.constant = constant

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        return self.constant


class SettingsEchoFeature:
    """Configured from the settings: ``from_settings`` receives the full Settings."""

    name: ClassVar[str] = "half_life_echo"

    def __init__(self, half_life_hours: float) -> None:
        self.half_life_hours = half_life_hours

    @classmethod
    def from_settings(cls, settings: Settings) -> SettingsEchoFeature:
        return cls(settings.feed.recency_half_life_hours)

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        return self.half_life_hours / 100


class OutOfRangeFeature:
    """Returns values outside [0, 1] (the scorer clamps them)."""

    name: ClassVar[str] = "out_of_range"
    result: ClassVar[float] = 7.5

    def value(self, candidate: FeedCandidate, viewer: ViewerContext) -> float:
        return self.result


class NotAFeature:
    """Has no ``value`` method."""

    name: ClassVar[str] = "broken"


# A ready instance (not a class) is used as it is.
READY_INSTANCE = ConstantFeature(0.9)
