"""Species encyclopedia database models.

Tables: ``taxon_categories``, ``species_encyclopedia``, ``species_media``.

The encyclopedia is the reference every verified observation points to. It
also covers non-biological subjects (rocks, mountains), so the taxonomy
columns are nullable. ``is_location_sensitive`` is a generated column: the
single source of truth for "coordinates of this species must be generalised"
(FOG-6), so the rule cannot drift between services and workers. Observations
and heatmap cells carry snapshots of it (``observations.is_location_sensitive``,
``heatmap_cells.is_sensitive``), each bounded by a CHECK constraint; when it
changes, services re-generalise the affected rows from a domain event.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from geoalchemy2 import WKBElement
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.orm import (
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    geometry,
    gist_index,
    str_enum,
)
from app.modules.species.enums import EntityKind, IucnStatus, TaxonRank

# COALESCE: ``NULL = ANY (...)`` is NULL, which would make the column NULL for
# every species without an IUCN assessment. ``= ANY (ARRAY[...])`` rather than
# ``IN (...)``: it is the form PostgreSQL stores, so Alembic can recognise the
# reflected expression as unchanged instead of warning on every autogenerate.
_LOCATION_SENSITIVE_SQL = (
    "is_endemic OR is_protected OR COALESCE(iucn_status = ANY (ARRAY['VU', 'EN', 'CR']), false)"
)


class TaxonCategory(Base):
    """Photo category chosen at upload (plant, flower, tree, animal, ...).

    A lookup table rather than an enum, so a new category is a data change and
    not a code change (Open/Closed). Rows are seeded by the migration.
    """

    __tablename__ = "taxon_categories"

    code: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    name_tr: Mapped[str] = mapped_column(sa.String(64))
    name_en: Mapped[str] = mapped_column(sa.String(64))
    kind: Mapped[EntityKind] = mapped_column(str_enum(EntityKind, name="kind"))
    icon_key: Mapped[str | None] = mapped_column(sa.String(512))
    sort_order: Mapped[int] = mapped_column(
        sa.SmallInteger(), default=0, server_default=sa.text("0")
    )
    is_active: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))


class Species(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Encyclopedia entry (species, rock type or landform)."""

    __tablename__ = "species_encyclopedia"
    __table_args__ = (
        sa.CheckConstraint(
            "active_months IS NULL OR "
            "active_months <@ ARRAY[1,2,3,4,5,6,7,8,9,10,11,12]::smallint[]",
            name="active_months_valid",
        ),
        sa.CheckConstraint("rarity_score >= 0 AND rarity_score <= 1", name="rarity_score_range"),
        gist_index("species_encyclopedia", "habitat_polygon"),
        sa.Index(
            "ix_species_encyclopedia_sensitive",
            "category_code",
            postgresql_where=sa.text("is_location_sensitive"),
        ),
        # Trigram indexes: typo-tolerant, substring search over names (pg_trgm).
        sa.Index(
            "ix_species_encyclopedia_scientific_name_trgm",
            "scientific_name",
            postgresql_using="gin",
            postgresql_ops={"scientific_name": "gin_trgm_ops"},
        ),
        sa.Index(
            "ix_species_encyclopedia_common_name_tr_trgm",
            "common_name_tr",
            postgresql_using="gin",
            postgresql_ops={"common_name_tr": "gin_trgm_ops"},
        ),
    )

    scientific_name: Mapped[str] = mapped_column(sa.String(255), unique=True)
    common_name_tr: Mapped[str | None] = mapped_column(sa.String(255))
    common_name_en: Mapped[str | None] = mapped_column(sa.String(255))
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    # NULL for entries without a Linnaean taxonomy (rocks, landforms).
    taxon_rank: Mapped[TaxonRank | None] = mapped_column(str_enum(TaxonRank, name="taxon_rank"))
    kingdom: Mapped[str | None] = mapped_column(sa.String(128))
    phylum: Mapped[str | None] = mapped_column(sa.String(128))
    class_name: Mapped[str | None] = mapped_column(sa.String(128))
    order_name: Mapped[str | None] = mapped_column(sa.String(128))
    family: Mapped[str | None] = mapped_column(sa.String(128))
    genus: Mapped[str | None] = mapped_column(sa.String(128))
    description: Mapped[str | None] = mapped_column(sa.Text())
    is_endemic: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    is_protected: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    iucn_status: Mapped[IucnStatus | None] = mapped_column(str_enum(IucnStatus, name="iucn_status"))
    endemic_region: Mapped[str | None] = mapped_column(sa.String(128))
    # Distribution / endemic range (for landforms: the extent). Input of the
    # habitat-match verification rule.
    habitat_polygon: Mapped[WKBElement | None] = mapped_column(geometry("MULTIPOLYGON"))
    # Months (1-12) in which the subject is observable (flowering, activity).
    active_months: Mapped[list[int] | None] = mapped_column(ARRAY(sa.SmallInteger()))
    # 0 = common .. 1 = very rare; weights contest scores and badges.
    rarity_score: Mapped[float] = mapped_column(default=0.0, server_default=sa.text("0"))
    # Identifiers in external databases: gbif_key, inat_taxon_id, wikidata_qid, ...
    external_refs: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    is_location_sensitive: Mapped[bool] = mapped_column(
        sa.Computed(_LOCATION_SENSITIVE_SQL, persisted=True)
    )
    is_active: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    media: Mapped[list[SpeciesMedia]] = relationship(
        back_populates="species",
        lazy="raise",
        passive_deletes=True,
        order_by="SpeciesMedia.sort_order",
    )


class SpeciesMedia(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Curated reference image of an encyclopedia entry, with licence attribution."""

    __tablename__ = "species_media"
    __table_args__ = (
        # At most one cover image per entry.
        sa.Index(
            "uq_species_media_primary",
            "species_id",
            unique=True,
            postgresql_where=sa.text("is_primary"),
        ),
        # One encyclopedia image per media asset. UNIQUE admits any number of
        # NULLs, and its index also covers the foreign key.
        sa.UniqueConstraint("media_id"),
    )

    species_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="CASCADE"), index=True
    )
    # Object key in the public bucket.
    object_key: Mapped[str] = mapped_column(sa.String(512))
    source_url: Mapped[str | None] = mapped_column(sa.String(1024))
    license: Mapped[str | None] = mapped_column(sa.String(64))
    attribution: Mapped[str | None] = mapped_column(sa.String(255))
    is_primary: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    sort_order: Mapped[int] = mapped_column(
        sa.SmallInteger(), default=0, server_default=sa.text("0")
    )
    # The image's media asset (purpose ``species_reference``): its hashes and
    # embedding make the duplicate check recognise observation photos copied
    # from the encyclopedia or the internet. NULL for an image curated without
    # an asset, or once the asset is deleted. Added by revision 0002, whose
    # ALTER TABLE appends it after ``created_at``; the sort order keeps
    # ``metadata.create_all`` in the same column order.
    media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL"), sort_order=200
    )

    species: Mapped[Species] = relationship(back_populates="media", lazy="raise")
