"""Map test helpers: heatmap table snapshots.

The heatmap is maintained by the ``map`` consumer; tests feed it the
envelopes the outbox relay would send (:mod:`tests.factories.events`:
``envelope(verified_event(observation))`` and so on) and compare
``heatmap_cells`` with the counts recomputed independently from the ledger
(``expected_heatmap``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.geo import HEATMAP_H3_RESOLUTIONS
from app.modules.map.models import HeatmapCell, HeatmapContribution

HeatmapKey = tuple[int, int, uuid.UUID, int]


@dataclass(frozen=True, slots=True)
class HeatmapRow:
    """The content of one ``heatmap_cells`` row (``updated_at`` left out)."""

    category_code: str
    is_sensitive: bool
    observation_count: int
    last_observed_at: datetime | None


async def heatmap_snapshot(session: AsyncSession) -> dict[HeatmapKey, HeatmapRow]:
    """Every ``heatmap_cells`` row, keyed by ``(resolution, h3_index, species_id, month)``."""
    rows = await session.execute(
        sa.select(
            HeatmapCell.resolution,
            HeatmapCell.h3_index,
            HeatmapCell.species_id,
            HeatmapCell.month,
            HeatmapCell.category_code,
            HeatmapCell.is_sensitive,
            HeatmapCell.observation_count,
            HeatmapCell.last_observed_at,
        )
    )
    return {
        (row.resolution, row.h3_index, row.species_id, row.month): HeatmapRow(
            row.category_code, row.is_sensitive, row.observation_count, row.last_observed_at
        )
        for row in rows
    }


async def expected_heatmap(
    session: AsyncSession, resolutions: tuple[int, ...] = HEATMAP_H3_RESOLUTIONS
) -> dict[HeatmapKey, HeatmapRow]:
    """The rows the ledger implies, computed independently of the map service."""
    columns = {
        4: HeatmapContribution.cell_r4,
        5: HeatmapContribution.cell_r5,
        6: HeatmapContribution.cell_r6,
    }
    expected: dict[HeatmapKey, HeatmapRow] = {}
    for resolution in resolutions:
        column = columns[resolution]
        rows = await session.execute(
            sa.select(
                column.label("cell"),
                HeatmapContribution.species_id,
                HeatmapContribution.month,
                sa.func.max(HeatmapContribution.category_code).label("category_code"),
                sa.func.bool_or(HeatmapContribution.is_sensitive).label("is_sensitive"),
                sa.func.count().label("observations"),
                sa.func.max(HeatmapContribution.observed_at).label("last_observed_at"),
            )
            .where(column.is_not(None))
            .group_by(column, HeatmapContribution.species_id, HeatmapContribution.month)
        )
        for row in rows:
            expected[(resolution, row.cell, row.species_id, row.month)] = HeatmapRow(
                row.category_code, row.is_sensitive, row.observations, row.last_observed_at
            )
    return expected


async def contribution_ids(session: AsyncSession) -> set[uuid.UUID]:
    """The observations that currently feed the heatmap."""
    return set(await session.scalars(sa.select(HeatmapContribution.observation_id)))
