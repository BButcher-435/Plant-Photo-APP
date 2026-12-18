"""Discovery journal API.

* ``GET /journal`` - the caller's own journal (every visibility), newest
  observation first; filters ``category`` and ``species_id``; keyset cursor
  (scope ``journal``, key ``observed_at DESC, id DESC``).
* ``GET /journal/summary`` - the caller's taxonomic inventory: totals and
  per-category species tallies.
* ``GET /users/{user_id}/journal`` and ``GET /users/{user_id}/journal/summary``
  - another user's journal (anonymous callers allowed; a present but invalid
  token is still 401). 404 ``user_not_found`` unless the caller may see the
  user's profile (``social.can_view_profile``: active, no block either way,
  public profile or accepted follower) and the user shows their journal
  publicly. Visible entries: ``public``, plus ``followers`` for accepted
  followers; ``private`` never. The owner calling these sees everything.
  For other callers ``is_first_of_species`` and the summary's
  ``first_sightings`` refer to the earliest VISIBLE sighting of each
  species, so a hidden earlier sighting is never revealed.

Items carry the public representation of the observation's location and
the photo derivatives (public URLs, or short-lived presigned URLs while the
photo is private), never the raw point, the GPS altitude or EXIF. Hydration
is batched (observation cards, species briefs, media briefs), so a page
costs a fixed number of queries.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_session
from app.core.pagination import (
    CursorCodec,
    CursorCodecDep,
    CursorPage,
    PageRequest,
    PageRequestDep,
)
from app.modules.agenda import service
from app.modules.agenda.schemas import (
    JournalCategoryOut,
    JournalEntryOut,
    JournalSpeciesTallyOut,
    JournalSummaryOut,
    JournalTotalsOut,
    location_out,
    species_out,
)
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.media import service as media_service
from app.modules.observations.schemas import ObservationMediaOut
from app.modules.species import service as species_service

router = APIRouter(tags=["journal"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
CATEGORY_CODE_MAX_LENGTH: Final = 32

CategoryFilter = Annotated[
    str | None,
    Query(
        alias="category",
        min_length=1,
        max_length=CATEGORY_CODE_MAX_LENGTH,
        description="Only entries of this category",
    ),
]
SpeciesFilter = Annotated[uuid.UUID | None, Query(description="Only entries of this species")]


async def _media_out(brief: media_service.MediaBrief | None) -> ObservationMediaOut:
    if brief is None:
        return ObservationMediaOut(thumb_url=None, display_url=None)
    return ObservationMediaOut(
        thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
    )


async def _journal_page(
    session: AsyncSession,
    scope: service.JournalScope,
    *,
    codec: CursorCodec,
    page: PageRequest,
    category_code: str | None,
    species_id: uuid.UUID | None,
) -> CursorPage[JournalEntryOut]:
    entries, next_cursor = await service.list_entries(
        session,
        scope,
        category_code=category_code,
        species_id=species_id,
        limit=page.limit,
        codec=codec,
        cursor=page.cursor,
    )
    items = await service.present_entries(session, scope, entries)
    species = await species_service.get_species_briefs(
        session, {item.entry.species_id for item in items}
    )
    media = await media_service.get_media_briefs(session, [item.card.media_id for item in items])
    bodies = [
        JournalEntryOut(
            observation_id=item.entry.observation_id,
            species=species_out(species[item.entry.species_id]),
            category_code=item.entry.category_code,
            observed_at=item.entry.observed_at,
            is_first_of_species=item.entry.is_first_of_species,
            media=await _media_out(media.get(item.card.media_id)),
            location=location_out(item.card.location),
        )
        for item in items
        if item.entry.species_id in species
    ]
    return CursorPage[JournalEntryOut](items=bodies, next_cursor=next_cursor)


def _summary_out(summary: service.JournalSummary) -> JournalSummaryOut:
    totals = summary.totals
    return JournalSummaryOut(
        totals=JournalTotalsOut(
            observations=totals.observations,
            unique_species=totals.unique_species,
            first_sightings=totals.first_sightings,
            endemic_species=totals.endemic_species,
        ),
        categories=[
            JournalCategoryOut(
                category_code=category.category_code,
                name_tr=category.name_tr,
                name_en=category.name_en,
                observations=category.observations,
                unique_species=category.unique_species,
                species=[
                    JournalSpeciesTallyOut(
                        species=species_out(tally.species),
                        observations=tally.observations,
                        first_observed_at=tally.first_observed_at,
                    )
                    for tally in category.species
                ],
            )
            for category in summary.categories
        ],
    )


@router.get("/journal", response_model=CursorPage[JournalEntryOut])
async def my_journal(
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    page: PageRequestDep,
    category_code: CategoryFilter = None,
    species_id: SpeciesFilter = None,
) -> CursorPage[JournalEntryOut]:
    """The caller's discovery journal (every visibility), newest observation first."""
    scope = await service.journal_scope(
        session, viewer_id=principal.user_id, owner_id=principal.user_id
    )
    return await _journal_page(
        session, scope, codec=codec, page=page, category_code=category_code, species_id=species_id
    )


@router.get("/journal/summary", response_model=JournalSummaryOut)
async def my_journal_summary(principal: CurrentPrincipal, session: SessionDep) -> JournalSummaryOut:
    """The caller's taxonomic inventory."""
    scope = await service.journal_scope(
        session, viewer_id=principal.user_id, owner_id=principal.user_id
    )
    return _summary_out(await service.summarize(session, scope))


@router.get("/users/{user_id}/journal", response_model=CursorPage[JournalEntryOut])
async def user_journal(
    user_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    page: PageRequestDep,
    category_code: CategoryFilter = None,
    species_id: SpeciesFilter = None,
) -> CursorPage[JournalEntryOut]:
    """Another user's journal as far as the caller may see it; else 404 ``user_not_found``."""
    viewer_id = principal.user_id if principal is not None else None
    scope = await service.journal_scope(session, viewer_id=viewer_id, owner_id=user_id)
    return await _journal_page(
        session, scope, codec=codec, page=page, category_code=category_code, species_id=species_id
    )


@router.get("/users/{user_id}/journal/summary", response_model=JournalSummaryOut)
async def user_journal_summary(
    user_id: uuid.UUID, principal: OptionalPrincipal, session: SessionDep
) -> JournalSummaryOut:
    """Another user's taxonomic inventory over the entries the caller may see."""
    viewer_id = principal.user_id if principal is not None else None
    scope = await service.journal_scope(session, viewer_id=viewer_id, owner_id=user_id)
    return _summary_out(await service.summarize(session, scope))
