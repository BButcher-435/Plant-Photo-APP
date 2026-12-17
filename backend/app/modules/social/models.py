"""Social module database models.

Tables: ``follows``, ``posts``, ``post_media``, ``likes``, ``comments``,
``bookmarks``, ``user_blocks``, ``moderation_reports``.

Rows of other modules (users, observations, media assets, species) are
referenced by plain foreign keys only, never ORM relationships (modular
monolith). Personal social data uses ``ON DELETE CASCADE`` towards ``users``:
the KVKK anonymisation path removes it explicitly and the cascade only backs an
administrative hard delete. Moderation reports use ``SET NULL`` instead so that
they outlive the accounts involved (audit trail).
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import ContentVisibility
from app.core.orm import (
    CreatedAtMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    str_enum,
)
from app.modules.social.enums import (
    FollowStatus,
    PostKind,
    ReportReason,
    ReportStatus,
    ReportTargetType,
)


class Follow(CreatedAtMixin, Base):
    """Directed follow edge; ``pending`` until a private profile accepts it."""

    __tablename__ = "follows"
    __table_args__ = (
        sa.CheckConstraint("follower_id <> followee_id", name="no_self_follow"),
        # Follower lists and pending follow requests of a user.
        sa.Index("ix_follows_followee_id_status", "followee_id", "status"),
    )

    follower_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    followee_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[FollowStatus] = mapped_column(
        str_enum(FollowStatus, name="status"),
        default=FollowStatus.ACCEPTED,
        server_default=FollowStatus.ACCEPTED.value,
    )
    accepted_at: Mapped[datetime | None]


class Post(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Feed item: a shared observation, a photo post or a text note.

    Like / comment / bookmark counters are denormalised so that feed pages are
    rendered without aggregate queries.
    """

    __tablename__ = "posts"
    __table_args__ = (
        sa.CheckConstraint(
            "like_count >= 0 AND comment_count >= 0 AND bookmark_count >= 0",
            name="counters_non_negative",
        ),
        sa.CheckConstraint(
            "kind <> 'observation' OR observation_id IS NOT NULL",
            name="observation_kind_has_observation",
        ),
        # Photo posts may go without a caption; a note without text is meaningless.
        sa.CheckConstraint("kind <> 'note' OR body IS NOT NULL", name="note_has_body"),
        sa.Index("ix_posts_author_id_created_at", "author_id", "created_at"),
        # Public "explore" feed.
        sa.Index(
            "ix_posts_public_created_at",
            "created_at",
            postgresql_where=sa.text(
                "deleted_at IS NULL AND visibility = 'public' AND is_feed_eligible"
            ),
        ),
        # An observation is shared at most once (while that share is not deleted).
        sa.Index(
            "uq_posts_observation_share",
            "observation_id",
            unique=True,
            postgresql_where=sa.text("kind = 'observation' AND deleted_at IS NULL"),
        ),
    )

    author_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[PostKind] = mapped_column(str_enum(PostKind, name="kind"))
    # Plain index besides the partial unique one: the cascade from ``observations``
    # must also find deleted and non-observation posts.
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str | None] = mapped_column(sa.String(5000))
    visibility: Mapped[ContentVisibility] = mapped_column(
        str_enum(ContentVisibility, name="visibility"),
        default=ContentVisibility.PUBLIC,
        server_default=ContentVisibility.PUBLIC.value,
    )
    like_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    comment_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    bookmark_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    # Moderation switch: hides the post from feeds without deleting it.
    is_feed_eligible: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))

    media: Mapped[list[PostMedia]] = relationship(
        back_populates="post",
        lazy="raise",
        passive_deletes=True,
        order_by="PostMedia.position",
    )


class PostMedia(Base):
    """Ordered photos (carousel) of a post."""

    __tablename__ = "post_media"
    __table_args__ = (
        sa.UniqueConstraint("post_id", "position"),
        sa.CheckConstraint("position >= 0", name="position_non_negative"),
    )

    post_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    position: Mapped[int] = mapped_column(sa.SmallInteger())

    post: Mapped[Post] = relationship(back_populates="media", lazy="raise")


class Like(CreatedAtMixin, Base):
    """A user's like on a post (the composite key makes liking idempotent)."""

    __tablename__ = "likes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Comment(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Comment on a post; a non-NULL ``parent_id`` makes it a reply."""

    __tablename__ = "comments"
    __table_args__ = (sa.Index("ix_comments_post_id_created_at", "post_id", "created_at"),)

    post_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("posts.id", ondelete="CASCADE"))
    author_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("comments.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(sa.String(2000))


class Bookmark(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A saved post or encyclopedia species.

    Both target kinds share one table so that "my saved items" is a single
    time-ordered list; exactly one target column is set per row.
    """

    __tablename__ = "bookmarks"
    __table_args__ = (
        sa.CheckConstraint("num_nonnulls(post_id, species_id) = 1", name="exactly_one_target"),
        sa.Index(
            "uq_bookmarks_user_post",
            "user_id",
            "post_id",
            unique=True,
            postgresql_where=sa.text("post_id IS NOT NULL"),
        ),
        sa.Index(
            "uq_bookmarks_user_species",
            "user_id",
            "species_id",
            unique=True,
            postgresql_where=sa.text("species_id IS NOT NULL"),
        ),
        sa.Index("ix_bookmarks_user_id_created_at", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("posts.id", ondelete="CASCADE"), index=True
    )
    species_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="CASCADE"), index=True
    )


class UserBlock(CreatedAtMixin, Base):
    """``blocker`` no longer sees, nor is contacted by, ``blocked``."""

    __tablename__ = "user_blocks"
    __table_args__ = (sa.CheckConstraint("blocker_id <> blocked_id", name="no_self_block"),)

    blocker_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    blocked_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class ModerationReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """User report about an account or a piece of content, handled by moderators."""

    __tablename__ = "moderation_reports"
    __table_args__ = (
        sa.Index("ix_moderation_reports_status_created_at", "status", "created_at"),
        sa.Index("ix_moderation_reports_target", "target_type", "target_id"),
    )

    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    target_type: Mapped[ReportTargetType] = mapped_column(
        str_enum(ReportTargetType, name="target_type")
    )
    # Polymorphic reference without a foreign key: targets live in several
    # modules' tables and the report must outlive the target's deletion.
    target_id: Mapped[uuid.UUID]
    reason: Mapped[ReportReason] = mapped_column(str_enum(ReportReason, name="reason"))
    details: Mapped[str | None] = mapped_column(sa.String(2000))
    status: Mapped[ReportStatus] = mapped_column(
        str_enum(ReportStatus, name="status"),
        default=ReportStatus.OPEN,
        server_default=ReportStatus.OPEN.value,
    )
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    handled_at: Mapped[datetime | None]
    resolution_note: Mapped[str | None] = mapped_column(sa.String(2000))
