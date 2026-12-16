"""Module boundaries of the verification interfaces.

The rules, moderation stages and adapters must not depend on the media
module's internals (the pipeline converts its processing result into
``MediaFacts``), nor on another module's models.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import app
from app.modules.observations import verification

PACKAGE_DIR = Path(verification.__file__).parent
BACKEND_DIR = Path(app.__file__).parent.parent
OWN_MODULES = ("__init__", "rules", "moderation", "classifier", "external")


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.add(node.module)
    return names


@pytest.mark.parametrize("module", OWN_MODULES)
def test_no_import_of_the_media_module_or_foreign_models(module: str) -> None:
    imported = _imported_modules(PACKAGE_DIR / f"{module}.py")

    assert not {name for name in imported if name.startswith("app.modules.media")}
    foreign_models = {
        name
        for name in imported
        if name.startswith("app.modules.")
        and name.endswith(".models")
        and not name.startswith("app.modules.observations.")
    }
    assert not foreign_models


def _media_modules_loaded_by(*imports: str) -> list[str]:
    """The ``app.modules.media`` modules a fresh interpreter has after ``imports``."""
    probe = "\n".join(
        [
            "import sys",
            *(f"import {name}" for name in imports),
            "media = 'app.modules.media'",
            "loaded = sorted(m for m in sys.modules if m == media or m.startswith(media + '.'))",
            "print(','.join(loaded))",
        ]
    )
    completed = subprocess.run(  # noqa: S603 - fixed interpreter and code
        [sys.executable, "-c", probe],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    output = completed.stdout.strip()
    return output.split(",") if output else []


def test_importing_the_package_loads_nothing_of_the_media_module() -> None:
    loaded = _media_modules_loaded_by(
        "app.modules.observations.verification.rules", "app.modules.observations.verification"
    )

    assert loaded == []


def test_the_import_probe_detects_media_imports() -> None:
    assert "app.modules.media.enums" in _media_modules_loaded_by("app.modules.media.enums")
