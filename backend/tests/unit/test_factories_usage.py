"""Shared test factories carry no dead code: every public helper is used by a test."""

from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
FACTORIES = TESTS / "factories"


def _public_helpers(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        and not node.name.startswith("_")
    ]


def test_every_public_factory_helper_is_used() -> None:
    sources = {path: path.read_text(encoding="utf-8") for path in TESTS.rglob("*.py")}
    unused = []
    for path in sorted(FACTORIES.glob("*.py")):
        for name in _public_helpers(path):
            pattern = re.compile(rf"\b{re.escape(name)}\b")
            # The definition itself is one occurrence; a use is any other.
            if sum(len(pattern.findall(source)) for source in sources.values()) < 2:
                unused.append(f"{path.relative_to(TESTS)}::{name}")

    assert unused == []
