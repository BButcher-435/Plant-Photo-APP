"""Observations for tests: stored rows in any state and API submission bodies.

``create_observation`` inserts an observation directly (no API call, no
upload): the location is generalised with the real
:func:`app.modules.observations.geo.generalize_location`, so every row
satisfies the location CHECK constraints, and a media asset without stored
objects is created unless ``media_id`` is given. ``submission_body`` builds
the JSON body of ``POST /observations``.

Test points satisfy :func:`tests.privacy.check_test_point` (far enough from
their res-6 cell centre) and are also more than the privacy tolerance away
from their res-7 cell centre, so a generalised location never looks like
the raw point.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import GeoSettings, get_settings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.orm import uuid7
from app.modules.media.enums import MediaStatus
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    RejectionReason,
    VerificationMethod,
)
from app.modules.observations.geo import generalize_location, point_wkb
from app.modules.observations.models import Observation
from tests.factories.media import insert_media_asset

# Spil Dagi, Manisa (inside the Anemone coronaria test range).
SPIL_LATITUDE: Final = 38.6101
SPIL_LONGITUDE: Final = 27.4512
SPIL_ALTITUDE_M: Final = 1043.7
# Istanbul (Fatih), far from any test range.
ISTANBUL_LATITUDE: Final = 41.0151
ISTANBUL_LONGITUDE: Final = 28.9796
# A fixed photo time: no generated timestamp text can resemble a coordinate.
DEFAULT_OBSERVED_AT: Final = datetime(2026, 4, 12, 9, 30, tzinfo=UTC)


async def create_observation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    media_id: uuid.UUID | None = None,
    latitude: float = SPIL_LATITUDE,
    longitude: float = SPIL_LONGITUDE,
    altitude_m: float | None = SPIL_ALTITUDE_M,
    requested: LocationVisibility = LocationVisibility.EXACT,
    is_location_sensitive: bool = True,
    status: ObservationStatus = ObservationStatus.PENDING,
    species_id: uuid.UUID | None = None,
    suggested_species_id: uuid.UUID | None = None,
    category_code: str | None = None,
    rejection_reason: RejectionReason | None = None,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    note: str | None = None,
    observed_at: datetime = DEFAULT_OBSERVED_AT,
    created_at: datetime | None = None,
    deleted: bool = False,
    geo: GeoSettings | None = None,
    commit: bool = True,
) -> Observation:
    """Insert an observation; ``verified`` needs ``species_id``, ``rejected`` a reason
    (defaults: ``other``). ``commit=False`` only flushes."""
    if media_id is None:
        media_id = await insert_media_asset(
            session, owner_id=user_id, status=MediaStatus.UPLOADED, commit=False
        )
    if status is ObservationStatus.REJECTED and rejection_reason is None:
        rejection_reason = RejectionReason.OTHER
    location = generalize_location(
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude_m,
        requested=requested,
        is_sensitive=is_location_sensitive,
        geo=geo or get_settings().geo,
    )
    decided = status in {ObservationStatus.VERIFIED, ObservationStatus.REJECTED}
    values: dict[str, Any] = {}
    if created_at is not None:
        values["created_at"] = created_at
    observation = Observation(
        id=uuid7(),
        user_id=user_id,
        media_id=media_id,
        category_code=category_code,
        user_suggested_species_id=suggested_species_id,
        species_id=species_id,
        status=status,
        rejection_reason=rejection_reason,
        raw_location=point_wkb(latitude, longitude),
        altitude_m=altitude_m,
        location_source=LocationSource.DEVICE_GPS,
        is_location_sensitive=is_location_sensitive,
        requested_location_visibility=requested,
        location_visibility=location.location_visibility,
        generalized_grid_id=location.grid_id,
        grid_resolution=location.grid_resolution,
        public_location=(
            point_wkb(location.public_latitude, location.public_longitude)
            if location.public_latitude is not None and location.public_longitude is not None
            else None
        ),
        public_altitude_m=location.public_altitude_m,
        observed_at=observed_at,
        note=note,
        visibility=visibility,
        verification_method=VerificationMethod.AUTOMATIC if decided else None,
        verified_at=datetime.now(UTC) if status is ObservationStatus.VERIFIED else None,
        confidence_score=0.91 if status is ObservationStatus.VERIFIED else None,
        verification_attempts=1 if decided else 0,
        deleted_at=datetime.now(UTC) if deleted else None,
        **values,
    )
    session.add(observation)
    await session.flush()
    if commit:
        await session.commit()
    return observation


def submission_body(media_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    """JSON body of ``POST /observations`` at Spil Dagi (``overrides`` replace fields;
    a value of ``None`` removes the field)."""
    body: dict[str, Any] = {
        "media_id": str(media_id),
        "latitude": SPIL_LATITUDE,
        "longitude": SPIL_LONGITUDE,
        "altitude_m": SPIL_ALTITUDE_M,
        "coordinate_uncertainty_m": 8.0,
        "location_source": LocationSource.DEVICE_GPS.value,
        "observed_at": DEFAULT_OBSERVED_AT.isoformat(),
        "note": "Sabah yürüyüşünde görüldü.",
    }
    for key, value in overrides.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return body
