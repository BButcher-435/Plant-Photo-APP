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
    ContentStatus,
    FollowStatus,
    ModerationAction,
    PostKind,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)

# A post or comment carries a moderation reason only while it is not published.
_MODERATION_REASON_STATE = "moderation_reason IS NULL OR status <> 'published'"


class Follow(CreatedAtMixin, Base):
    """Directed follow edge; ``pending`` until a private profile accepts it."""

    __tablename__ = "follows"
    __table_args__ = (
        sa.CheckConstraint("follower_id <> followee_id", name="no_self_follow"),
        sa.CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)", name="accepted_at_status"
        ),
        # Fan-out keyset over accepted followers, capped counts, bulk accept; also
        # covers the followee foreign key.
        sa.Index("ix_follows_followee_status_follower", "followee_id", "status", "follower_id"),
        # Keyset pages of followers, followees and pending requests.
        sa.Index(
            "ix_follows_followers_page",
            "followee_id",
            sa.text("accepted_at DESC"),
            sa.text("follower_id DESC"),
            postgresql_where=sa.text("status = 'accepted'"),
        ),
        sa.Index(
            "ix_follows_following_page",
            "follower_id",
            sa.text("accepted_at DESC"),
            sa.text("followee_id DESC"),
            postgresql_where=sa.text("status = 'accepted'"),
        ),
        sa.Index(
            "ix_follows_requests_page",
            "followee_id",
            sa.text("created_at DESC"),
            sa.text("follower_id DESC"),
            postgresql_where=sa.text("status = 'pending'"),
        ),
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
    # Set exactly for accepted edges (follower and followee page order).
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
        sa.CheckConstraint(
            "is_feed_eligible = (status = 'published')", name="feed_eligible_status"
        ),
        sa.CheckConstraint(_MODERATION_REASON_STATE, name="moderation_reason_state"),
        sa.CheckConstraint("revision >= 0", name="revision_non_negative"),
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
    # True exactly when ``status`` is ``published`` (CHECK); every write sets both.
    is_feed_eligible: Mapped[bool] = mapped_column(default=True, server_default=sa.text("true"))
    status: Mapped[ContentStatus] = mapped_column(
        str_enum(ContentStatus, name="status"),
        default=ContentStatus.PUBLISHED,
        server_default=ContentStatus.PUBLISHED.value,
        sort_order=200,
    )
    moderation_reason: Mapped[str | None] = mapped_column(sa.String(64), sort_order=201)
    # Bumped with every change of status, visibility or deletion (feed hash guard).
    revision: Mapped[int] = mapped_column(
        sa.BigInteger(), default=0, server_default=sa.text("0"), sort_order=202
    )
    edited_at: Mapped[datetime | None] = mapped_column(sort_order=203)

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
        # A media asset belongs to at most one post (also covers the media FK).
        sa.UniqueConstraint("media_id"),
        sa.CheckConstraint("position >= 0", name="position_non_negative"),
    )

    post_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("posts.id", ondelete="CASCADE"), primary_key=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True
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
    __table_args__ = (
        sa.CheckConstraint(_MODERATION_REASON_STATE, name="moderation_reason_state"),
        sa.CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        # Post foreign key cascade.
        sa.Index("ix_comments_post_id_created_at", "post_id", "created_at"),
        # Live top-level comments of a post, oldest first.
        sa.Index(
            "ix_comments_post_top_level",
            "post_id",
            "created_at",
            "id",
            postgresql_where=sa.text("parent_id IS NULL AND deleted_at IS NULL"),
        ),
        # Replies of a comment, oldest first; also covers the self foreign key.
        sa.Index("ix_comments_parent_id_created_at", "parent_id", "created_at", "id"),
    )

    post_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("posts.id", ondelete="CASCADE"))
    author_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("comments.id", ondelete="CASCADE")
    )
    body: Mapped[str] = mapped_column(sa.String(2000))
    status: Mapped[ContentStatus] = mapped_column(
        str_enum(ContentStatus, name="status"),
        default=ContentStatus.PUBLISHED,
        server_default=ContentStatus.PUBLISHED.value,
        sort_order=200,
    )
    moderation_reason: Mapped[str | None] = mapped_column(sa.String(64), sort_order=201)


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
        # "My saved items", newest first (keyset).
        sa.Index(
            "ix_bookmarks_user_saved_page",
            "user_id",
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ),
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
    __table_args__ = (
        sa.CheckConstraint("blocker_id <> blocked_id", name="no_self_block"),
        # The blocker's block list, newest first (keyset).
        sa.Index(
            "ix_user_blocks_blocker_page",
            "blocker_id",
            sa.text("created_at DESC"),
            sa.text("blocked_id DESC"),
        ),
    )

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
        sa.CheckConstraint("priority BETWEEN 0 AND 3", name="priority_range"),
        sa.CheckConstraint(
            "(source = 'system') = (rule_name IS NOT NULL)", name="rule_name_source"
        ),
        sa.CheckConstraint(
            "(status IN ('actioned', 'dismissed')) = "
            "(action IS NOT NULL AND handled_at IS NOT NULL)",
            name="resolution",
        ),
        sa.CheckConstraint("source = 'user' OR reporter_id IS NULL", name="system_reporter"),
        # One open report per reporter and target, and one open system report per target.
        sa.Index(
            "uq_moderation_reports_open_user",
            "reporter_id",
            "target_type",
            "target_id",
            unique=True,
            postgresql_where=sa.text("source = 'user' AND status IN ('open', 'reviewing')"),
        ),
        sa.Index(
            "uq_moderation_reports_open_system",
            "target_type",
            "target_id",
            unique=True,
            postgresql_where=sa.text("source = 'system' AND status IN ('open', 'reviewing')"),
        ),
        # The moderation queue (open and reviewing by priority) and the handled history.
        sa.Index("ix_moderation_reports_queue", "status", "priority", "created_at", "id"),
        sa.Index(
            "ix_moderation_reports_handled",
            "status",
            sa.text("handled_at DESC"),
            sa.text("id DESC"),
            postgresql_where=sa.text("handled_at IS NOT NULL"),
        ),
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
    source: Mapped[ReportSource] = mapped_column(
        str_enum(ReportSource, name="source"),
        default=ReportSource.USER,
        server_default=ReportSource.USER.value,
        sort_order=200,
    )
    # 0 is handled first (sensitive locations), 3 last.
    priority: Mapped[int] = mapped_column(
        sa.SmallInteger(), default=3, server_default=sa.text("3"), sort_order=201
    )
    target_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True, sort_order=202
    )
    # The moderation rule that filed a system report.
    rule_name: Mapped[str | None] = mapped_column(sa.String(64), sort_order=203)
    action: Mapped[ModerationAction | None] = mapped_column(
        str_enum(ModerationAction, name="action"), sort_order=204
    )
