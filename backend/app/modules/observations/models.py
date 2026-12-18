"""Observation database models.

Tables: ``observations``, ``verification_logs``.

Location privacy (FOG-6):

* ``raw_location`` (exact GPS point) and ``altitude_m`` (GPS altitude, which
  with a public elevation model narrows a generalised cell down to a contour
  band) are sensitive columns (deferred + raiseload), read by the
  verification workers. For sensitive species the expert panel gets derived
  information only (H3 cell, habitat-match result and distance), never the
  raw point.
* Everything other users see derives from ``public_location``,
  ``public_altitude_m`` and ``generalized_grid_id``, computed by the service
  on the H3 grid: resolution 6 at most for sensitive species, 7 for
  user-generalised locations.
* ``requested_location_visibility`` is the user's choice and
  ``location_visibility`` the effective one; the effective value is never
  less private than the request, so re-generalising (a species becoming
  sensitive, or no longer being so) can always be reverted to the user's
  choice.
* ``is_location_sensitive`` is a snapshot of the sensitivity of the species
  the observation is attributed to (``species_encyclopedia``, same column
  name). Services set it at upload (from the suggested species), after
  prediction and on verification, and fail closed: until the species is
  known the location is generalised as if it were sensitive. A CHECK makes a
  sensitive observation with an exact location or a finer cell impossible.
  Changes of a species' sensitivity are propagated by a domain event and a
  re-generalisation worker (Phase 2), not by a cross-module trigger.
* ``generalized_grid_id`` is set even for hidden locations so that
  aggregation never needs the raw point. Serialisers must therefore never
  output it (nor any cell derived from it) when ``location_visibility`` is
  ``hidden``; only ``public_location`` is null-guarded by the schema.

``verification_logs`` is the explainable audit trail of the hybrid
verification pipeline: one row per rule evaluation, never updated, ordered by
``(attempt, seq)``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from geoalchemy2 import WKBElement
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.geo import H3_MAX_RESOLUTION, MAX_SENSITIVE_H3_RESOLUTION
from app.core.orm import (
    CreatedAtMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    geometry,
    gist_index,
    h3_cell_at_resolution_sql,
    sensitive_column,
    str_enum,
)
from app.modules.observations.enums import (
    LocationSource,
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)


class Observation(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A photographed nature subject at a place and time, with its verification state.

    Optimistically locked through ``version_id``: when two experts decide on the
    same observation concurrently, the second commit fails instead of silently
    overwriting the first decision.
    """

    __tablename__ = "observations"
    __table_args__ = (
        sa.CheckConstraint(
            "status <> 'verified' OR species_id IS NOT NULL", name="verified_has_species"
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejected_has_reason"
        ),
        sa.CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1", name="confidence_score_range"
        ),
        sa.CheckConstraint(
            f"grid_resolution BETWEEN 0 AND {H3_MAX_RESOLUTION}", name="grid_resolution_range"
        ),
        sa.CheckConstraint(
            h3_cell_at_resolution_sql("generalized_grid_id", "grid_resolution"),
            name="grid_id_matches_resolution",
        ),
        sa.CheckConstraint("verification_attempts >= 0", name="verification_attempts_non_negative"),
        sa.CheckConstraint(
            "(location_visibility = 'hidden') = (public_location IS NULL)",
            name="public_location_matches_visibility",
        ),
        sa.CheckConstraint(
            "location_visibility = 'exact' OR public_altitude_m IS NULL",
            name="public_altitude_only_when_exact",
        ),
        # Ordering exact < generalized < hidden: the platform may hide more
        # than the user asked for, never less.
        sa.CheckConstraint(
            "requested_location_visibility = 'exact' OR location_visibility = 'hidden'"
            " OR location_visibility = requested_location_visibility",
            name="visibility_honours_request",
        ),
        sa.CheckConstraint(
            "NOT is_location_sensitive OR (location_visibility <> 'exact'"
            f" AND grid_resolution <= {MAX_SENSITIVE_H3_RESOLUTION})",
            name="sensitive_location_generalized",
        ),
        gist_index("observations", "raw_location"),
        gist_index("observations", "public_location"),
        sa.Index("ix_observations_user_id_created_at", "user_id", "created_at"),
        sa.Index("ix_observations_species_id_observed_at", "species_id", "observed_at"),
        sa.Index("ix_observations_status_created_at", "status", "created_at"),
        sa.Index(
            "ix_observations_review_queue",
            "created_at",
            postgresql_where=sa.text("status = 'expert_review' AND deleted_at IS NULL"),
        ),
        # Keyset pages in change order for the verification reconcile task:
        # the recent pass of the photo visibility repair and the stuck
        # observation lease read (updated_at, id) ranges instead of scanning
        # and sorting the whole table on every run.
        sa.Index("ix_observations_updated_at_id", "updated_at", "id"),
        # A user's verified species and counts (badges, contest backfills).
        sa.Index(
            "ix_observations_user_verified",
            "user_id",
            "species_id",
            postgresql_where=sa.text("status = 'verified' AND deleted_at IS NULL"),
        ),
    )

    # RESTRICT: scientific data outlives accounts (KVKK anonymisation keeps the
    # tombstone user row instead of deleting it).
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="RESTRICT"))
    # Primary photo; one observation per uploaded asset.
    media_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="RESTRICT"), unique=True
    )
    # Category chosen by the user at upload.
    category_code: Mapped[str | None] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    user_suggested_species_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="SET NULL"), index=True
    )
    # Top-1 prediction of the visual recognition model.
    predicted_species_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="SET NULL"), index=True
    )
    # Final identification, set on verification.
    species_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="RESTRICT")
    )
    status: Mapped[ObservationStatus] = mapped_column(
        str_enum(ObservationStatus, name="status"),
        default=ObservationStatus.PENDING,
        server_default=ObservationStatus.PENDING.value,
    )
    confidence_score: Mapped[float | None]
    rejection_reason: Mapped[RejectionReason | None] = mapped_column(
        str_enum(RejectionReason, name="rejection_reason")
    )
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="SET NULL"), index=True
    )

    raw_location: Mapped[WKBElement] = sensitive_column(geometry("POINT"))
    coordinate_uncertainty_m: Mapped[float | None]
    # GPS altitude in metres; as location-revealing as the point itself.
    altitude_m: Mapped[float | None] = sensitive_column(sa.Float())
    # Altitude other users may see: only for exact locations (NULL otherwise).
    public_altitude_m: Mapped[float | None] = mapped_column(sa.Float())
    location_source: Mapped[LocationSource] = mapped_column(
        str_enum(LocationSource, name="location_source")
    )
    # Snapshot of the attributed species' sensitivity (see the module docstring).
    is_location_sensitive: Mapped[bool] = mapped_column(
        default=False, server_default=sa.text("false")
    )
    # What the user asked for; ``location_visibility`` is what is applied.
    requested_location_visibility: Mapped[LocationVisibility] = mapped_column(
        str_enum(LocationVisibility, name="requested_location_visibility")
    )
    location_visibility: Mapped[LocationVisibility] = mapped_column(
        str_enum(LocationVisibility, name="location_visibility")
    )
    # H3 cell (as int64) at ``grid_resolution``; set even for hidden locations so
    # that aggregation (heatmap, regional queries) never needs the raw point.
    # Never serialised for hidden locations (see the module docstring).
    generalized_grid_id: Mapped[int] = mapped_column(sa.BigInteger(), index=True)
    grid_resolution: Mapped[int] = mapped_column(sa.SmallInteger())
    # Exact point, H3 cell centre when generalised, NULL when hidden.
    public_location: Mapped[WKBElement | None] = mapped_column(geometry("POINT"))

    observed_at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(sa.String(2000))
    visibility: Mapped[ContentVisibility] = mapped_column(
        str_enum(ContentVisibility, name="visibility"),
        default=ContentVisibility.PUBLIC,
        server_default=ContentVisibility.PUBLIC.value,
    )

    verification_method: Mapped[VerificationMethod | None] = mapped_column(
        str_enum(VerificationMethod, name="verification_method")
    )
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    verified_at: Mapped[datetime | None]
    verification_attempts: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    last_verification_error: Mapped[str | None] = mapped_column(sa.Text())
    # Maintained by the ORM (``version_id_col``); the server default covers raw SQL inserts.
    version_id: Mapped[int] = mapped_column(server_default=sa.text("1"))

    verification_logs: Mapped[list[VerificationLog]] = relationship(
        back_populates="observation",
        lazy="raise",
        passive_deletes=True,
        # Explicit step order: created_at is the transaction time (equal for
        # every row of a run) and ids from different workers are not ordered.
        order_by="[VerificationLog.attempt, VerificationLog.seq]",
    )

    __mapper_args__ = {**Base.__mapper_args__, "version_id_col": version_id}


class VerificationLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Result of one verification rule for one attempt (explainable decision).

    Re-running the pipeline appends rows with a higher ``attempt``, so every
    decision stays traceable to the rule version that produced it. ``seq``
    numbers the steps of one attempt in execution order.
    """

    __tablename__ = "verification_logs"
    __table_args__ = (
        sa.UniqueConstraint("observation_id", "attempt", "seq"),
        sa.CheckConstraint("seq >= 0", name="seq_non_negative"),
        sa.CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        sa.CheckConstraint("weight >= 0", name="weight_non_negative"),
        sa.CheckConstraint("duration_ms >= 0", name="duration_ms_non_negative"),
        sa.Index("ix_verification_logs_observation_id_created_at", "observation_id", "created_at"),
    )

    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="CASCADE")
    )
    attempt: Mapped[int] = mapped_column(sa.SmallInteger(), default=1, server_default=sa.text("1"))
    # Position of the step within its attempt, assigned by the pipeline.
    seq: Mapped[int] = mapped_column(sa.SmallInteger())
    step: Mapped[VerificationStep] = mapped_column(str_enum(VerificationStep, name="step"))
    rule_name: Mapped[str] = mapped_column(sa.String(64))
    rule_version: Mapped[str] = mapped_column(sa.String(32))
    outcome: Mapped[StepOutcome] = mapped_column(str_enum(StepOutcome, name="outcome"))
    score: Mapped[float | None]
    weight: Mapped[float | None]
    explanation: Mapped[str | None] = mapped_column(sa.Text())
    details: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    duration_ms: Mapped[int | None]
    # Deciding expert of an ``expert_decision`` step.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    observation: Mapped[Observation] = relationship(
        back_populates="verification_logs", lazy="raise"
    )
