"""The default badge catalogue and its frozen copy in revision 0004."""

# Turkish badge names: the dotless i is a letter, not a confusable character.
# ruff: noqa: RUF001

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.modules.badges.catalogue import (
    DEFAULT_BADGE_CODES,
    DEFAULT_BADGES,
    RULE_CONTEST_WINNER,
    RULE_ENDEMIC_SPECIES_COUNT,
    RULE_UNIQUE_SPECIES_COUNT,
    default_badge,
)
from app.modules.badges.enums import BadgeTier
from app.modules.badges.models import Badge

BACKEND_DIR = Path(__file__).resolve().parents[3]
REVISION_0004 = BACKEND_DIR / "alembic" / "versions" / "20261217_0004_phase3_projections.py"
SEEDED_CATEGORIES = ("plant", "flower", "tree", "animal", "insect", "rock", "mountain")


def _revision_0004() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0004", REVISION_0004)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _catalogue_rows() -> list[dict[str, Any]]:
    return [{**badge.as_row(), "id": str(badge.id)} for badge in DEFAULT_BADGES]


def test_the_migration_seeds_exactly_the_catalogue() -> None:
    frozen = _revision_0004()

    assert [dict(row) for row in frozen.DEFAULT_BADGE_ROWS] == _catalogue_rows()
    assert set(frozen.DEFAULT_BADGE_CODES) == DEFAULT_BADGE_CODES


def test_rows_cover_every_badge_column_except_timestamps() -> None:
    columns = {column.name for column in Badge.__table__.columns}

    for row in _catalogue_rows():
        assert set(row) == columns - {"created_at", "updated_at"}


def test_codes_ids_and_sort_orders_are_unique() -> None:
    assert len(DEFAULT_BADGE_CODES) == len(DEFAULT_BADGES) == 14
    assert len({badge.id for badge in DEFAULT_BADGES}) == len(DEFAULT_BADGES)
    assert len({badge.sort_order for badge in DEFAULT_BADGES}) == len(DEFAULT_BADGES)
    assert all(badge.id.version == 7 for badge in DEFAULT_BADGES)


_U, _E, _W = RULE_UNIQUE_SPECIES_COUNT, RULE_ENDEMIC_SPECIES_COUNT, RULE_CONTEST_WINNER


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("first_discovery", (BadgeTier.BRONZE, _U, {"threshold": 1}, False, 10)),
        ("curious_explorer", (BadgeTier.SILVER, _U, {"threshold": 10}, False, 20)),
        ("naturalist", (BadgeTier.GOLD, _U, {"threshold": 50}, False, 30)),
        ("endemic_hunter", (BadgeTier.GOLD, _E, {"threshold": 1}, False, 40)),
        ("endemic_guardian", (BadgeTier.PLATINUM, _E, {"threshold": 10}, False, 50)),
        ("contest_champion", (BadgeTier.SPECIAL, _W, {"max_rank": 1}, True, 100)),
        ("contest_podium", (BadgeTier.GOLD, _W, {"max_rank": 3}, True, 110)),
    ],
)
def test_contract_badges(code: str, expected: tuple[Any, ...]) -> None:
    badge = default_badge(code)

    actual = (
        badge.tier,
        badge.rule_type,
        dict(badge.rule_params),
        badge.is_repeatable,
        badge.sort_order,
    )
    assert actual == expected


def test_one_expert_badge_per_seeded_category() -> None:
    experts = [badge for badge in DEFAULT_BADGES if badge.code.startswith("expert_")]

    assert [badge.code for badge in experts] == [f"expert_{code}" for code in SEEDED_CATEGORIES]
    assert [badge.sort_order for badge in experts] == list(range(60, 67))
    assert [badge.name_tr for badge in experts] == [
        "Bitki Uzmanı",
        "Çiçek Uzmanı",
        "Ağaç Uzmanı",
        "Hayvan Uzmanı",
        "Böcek Uzmanı",
        "Taş ve Kayaç Uzmanı",
        "Dağ Uzmanı",
    ]
    for badge, category in zip(experts, SEEDED_CATEGORIES, strict=True):
        assert badge.tier is BadgeTier.GOLD
        assert badge.rule_type == RULE_UNIQUE_SPECIES_COUNT
        assert dict(badge.rule_params) == {"threshold": 10, "category_code": category}
        assert badge.name_en.endswith(" Expert")
        assert not badge.is_repeatable


def test_definitions_are_immutable() -> None:
    badge = DEFAULT_BADGES[0]

    with pytest.raises(TypeError):
        badge.rule_params["threshold"] = 99  # type: ignore[index]
    row = badge.as_row()
    row["rule_params"]["threshold"] = 99
    assert badge.rule_params["threshold"] == 1
    assert isinstance(badge.id, uuid.UUID)


def test_unknown_codes_raise() -> None:
    with pytest.raises(KeyError):
        default_badge("no_such_badge")
