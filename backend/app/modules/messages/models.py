"""Direct messaging database models.

Tables: ``dm_conversations``, ``dm_participants``, ``direct_messages``,
``dm_sync_states``, ``dm_sync_events``.

A conversation is strictly one-to-one. The user pair is stored ordered
(``user_low_id < user_high_id``) under a UNIQUE constraint, so opening the chat
with someone is a race-free ``INSERT ... ON CONFLICT`` instead of a
lookup-then-create. Per-user state (read marker, unread counter, mute/archive)
lives in ``dm_participants``. Messages are soft-deleted so that the history
shows "message deleted" in its place; a deleted account's messages are removed
by the account service (KVKK).

Ordering: each message gets the next ``seq`` of its conversation
(``dm_conversations.last_seq``); read markers and the per-user "cleared for
me" point are sequence numbers. ``dm_sync_events`` is every user's gapless,
commit-ordered log of message, read-receipt and conversation changes (the
WebSocket and polling cursor); ``dm_sync_states`` holds its counters.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.orm import CreatedAtMixin, SoftDeleteMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.messages.enums import MessageKind, SyncEventKind


class DmConversation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One-to-one conversation between two users."""

    __tablename__ = "dm_conversations"
    __table_args__ = (
        sa.UniqueConstraint("user_low_id", "user_high_id"),
        sa.CheckConstraint("user_low_id < user_high_id", name="ordered_pair"),
        sa.CheckConstraint("last_seq >= 0", name="last_seq_non_negative"),
    )

    user_low_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    user_high_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # Inbox ordering; advanced together with every new message.
    last_message_at: Mapped[datetime | None]
    # Sequence number of the conversation's newest message (0: none yet).
    last_seq: Mapped[int] = mapped_column(
        sa.BigInteger(), default=0, server_default=sa.text("0"), sort_order=200
    )

    participants: Mapped[list[DmParticipant]] = relationship(
        back_populates="conversation", lazy="raise", passive_deletes=True
    )


class DmParticipant(Base):
    """A user's own view of a conversation (read marker, unread counter, mute/archive)."""

    __tablename__ = "dm_participants"
    __table_args__ = (
        sa.CheckConstraint("unread_count >= 0", name="unread_count_non_negative"),
        sa.CheckConstraint(
            "last_read_seq >= 0 AND cleared_through_seq >= 0", name="seqs_non_negative"
        ),
        sa.CheckConstraint("last_read_seq >= cleared_through_seq", name="read_covers_cleared"),
        # A user's inbox, newest conversation first (keyset).
        sa.Index(
            "ix_dm_participants_inbox",
            "user_id",
            "is_archived",
            sa.text("last_message_at DESC"),
            sa.text("conversation_id DESC"),
            postgresql_where=sa.text("last_message_at IS NOT NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("dm_conversations.id", ondelete="CASCADE"), primary_key=True
    )
    # Indexed on its own: the inbox is looked up by user, not by conversation.
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    last_read_at: Mapped[datetime | None]
    unread_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    is_muted: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    is_archived: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    # Highest message sequence the user has read.
    last_read_seq: Mapped[int] = mapped_column(
        sa.BigInteger(), default=0, server_default=sa.text("0"), sort_order=200
    )
    # Messages up to this sequence are hidden for the user ("clear for me").
    cleared_through_seq: Mapped[int] = mapped_column(
        sa.BigInteger(), default=0, server_default=sa.text("0"), sort_order=201
    )
    # Set while the user accepts messages in this conversation (opened or replied).
    accepted_at: Mapped[datetime | None] = mapped_column(sort_order=202)
    # The user's inbox order (NULL: nothing to show since the last clear).
    last_message_at: Mapped[datetime | None] = mapped_column(sort_order=203)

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
        sa.CheckConstraint("seq > 0", name="seq_positive"),
        # History pages by sequence; also covers the conversation FK.
        sa.UniqueConstraint("conversation_id", "seq"),
        # Idempotent sends; also covers the sender FK.
        sa.UniqueConstraint("sender_id", "client_message_id"),
        # A media asset is sent at most once (NULLs are distinct; covers the media FK).
        sa.UniqueConstraint("media_id"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("dm_conversations.id", ondelete="CASCADE")
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    # Position in the conversation (1, 2, ...), assigned from dm_conversations.last_seq.
    seq: Mapped[int] = mapped_column(sa.BigInteger(), sort_order=200)
    # Chosen by the sender's client; a resend with the same id is a replay.
    client_message_id: Mapped[uuid.UUID] = mapped_column(sort_order=201)
    kind: Mapped[MessageKind] = mapped_column(str_enum(MessageKind, name="kind"))
    body: Mapped[str | None] = mapped_column(sa.String(4000))
    media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL")
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="SET NULL"), index=True
    )


class DmSyncState(Base):
    """Counters of a user's sync log: the last sequence written and the purged prefix."""

    __tablename__ = "dm_sync_states"
    __table_args__ = (
        sa.CheckConstraint(
            "0 <= purged_through_seq AND purged_through_seq <= last_seq", name="purge_bounds"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    last_seq: Mapped[int] = mapped_column(sa.BigInteger(), default=0, server_default=sa.text("0"))
    purged_through_seq: Mapped[int] = mapped_column(
        sa.BigInteger(), default=0, server_default=sa.text("0")
    )


class DmSyncEvent(CreatedAtMixin, Base):
    """One entry of a user's sync log (ids only; the content is rendered at read time).

    ``conversation_id`` and ``message_id`` carry no foreign key: an entry
    outlives the purge of its message and is skipped when rendered.
    """

    __tablename__ = "dm_sync_events"
    __table_args__ = (
        sa.CheckConstraint("kind <> 'message' OR message_id IS NOT NULL", name="message_has_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(sa.BigInteger(), primary_key=True)
    kind: Mapped[SyncEventKind] = mapped_column(str_enum(SyncEventKind, name="kind"))
    conversation_id: Mapped[uuid.UUID]
    message_id: Mapped[uuid.UUID | None]
