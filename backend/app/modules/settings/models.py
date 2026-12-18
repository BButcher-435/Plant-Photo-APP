"""Settings database models.

Tables: ``user_settings``, ``support_tickets``.

Preferences are kept out of ``users`` so that the auth module only owns
credentials and authorisation state. Both tables hold personal data: the
account service deletes them on KVKK anonymisation (``ON DELETE CASCADE`` is
the safety net for an administrative hard delete).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.enums import LocationVisibility
from app.core.orm import TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.settings.enums import (
    MessagePermission,
    ProfileVisibility,
    SupportCategory,
    ThemePreference,
    TicketStatus,
)


class UserSettings(TimestampMixin, Base):
    """Privacy and preference settings of one user (1:1 with ``users``)."""

    __tablename__ = "user_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    profile_visibility: Mapped[ProfileVisibility] = mapped_column(
        str_enum(ProfileVisibility, name="profile_visibility"),
        default=ProfileVisibility.PUBLIC,
        server_default=ProfileVisibility.PUBLIC.value,
    )
    # Default exposure of the user's new observations. Sensitive species are
    # always generalised server-side, whatever this preference says (FOG-6).
    location_precision: Mapped[LocationVisibility] = mapped_column(
        str_enum(LocationVisibility, name="location_precision"),
        default=LocationVisibility.EXACT,
        server_default=LocationVisibility.EXACT.value,
    )
    messages_from: Mapped[MessagePermission] = mapped_column(
        str_enum(MessagePermission, name="messages_from"),
        default=MessagePermission.FOLLOWERS,
        server_default=MessagePermission.FOLLOWERS.value,
    )
    show_in_leaderboards: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))
    show_journal_publicly: Mapped[bool] = mapped_column(
        default=True, server_default=sa.text("true")
    )
    # Per kind / channel switches, e.g. {"post_liked": {"push": false}}. JSONB so
    # that a new notification kind needs no migration.
    notification_preferences: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    language: Mapped[str] = mapped_column(sa.String(8), default="tr", server_default="tr")
    theme: Mapped[ThemePreference] = mapped_column(
        str_enum(ThemePreference, name="theme"),
        default=ThemePreference.SYSTEM,
        server_default=ThemePreference.SYSTEM.value,
    )


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A help request from a user, handled by a moderator."""

    __tablename__ = "support_tickets"
    __table_args__ = (
        sa.CheckConstraint(
            "(response IS NULL) = (responded_at IS NULL)", name="response_consistent"
        ),
        sa.Index("ix_support_tickets_status_created_at", "status", "created_at"),
        # A user's own tickets, newest first (keyset); also covers the user FK.
        sa.Index(
            "ix_support_tickets_user_page",
            "user_id",
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    category: Mapped[SupportCategory] = mapped_column(str_enum(SupportCategory, name="category"))
    subject: Mapped[str] = mapped_column(sa.String(200))
    body: Mapped[str] = mapped_column(sa.Text())
    status: Mapped[TicketStatus] = mapped_column(
        str_enum(TicketStatus, name="status"),
        default=TicketStatus.OPEN,
        server_default=TicketStatus.OPEN.value,
    )
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    resolved_at: Mapped[datetime | None]
    # The moderator's answer, shown to the ticket's owner.
    response: Mapped[str | None] = mapped_column(sa.String(5000), sort_order=200)
    responded_at: Mapped[datetime | None] = mapped_column(sort_order=201)
