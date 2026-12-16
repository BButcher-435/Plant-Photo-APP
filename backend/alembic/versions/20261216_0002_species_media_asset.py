"""Link curated species reference images to their media assets.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16 09:00:00.000000+00:00

``species_media.media_id`` references the ``media_assets`` row (purpose
``species_reference``) of an encyclopedia image. The asset carries the
image's hashes and embedding, so the duplicate check of the verification
pipeline recognises observation photos copied from the encyclopedia or the
internet.

* Nullable: images curated without an asset stay valid, and deleting an asset
  only unlinks the image (``ON DELETE SET NULL``).
* A plain unique constraint: one encyclopedia image per asset. UNIQUE admits
  any number of NULLs, and its index covers the foreign key, so no other
  index is created.

Locking: adding a nullable column without a default only changes the catalog.
The unique index is built over ``species_media`` (curated reference data, a
small table), and the foreign key's validation only reads ``species_media``,
whose new column is still NULL everywhere: the stronger locks the migration
takes are held for moments. ``env.py``'s lock timeout still applies.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("species_media", sa.Column("media_id", sa.UUID(), nullable=True))
    op.create_unique_constraint(op.f("uq_species_media_media_id"), "species_media", ["media_id"])
    op.create_foreign_key(
        op.f("fk_species_media_media_id_media_assets"),
        "species_media",
        "media_assets",
        ["media_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_species_media_media_id_media_assets"), "species_media", type_="foreignkey"
    )
    op.drop_constraint(op.f("uq_species_media_media_id"), "species_media", type_="unique")
    op.drop_column("species_media", "media_id")
