"""What users may know about the verification pipeline (help page facts; decision D53).

The help endpoint ``GET /help/verification-rules`` explains how an observation
is verified. Its facts come from here: the built-in rule classes in registry
order (:data:`BUILTIN_RULE_TYPES`, their class attributes ``name``,
``version``, ``step`` and ``on_error``), the scoring weights and the public
thresholds of ``settings.verification``, and the location generalisation
resolutions of ``settings.geo``. Nothing is instantiated: no classifier, no
external source, no moderation stage, so describing the pipeline never loads a
model or opens a connection.

Never described: duplicate detection thresholds, moderation parameters,
adapter names and external endpoints (they would help to evade the checks).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from app.modules.observations.enums import VerificationStep
from app.modules.observations.verification.builtin_rules import (
    ContentModerationRule,
    DuplicateCheckRule,
    ExternalReferenceRule,
    HabitatMatchRule,
    LocationConsistencyRule,
    VisualRecognitionRule,
)
from app.modules.observations.verification.rules import OnError

if TYPE_CHECKING:
    from app.core.config import Settings

__all__ = ["BUILTIN_RULE_TYPES", "PipelineDescription", "RuleDescription", "describe_pipeline"]

# The built-in rule classes in the order build_rule_registry registers them.
BUILTIN_RULE_TYPES: Final = (
    ContentModerationRule,
    DuplicateCheckRule,
    VisualRecognitionRule,
    HabitatMatchRule,
    LocationConsistencyRule,
    ExternalReferenceRule,
)


@dataclass(frozen=True, slots=True)
class RuleDescription:
    """One rule: identity, pipeline step, error policy and score weight (``None``: a gate)."""

    name: str
    version: str
    step: VerificationStep
    on_error: OnError
    weight: float | None


@dataclass(frozen=True, slots=True)
class PipelineDescription:
    """The rules in order and the thresholds users may know."""

    rules: tuple[RuleDescription, ...]
    auto_verify_threshold: float
    min_prediction_confidence: float
    habitat_max_distance_km: float
    sensitive_cell_resolution: int
    generalized_cell_resolution: int


def describe_pipeline(settings: Settings) -> PipelineDescription:
    """The built-in pipeline as configured by ``settings`` (class attributes only)."""
    weights = settings.verification.weights
    return PipelineDescription(
        rules=tuple(
            RuleDescription(
                name=rule.name,
                version=rule.version,
                step=rule.step,
                on_error=rule.on_error,
                weight=weights.get(rule.name),
            )
            for rule in BUILTIN_RULE_TYPES
        ),
        auto_verify_threshold=settings.verification.auto_verify_threshold,
        min_prediction_confidence=settings.verification.min_prediction_confidence,
        habitat_max_distance_km=settings.verification.habitat_max_distance_km,
        sensitive_cell_resolution=settings.geo.sensitive_h3_resolution,
        generalized_cell_resolution=settings.geo.generalized_h3_resolution,
    )
