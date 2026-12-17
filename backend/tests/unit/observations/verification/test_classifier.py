"""The species classifier protocol, the deterministic mock and the loader."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.config import Settings
from app.modules.observations.verification import classifier as classifier_module
from app.modules.observations.verification import rules
from app.modules.observations.verification.classifier import (
    ClassifierUnavailableError,
    MockClassifier,
    SpeciesClassifier,
    load_classifier,
    validate_classifier,
)
from app.modules.observations.verification.rules import (
    InvalidComponentError,
    PluginLoadError,
    RuleUnavailableError,
    error_text,
)
from tests.unit.observations.verification.helpers import media_facts


def _with_classifier(settings: Settings, spec: str, **changes: object) -> Settings:
    return settings.model_copy(
        update={
            "verification": settings.verification.model_copy(update={"classifier": spec, **changes})
        }
    )


async def test_mock_echoes_the_suggested_species() -> None:
    suggested = uuid.uuid4()

    predictions = await MockClassifier(confidence=0.9).predict(
        media_facts(), category_code="flower", suggested_species_id=suggested, top_k=5
    )

    assert len(predictions) == 1
    assert predictions[0].species_id == suggested
    assert predictions[0].scientific_name is None
    assert predictions[0].confidence == 0.9


async def test_mock_predicts_nothing_without_a_suggestion() -> None:
    predictions = await MockClassifier(confidence=0.9).predict(
        media_facts(), category_code=None, suggested_species_id=None, top_k=3
    )

    assert predictions == []


async def test_mock_is_deterministic() -> None:
    mock = MockClassifier(confidence=0.75)
    suggested = uuid.uuid4()

    first = await mock.predict(
        media_facts(), category_code="flower", suggested_species_id=suggested, top_k=1
    )
    second = await mock.predict(
        media_facts(), category_code="tree", suggested_species_id=suggested, top_k=1
    )

    assert first == second


@pytest.mark.parametrize("top_k", [0, -1, True, 1.5])
async def test_top_k_must_be_positive(top_k: Any) -> None:
    with pytest.raises(ValueError, match="top_k"):
        await MockClassifier(confidence=0.9).predict(
            media_facts(), category_code=None, suggested_species_id=uuid.uuid4(), top_k=top_k
        )


@pytest.mark.parametrize("confidence", [-0.1, 1.1, float("nan"), True])
def test_mock_confidence_must_be_within_the_unit_interval(confidence: Any) -> None:
    with pytest.raises(ValueError, match="confidence"):
        MockClassifier(confidence=confidence)


def test_mock_satisfies_the_protocol() -> None:
    mock = MockClassifier(confidence=0.5)

    assert validate_classifier(mock) is mock
    assert isinstance(mock, SpeciesClassifier)
    assert (mock.name, mock.version) == ("mock", "1")


def test_validate_classifier_refuses_objects_without_async_predict() -> None:
    class SyncClassifier:
        name = "sync_model"
        version = "1"

        def predict(self, *args: Any, **kwargs: Any) -> list[Any]:
            return []

    with pytest.raises(InvalidComponentError, match="async def predict"):
        validate_classifier(SyncClassifier())


def test_load_classifier_defaults_to_the_mock_with_the_configured_confidence(
    settings: Settings,
) -> None:
    loaded = load_classifier(_with_classifier(settings, "mock", mock_classifier_confidence=0.66))

    assert isinstance(loaded, MockClassifier)
    assert loaded.confidence == 0.66
    assert isinstance(load_classifier(settings), MockClassifier)


@pytest.mark.parametrize("spec", ["Mock", "torch", "", "mock ", "app.missing"])
def test_load_classifier_refuses_unknown_names(settings: Settings, spec: str) -> None:
    with pytest.raises(PluginLoadError, match=r"unknown verification\.classifier"):
        load_classifier(_with_classifier(settings, spec))


def test_load_classifier_reports_import_failures(settings: Settings) -> None:
    with pytest.raises(PluginLoadError, match="cannot import module"):
        load_classifier(_with_classifier(settings, "circuif_models.no_such_module:Model"))


def test_classifier_outages_are_rule_outages() -> None:
    error = ClassifierUnavailableError("model server unreachable")

    assert isinstance(error, RuleUnavailableError)
    assert error_text(error) == "ClassifierUnavailableError: model server unreachable"


def test_prediction_is_shared_with_the_rules_module() -> None:
    assert classifier_module.Prediction is rules.Prediction
