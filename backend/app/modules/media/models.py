"""Media database models.

Tables: ``media_assets``, ``media_embeddings``.

``media_assets`` is the single registry of every uploaded binary, whatever
feature it belongs to; other modules reference it by id only. Originals live in
the private bucket (``ingested/`` key space) and are only read server-side.
Server-generated EXIF-stripped derivatives (``variants``) go to the public
bucket only for public content and system assets; derivatives of direct
messages and of followers-only or private content stay in the private bucket
and are served through short-lived presigned URLs (see
``app.core.storage.derivative_bucket``). Raw EXIF can contain GPS coordinates
and is therefore a sensitive column (FOG-6).

Embeddings and model versions (FOG-8): distances between vectors of
different models are meaningless, and pgvector applies a ``WHERE
model_version = ...`` filter only after the HNSW scan, so one index over every
version returns far fewer than ``k`` rows for a minority version. Each model
version therefore has its own *partial* HNSW index:

* ``EMBEDDING_MODEL_VERSIONS`` lists the versions that have an index; the
  model declares one per entry (``embedding_hnsw_index``).
* A new version ships a migration that creates its index with
  ``CREATE INDEX CONCURRENTLY`` inside ``op.get_context().autocommit_block()``
  (the table is large and live by then), next to the version added here.
  Retiring a version drops its index the same way.
* Similarity queries filter with ``embedding_version_clause(version)``, which
  renders the version as a literal: the planner only uses a partial index
  when the predicate is provably implied, which a bind parameter in a generic
  (prepared) plan is not.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.orm import (
    CreatedAtMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    sensitive_column,
    str_enum,
)
from app.modules.media.enums import MediaPurpose, MediaStatus

EMBEDDING_DIM = 512

# Version written by the current embedding model; searched by default.
EMBEDDING_MODEL_VERSION = "v1"
# Every version with a partial HNSW index (current first).
EMBEDDING_MODEL_VERSIONS: tuple[str, ...] = (EMBEDDING_MODEL_VERSION,)

# Versions end up in index names and SQL literals: keep them identifier-safe.
_MODEL_VERSION_PATTERN = re.compile(r"[a-z0-9_]{1,24}")


def _checked_model_version(version: str) -> str:
    if not _MODEL_VERSION_PATTERN.fullmatch(version):
        msg = f"embedding model version {version!r} must match {_MODEL_VERSION_PATTERN.pattern}"
        raise ValueError(msg)
    return version


def embedding_hnsw_index(version: str) -> sa.Index:
    """Partial HNSW index (cosine distance) over the embeddings of one model version."""
    version = _checked_model_version(version)
    return sa.Index(
        f"ix_media_embeddings_{version}_hnsw",
        "embedding",
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text(f"model_version = '{version}'"),
    )


class MediaAsset(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """One uploaded binary (original object plus its derivatives)."""

    __tablename__ = "media_assets"
    __table_args__ = (
        sa.UniqueConstraint("bucket", "object_key"),
        sa.CheckConstraint("byte_size >= 0", name="byte_size_non_negative"),
        sa.CheckConstraint(
            "(width IS NULL OR width > 0) AND (height IS NULL OR height > 0)",
            name="dimensions_positive",
        ),
        sa.CheckConstraint(
            "objects_purged_at IS NULL OR status = 'deleted'", name="objects_purged_when_deleted"
        ),
        # Discarded assets whose objects the media GC has not removed yet.
        sa.Index(
            "ix_media_assets_discarded",
            "deleted_at",
            postgresql_where=sa.text("status = 'deleted' AND objects_purged_at IS NULL"),
        ),
        # Post, message and avatar uploads never attached (the GC discards them).
        sa.Index(
            "ix_media_assets_unattached",
            "created_at",
            postgresql_where=sa.text(
                "attached_at IS NULL AND status <> 'deleted' "
                "AND purpose IN ('post', 'message', 'avatar')"
            ),
        ),
        # Attached post, message and avatar media whose original is still stored.
        sa.Index(
            "ix_media_assets_original_pending",
            "attached_at",
            postgresql_where=sa.text(
                "attached_at IS NOT NULL AND original_purged_at IS NULL "
                "AND purpose IN ('post', 'message', 'avatar')"
            ),
        ),
    )

    # NULL for system assets (badge icons, contest covers).
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[MediaPurpose] = mapped_column(str_enum(MediaPurpose, name="purpose"))
    status: Mapped[MediaStatus] = mapped_column(
        str_enum(MediaStatus, name="status"),
        default=MediaStatus.PENDING_UPLOAD,
        server_default=MediaStatus.PENDING_UPLOAD.value,
    )
    bucket: Mapped[str] = mapped_column(sa.String(63))
    object_key: Mapped[str] = mapped_column(sa.String(512))
    content_type: Mapped[str] = mapped_column(sa.String(100))
    byte_size: Mapped[int | None] = mapped_column(sa.BigInteger())
    width: Mapped[int | None]
    height: Mapped[int | None]
    # Hex SHA-256 of the original: exact-duplicate detection.
    sha256: Mapped[str | None] = mapped_column(sa.String(64), index=True)
    # 64-bit perceptual / difference hashes (near-duplicate detection), stored
    # as signed BIGINT because PostgreSQL has no unsigned 64-bit integer.
    phash: Mapped[int | None] = mapped_column(sa.BigInteger(), index=True)
    dhash: Mapped[int | None] = mapped_column(sa.BigInteger())
    # Derivative placements, e.g.
    # {"thumb_256": {"bucket": "public", "key": "derived/observation/..."}}.
    # The bucket is "public" or "originals" (see app.core.storage.derivative_bucket).
    variants: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    exif: Mapped[dict[str, Any] | None] = sensitive_column()
    # EXIF DateTimeOriginal.
    captured_at: Mapped[datetime | None]
    # The ingested original was deleted; only the EXIF-free derivatives remain.
    original_purged_at: Mapped[datetime | None] = mapped_column(sort_order=200)
    # A discarded asset's objects (original and derivatives) were deleted by the GC.
    objects_purged_at: Mapped[datetime | None] = mapped_column(sort_order=201)
    # A post, message or avatar referenced this asset (unattached ones are discarded).
    attached_at: Mapped[datetime | None] = mapped_column(sort_order=202)


class MediaEmbedding(CreatedAtMixin, Base):
    """Image embedding of a media asset (visual similarity search).

    Keyed by model version so that a model upgrade can re-embed in the
    background while search keeps using the previous version.
    """

    __tablename__ = "media_embeddings"
    __table_args__ = tuple(embedding_hnsw_index(version) for version in EMBEDDING_MODEL_VERSIONS)

    media_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True
    )
    model_version: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    model_name: Mapped[str] = mapped_column(sa.String(64))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))


def embedding_version_clause(version: str = EMBEDDING_MODEL_VERSION) -> sa.ColumnElement[bool]:
    """``model_version = '<version>'`` with the version inlined as a literal.

    Required in every similarity query so that the version's partial HNSW
    index is usable (see the module docstring).
    """
    literal = sa.literal(_checked_model_version(version), sa.String(32), literal_execute=True)
    return MediaEmbedding.model_version == literal
