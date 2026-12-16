"""A third-party style plugin module, loaded by import path in the plugin tests.

It defines components the way an outside package would: classes created
from the settings, classes created without arguments, ready instances, and
objects that must be refused.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.observations.enums import StepOutcome, VerificationStep
from app.modules.observations.verification.external import ExternalReferenceResult
from app.modules.observations.verification.moderation import StageVerdict
from app.modules.observations.verification.rules import (
    MediaFacts,
    OnError,
    Prediction,
    RuleContext,
    RuleResult,
)
from app.modules.species.service import SpeciesBrief

FACTORY_SECRET = "plugin-factory-secret-value"


class ThresholdEchoRule:
    """Created with ``from_settings``: scores with the configured auto-verify threshold."""

    name = "threshold_echo"
    version = "2.1"
    step = VerificationStep.EXTERNAL_REFERENCE
    on_error = OnError.SKIP

    def __init__(self, score: float) -> None:
        self.score = score

    @classmethod
    def from_settings(cls, settings: Settings) -> ThresholdEchoRule:
        return cls(score=settings.verification.auto_verify_threshold)

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        return RuleResult(
            outcome=StepOutcome.PASSED,
            score=self.score,
            explanation="echoes the auto-verify threshold",
            details={"attempt": ctx.attempt},
        )


class SpamRule:
    """Created without arguments."""

    name = "spam_filter"
    version = "1"
    step = VerificationStep.CONTENT_MODERATION
    on_error = OnError.RETRY

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        return RuleResult(outcome=StepOutcome.PASSED, score=None, explanation="no spam")


READY_RULE = SpamRule()


class Namespace:
    """Holds a rule class one attribute deep (dotted import path)."""

    Nested = SpamRule


class SyncEvaluateRule:
    name = "sync_rule"
    version = "1"
    step = VerificationStep.HABITAT_MATCH
    on_error = OnError.RETRY

    def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        return RuleResult(outcome=StepOutcome.PASSED, score=1.0, explanation="synchronous")


class AggregateStepRule(SpamRule):
    name = "sneaky_aggregate"
    step = VerificationStep.AGGREGATE


class NeedsArgumentsRule(SpamRule):
    name = "needs_arguments"

    def __init__(self, required: str) -> None:
        self.required = required


class FailingFactoryRule(SpamRule):
    name = "failing_factory"

    @classmethod
    def from_settings(cls, settings: Settings) -> FailingFactoryRule:
        msg = f"cannot connect with {FACTORY_SECRET}"
        raise RuntimeError(msg)


NOT_A_COMPONENT = 42


class SharpnessStage:
    """A moderation stage plugin."""

    name = "sharpness"
    version = "0.3"

    async def check(self, media: MediaFacts) -> StageVerdict:
        return StageVerdict.ok("sharp enough", {"width": media.width})


class LabelClassifier:
    """A classifier plugin returning a name-only prediction (resolved by the pipeline)."""

    name = "label_model"
    version = "2026.12"

    def __init__(self, confidence: float) -> None:
        self.confidence = confidence

    @classmethod
    def from_settings(cls, settings: Settings) -> LabelClassifier:
        return cls(confidence=settings.verification.min_prediction_confidence)

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]:
        return [Prediction(None, "Anemone coronaria", self.confidence)][:top_k]


class AtlasReference:
    """An external reference plugin."""

    name = "atlas"
    version = "1"

    async def lookup(self, species: SpeciesBrief, *, cell: int) -> ExternalReferenceResult:
        return ExternalReferenceResult(
            matched=True, score=0.9, source=self.name, details={"atlas": "regional"}
        )
