"""Helpers of the map API tests: seeded observations, near cells and cache control."""

from __future__ import annotations

import uuid
from typing import Any, Final

import h3
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.map.consumers import MapDeps, MapOutcome, handle
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from tests.factories.events import envelope, verified_event
from tests.factories.observations import SPIL_LATITUDE, SPIL_LONGITUDE, create_observation

MAP_API: Final = "/api/v1/map"
# Manisa and Spil Dagi.
MANISA_BBOX: Final = "27.2,38.4,27.9,38.9"
SPIL_BBOX: Final = "27.40,38.58,27.50,38.64"


async def verified_observation(
    session: AsyncSession,
    deps: MapDeps,
    *,
    user_id: uuid.UUID,
    species_id: uuid.UUID,
    count: bool = True,
    **overrides: Any,
) -> Observation:
    """A verified observation (non-sensitive unless overridden), counted by the
    ``map`` consumer unless ``count=False``."""
    values: dict[str, Any] = {
        "status": ObservationStatus.VERIFIED,
        "species_id": species_id,
        "is_location_sensitive": False,
    }
    values.update(overrides)
    observation = await create_observation(session, user_id=user_id, **values)
    if count:
        outcome = await handle(envelope(verified_event(observation)), deps=deps)
        assert outcome in {MapOutcome.COUNTED, MapOutcome.SKIPPED}
    return observation


def near_cell(
    latitude: float = SPIL_LATITUDE, longitude: float = SPIL_LONGITUDE, resolution: int = 7
) -> str:
    """The ``near`` parameter a client at the point would send."""
    return str(h3.latlng_to_cell(latitude, longitude, resolution))


async def map_cache_keys(settings: Settings, namespace: str) -> list[str]:
    """The keys of a map cache namespace (``map-heatmap``, ``map-points``, ``map-recent``)."""
    client = Redis.from_url(settings.redis.url)
    try:
        pattern = f"{settings.redis.key_prefix}:cache:{namespace}:*"
        return sorted([key.decode() async for key in client.scan_iter(match=pattern)])
    finally:
        await client.aclose()


async def clear_map_caches(settings: Settings) -> None:
    """Drop every map cache entry (the next request reads the database again)."""
    client = Redis.from_url(settings.redis.url)
    try:
        keys = [
            key async for key in client.scan_iter(match=f"{settings.redis.key_prefix}:cache:map-*")
        ]
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()


def with_map_settings(settings: Settings, **overrides: Any) -> Settings:
    """``settings`` with some ``map`` fields replaced."""
    return settings.model_copy(update={"map": settings.map.model_copy(update=overrides)})
