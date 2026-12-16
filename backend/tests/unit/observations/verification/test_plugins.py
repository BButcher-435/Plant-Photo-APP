"""Loading rules and adapters by import path (Open/Closed extension).

The plugins live in :mod:`tests.unit.observations.verification.plugins`, a
module the application knows nothing about, exactly like a third-party
package would.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.modules.observations.verification.classifier import load_classifier
from app.modules.observations.verification.external import load_external_reference
from app.modules.observations.verification.moderation import (
    build_moderation_pipeline,
    load_moderation_stage,
)
from app.modules.observations.verification.rules import (
    PluginLoadError,
    RuleRegistry,
    UnknownRuleError,
    import_object,
    instantiate_plugin,
    is_import_path,
    load_rule,
)
from tests.unit.observations.verification import plugins
from tests.unit.observations.verification.helpers import (
    RAW_CELL,
    StubRule,
    media_facts,
    rule_context,
    species_brief,
    unused_session,
)

PLUGINS = "tests.unit.observations.verification.plugins"


def _with_verification(settings: Settings, **changes: object) -> Settings:
    return settings.model_copy(
        update={"verification": settings.verification.model_copy(update=changes)}
    )


# --- Import paths ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "module",
        "module:",
        ":Name",
        "pkg..mod:Name",
        "pkg.mod:Na-me",
        "pkg/mod:Name",
        " pkg.mod:Name",
        "pkg.mod:Name:Other",
        "pkg.mod:Name.",
    ],
)
def test_malformed_import_paths_are_refused(path: str) -> None:
    assert not is_import_path(path)
    with pytest.raises(PluginLoadError, match="invalid import path"):
        import_object(path)


def test_import_object_resolves_module_attributes_and_dotted_names() -> None:
    assert import_object(f"{PLUGINS}:SpamRule") is plugins.SpamRule
    assert import_object(f"{PLUGINS}:Namespace.Nested") is plugins.SpamRule
    assert is_import_path("package.module:ClassName")


def test_import_object_reports_missing_modules_and_attributes() -> None:
    with pytest.raises(PluginLoadError, match="cannot import module"):
        import_object("tests.unit.observations.verification.no_such_module:Rule")
    with pytest.raises(PluginLoadError, match="'Missing' not found"):
        import_object(f"{PLUGINS}:Missing")
    with pytest.raises(PluginLoadError, match="'Deeper' not found"):
        import_object(f"{PLUGINS}:Namespace.Deeper")


# --- Instantiation ---------------------------------------------------------------------------


def test_classes_with_from_settings_receive_the_settings(settings: Settings) -> None:
    tuned = _with_verification(settings, auto_verify_threshold=0.66)

    rule = instantiate_plugin(f"{PLUGINS}:ThresholdEchoRule", tuned)

    assert isinstance(rule, plugins.ThresholdEchoRule)
    assert rule.score == 0.66


def test_classes_without_from_settings_are_created_without_arguments(settings: Settings) -> None:
    assert isinstance(instantiate_plugin(f"{PLUGINS}:SpamRule", settings), plugins.SpamRule)


def test_ready_instances_are_used_as_they_are(settings: Settings) -> None:
    assert instantiate_plugin(f"{PLUGINS}:READY_RULE", settings) is plugins.READY_RULE


def test_constructor_failures_name_only_the_exception_class(settings: Settings) -> None:
    with pytest.raises(PluginLoadError, match="TypeError") as needs_arguments:
        instantiate_plugin(f"{PLUGINS}:NeedsArgumentsRule", settings)
    with pytest.raises(PluginLoadError, match="RuntimeError") as failing_factory:
        instantiate_plugin(f"{PLUGINS}:FailingFactoryRule", settings)

    assert isinstance(needs_arguments.value.__cause__, TypeError)
    assert plugins.FACTORY_SECRET not in str(failing_factory.value)
    assert isinstance(failing_factory.value.__cause__, RuntimeError)


# --- Rules -----------------------------------------------------------------------------------


async def test_a_rule_plugin_is_loaded_validated_and_evaluated(settings: Settings) -> None:
    rule = load_rule(f"{PLUGINS}:ThresholdEchoRule", settings)
    ctx = rule_context(settings.verification, attempt=3)

    result = await rule.evaluate(ctx, unused_session())

    assert rule.name == "threshold_echo"
    assert result.score == settings.verification.auto_verify_threshold
    assert result.details == {"attempt": 3}


@pytest.mark.parametrize(
    ("attribute", "problem"),
    [
        ("SyncEvaluateRule", "async def evaluate"),
        ("AggregateStepRule", "reserved"),
        ("NOT_A_COMPONENT", "name"),
    ],
)
def test_invalid_rule_plugins_are_refused_at_load_time(
    settings: Settings, attribute: str, problem: str
) -> None:
    with pytest.raises(PluginLoadError, match=problem) as caught:
        load_rule(f"{PLUGINS}:{attribute}", settings)

    assert f"{PLUGINS}:{attribute}" in str(caught.value)


def test_registry_registers_plugins_by_import_path_in_position(settings: Settings) -> None:
    registry = RuleRegistry(
        [StubRule("content_moderation"), StubRule("duplicate_check"), StubRule("habitat_match")]
    )

    spam = registry.register_plugin(f"{PLUGINS}:SpamRule", settings, after="content_moderation")
    echo = registry.register_plugin(f"{PLUGINS}:ThresholdEchoRule", settings)

    assert registry.names() == (
        "content_moderation",
        "spam_filter",
        "duplicate_check",
        "habitat_match",
        "threshold_echo",
    )
    assert registry.get("spam_filter") is spam
    assert registry.get("threshold_echo") is echo


def test_registering_a_plugin_after_an_unknown_rule_fails(settings: Settings) -> None:
    registry = RuleRegistry([StubRule("content_moderation")])

    with pytest.raises(UnknownRuleError):
        registry.register_plugin(f"{PLUGINS}:SpamRule", settings, after="no_such_rule")

    assert registry.names() == ("content_moderation",)


# --- Adapters --------------------------------------------------------------------------------


async def test_a_classifier_plugin_is_loaded_from_the_settings(settings: Settings) -> None:
    configured = _with_verification(
        settings, classifier=f"{PLUGINS}:LabelClassifier", min_prediction_confidence=0.42
    )

    classifier = load_classifier(configured)
    predictions = await classifier.predict(
        media_facts(), category_code="flower", suggested_species_id=None, top_k=3
    )

    assert classifier.name == "label_model"
    assert [(p.species_id, p.scientific_name, p.confidence) for p in predictions] == [
        (None, "Anemone coronaria", 0.42)
    ]


async def test_a_moderation_stage_plugin_runs_in_the_configured_order(settings: Settings) -> None:
    configured = _with_verification(
        settings, moderation_stages=["integrity", f"{PLUGINS}:SharpnessStage", "quality"]
    )

    pipeline = build_moderation_pipeline(configured)
    result = await pipeline.check(media_facts())

    assert pipeline.stage_names == ("integrity", "sharpness", "quality")
    assert result.passed
    assert [report.stage for report in result.reports] == ["integrity", "sharpness", "quality"]
    assert result.reports[1].version == "0.3"


async def test_an_external_reference_plugin_is_loaded_from_the_settings(
    settings: Settings,
) -> None:
    configured = _with_verification(settings, external_reference=f"{PLUGINS}:AtlasReference")

    source = load_external_reference(configured)
    result = await source.lookup(species_brief(), cell=RAW_CELL)

    assert source.name == "atlas"
    assert (result.matched, result.score, result.source) == (True, 0.9, "atlas")


@pytest.mark.parametrize("attribute", ["SpamRule", "NOT_A_COMPONENT", "SharpnessStage"])
def test_adapter_plugins_of_the_wrong_kind_are_refused(settings: Settings, attribute: str) -> None:
    path = f"{PLUGINS}:{attribute}"

    with pytest.raises(PluginLoadError, match="not a valid species classifier"):
        load_classifier(_with_verification(settings, classifier=path))
    with pytest.raises(PluginLoadError, match="not a valid external reference"):
        load_external_reference(_with_verification(settings, external_reference=path))
    if attribute != "SharpnessStage":
        with pytest.raises(PluginLoadError, match="not a valid moderation stage"):
            load_moderation_stage(path, settings)
