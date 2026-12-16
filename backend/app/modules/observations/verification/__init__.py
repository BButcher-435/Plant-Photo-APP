"""Hybrid verification of observations: interfaces and adapters.

* :mod:`.rules` - the rule protocol and its inputs/outputs
  (:class:`VerificationRule`, :class:`RuleContext`, :class:`MediaFacts`,
  :class:`RuleResult`, :class:`OnError`), the ordered :class:`RuleRegistry`
  (Open/Closed: new rules are registered, the pipeline is never edited),
  :class:`RuleUnavailableError` for transient outages, and plugin loading by
  import path.
* :mod:`.moderation` - :class:`ContentModerationPipeline` and its stages
  (built in: ``integrity``, ``quality``).
* :mod:`.classifier` - the visual recognition adapter
  (:class:`SpeciesClassifier`, :class:`MockClassifier`).
* :mod:`.external` - external taxonomic references
  (:class:`ExternalReferenceSource`: mock, GBIF, disabled).

The built-in rules and the pipeline that runs them live next to these
modules and build on them. Nothing in this package imports the media module:
the pipeline converts the media processing result into :class:`MediaFacts`.
"""

from app.modules.observations.verification.classifier import (
    ClassifierUnavailableError,
    MockClassifier,
    SpeciesClassifier,
    load_classifier,
)
from app.modules.observations.verification.external import (
    DisabledExternalReference,
    ExternalReferenceResult,
    ExternalReferenceSource,
    ExternalReferenceUnavailableError,
    GbifExternalReference,
    MockExternalReference,
    load_external_reference,
)
from app.modules.observations.verification.moderation import (
    ContentModerationPipeline,
    IntegrityStage,
    ModerationResult,
    ModerationStage,
    QualityStage,
    StageVerdict,
    build_moderation_pipeline,
    load_moderation_stages,
)
from app.modules.observations.verification.rules import (
    MediaFacts,
    OnError,
    PluginLoadError,
    Prediction,
    RuleContext,
    RuleRegistry,
    RuleResult,
    RuleUnavailableError,
    VerificationRule,
    error_text,
)

__all__ = [
    "ClassifierUnavailableError",
    "ContentModerationPipeline",
    "DisabledExternalReference",
    "ExternalReferenceResult",
    "ExternalReferenceSource",
    "ExternalReferenceUnavailableError",
    "GbifExternalReference",
    "IntegrityStage",
    "MediaFacts",
    "MockClassifier",
    "MockExternalReference",
    "ModerationResult",
    "ModerationStage",
    "OnError",
    "PluginLoadError",
    "Prediction",
    "QualityStage",
    "RuleContext",
    "RuleRegistry",
    "RuleResult",
    "RuleUnavailableError",
    "SpeciesClassifier",
    "StageVerdict",
    "VerificationRule",
    "build_moderation_pipeline",
    "error_text",
    "load_classifier",
    "load_external_reference",
    "load_moderation_stages",
]
