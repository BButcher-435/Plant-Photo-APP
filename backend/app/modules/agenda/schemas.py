"""Response bodies of the journal API (``/journal``, ``/users/{user_id}/journal``).

Species, photos and locations reuse the observation response models
(:class:`~app.modules.observations.schemas.ObservationSpeciesOut`,
:class:`~app.modules.observations.schemas.ObservationMediaOut`,
:class:`~app.modules.observations.schemas.ObservationLocationOut`). The
location is always the public representation of the observation's
location (nothing for a hidden one), also for the owner: the raw point
never leaves the observations module.
"""

from __future__ import annotations

import uuid

from pydantic import AwareDatetime

from app.core.schemas import PublicSchema
from app.modules.observations import service as observations_service
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.species import service as species_service


class JournalEntryOut(PublicSchema):
    """One verified observation in a discovery journal."""

    observation_id: uuid.UUID
    species: ObservationSpeciesOut
    category_code: str
    observed_at: AwareDatetime
    is_first_of_species: bool
    media: ObservationMediaOut
    location: ObservationLocationOut


class JournalTotalsOut(PublicSchema):
    """Totals over the journal entries the caller may see."""

    observations: int
    unique_species: int
    first_sightings: int
    endemic_species: int


class JournalSpeciesTallyOut(PublicSchema):
    """A species of the inventory: how often it was observed and since when."""

    species: ObservationSpeciesOut
    observations: int
    first_observed_at: AwareDatetime


class JournalCategoryOut(PublicSchema):
    """One category of the inventory (``species``: at most 500, earliest first).

    The names are ``null`` for a category that is no longer active.
    """

    category_code: str
    name_tr: str | None
    name_en: str | None
    observations: int
    unique_species: int
    species: list[JournalSpeciesTallyOut]


class JournalSummaryOut(PublicSchema):
    """The taxonomic inventory of a journal (categories in display order)."""

    totals: JournalTotalsOut
    categories: list[JournalCategoryOut]


def species_out(brief: species_service.SpeciesBrief) -> ObservationSpeciesOut:
    """The response body of an encyclopedia entry."""
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


def location_out(location: observations_service.PublicLocation) -> ObservationLocationOut:
    """The response body of a public location (hidden: no coordinates, no cell)."""
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ObservationLocationOut(
        visibility=location.visibility,
        latitude=location.latitude,
        longitude=location.longitude,
        public_altitude_m=location.public_altitude_m,
        cell=cell,
    )
