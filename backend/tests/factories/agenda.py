"""Journal test data: verified observations and journal rows.

``create_verified_observation`` stores a verified observation whose photo has
public derivatives (no stored objects: their URLs are built, never fetched).
``journal_entries`` and ``first_sightings`` read the committed journal rows.
The events of these observations and their envelopes come from
:mod:`tests.factories.events`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.core.storage import Bucket
from app.modules.agenda.models import JournalEntry
from app.modules.media.enums import MediaStatus
from app.modules.media.service import DISPLAY_VARIANT, THUMBNAIL_VARIANT
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.media import insert_media_asset
from tests.factories.observations import DEFAULT_OBSERVED_AT, create_observation


def public_variants(key_id: uuid.UUID) -> dict[str, dict[str, str]]:
    """``media_assets.variants`` of derivatives in the public bucket (never stored)."""
    return {
        THUMBNAIL_VARIANT: {"bucket": Bucket.PUBLIC.value, "key": f"derived/{key_id}/thumb.webp"},
        DISPLAY_VARIANT: {"bucket": Bucket.PUBLIC.value, "key": f"derived/{key_id}/display.webp"},
    }


async def create_verified_observation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    observed_at: datetime = DEFAULT_OBSERVED_AT,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    status: ObservationStatus = ObservationStatus.VERIFIED,
    with_variants: bool = True,
    **values: Any,
) -> Observation:
    """A stored observation (verified by default) with a processed photo."""
    media_id = await insert_media_asset(
        session,
        owner_id=user_id,
        status=MediaStatus.PROCESSED,
        variants=public_variants(uuid7()) if with_variants else None,
        commit=False,
    )
    return await create_observation(
        session,
        user_id=user_id,
        media_id=media_id,
        species_id=species_id,
        status=status,
        observed_at=observed_at,
        visibility=visibility,
        **values,
    )


async def journal_entries(session: AsyncSession, user_id: uuid.UUID) -> list[JournalEntry]:
    """The user's journal rows as committed now, oldest observation first."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(JournalEntry)
            .where(JournalEntry.user_id == user_id)
            .order_by(JournalEntry.observed_at, JournalEntry.observation_id)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows


async def first_sightings(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
    """``{species_id: observation_id}`` of the user's flagged first sightings."""
    return {
        entry.species_id: entry.observation_id
        for entry in await journal_entries(session, user_id)
        if entry.is_first_of_species
    }
