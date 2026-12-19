"""Badge database models.

Tables: ``badges``, ``user_badges``.

Badges are data, not code: ``rule_type`` names a strategy of the badge rule
engine and ``rule_params`` configures it, so a new badge or threshold is an
INSERT rather than a deployment; only a new kind of rule needs code (FOG-8).
Awards are idempotent: ``UNIQUE (user_id, badge_id, context_key)`` lets the
badge worker process the same domain event more than once safely. A
moderator's revocation keeps the row (``revoked_at``, ``revoked_by_id``), so
the unique constraint keeps blocking a re-award; award listings exclude
revoked rows. The default catalogue is ``app.modules.badges.catalogue``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.orm import TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.badges.enums import BadgeTier


class Badge(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Badge definition (catalogue entry)."""

    __tablename__ = "badges"

    code: Mapped[str] = mapped_column(sa.String(64), unique=True)
    name_tr: Mapped[str] = mapped_column(sa.String(120))
    name_en: Mapped[str] = mapped_column(sa.String(120))
    description_tr: Mapped[str | None] = mapped_column(sa.Text())
    description_en: Mapped[str | None] = mapped_column(sa.Text())
    # Object key in the public bucket.
    icon_key: Mapped[str | None] = mapped_column(sa.String(512))
    tier: Mapped[BadgeTier] = mapped_column(str_enum(BadgeTier, name="tier"))
    # Strategy key of the rule engine (e.g. ``unique_species_count``); a plain
    # string rather than an enum so that adding a rule needs no migration.
    rule_type: Mapped[str] = mapped_column(sa.String(64), index=True)
    rule_params: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    is_repeatable: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))
    sort_order: Mapped[int] = mapped_column(
        sa.SmallInteger(), default=0, server_default=sa.text("0")
    )


class UserBadge(UUIDPrimaryKeyMixin, Base):
    """A badge awarded to a user (revoked by a moderator when ``revoked_at`` is set)."""

    __tablename__ = "user_badges"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "badge_id", "context_key"),
        sa.Index("ix_user_badges_user_id_awarded_at", "user_id", "awarded_at"),
        # The revoker is kept only with a revocation (SET NULL may clear it later).
        sa.CheckConstraint(
            "revoked_by_id IS NULL OR revoked_at IS NOT NULL", name="revoker_has_revocation"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    badge_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("badges.id", ondelete="RESTRICT"), index=True
    )
    # '' for one-off badges, a discriminator (e.g. the contest id) for repeatable
    # ones. NOT NULL on purpose: NULLs never collide in a UNIQUE constraint.
    context_key: Mapped[str] = mapped_column(sa.String(128), default="", server_default="")
    contest_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("contests.id", ondelete="SET NULL"), index=True
    )
    # Domain event that triggered the award (audit trail).
    source_event_id: Mapped[uuid.UUID | None]
    awarded_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    # Moderator revocation (revision 0004 appends both columns).
    revoked_at: Mapped[datetime | None] = mapped_column(sort_order=200)
    revoked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True, sort_order=201
    )

    badge: Mapped[Badge] = relationship(lazy="raise")
