"""Assertion helpers of the observations integration tests (fresh reads, committed state)."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from geoalchemy2.shape import to_shape
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.events.models import OutboxEvent
from app.modules.media.models import MediaAsset
from app.modules.observations.models import Observation


async def load_observation(session: AsyncSession, observation_id: uuid.UUID) -> Observation:
    """The committed row, raw columns included (server-side assertions only)."""
    observation = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id)
        .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
        .execution_options(populate_existing=True)
    )
    await session.commit()
    assert observation is not None
    return observation


def raw_point(observation: Observation) -> tuple[float, float]:
    """``(latitude, longitude)`` of the stored raw point."""
    point = to_shape(observation.raw_location)
    return float(point.y), float(point.x)


async def count_observations(session: AsyncSession, **filters: Any) -> int:
    query = sa.select(sa.func.count()).select_from(Observation)
    for name, value in filters.items():
        query = query.where(getattr(Observation, name) == value)
    count = await session.scalar(query)
    await session.commit()
    return int(count or 0)


async def outbox_events(session: AsyncSession, event_type: str | None = None) -> list[OutboxEvent]:
    """Outbox rows (optionally of one type) in the order they were recorded."""
    query = sa.select(OutboxEvent).order_by(OutboxEvent.id)
    if event_type is not None:
        query = query.where(OutboxEvent.event_type == event_type)
    rows = list((await session.scalars(query.execution_options(populate_existing=True))).all())
    await session.commit()
    return rows


async def load_media(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .execution_options(populate_existing=True)
    )
    await session.commit()
    assert asset is not None
    return asset
