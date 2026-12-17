"""Personal discovery journal (agenda) database models.

Tables: ``journal_entries``.

The journal is a read-optimised projection of verified observations, written
by an idempotent event consumer (``observation_id`` is unique, so a redelivered
event cannot add a second entry). Taxonomic grouping and "first sighting of
this species" are answered from here without touching ``observations``.

``visibility`` is the observation's content visibility when it was verified:
other users' journal views filter on it in SQL (public entries, plus
followers-only ones for accepted followers; private entries never), before
keyset pagination over ``ix_journal_entries_user_visibility_observed_at``.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.enums import ContentVisibility
from app.core.orm import CreatedAtMixin, UUIDPrimaryKeyMixin, str_enum


class JournalEntry(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One verified observation in its owner's discovery journal."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        sa.Index("ix_journal_entries_user_id_observed_at", "user_id", "observed_at"),
        sa.Index(
            "ix_journal_entries_user_id_category_code", "user_id", "category_code", "observed_at"
        ),
        sa.Index("ix_journal_entries_user_id_species_id", "user_id", "species_id"),
        # Journal pages of a user filtered by what the viewer may see, newest first.
        sa.Index(
            "ix_journal_entries_user_visibility_observed_at",
            "user_id",
            "visibility",
            sa.text("observed_at DESC"),
            sa.text("id DESC"),
        ),
        # Exactly one entry per user and species is marked as the first sighting.
        sa.Index(
            "uq_journal_entries_first_species",
            "user_id",
            "species_id",
            unique=True,
            postgresql_where=sa.text("is_first_of_species"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="CASCADE"), unique=True
    )
    species_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="RESTRICT"), index=True
    )
    # Denormalised from the species for taxonomic grouping. Indexed so that the
    # ON UPDATE CASCADE of a category rename does not scan the whole journal.
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    observed_at: Mapped[datetime]
    is_first_of_species: Mapped[bool] = mapped_column(
        default=False, server_default=sa.text("false")
    )
    # Added by revision 0004 (ALTER TABLE appends it after ``created_at``); the
    # sort order keeps ``metadata.create_all`` in the same column order.
    visibility: Mapped[ContentVisibility] = mapped_column(
        str_enum(ContentVisibility, name="visibility"), sort_order=200
    )
