"""Settings module public interface (read-only in Phase 2).

Other modules read a user's preferences only through these functions. A user
without a ``user_settings`` row (registration does not create one) has the
model defaults; the settings endpoints that write the row arrive in Phase 4.
"""

from __future__ import annotations

import uuid
from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import LocationVisibility
from app.modules.settings.models import UserSettings

# Default exposure of new observations: the ``user_settings.location_precision``
# column default (a unit test keeps the two equal).
DEFAULT_LOCATION_PRECISION: Final = LocationVisibility.EXACT


async def get_location_precision(session: AsyncSession, user_id: uuid.UUID) -> LocationVisibility:
    """The user's default location visibility for new observations.

    The stored ``location_precision``, or :data:`DEFAULT_LOCATION_PRECISION`
    when the user has no settings row. Sensitive species are generalised
    whatever this says (``app.modules.observations.geo``).
    """
    stored = await session.scalar(
        sa.select(UserSettings.location_precision).where(UserSettings.user_id == user_id)
    )
    return LocationVisibility(stored) if stored is not None else DEFAULT_LOCATION_PRECISION
