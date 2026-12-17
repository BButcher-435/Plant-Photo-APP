"""Species encyclopedia factories (through ``app.modules.species.service``).

``create_species`` inserts an entry with sensible defaults (a unique
scientific name, category ``flower``, no habitat range) and commits unless
``commit=False``; pass ``habitat_wkt`` (lon/lat WKT ``POLYGON`` or
``MULTIPOLYGON``) for a range. ``create_anemone_coronaria`` builds the
Manisa "Anemon lalesi" of the end-to-end scenario. ``add_reference_image``
attaches a curated image.
"""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF002, RUF003

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.species import service
from app.modules.species.enums import IucnStatus, TaxonRank
from app.modules.species.schemas import SpeciesCreate

# Spil Dağı and the Manisa plain (lon 27.20..27.80, lat 38.45..38.80).
MANISA_HABITAT_WKT: Final = (
    "MULTIPOLYGON(((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, 27.20 38.45)))"
)
ANEMONE_GBIF_KEY: Final = 3033830


async def create_species(
    session: AsyncSession,
    *,
    scientific_name: str | None = None,
    category_code: str = "flower",
    common_name_tr: str | None = None,
    common_name_en: str | None = None,
    habitat_wkt: str | None = None,
    is_endemic: bool = False,
    is_protected: bool = False,
    iucn_status: IucnStatus | None = None,
    active_months: list[int] | None = None,
    external_refs: dict[str, str | int] | None = None,
    rarity_score: float = 0.0,
    is_active: bool = True,
    commit: bool = True,
    **extra: Any,
) -> service.SpeciesBrief:
    """Create an encyclopedia entry; ``extra`` holds any other ``SpeciesCreate`` field."""
    data = SpeciesCreate(
        scientific_name=scientific_name or f"Testia species{uuid.uuid4().hex[:10]}",
        category_code=category_code,
        common_name_tr=common_name_tr,
        common_name_en=common_name_en,
        habitat_wkt=habitat_wkt,
        is_endemic=is_endemic,
        is_protected=is_protected,
        iucn_status=iucn_status,
        active_months=active_months,
        external_refs=external_refs or {},
        rarity_score=rarity_score,
        is_active=is_active,
        **extra,
    )
    brief = await service.create_species(session, data)
    if commit:
        await session.commit()
    return brief


async def create_anemone_coronaria(
    session: AsyncSession, *, commit: bool = True, **overrides: Any
) -> service.SpeciesBrief:
    """*Anemone coronaria* ("Anemon lalesi"): endemic to Manisa in the scenario,
    hence location sensitive, with the Spil Dağı range and active in February-May."""
    values: dict[str, Any] = {
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "taxon_rank": TaxonRank.SPECIES,
        "kingdom": "Plantae",
        "family": "Ranunculaceae",
        "genus": "Anemone",
        "is_endemic": True,
        "endemic_region": "Manisa (Spil Dağı)",
        "habitat_wkt": MANISA_HABITAT_WKT,
        "active_months": [2, 3, 4, 5],
        "external_refs": {"gbif_key": ANEMONE_GBIF_KEY},
        "rarity_score": 0.8,
    }
    values.update(overrides)
    return await create_species(session, commit=commit, **values)


async def add_reference_image(
    session: AsyncSession,
    species_id: uuid.UUID,
    *,
    media_id: uuid.UUID | None = None,
    object_key: str | None = None,
    license: str | None = "CC BY 4.0",
    attribution: str | None = "Circuif test fixture",
    source_url: str | None = None,
    is_primary: bool = False,
    commit: bool = True,
) -> service.ReferenceImage:
    """Attach a reference image (default key under ``species/<species_id>/``)."""
    image = await service.add_reference_media(
        session,
        species_id,
        media_id=media_id,
        object_key=object_key or f"species/{species_id}/{uuid.uuid4().hex}.webp",
        license=license,
        attribution=attribution,
        source_url=source_url,
        is_primary=is_primary,
    )
    if commit:
        await session.commit()
    return image
