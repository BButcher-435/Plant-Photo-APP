"""``species.service.rarity_of``: the rarity used by feed ranking, contests and badges."""

from __future__ import annotations

import math
import uuid

import pytest

from app.modules.species.service import (
    ENDEMIC_RARITY,
    PROTECTED_RARITY,
    RarityFacts,
    rarity_of,
)


def _facts(score: float, *, endemic: bool = False, protected: bool = False) -> RarityFacts:
    return RarityFacts(uuid.uuid4(), "flower", endemic, protected, score)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (_facts(0.0), 0.0),
        (_facts(0.35), 0.35),
        (_facts(0.35, protected=True), 0.8),
        (_facts(0.9, protected=True), 0.9),
        (_facts(0.2, endemic=True), 1.0),
        (_facts(0.2, endemic=True, protected=True), 1.0),
        (_facts(1.7), 1.0),
        (_facts(-0.5), 0.0),
        (_facts(math.nan), 0.0),
        (_facts(math.nan, protected=True), 0.8),
        (_facts(math.inf), 0.0),
    ],
)
def test_rarity_is_the_score_raised_by_protection_and_clamped(
    facts: RarityFacts, expected: float
) -> None:
    assert rarity_of(facts) == expected


def test_protection_floors() -> None:
    assert (ENDEMIC_RARITY, PROTECTED_RARITY) == (1.0, 0.8)
