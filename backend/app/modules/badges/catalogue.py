"""The default badge catalogue: the single definition of the built-in badges.

Revision 0004 inserts a frozen literal copy of :data:`DEFAULT_BADGES`
(``INSERT ... ON CONFLICT (code) DO NOTHING``), and the integration test
fixtures re-insert it after every truncation; a unit test keeps the two
copies equal. Moderators add further badges, or change these, through the
admin endpoints: badges are data, and a new badge with an existing rule type
needs no deployment.

Rule types name strategies of the badge rule engine
(``app.modules.badges.rules``): ``unique_species_count`` (optionally
restricted to a ``category_code``: category expertise),
``endemic_species_count`` and ``contest_winner`` (``max_rank``; repeatable,
one award per contest). The ids are fixed so that every environment refers
to the same rows.
"""

# Turkish badge names: the dotless i is a letter, not a confusable character.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

from app.modules.badges.enums import BadgeTier

RULE_UNIQUE_SPECIES_COUNT: Final = "unique_species_count"
RULE_ENDEMIC_SPECIES_COUNT: Final = "endemic_species_count"
RULE_CONTEST_WINNER: Final = "contest_winner"


@dataclass(frozen=True, slots=True)
class BadgeDefinition:
    """One catalogue entry (a ``badges`` row without its timestamps)."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    description_tr: str
    description_en: str
    tier: BadgeTier
    rule_type: str
    rule_params: Mapping[str, Any]
    is_repeatable: bool
    sort_order: int

    def as_row(self) -> dict[str, Any]:
        """The ``badges`` column values of this entry (``icon_key`` unset, active)."""
        return {
            "id": self.id,
            "code": self.code,
            "name_tr": self.name_tr,
            "name_en": self.name_en,
            "description_tr": self.description_tr,
            "description_en": self.description_en,
            "icon_key": None,
            "tier": self.tier.value,
            "rule_type": self.rule_type,
            "rule_params": dict(self.rule_params),
            "is_repeatable": self.is_repeatable,
            "is_active": True,
            "sort_order": self.sort_order,
        }


def _badge(
    badge_id: str,
    code: str,
    *,
    names: tuple[str, str],
    descriptions: tuple[str, str],
    tier: BadgeTier,
    rule_type: str,
    rule_params: dict[str, Any],
    sort_order: int,
    is_repeatable: bool = False,
) -> BadgeDefinition:
    return BadgeDefinition(
        id=uuid.UUID(badge_id),
        code=code,
        name_tr=names[0],
        name_en=names[1],
        description_tr=descriptions[0],
        description_en=descriptions[1],
        tier=tier,
        rule_type=rule_type,
        rule_params=MappingProxyType(rule_params),
        is_repeatable=is_repeatable,
        sort_order=sort_order,
    )


# (id, category code, Turkish category name, English category name) of the
# seeded photo categories, in their sort order.
_EXPERT_CATEGORIES: Final = (
    ("01a27e57-ee31-703b-8b01-e6e9bb271d39", "plant", "Bitki", "Plant"),
    ("01a27e57-ee31-705d-b8c6-a6a32dcf0f64", "flower", "Çiçek", "Flower"),
    ("01a27e57-ee31-707b-aeff-faf8db7fdc8d", "tree", "Ağaç", "Tree"),
    ("01a27e57-ee31-709a-b32a-876a0d6e7eab", "animal", "Hayvan", "Animal"),
    ("01a27e57-ee31-70b9-a966-968f91cff99a", "insect", "Böcek", "Insect"),
    ("01a27e57-ee31-70d5-a31e-5b5ab9adc547", "rock", "Taş ve Kayaç", "Stone and Rock"),
    ("01a27e57-ee31-70f3-99c7-7a8b5e38adcc", "mountain", "Dağ", "Mountain"),
)
EXPERT_BADGE_THRESHOLD: Final = 10

DEFAULT_BADGES: Final[tuple[BadgeDefinition, ...]] = (
    _badge(
        "01a27e57-ee30-7e3e-b49a-f680dbcbaa9f",
        "first_discovery",
        names=("İlk Keşif", "First Discovery"),
        descriptions=(
            "İlk doğrulanmış türünü keşfettin.",
            "You discovered your first verified species.",
        ),
        tier=BadgeTier.BRONZE,
        rule_type=RULE_UNIQUE_SPECIES_COUNT,
        rule_params={"threshold": 1},
        sort_order=10,
    ),
    _badge(
        "01a27e57-ee30-7f78-8c88-c8474dd06554",
        "curious_explorer",
        names=("Meraklı Kâşif", "Curious Explorer"),
        descriptions=(
            "10 farklı doğrulanmış tür keşfettin.",
            "You discovered 10 different verified species.",
        ),
        tier=BadgeTier.SILVER,
        rule_type=RULE_UNIQUE_SPECIES_COUNT,
        rule_params={"threshold": 10},
        sort_order=20,
    ),
    _badge(
        "01a27e57-ee30-7fc3-a401-e6d4b8873a97",
        "naturalist",
        names=("Doğa Bilgini", "Naturalist"),
        descriptions=(
            "50 farklı doğrulanmış tür keşfettin.",
            "You discovered 50 different verified species.",
        ),
        tier=BadgeTier.GOLD,
        rule_type=RULE_UNIQUE_SPECIES_COUNT,
        rule_params={"threshold": 50},
        sort_order=30,
    ),
    _badge(
        "01a27e57-ee30-7fee-b5e7-5cc8b2487f6e",
        "endemic_hunter",
        names=("Endemik Avcısı", "Endemic Hunter"),
        descriptions=(
            "İlk endemik türünü keşfettin.",
            "You discovered your first endemic species.",
        ),
        tier=BadgeTier.GOLD,
        rule_type=RULE_ENDEMIC_SPECIES_COUNT,
        rule_params={"threshold": 1},
        sort_order=40,
    ),
    _badge(
        "01a27e57-ee31-7012-b6e1-d7b9bcaa764f",
        "endemic_guardian",
        names=("Endemik Koruyucusu", "Endemic Guardian"),
        descriptions=(
            "10 farklı endemik tür keşfettin.",
            "You discovered 10 different endemic species.",
        ),
        tier=BadgeTier.PLATINUM,
        rule_type=RULE_ENDEMIC_SPECIES_COUNT,
        rule_params={"threshold": 10},
        sort_order=50,
    ),
    *(
        _badge(
            badge_id,
            f"expert_{code}",
            names=(f"{name_tr} Uzmanı", f"{name_en} Expert"),
            descriptions=(
                f"{name_tr} kategorisinde {EXPERT_BADGE_THRESHOLD} farklı doğrulanmış tür "
                "keşfettin.",
                f"You discovered {EXPERT_BADGE_THRESHOLD} different verified species in the "
                f"{name_en} category.",
            ),
            tier=BadgeTier.GOLD,
            rule_type=RULE_UNIQUE_SPECIES_COUNT,
            rule_params={"threshold": EXPERT_BADGE_THRESHOLD, "category_code": code},
            sort_order=60 + position,
        )
        for position, (badge_id, code, name_tr, name_en) in enumerate(_EXPERT_CATEGORIES)
    ),
    _badge(
        "01a27e57-ee31-7115-b28c-8b18444b62df",
        "contest_champion",
        names=("Yarışma Şampiyonu", "Contest Champion"),
        descriptions=(
            "Bir yarışmayı birinci sırada tamamladın.",
            "You finished a contest in first place.",
        ),
        tier=BadgeTier.SPECIAL,
        rule_type=RULE_CONTEST_WINNER,
        rule_params={"max_rank": 1},
        sort_order=100,
        is_repeatable=True,
    ),
    _badge(
        "01a27e57-ee31-7133-9423-da5193f56c88",
        "contest_podium",
        names=("Yarışma Kürsüsü", "Contest Podium"),
        descriptions=(
            "Bir yarışmayı ilk üç arasında tamamladın.",
            "You finished a contest in the top three.",
        ),
        tier=BadgeTier.GOLD,
        rule_type=RULE_CONTEST_WINNER,
        rule_params={"max_rank": 3},
        sort_order=110,
        is_repeatable=True,
    ),
)

DEFAULT_BADGE_CODES: Final = frozenset(badge.code for badge in DEFAULT_BADGES)


def default_badge(code: str) -> BadgeDefinition:
    """The catalogue entry with ``code``; :class:`KeyError` if there is none."""
    for badge in DEFAULT_BADGES:
        if badge.code == code:
            return badge
    raise KeyError(code)
