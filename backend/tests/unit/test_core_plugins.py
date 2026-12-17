"""The shared plugin loader (``app.core.plugins``) and its re-export from the verification rules."""

from __future__ import annotations

import pytest

from app.core import plugins
from app.core.config import Settings
from app.modules.observations.verification import rules
from tests.unit.observations.verification import plugins as fixture_plugins

FIXTURES = "tests.unit.observations.verification.plugins"


def test_verification_rules_re_export_the_core_loader() -> None:
    assert rules.PluginLoadError is plugins.PluginLoadError
    assert rules.import_object is plugins.import_object
    assert rules.instantiate_plugin is plugins.instantiate_plugin
    assert rules.is_import_path is plugins.is_import_path
    assert {"PluginLoadError", "import_object", "instantiate_plugin", "is_import_path"} <= set(
        rules.__all__
    )
    assert set(plugins.__all__) == {
        "PluginLoadError",
        "import_object",
        "instantiate_plugin",
        "is_import_path",
    }


def test_every_name_in_the_rules_export_list_exists() -> None:
    missing = [name for name in rules.__all__ if not hasattr(rules, name)]

    assert missing == []


@pytest.mark.parametrize(
    ("path", "valid"),
    [
        ("package.module:Name", True),
        ("pkg:Outer.Inner", True),
        ("_private.mod:_Name", True),
        ("module", False),
        ("module:", False),
        (":Name", False),
        ("pkg..mod:Name", False),
        ("pkg.mod:Na-me", False),
        ("pkg.mod:Name:Other", False),
        (" pkg.mod:Name", False),
    ],
)
def test_import_path_syntax(path: str, valid: bool) -> None:
    assert plugins.is_import_path(path) is valid


def test_import_object_resolves_attributes_and_reports_failures() -> None:
    assert plugins.import_object(f"{FIXTURES}:SpamRule") is fixture_plugins.SpamRule
    assert plugins.import_object(f"{FIXTURES}:Namespace.Nested") is fixture_plugins.SpamRule
    with pytest.raises(plugins.PluginLoadError, match="invalid import path"):
        plugins.import_object("not a path")
    with pytest.raises(plugins.PluginLoadError, match="cannot import module"):
        plugins.import_object("tests.unit.no_such_module:Thing")
    with pytest.raises(plugins.PluginLoadError, match="'Missing' not found"):
        plugins.import_object(f"{FIXTURES}:Missing")


def test_instantiate_plugin_uses_from_settings_a_plain_constructor_or_the_object(
    settings: Settings,
) -> None:
    from_settings = plugins.instantiate_plugin(f"{FIXTURES}:ThresholdEchoRule", settings)
    plain = plugins.instantiate_plugin(f"{FIXTURES}:SpamRule", settings)
    ready = plugins.instantiate_plugin(f"{FIXTURES}:READY_RULE", settings)

    assert isinstance(from_settings, fixture_plugins.ThresholdEchoRule)
    assert isinstance(plain, fixture_plugins.SpamRule)
    assert ready is fixture_plugins.READY_RULE


def test_failing_constructors_name_only_the_exception_class(settings: Settings) -> None:
    with pytest.raises(plugins.PluginLoadError, match="TypeError") as needs_arguments:
        plugins.instantiate_plugin(f"{FIXTURES}:NeedsArgumentsRule", settings)
    with pytest.raises(plugins.PluginLoadError, match="RuntimeError") as failing_factory:
        plugins.instantiate_plugin(f"{FIXTURES}:FailingFactoryRule", settings)

    assert isinstance(needs_arguments.value.__cause__, TypeError)
    assert isinstance(failing_factory.value.__cause__, RuntimeError)
    expected = f"cannot create '{FIXTURES}:FailingFactoryRule': RuntimeError"
    assert str(failing_factory.value) == expected
