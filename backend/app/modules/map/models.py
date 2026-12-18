"""Map database models.

Tables: ``heatmap_cells``, ``heatmap_contributions``.

Observation counts pre-aggregated per H3 cell, species and month. The heatmap
and "discoverable here this month" read only ``heatmap_cells``, never raw
coordinates (FOG-6); it is maintained from verified-observation events.

Rows of location-sensitive species (``is_sensitive``) exist only at H3
resolution 6 or coarser: a CHECK constraint rejects finer cells, whatever the
aggregation job is configured to produce.

``heatmap_contributions`` is the ledger behind the counts: one row per
observation that feeds the heatmap, with its cell at each candidate heatmap
resolution (derived from the observation's stored, already generalised cell,
never from the raw point). A count is ``count(*)`` over the contributions of
a (species, month, cell), so it is exact, recomputable after any failure and
unaffected by the order in which verifications and deletions arrive.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.geo import H3_MAX_RESOLUTION, MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import CreatedAtMixin, h3_cell_at_resolution_sql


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


class HeatmapContribution(CreatedAtMixin, Base):
    """One observation's contribution to the heatmap counts (the count ledger).

    ``cell_r4``, ``cell_r5`` and ``cell_r6`` are the ancestors of the
    observation's stored cell at resolutions 4, 5 and 6. A stored cell coarser
    than a resolution contributes only to the resolutions it covers: the finer
    columns are NULL (a NULL satisfies its CHECK; a finer cell is never
    present without the coarser one). ``is_sensitive`` is the observation's
    sensitivity snapshot when it was counted; ``month`` is the UTC month of
    ``observed_at``.
    """

    __tablename__ = "heatmap_contributions"
    __table_args__ = (
        sa.CheckConstraint("month BETWEEN 1 AND 12", name="month_range"),
        sa.CheckConstraint(h3_cell_at_resolution_sql("cell_r4", "4"), name="cell_r4_resolution"),
        sa.CheckConstraint(h3_cell_at_resolution_sql("cell_r5", "5"), name="cell_r5_resolution"),
        sa.CheckConstraint(h3_cell_at_resolution_sql("cell_r6", "6"), name="cell_r6_resolution"),
        sa.CheckConstraint("cell_r6 IS NULL OR cell_r5 IS NOT NULL", name="cells_nested"),
        # Recomputing one heatmap row counts the contributions of its group.
        sa.Index(
            "ix_heatmap_contributions_species_id_month_cell_r4", "species_id", "month", "cell_r4"
        ),
        sa.Index(
            "ix_heatmap_contributions_species_id_month_cell_r5", "species_id", "month", "cell_r5"
        ),
        sa.Index(
            "ix_heatmap_contributions_species_id_month_cell_r6", "species_id", "month", "cell_r6"
        ),
    )

    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="CASCADE"), primary_key=True
    )
    species_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="CASCADE")
    )
    # The species' category (the heatmap rows denormalise it for filters).
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    month: Mapped[int] = mapped_column(sa.SmallInteger())
    cell_r4: Mapped[int] = mapped_column(sa.BigInteger())
    cell_r5: Mapped[int | None] = mapped_column(sa.BigInteger())
    cell_r6: Mapped[int | None] = mapped_column(sa.BigInteger())
    is_sensitive: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    observed_at: Mapped[datetime]
