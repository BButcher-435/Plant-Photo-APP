"""Loading of operator-configured plugins named by import path.

Extension points name their plugins in the settings as ``package.module:Name``
(``Name`` may be a dotted path inside the module): verification adapters,
moderation stages and rules (``VerificationSettings``), feed score features
(``FeedSettings.feature_plugins``) and badge rules
(``BadgeSettings.rule_plugins``). :func:`import_object` resolves such a path
and :func:`instantiate_plugin` creates the plugin: a class is instantiated
with ``Name.from_settings(settings)`` when it defines that class method (it
gets the full :class:`~app.core.config.Settings`) or ``Name()`` otherwise;
any other object (a module-level instance) is used as it is. Every failure is
a :class:`PluginLoadError`, so a misconfigured process fails at start-up.

Import paths come from the operator's configuration, never from requests.
Error messages name the path and the exception class only (a constructor's
own message may quote configuration values).
"""

from __future__ import annotations

import importlib
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.config import Settings

__all__ = ["PluginLoadError", "import_object", "instantiate_plugin", "is_import_path"]

# ``package.module:Name`` (the attribute may be a dotted path inside the module).
_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_IMPORT_PATH = re.compile(rf"{_IDENTIFIER}(?:\.{_IDENTIFIER})*:{_IDENTIFIER}(?:\.{_IDENTIFIER})*")


class PluginLoadError(ValueError):
    """An adapter, stage, rule or feature named in the configuration cannot be loaded."""


def is_import_path(value: str) -> bool:
    """True if ``value`` has the form ``package.module:Name``."""
    return bool(_IMPORT_PATH.fullmatch(value))


def import_object(path: str) -> object:
    """Import ``package.module:Name`` (``Name`` may be dotted) and return the object.

    Raises :class:`PluginLoadError` for a malformed path, a module that
    cannot be imported or a missing attribute.
    """
    if not is_import_path(path):
        msg = f"invalid import path {path!r}: expected 'package.module:Name'"
        raise PluginLoadError(msg)
    module_name, _, qualified_name = path.partition(":")
    try:
        target: object = importlib.import_module(module_name)
    except ImportError as exc:
        msg = f"cannot import module {module_name!r} of {path!r}"
        raise PluginLoadError(msg) from exc
    for attribute in qualified_name.split("."):
        try:
            target = getattr(target, attribute)
        except AttributeError:
            msg = f"{path!r} does not exist: {attribute!r} not found"
            raise PluginLoadError(msg) from None
    return target


def instantiate_plugin(path: str, settings: Settings) -> object:
    """Load the object named by ``path`` and create the plugin instance.

    A class is instantiated with ``cls.from_settings(settings)`` when it
    defines that method, else with ``cls()``; any other object is returned
    as it is (a ready instance). A failing constructor raises
    :class:`PluginLoadError` naming only the exception class (its text may
    quote configuration values).
    """
    target = import_object(path)
    if not isinstance(target, type):
        return target
    factory = getattr(target, "from_settings", None)
    try:
        if callable(factory):
            return factory(settings)
        return target()
    except Exception as exc:
        msg = f"cannot create {path!r}: {type(exc).__name__}"
        raise PluginLoadError(msg) from exc
