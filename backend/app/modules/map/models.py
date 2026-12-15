"""Map database models.

Tables: ``heatmap_cells``.

Observation counts pre-aggregated per H3 cell, species and month. The heatmap
and "discoverable here this month" read only this table, never raw coordinates
(FOG-6); it is maintained from verified-observation events.

Rows of location-sensitive species (``is_sensitive``) exist only at H3
resolution 6 or coarser: a CHECK constraint rejects finer cells, whatever the
aggregation job is configured to produce.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.geo import H3_MAX_RESOLUTION, MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import h3_cell_at_resolution_sql


class HeatmapCell(Base):
    """Verified observation count of one species in one H3 cell for one month."""

    __tablename__ = "heatmap_cells"
    __table_args__ = (
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month_range"),
        sa.CheckConstraint(
            f"resolution BETWEEN 0 AND {H3_MAX_RESOLUTION}", name="resolution_range"
        ),
        sa.CheckConstraint(
            h3_cell_at_resolution_sql("h3_index", "resolution"),
            name="h3_index_matches_resolution",
        ),
        sa.CheckConstraint(
            f"NOT is_sensitive OR resolution <= {MAX_SENSITIVE_H3_RESOLUTION}",
            name="sensitive_resolution_limit",
        ),
        sa.CheckConstraint("observation_count >= 0", name="observation_count_non_negative"),
        sa.Index("ix_heatmap_cells_species_id_resolution", "species_id", "resolution"),
        sa.Index("ix_heatmap_cells_resolution_month", "resolution", "month"),
    )

    resolution: Mapped[int] = mapped_column(sa.SmallInteger(), primary_key=True)
    # H3 cell index as int64 (H3 indexes fit in 63 bits).
    h3_index: Mapped[int] = mapped_column(sa.BigInteger(), primary_key=True)
    species_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="CASCADE"), primary_key=True
    )
    month: Mapped[int] = mapped_column(sa.SmallInteger(), primary_key=True)
    # Denormalised from the species so map filters need no join.
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    # Denormalised from the species' ``is_location_sensitive``.
    is_sensitive: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    observation_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    last_observed_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(
        server_default=sa.func.now(), onupdate=sa.func.now()
    )
