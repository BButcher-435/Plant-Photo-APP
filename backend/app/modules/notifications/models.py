"""Notification database models.

Tables: ``notifications``.

Notifications are created by event consumers. ``dedupe_key`` (derived from
the source event) makes creation idempotent under at-least-once delivery.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.orm import CreatedAtMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.notifications.enums import NotificationKind


class Notification(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """An in-app notification for one recipient."""

    __tablename__ = "notifications"
    __table_args__ = (
        # NULL keys are distinct, so notifications without a key are not limited.
        sa.UniqueConstraint("user_id", "dedupe_key"),
        sa.Index("ix_notifications_user_id_created_at", "user_id", "created_at"),
        sa.Index("ix_notifications_unread", "user_id", postgresql_where=sa.text("read_at IS NULL")),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[NotificationKind] = mapped_column(str_enum(NotificationKind, name="kind"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Template variables for the client (ids, names, counts).
    payload: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    dedupe_key: Mapped[str | None] = mapped_column(sa.String(128))
    read_at: Mapped[datetime | None]
