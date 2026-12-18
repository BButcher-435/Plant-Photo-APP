"""Contest, announcement and community event database models.

Tables: ``contests``, ``contest_categories``, ``contest_participants``,
``contest_entries``, ``announcements``, ``events`` (community events -
unrelated to domain events, which live in ``outbox_events``), ``event_media``.

A contest restricted to photo categories lists them in ``contest_categories``
(no rows: every category). A join table rather than an array column, so the
category codes are foreign keys: an unknown code is rejected and a renamed
code cascades like everywhere else.

Contest entries reference their participation through a composite foreign key:
an entry cannot exist for a user who has not joined the contest, and removing
a participation removes its entries. Scores are denormalised on
``contest_participants`` so that a leaderboard is a single index scan.
Organiser / author columns use ``SET NULL`` so that contests and events
outlive the accounts that created them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from geoalchemy2 import WKBElement
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.orm import (
    CreatedAtMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    geometry,
    gist_index,
    str_enum,
)
from app.modules.contests.enums import (
    AnnouncementKind,
    ContestScoring,
    ContestStatus,
    EntryStatus,
    EventKind,
    EventStatus,
)


class Contest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Time-boxed observation contest, optionally restricted to taxon
    categories, a region or endemic species."""

    __tablename__ = "contests"
    __table_args__ = (
        sa.CheckConstraint("ends_at > starts_at", name="ends_after_starts"),
        sa.CheckConstraint("max_entries_per_user > 0", name="max_entries_per_user_positive"),
        gist_index("contests", "region"),
        sa.Index("ix_contests_status_starts_at", "status", "starts_at"),
    )

    slug: Mapped[str] = mapped_column(sa.String(120), unique=True)
    title: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str | None] = mapped_column(sa.Text())
    rules_text: Mapped[str | None] = mapped_column(sa.Text())
    scoring_rule: Mapped[ContestScoring] = mapped_column(
        str_enum(ContestScoring, name="scoring_rule")
    )
    region_name: Mapped[str | None] = mapped_column(sa.String(120))
    region: Mapped[WKBElement | None] = mapped_column(geometry("MULTIPOLYGON"))
    endemic_only: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    starts_at: Mapped[datetime]
    # Indexed for the scheduler that closes contests once they end.
    ends_at: Mapped[datetime] = mapped_column(index=True)
    status: Mapped[ContestStatus] = mapped_column(
        str_enum(ContestStatus, name="status"),
        default=ContestStatus.DRAFT,
        server_default=ContestStatus.DRAFT.value,
    )
    prize_badge_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("badges.id", ondelete="SET NULL"), index=True
    )
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL"), index=True
    )
    max_entries_per_user: Mapped[int | None]
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Set once the final ranking and prizes are written; guards against re-finalising.
    finalized_at: Mapped[datetime | None]

    categories: Mapped[list[ContestCategory]] = relationship(
        back_populates="contest",
        lazy="raise",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ContestCategory.category_code",
    )


class ContestCategory(Base):
    """A photo category a contest is restricted to."""

    __tablename__ = "contest_categories"

    contest_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("contests.id", ondelete="CASCADE"), primary_key=True
    )
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        primary_key=True,
        index=True,
    )

    contest: Mapped[Contest] = relationship(back_populates="categories", lazy="raise")


class ContestParticipant(Base):
    """A user's participation in a contest with the denormalised leaderboard score."""

    __tablename__ = "contest_participants"
    __table_args__ = (
        sa.CheckConstraint("entry_count >= 0", name="entry_count_non_negative"),
        sa.CheckConstraint("final_rank > 0", name="final_rank_positive"),
        # Leaderboard and final ranking order: score, then who reached it first.
        sa.Index(
            "ix_contest_participants_leaderboard",
            "contest_id",
            sa.text("score DESC"),
            sa.text("last_scored_at NULLS LAST"),
            "user_id",
        ),
    )

    contest_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("contests.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    joined_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    score: Mapped[float] = mapped_column(default=0.0, server_default=sa.text("0"))
    entry_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    final_rank: Mapped[int | None]
    is_winner: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    # ``created_at`` of the newest entry that earned points (tie-break: whoever
    # reached the score first ranks higher). Added by revision 0004.
    last_scored_at: Mapped[datetime | None] = mapped_column(sort_order=200)


class ContestEntry(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """An observation submitted to a contest and the points it earned."""

    __tablename__ = "contest_entries"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["contest_id", "user_id"],
            ["contest_participants.contest_id", "contest_participants.user_id"],
            ondelete="CASCADE",
        ),
        # An observation counts at most once per contest.
        sa.UniqueConstraint("contest_id", "observation_id"),
        sa.Index("ix_contest_entries_contest_id_user_id", "contest_id", "user_id"),
    )

    contest_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    observation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("observations.id", ondelete="CASCADE"), index=True
    )
    # Copied from the verified observation: unique-species scoring groups by it.
    species_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("species_encyclopedia.id", ondelete="RESTRICT"), index=True
    )
    points: Mapped[float] = mapped_column(default=0.0, server_default=sa.text("0"))
    status: Mapped[EntryStatus] = mapped_column(
        str_enum(EntryStatus, name="status"),
        default=EntryStatus.PENDING,
        server_default=EntryStatus.PENDING.value,
    )


class Announcement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Platform announcement; ``published_at IS NULL`` means draft."""

    __tablename__ = "announcements"
    __table_args__ = (
        sa.CheckConstraint(
            "expires_at IS NULL OR published_at IS NULL OR expires_at > published_at",
            name="expires_after_published",
        ),
        sa.Index(
            "ix_announcements_published",
            "published_at",
            postgresql_where=sa.text("published_at IS NOT NULL"),
        ),
    )

    title: Mapped[str] = mapped_column(sa.String(200))
    body: Mapped[str] = mapped_column(sa.Text())
    kind: Mapped[AnnouncementKind] = mapped_column(str_enum(AnnouncementKind, name="kind"))
    contest_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("contests.id", ondelete="SET NULL"), index=True
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("events.id", ondelete="SET NULL"), index=True
    )
    is_pinned: Mapped[bool] = mapped_column(default=False, server_default=sa.text("false"))
    published_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )


class CommunityEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Community event (field trip, workshop, bioblitz, ...) with an archive gallery."""

    __tablename__ = "events"
    __table_args__ = (
        sa.CheckConstraint("ends_at >= starts_at", name="ends_not_before_starts"),
        gist_index("events", "location"),
        sa.Index("ix_events_status_starts_at", "status", "starts_at"),
    )

    slug: Mapped[str] = mapped_column(sa.String(120), unique=True)
    title: Mapped[str] = mapped_column(sa.String(200))
    description: Mapped[str | None] = mapped_column(sa.Text())
    kind: Mapped[EventKind] = mapped_column(str_enum(EventKind, name="kind"))
    status: Mapped[EventStatus] = mapped_column(
        str_enum(EventStatus, name="status"),
        default=EventStatus.DRAFT,
        server_default=EventStatus.DRAFT.value,
    )
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    location_name: Mapped[str | None] = mapped_column(sa.String(200))
    # Public meeting point chosen by the organiser, not observation data: not sensitive.
    location: Mapped[WKBElement | None] = mapped_column(geometry("POINT"))
    contest_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("contests.id", ondelete="SET NULL"), index=True
    )
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL"), index=True
    )
    # Winners snapshot shown on past event pages without recomputing the contest.
    winners_summary: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=sa.text("'{}'::jsonb")
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    media: Mapped[list[EventMedia]] = relationship(
        back_populates="event",
        lazy="raise",
        passive_deletes=True,
        order_by="EventMedia.position",
    )


class EventMedia(Base):
    """Photo of an event's archive gallery."""

    __tablename__ = "event_media"

    event_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    position: Mapped[int] = mapped_column(sa.SmallInteger(), default=0, server_default=sa.text("0"))
    caption: Mapped[str | None] = mapped_column(sa.String(300))

    event: Mapped[CommunityEvent] = relationship(back_populates="media", lazy="raise")
