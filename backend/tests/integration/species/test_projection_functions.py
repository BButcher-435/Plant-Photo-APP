"""Species functions of the Phase 3 projections: rarity facts, "discoverable
here" habitat candidates, category lookups.

The Manisa range of the factory spans lon 27.20..27.80, lat 38.45..38.80.
"""

from __future__ import annotations

import math
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.species import service
from app.modules.species.enums import IucnStatus
from tests.factories.species import MANISA_HABITAT_WKT, create_species

INSIDE = {"latitude": 38.61, "longitude": 27.45}
OUTSIDE = {"latitude": 41.01, "longitude": 28.97}


async def test_rarity_facts_of_existing_entries(session: AsyncSession) -> None:
    rare = await create_species(
        session, category_code="insect", is_endemic=True, is_protected=True, rarity_score=0.4
    )
    retired = await create_species(session, is_active=False, rarity_score=0.2)

    facts = await service.rarity_facts(session, [rare.id, retired.id, uuid.uuid4()])

    assert facts == {
        rare.id: service.RarityFacts(rare.id, "insect", True, True, 0.4),
        retired.id: service.RarityFacts(retired.id, "flower", False, False, 0.2),
    }
    assert await service.rarity_facts(session, []) == {}


async def test_category_codes_and_species_of_a_category(session: AsyncSession) -> None:
    trees = sorted([(await create_species(session, category_code="tree")).id for _ in range(2)])
    retired_tree = await create_species(session, category_code="tree", is_active=False)
    flower = await create_species(session, category_code="flower")

    assert await service.species_ids_in_category(session, "tree") == sorted(
        [*trees, retired_tree.id]
    )
    assert await service.species_ids_in_category(session, "no_such_category") == []
    assert await service.category_codes(session, [trees[0], flower.id, uuid.uuid4()]) == {
        trees[0]: "tree",
        flower.id: "flower",
    }
    assert await service.category_codes(session, []) == {}


async def test_species_in_habitat_are_active_non_sensitive_and_in_season(
    session: AsyncSession,
) -> None:
    all_year = await create_species(session, habitat_wkt=MANISA_HABITAT_WKT)
    spring = await create_species(session, habitat_wkt=MANISA_HABITAT_WKT, active_months=[3, 4, 5])
    excluded = [
        # Sensitive species are never revealed by "discoverable here".
        await create_species(session, habitat_wkt=MANISA_HABITAT_WKT, is_endemic=True),
        await create_species(session, habitat_wkt=MANISA_HABITAT_WKT, is_protected=True),
        await create_species(
            session, habitat_wkt=MANISA_HABITAT_WKT, iucn_status=IucnStatus.ENDANGERED
        ),
        await create_species(session, habitat_wkt=MANISA_HABITAT_WKT, is_active=False),
        await create_species(session),
    ]

    april = await service.species_in_habitat(session, **INSIDE, month=4)
    july = await service.species_in_habitat(session, **INSIDE, month=7)
    elsewhere = await service.species_in_habitat(session, **OUTSIDE, month=4)

    assert april == sorted([all_year.id, spring.id])
    assert july == [all_year.id]
    assert elsewhere == []
    assert not set(april) & {species.id for species in excluded}


@pytest.mark.parametrize(
    ("latitude", "longitude", "month", "message"),
    [
        (91.0, 27.0, 4, "latitude and longitude"),
        (38.0, math.inf, 4, "latitude and longitude"),
        (38.0, 27.0, 0, "month"),
        (38.0, 27.0, 13, "month"),
        (38.0, 27.0, True, "month"),
    ],
)
async def test_species_in_habitat_rejects_invalid_input(
    session: AsyncSession, latitude: float, longitude: float, month: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        await service.species_in_habitat(
            session, latitude=latitude, longitude=longitude, month=month
        )
