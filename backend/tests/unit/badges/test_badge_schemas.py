"""Moderator inputs of the badges API and the icon key rule."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.badges.enums import BadgeTier
from app.modules.badges.schemas import BadgeCreateIn, BadgeUpdateIn
from app.modules.badges.service import is_servable_icon_key


def _create(**overrides: Any) -> BadgeCreateIn:
    values: dict[str, Any] = {
        "code": "spring_botanist",
        "name_tr": "Bahar Botanikçisi",
        "name_en": "Spring Botanist",
        "tier": "silver",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 5, "category_code": "flower"},
    }
    values.update(overrides)
    return BadgeCreateIn.model_validate(values)


def test_a_create_body_is_normalised() -> None:
    body = _create(
        name_tr="  Bahar \t Botanikçisi ",
        description_tr="   ",
        description_en="  Five flowers.  ",
    )

    assert body.name_tr == "Bahar Botanikçisi"
    assert body.description_tr is None
    assert body.description_en == "Five flowers."
    assert body.tier is BadgeTier.SILVER
    assert body.is_repeatable is False
    assert body.is_active is True
    assert body.sort_order == 0
    assert body.icon_key is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"code": "Spring"},
        {"code": "s"},
        {"code": "1st_badge"},
        {"code": "spring-botanist"},
        {"code": "x" * 65},
        {"name_tr": "   "},
        {"name_en": "x" * 121},
        {"tier": "diamond"},
        {"sort_order": -1},
        {"sort_order": 40_000},
        {"rule_type": ""},
        {"icon_key": ""},
        {"unexpected": True},
    ],
)
def test_invalid_create_bodies_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _create(**overrides)


def test_an_update_changes_only_what_was_sent() -> None:
    body = BadgeUpdateIn.model_validate({"name_en": " Spring  Botanist ", "icon_key": None})

    assert body.model_dump(exclude_unset=True) == {"name_en": "Spring Botanist", "icon_key": None}


@pytest.mark.parametrize(
    "field", ["name_tr", "name_en", "tier", "rule_params", "is_active", "sort_order"]
)
def test_required_fields_cannot_be_cleared(field: str) -> None:
    with pytest.raises(ValidationError, match="cannot be null"):
        BadgeUpdateIn.model_validate({field: None})


@pytest.mark.parametrize("field", ["description_tr", "description_en", "icon_key"])
def test_optional_fields_can_be_cleared(field: str) -> None:
    body = BadgeUpdateIn.model_validate({field: None})

    assert body.model_dump(exclude_unset=True) == {field: None}


def test_the_update_body_refuses_identity_fields() -> None:
    for field in ("code", "rule_type", "is_repeatable"):
        with pytest.raises(ValidationError):
            BadgeUpdateIn.model_validate({field: "x"})


@pytest.mark.parametrize(
    ("key", "servable"),
    [
        ("badges/first_discovery.svg", True),
        ("derived/0193b7c4-0000-7000-8000-000000000001/display.webp", True),
        ("uploads/badge_icon/2026/12/system/x.png", False),
        ("ingested/badge_icon/2026/12/system/x.png", False),
        ("/badges/first.svg", False),
        (" badges/first.svg", False),
        ("badges/first.svg\n", False),
        ("", False),
        ("b" * 513, False),
    ],
)
def test_icon_keys_never_name_uploads_or_originals(key: str, servable: bool) -> None:
    assert is_servable_icon_key(key) is servable
