"""Species classifiers: the visual recognition adapter (Adapter pattern).

:class:`SpeciesClassifier` is what the ``visual_recognition`` rule calls:
``await classifier.predict(media, category_code=..., suggested_species_id=...,
top_k=...)`` returns up to ``top_k`` :class:`Prediction` objects, best first.

``verification.classifier`` selects the implementation:

* ``mock`` (:class:`MockClassifier`): deterministic; returns the species the
  user suggested with ``verification.mock_classifier_confidence``, nothing
  without a suggestion. There is no trained model yet; workers warn about
  the mock in staging/production and the pipeline does not auto-verify on it
  there.
* ``package.module:ClassName``: a real model adapter (for example a PyTorch
  model from the ``ml`` extra), created with ``ClassName.from_settings(settings)``
  or ``ClassName()`` and validated against :class:`SpeciesClassifier` at
  load time.

A classifier whose backend is temporarily unreachable (model server down,
GPU out of memory) raises :class:`ClassifierUnavailableError` with a fixed
message: the observation stays pending and is retried (FOG-4).
"""

from __future__ import annotations

import uuid
from typing import Final, Protocol, cast, runtime_checkable

from app.core.config import Settings
from app.modules.observations.verification.rules import (
    InvalidComponentError,
    MediaFacts,
    PluginLoadError,
    Prediction,
    RuleUnavailableError,
    instantiate_plugin,
    is_import_path,
    is_unit_interval,
    require_coroutine_method,
    validate_identity,
)

__all__ = [
    "MOCK_CLASSIFIER",
    "ClassifierUnavailableError",
    "MockClassifier",
    "Prediction",
    "SpeciesClassifier",
    "load_classifier",
    "validate_classifier",
]

MOCK_CLASSIFIER: Final = "mock"


class ClassifierUnavailableError(RuleUnavailableError):
    """The classifier backend is temporarily unavailable; retry later."""


@runtime_checkable
class SpeciesClassifier(Protocol):
    """Predicts species from a photo (see the module docstring).

    ``predict`` returns at most ``top_k`` predictions ordered by descending
    confidence; an empty list means "no idea". ``category_code`` (the user's
    category, may be ``None``) and ``suggested_species_id`` are hints a model
    may use to narrow its label space.
    """

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]: ...


def _require_top_k(top_k: int) -> None:
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        msg = "top_k must be a positive integer"
        raise ValueError(msg)


class MockClassifier:
    """Deterministic stand-in: echoes the user's suggestion.

    Returns ``[Prediction(suggested_species_id, None, confidence)]`` when a
    species was suggested and ``[]`` otherwise; the photo is not looked at.
    The pipeline resolves the species from the id.
    """

    name = MOCK_CLASSIFIER
    version = "1"

    def __init__(self, *, confidence: float) -> None:
        if not is_unit_interval(confidence):
            msg = "confidence must be a finite number within [0, 1]"
            raise ValueError(msg)
        self.confidence = float(confidence)

    @classmethod
    def from_settings(cls, settings: Settings) -> MockClassifier:
        return cls(confidence=settings.verification.mock_classifier_confidence)

    async def predict(
        self,
        media: MediaFacts,
        *,
        category_code: str | None,
        suggested_species_id: uuid.UUID | None,
        top_k: int,
    ) -> list[Prediction]:
        _require_top_k(top_k)
        if suggested_species_id is None:
            return []
        return [Prediction(suggested_species_id, None, self.confidence)]


def validate_classifier(classifier: object) -> SpeciesClassifier:
    """Return ``classifier`` if it satisfies :class:`SpeciesClassifier`, else raise
    :class:`~app.modules.observations.verification.rules.InvalidComponentError`."""
    validate_identity(classifier, kind="classifier")
    require_coroutine_method(classifier, "predict", kind="classifier")
    return cast(SpeciesClassifier, classifier)


def load_classifier(settings: Settings) -> SpeciesClassifier:
    """The classifier selected by ``verification.classifier``.

    ``"mock"`` or ``package.module:ClassName``; anything else, an import
    failure or an object that does not satisfy :class:`SpeciesClassifier`
    raises :class:`~app.modules.observations.verification.rules.PluginLoadError`.
    Workers call it once per process at start-up.
    """
    spec = settings.verification.classifier
    if spec == MOCK_CLASSIFIER:
        return MockClassifier.from_settings(settings)
    if not is_import_path(spec):
        msg = (
            f"unknown verification.classifier {spec!r}: "
            f"expected {MOCK_CLASSIFIER!r} or 'package.module:ClassName'"
        )
        raise PluginLoadError(msg)
    classifier = instantiate_plugin(spec, settings)
    try:
        return validate_classifier(classifier)
    except InvalidComponentError as exc:
        msg = f"{spec!r} is not a valid species classifier: {exc}"
        raise PluginLoadError(msg) from exc
