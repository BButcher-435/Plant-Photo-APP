"""Test data of the species integration tests.

``TURKISH_FLORA`` is a small encyclopedia with Turkish common names chosen to
exercise the search folding (dotted/dotless i, cedilla, breve) and ranking.
Media assets are inserted as plain rows: the species tests only need an id a
reference image can point to, not the media module.
"""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.species.enums import IucnStatus
from tests.factories.species import MANISA_HABITAT_WKT, create_species

TURKISH_FLORA: Final[tuple[dict[str, Any], ...]] = (
    {
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "is_endemic": True,
        "habitat_wkt": MANISA_HABITAT_WKT,
    },
    {
        "scientific_name": "Anemone blanda",
        "common_name_tr": "Dağ manisası",
        "common_name_en": "Balkan anemone",
        "category_code": "flower",
    },
    {
        "scientific_name": "Fritillaria imperialis",
        "common_name_tr": "Ters lale",
        "common_name_en": "Crown imperial",
        "category_code": "flower",
        "is_protected": True,
    },
    {
        "scientific_name": "Tulipa sylvestris",
        "common_name_tr": "Yabani lale",
        "common_name_en": "Wild tulip",
        "category_code": "flower",
    },
    {
        "scientific_name": "Crocus biflorus",
        "common_name_tr": "Çiğdem",
        "common_name_en": "Silvery crocus",
        "category_code": "flower",
    },
    {
        "scientific_name": "Galanthus elwesii",
        "common_name_tr": "Kardelen",
        "common_name_en": "Giant snowdrop",
        "category_code": "flower",
        "iucn_status": IucnStatus.VULNERABLE,
    },
    {
        "scientific_name": "Tamarix smyrnensis",
        "common_name_tr": "Ilgın",
        "common_name_en": "Smyrna tamarisk",
        "category_code": "tree",
    },
    {
        "scientific_name": "Liquidambar orientalis",
        "common_name_tr": "Sığla ağacı",
        "common_name_en": "Oriental sweetgum",
        "category_code": "tree",
        "is_endemic": True,
    },
    {
        "scientific_name": "Pinus brutia",
        "common_name_tr": "Kızılçam",
        "common_name_en": "Turkish pine",
        "category_code": "tree",
    },
    {
        "scientific_name": "Testudo graeca",
        "common_name_tr": "Tosbağa",
        "common_name_en": "Spur-thighed tortoise",
        "category_code": "animal",
        "iucn_status": IucnStatus.VULNERABLE,
    },
    {
        "scientific_name": "Anemone retirata",
        "common_name_tr": "Eski anemon lalesi",
        "common_name_en": "Retired anemone",
        "category_code": "flower",
        "is_active": False,
    },
)

ACTIVE_NAMES: Final = sorted(
    entry["scientific_name"] for entry in TURKISH_FLORA if entry.get("is_active", True)
)


async def create_turkish_flora(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Insert :data:`TURKISH_FLORA` (committed); ids by scientific name."""
    ids: dict[str, uuid.UUID] = {}
    for entry in TURKISH_FLORA:
        brief = await create_species(session, commit=False, **entry)
        ids[brief.scientific_name] = brief.id
    await session.commit()
    return ids


async def insert_media_asset(
    session: AsyncSession, *, purpose: str = "species_reference"
) -> uuid.UUID:
    """A processed media asset row (committed) for reference images to point to."""
    media_id = uuid.uuid4()
    await session.execute(
        sa.text(
            "INSERT INTO media_assets (id, purpose, status, bucket, object_key, content_type) "
            "VALUES (:id, :purpose, 'processed', 'public', :key, 'image/webp')"
        ),
        {"id": media_id, "purpose": purpose, "key": f"species/reference/{media_id}.webp"},
    )
    await session.commit()
    return media_id


async def add_category(session: AsyncSession, code: str, *, is_active: bool = True) -> None:
    """Insert a category (committed); ``taxon_categories`` is not truncated after a
    test, so callers remove it with :func:`remove_category`."""
    await session.execute(
        sa.text(
            "INSERT INTO taxon_categories (code, name_tr, name_en, kind, sort_order, is_active) "
            "VALUES (:code, 'Deneme', 'Test', 'biological', 999, :active)"
        ),
        {"code": code, "active": is_active},
    )
    await session.commit()


async def remove_category(session: AsyncSession, code: str) -> None:
    await session.rollback()
    await session.execute(
        sa.text("DELETE FROM species_encyclopedia WHERE category_code = :code"), {"code": code}
    )
    await session.execute(
        sa.text("DELETE FROM taxon_categories WHERE code = :code"), {"code": code}
    )
    await session.commit()
