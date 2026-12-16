"""Species encyclopedia API (public: no authentication required).

* ``GET /species/categories`` - the photo categories (cached in Redis).
* ``GET /species`` - browse active entries in ``scientific_name, id`` order
  with a keyset cursor, or search them with ``q`` (best ``limit`` matches,
  no next page). Filters: ``category``, ``endemic``, ``protected``,
  ``sensitive``.
* ``GET /species/{species_id}`` - one active entry with its reference images
  (404 ``species_not_found`` for missing or inactive entries).

Habitat polygons are never returned, only ``has_habitat_range``. Reference
images are public URLs of objects in the public bucket.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_session
from app.core.pagination import CursorCodecDep, CursorPage, InvalidCursorError, PageRequestDep
from app.core.storage import object_storage
from app.modules.species import service
from app.modules.species.schemas import (
    CategoryList,
    CategoryOut,
    ReferenceImageOut,
    SpeciesDetail,
    SpeciesSummary,
)

router = APIRouter(prefix="/species", tags=["species"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def _image_url(object_key: str | None) -> str | None:
    return object_storage.public_url(object_key) if object_key else None


def _summary_fields(
    brief: service.SpeciesBrief, cover: service.ReferenceImage | None
) -> dict[str, object]:
    return {
        "id": brief.id,
        "scientific_name": brief.scientific_name,
        "common_name_tr": brief.common_name_tr,
        "common_name_en": brief.common_name_en,
        "category_code": brief.category_code,
        "is_endemic": brief.is_endemic,
        "is_protected": brief.is_protected,
        "iucn_status": brief.iucn_status,
        "is_location_sensitive": brief.is_location_sensitive,
        "has_habitat_range": brief.has_habitat_range,
        "cover_image_url": _image_url(cover.object_key if cover is not None else None),
    }


@router.get("/categories", response_model=CategoryList)
async def list_categories(session: SessionDep) -> CategoryList:
    """Every active photo category, in display order."""
    categories = await service.cached_categories(session)
    return CategoryList(
        items=[
            CategoryOut(
                code=category.code,
                name_tr=category.name_tr,
                name_en=category.name_en,
                kind=category.kind,
                icon_url=_image_url(category.icon_key),
            )
            for category in categories
        ]
    )


@router.get("", response_model=CursorPage[SpeciesSummary])
async def list_species(
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    *,
    q: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=service.MAX_SEARCH_QUERY_LENGTH,
            description="Search text (scientific, Turkish or English name); typo tolerant",
        ),
    ] = None,
    category: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    endemic: bool | None = None,
    protected: bool | None = None,
    sensitive: Annotated[
        bool | None, Query(description="Location-sensitive entries (coordinates generalised)")
    ] = None,
) -> CursorPage[SpeciesSummary]:
    """Browse (keyset pages) or search (one page of the best matches) the encyclopedia."""
    filters = service.SpeciesFilters(
        category_code=category,
        is_endemic=endemic,
        is_protected=protected,
        is_location_sensitive=sensitive,
    )
    next_cursor: str | None = None
    if q is None:
        briefs, next_cursor = await service.browse_species(
            session, filters=filters, limit=page.limit, codec=codec, cursor=page.cursor
        )
    else:
        # Search results are a single page: no cursor continues them.
        if page.cursor is not None:
            raise InvalidCursorError
        briefs = await service.search_species(session, q, filters=filters, limit=page.limit)
    covers = await service.cover_images(session, [brief.id for brief in briefs])
    return CursorPage[SpeciesSummary](
        items=[
            SpeciesSummary.model_validate(_summary_fields(brief, covers.get(brief.id)))
            for brief in briefs
        ],
        next_cursor=next_cursor,
    )


@router.get("/{species_id}", response_model=SpeciesDetail)
async def get_species(species_id: uuid.UUID, session: SessionDep) -> SpeciesDetail:
    """One active encyclopedia entry with its reference images."""
    profile = await service.get_species_profile(session, species_id)
    brief = profile.brief
    return SpeciesDetail.model_validate(
        {
            **_summary_fields(brief, profile.cover),
            "taxon_rank": profile.taxon_rank,
            "kingdom": profile.kingdom,
            "phylum": profile.phylum,
            "class_name": profile.class_name,
            "order_name": profile.order_name,
            "family": profile.family,
            "genus": profile.genus,
            "description": profile.description,
            "endemic_region": profile.endemic_region,
            "active_months": list(brief.active_months) if brief.active_months is not None else None,
            "rarity_score": brief.rarity_score,
            "external_refs": dict(brief.external_refs),
            "images": [
                ReferenceImageOut(
                    id=image.id,
                    url=object_storage.public_url(image.object_key),
                    license=image.license,
                    attribution=image.attribution,
                    source_url=image.source_url,
                    is_primary=image.is_primary,
                )
                for image in profile.images
            ],
        }
    )
