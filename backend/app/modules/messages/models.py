"""Direct messaging database models.

Tables: ``dm_conversations``, ``dm_participants``, ``direct_messages``.

A conversation is strictly one-to-one. The user pair is stored ordered
(``user_low_id < user_high_id``) under a UNIQUE constraint, so opening the chat
with someone is a race-free ``INSERT ... ON CONFLICT`` instead of a
lookup-then-create. Per-user state (read marker, unread counter, mute/archive)
lives in ``dm_participants``. Messages are soft-deleted so that the history
shows "message deleted" in its place; a deleted account's messages are removed
by the account service (KVKK).
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.orm import CreatedAtMixin, SoftDeleteMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.messages.enums import MessageKind


class DmConversation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One-to-one conversation between two users."""

    __tablename__ = "dm_conversations"
    __table_args__ = (
        sa.UniqueConstraint("user_low_id", "user_high_id"),
        sa.CheckConstraint("user_low_id < user_high_id", name="ordered_pair"),
    )

    user_low_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    user_high_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # Inbox ordering; advanced together with every new message.
    last_message_at: Mapped[datetime | None]

    participants: Mapped[list[DmParticipant]] = relationship(
        back_populates="conversation", lazy="raise", passive_deletes=True
    )


class DmParticipant(Base):
    """A user's own view of a conversation (read marker, unread counter, mute/archive)."""

    __tablename__ = "dm_participants"
    __table_args__ = (sa.CheckConstraint("unread_count >= 0", name="unread_count_non_negative"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("dm_conversations.id", ondelete="CASCADE"), primary_key=True
    )
    # Indexed on its own: the inbox is looked up by user, not by conversation.
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    last_read_at: Mapped[datetime | None]
    last_read_message_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("direct_messages.id", ondelete="SET NULL"), index=True
    )
    unread_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    is_muted: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    is_archived: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))

    conversation: Mapped[DmConversation] = relationship(back_populates="participants", lazy="raise")


class DirectMessage(UUIDPrimaryKeyMixin, CreatedAtMixin, SoftDeleteMixin, Base):
    """A message carrying text, an image and/or an observation card."""

    __tablename__ = "direct_messages"
    __table_args__ = (
        # A live text message must carry a body. Image / observation-card
        # messages are not constrained the same way on purpose: their
        # attachment FK is ON DELETE SET NULL, so a hard-deleted photo or
        # observation degrades the message to "content no longer available"
        # instead of blocking the delete (the service validates the reference
        # when the message is sent).
        sa.CheckConstraint(
            "kind <> 'text' OR body IS NOT NULL OR deleted_at IS NOT NULL",
            name="text_has_body",
        ),
        # Keyset pagination of a conversation's history; ``id`` breaks timestamp ties.
        sa.Index(
            "ix_direct_messages_conversation_id_created_at",
            "conversation_id",
            "created_at",
            "id",
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("dm_conversations.id", ondelete="CASCADE")
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[MessageKind] = mapped_column(str_enum(MessageKind, name="kind"))
    body: Mapped[str | None] = mapped_column(sa.String(4000))
    media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL"), index=True
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="SET NULL"), index=True
    )
    edited_at: Mapped[datetime | None]
