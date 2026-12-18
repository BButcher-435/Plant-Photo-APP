"""``.env.example`` documents every setting, and no stale name (decision D68).

Every leaf of :class:`app.core.config.Settings` (nested sections become
``CIRCUIF_<SECTION>__<FIELD>``, the fields of a rate-limit rule
``CIRCUIF_<SECTION>__<RULE>__LIMIT`` / ``__WINDOW_SECONDS``) has an assignment
line in ``.env.example`` (commented out when it shows the default), under a
comment that explains it. Every ``CIRCUIF_*`` name assigned in ``.env.example``
or listed in ``x-backend-env`` of ``docker-compose.yml`` is a real setting
(``CIRCUIF_TEST_*`` belongs to the test suite and is excepted). The backend
containers read ``.env`` through ``env_file`` (optional), so documented
settings reach them without being listed in compose.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_EXAMPLE = REPO_ROOT / ".env.example"
COMPOSE = REPO_ROOT / "docker-compose.yml"

ENV_PREFIX = "CIRCUIF_"
TEST_PREFIX = "CIRCUIF_TEST_"
# ``CIRCUIF_X=value`` or ``# CIRCUIF_X=value``: an assignment, active or showing the default.
_ASSIGNMENT = re.compile(r"^(?:# )?(CIRCUIF_[A-Z0-9_]+)=(.*)$")
_COMPOSE_KEY = re.compile(r"^\s+(CIRCUIF_[A-Z0-9_]+):")


def leaf_settings(model: type[BaseModel], prefix: str = ENV_PREFIX) -> set[str]:
    """The environment names of every leaf setting of ``model``."""
    names: set[str] = set()
    for name, field in model.model_fields.items():
        env_name = f"{prefix}{name.upper()}"
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            names |= leaf_settings(annotation, f"{env_name}__")
        else:
            names.add(env_name)
    return names


def _require(path: Path) -> list[str]:
    if not path.is_file():
        pytest.skip(f"{path.name} is not part of this checkout (container run)")
    return path.read_text(encoding="utf-8").splitlines()


def _documented(lines: list[str]) -> dict[str, int]:
    """Assigned names of ``.env.example`` with the index of their first line."""
    names: dict[str, int] = {}
    for index, line in enumerate(lines):
        match = _ASSIGNMENT.match(line)
        if match and not match.group(1).startswith(TEST_PREFIX):
            names.setdefault(match.group(1), index)
    return names


def _compose_backend_env(lines: list[str]) -> set[str]:
    start = next(index for index, line in enumerate(lines) if line.startswith("x-backend-env:"))
    names: set[str] = set()
    for line in lines[start + 1 :]:
        if line and not line[0].isspace():
            break
        match = _COMPOSE_KEY.match(line)
        if match:
            names.add(match.group(1))
    return names


def test_leaf_settings_walk_nested_sections_and_rate_limit_rules() -> None:
    leaves = leaf_settings(Settings)

    assert "CIRCUIF_ENVIRONMENT" in leaves
    assert "CIRCUIF_DATABASE__URL" in leaves
    assert "CIRCUIF_SOCIAL__POST_LIMIT__LIMIT" in leaves
    assert "CIRCUIF_SOCIAL__POST_LIMIT__WINDOW_SECONDS" in leaves
    assert "CIRCUIF_SOCIAL__POST_LIMIT" not in leaves
    assert "CIRCUIF_MODERATION__MAX_LINKS" in leaves


def test_every_setting_is_documented_in_env_example() -> None:
    documented = _documented(_require(ENV_EXAMPLE))

    missing = sorted(leaf_settings(Settings) - documented.keys())

    assert missing == [], f".env.example lacks: {missing}"


def test_env_example_names_no_stale_setting() -> None:
    documented = _documented(_require(ENV_EXAMPLE))

    stale = sorted(documented.keys() - leaf_settings(Settings))

    assert stale == [], f".env.example names unknown settings: {stale}"


def test_every_documented_setting_has_a_comment_above_its_block() -> None:
    lines = _require(ENV_EXAMPLE)
    uncommented = []
    for name, index in _documented(lines).items():
        above = index - 1
        while above >= 0 and _ASSIGNMENT.match(lines[above]):
            above -= 1
        if above < 0 or not lines[above].startswith("#") or lines[above].strip() == "#":
            uncommented.append(name)

    assert uncommented == [], f"no explaining comment above: {sorted(uncommented)}"


def test_compose_backend_env_names_only_real_settings() -> None:
    names = _compose_backend_env(_require(COMPOSE))

    stale = sorted(
        name for name in names - leaf_settings(Settings) if not name.startswith(TEST_PREFIX)
    )

    assert names, "x-backend-env lists no CIRCUIF_* variable"
    assert stale == [], f"x-backend-env names unknown settings: {stale}"


def test_compose_backend_containers_read_the_optional_env_file() -> None:
    text = "\n".join(_require(COMPOSE))
    anchor = text.index("x-backend: &backend")
    backend = text[anchor : text.index("\nservices:", anchor)]

    assert re.search(r"env_file:\s*\n\s+- path: \.env\n\s+required: false", backend), backend
