"""Feed content for tests: verified observations shared as observation posts.

The feed has no tables of its own: its items are ``posts`` of kind
``observation`` pointing at verified observations. ``create_observation_post``
builds one such pair; ``bulk_observation_posts`` seeds many with a few
multi-row inserts (load and latency tests: thousands of rows in seconds).
Locations are generalised with the real
:func:`app.modules.observations.geo.generalize_location`; bulk points are
spread on a regular grid around a centre so that map queries see distinct
public points.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.orm import uuid7
from app.core.storage import Bucket
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.observations.enums import LocationSource, ObservationStatus, VerificationMethod
from app.modules.observations.geo import generalize_location, point_wkb
from app.modules.observations.models import Observation
from app.modules.social.enums import PostKind
from app.modules.social.models import Post
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE, create_observation
from tests.factories.social import create_post

# Points per grid row of bulk_observation_posts.
_GRID_WIDTH: Final = 100


@dataclass(frozen=True, slots=True)
class SeededPost:
    """An observation post created by the factories."""

    post_id: uuid.UUID
    observation_id: uuid.UUID
    author_id: uuid.UUID
    species_id: uuid.UUID
    created_at: datetime


async def create_observation_post(
    session: AsyncSession,
    *,
    author_id: uuid.UUID,
    species_id: uuid.UUID,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    created_at: datetime | None = None,
    is_location_sensitive: bool = False,
    commit: bool = True,
) -> SeededPost:
    """A verified observation of ``author_id`` and its live observation post."""
    observation = await create_observation(
        session,
        user_id=author_id,
        status=ObservationStatus.VERIFIED,
        species_id=species_id,
        visibility=visibility,
        is_location_sensitive=is_location_sensitive,
        commit=False,
    )
    post = await create_post(
        session,
        author_id=author_id,
        kind=PostKind.OBSERVATION,
        body=None,
        observation_id=observation.id,
        visibility=visibility,
        created_at=created_at,
        commit=commit,
    )
    return SeededPost(post.id, observation.id, author_id, species_id, post.created_at)


async def bulk_observation_posts(
    session: AsyncSession,
    *,
    author_ids: Sequence[uuid.UUID],
    species_ids: Sequence[uuid.UUID],
    posts_per_author: int,
    newest: datetime | None = None,
    spacing: timedelta = timedelta(minutes=1),
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    is_location_sensitive: bool = False,
    requested: LocationVisibility = LocationVisibility.EXACT,
    center: tuple[float, float] = (SPIL_LATITUDE, SPIL_LONGITUDE),
    grid_step_degrees: float = 0.01,
    commit: bool = True,
) -> list[SeededPost]:
    """Seed ``posts_per_author`` verified observation posts for every author.

    Posts are numbered round-robin over the authors (so every author has
    recent posts), created ``spacing`` apart going back from ``newest``
    (default now), with species taken round-robin from ``species_ids``.
    Returns the posts newest first.
    """
    if not author_ids or not species_ids or posts_per_author < 1:
        return []
    geo = get_settings().geo
    newest = newest or datetime.now(UTC)
    media_rows: list[dict[str, Any]] = []
    observation_rows: list[dict[str, Any]] = []
    post_rows: list[dict[str, Any]] = []
    seeded: list[SeededPost] = []
    for index in range(len(author_ids) * posts_per_author):
        author_id = author_ids[index % len(author_ids)]
        species_id = species_ids[index % len(species_ids)]
        created_at = newest - spacing * index
        latitude = center[0] + grid_step_degrees * (index % _GRID_WIDTH)
        longitude = center[1] + grid_step_degrees * (index // _GRID_WIDTH)
        location = generalize_location(
            latitude=latitude,
            longitude=longitude,
            altitude_m=None,
            requested=requested,
            is_sensitive=is_location_sensitive,
            geo=geo,
        )
        media_id, observation_id, post_id = uuid7(), uuid7(), uuid7()
        media_rows.append(
            {
                "id": media_id,
                "owner_id": author_id,
                "purpose": MediaPurpose.OBSERVATION,
                "status": MediaStatus.PROCESSED,
                "bucket": Bucket.ORIGINALS.value,
                "object_key": f"ingested/observation/bulk/{media_id}.jpg",
                "content_type": "image/jpeg",
                "byte_size": 1,
            }
        )
        observation_rows.append(
            {
                "id": observation_id,
                "user_id": author_id,
                "media_id": media_id,
                "species_id": species_id,
                "status": ObservationStatus.VERIFIED,
                "raw_location": point_wkb(latitude, longitude),
                "location_source": LocationSource.DEVICE_GPS,
                "is_location_sensitive": is_location_sensitive,
                "requested_location_visibility": requested,
                "location_visibility": location.location_visibility,
                "generalized_grid_id": location.grid_id,
                "grid_resolution": location.grid_resolution,
                "public_location": (
                    point_wkb(location.public_latitude, location.public_longitude)
                    if location.public_latitude is not None
                    and location.public_longitude is not None
                    else None
                ),
                "observed_at": created_at - timedelta(hours=1),
                "visibility": visibility,
                "verification_method": VerificationMethod.AUTOMATIC,
                "verified_at": created_at,
                "confidence_score": 0.9,
                "verification_attempts": 1,
            }
        )
        post_rows.append(
            {
                "id": post_id,
                "author_id": author_id,
                "kind": PostKind.OBSERVATION,
                "observation_id": observation_id,
                "visibility": visibility,
                "created_at": created_at,
                "updated_at": created_at,
            }
        )
        seeded.append(SeededPost(post_id, observation_id, author_id, species_id, created_at))
    await session.execute(sa.insert(MediaAsset), media_rows)
    await session.execute(sa.insert(Observation), observation_rows)
    await session.execute(sa.insert(Post), post_rows)
    await session.flush()
    if commit:
        await session.commit()
    return seeded
