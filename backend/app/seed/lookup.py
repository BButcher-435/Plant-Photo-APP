"""Read-only existence checks of the seed (natural keys, section 11.5 of the design).

The seed never writes through SQL: it writes through the API (or, where the
API cannot express a step, through service functions). To know what already
exists without authenticating (a complete world makes no login at all), it
reads the tables here with plain ``SELECT`` statements. Every function only
reads; none of them returns a raw location.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.subscriptions import subscriptions_for
from app.modules.auth.models import ExpertSpecialty, User, UserProfile
from app.modules.badges.models import Badge, UserBadge
from app.modules.contests.models import (
    Announcement,
    CommunityEvent,
    Contest,
    ContestParticipant,
    EventMedia,
)
from app.modules.messages.models import DirectMessage, DmConversation, DmParticipant
from app.modules.observations.models import Observation
from app.modules.settings.models import SupportTicket, UserSettings
from app.modules.social.enums import PostKind
from app.modules.social.models import (
    Bookmark,
    Comment,
    Follow,
    Like,
    ModerationReport,
    Post,
    UserBlock,
)

__all__ = [
    "AccountRow",
    "ConversationRow",
    "ObservationRow",
    "OutboxProgress",
    "account",
    "announcement",
    "badge_code_holders",
    "block_exists",
    "bookmark_exists",
    "comment_id",
    "contest",
    "contest_award_codes",
    "conversation",
    "event",
    "event_gallery_media",
    "follow_status",
    "like_exists",
    "message_id",
    "observation",
    "observation_media",
    "open_system_report",
    "outbox_progress",
    "participant_exists",
    "participant_read_state",
    "post_id",
    "post_status",
    "prize_badge_id",
    "report_exists",
    "settings_row",
    "share_post",
    "specialties",
    "species_bookmark_exists",
    "ticket",
    "unannounced_badges",
    "user_badges",
]


# --- Accounts --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccountRow:
    id: uuid.UUID
    status: str
    role: str
    created_at: datetime
    last_login_at: datetime | None
    bio: str | None
    location_label: str | None


async def account(session: AsyncSession, email: str) -> AccountRow | None:
    """The account registered with ``email`` (case-insensitive), with its profile texts."""
    row = (
        await session.execute(
            sa.select(
                User.id,
                User.status,
                User.role,
                User.created_at,
                User.last_login_at,
                UserProfile.bio,
                UserProfile.location_label,
            )
            .outerjoin(UserProfile, UserProfile.user_id == User.id)
            .where(sa.func.lower(User.email) == email.lower())
        )
    ).first()
    if row is None:
        return None
    return AccountRow(
        id=row.id,
        status=str(row.status),
        role=str(row.role),
        created_at=row.created_at,
        last_login_at=row.last_login_at,
        bio=row.bio,
        location_label=row.location_label,
    )


async def specialties(session: AsyncSession, user_id: uuid.UUID) -> set[str]:
    rows = await session.scalars(
        sa.select(ExpertSpecialty.category_code).where(ExpertSpecialty.user_id == user_id)
    )
    return set(rows)


async def settings_row(session: AsyncSession, user_id: uuid.UUID) -> dict[str, Any] | None:
    """The stored preference columns of a user, ``None`` without a settings row."""
    row = (
        await session.execute(
            sa.select(
                UserSettings.profile_visibility,
                UserSettings.location_precision,
                UserSettings.messages_from,
                UserSettings.show_in_leaderboards,
                UserSettings.show_journal_publicly,
            ).where(UserSettings.user_id == user_id)
        )
    ).first()
    if row is None:
        return None
    return {
        key: (str(value) if not isinstance(value, bool) else value)
        for key, value in row._mapping.items()
    }


# --- Observations and posts ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ObservationRow:
    id: uuid.UUID
    status: str
    visibility: str
    media_id: uuid.UUID


async def observation(
    session: AsyncSession, user_id: uuid.UUID, observed_at: datetime
) -> ObservationRow | None:
    """The user's live observation taken at ``observed_at`` (the natural key)."""
    row = (
        await session.execute(
            sa.select(
                Observation.id, Observation.status, Observation.visibility, Observation.media_id
            )
            .where(
                Observation.user_id == user_id,
                Observation.observed_at == observed_at,
                Observation.deleted_at.is_(None),
            )
            .order_by(Observation.created_at)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    return ObservationRow(
        id=row.id, status=str(row.status), visibility=str(row.visibility), media_id=row.media_id
    )


async def observation_media(session: AsyncSession, observation_id: uuid.UUID) -> uuid.UUID | None:
    media_id: uuid.UUID | None = await session.scalar(
        sa.select(Observation.media_id).where(Observation.id == observation_id)
    )
    return media_id


async def share_post(
    session: AsyncSession, observation_id: uuid.UUID
) -> tuple[uuid.UUID, str | None] | None:
    """The live share post of an observation: ``(post id, body)``."""
    row = (
        await session.execute(
            sa.select(Post.id, Post.body).where(
                Post.observation_id == observation_id,
                Post.kind == PostKind.OBSERVATION,
                Post.deleted_at.is_(None),
            )
        )
    ).first()
    return (row.id, row.body) if row is not None else None


async def post_id(session: AsyncSession, author_id: uuid.UUID, body: str) -> uuid.UUID | None:
    """The author's live photo or note post with exactly this text."""
    found: uuid.UUID | None = await session.scalar(
        sa.select(Post.id)
        .where(
            Post.author_id == author_id,
            Post.body == body,
            Post.kind.in_((PostKind.PHOTO, PostKind.NOTE)),
            Post.deleted_at.is_(None),
        )
        .order_by(Post.created_at)
        .limit(1)
    )
    return found


async def comment_id(
    session: AsyncSession, author_id: uuid.UUID, post: uuid.UUID, body: str
) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.select(Comment.id)
        .where(
            Comment.author_id == author_id,
            Comment.post_id == post,
            Comment.body == body,
            Comment.deleted_at.is_(None),
        )
        .order_by(Comment.created_at)
        .limit(1)
    )
    return found


async def like_exists(session: AsyncSession, user_id: uuid.UUID, post: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(Like.user_id == user_id, Like.post_id == post)
        )
    )


async def bookmark_exists(session: AsyncSession, user_id: uuid.UUID, post: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(Bookmark.user_id == user_id, Bookmark.post_id == post)
        )
    )


async def species_bookmark_exists(
    session: AsyncSession, user_id: uuid.UUID, species_id: uuid.UUID
) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(
                Bookmark.user_id == user_id, Bookmark.species_id == species_id
            )
        )
    )


# --- Graph -----------------------------------------------------------------------------------


async def follow_status(
    session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> str | None:
    status = await session.scalar(
        sa.select(Follow.status).where(
            Follow.follower_id == follower_id, Follow.followee_id == followee_id
        )
    )
    return str(status) if status is not None else None


async def block_exists(session: AsyncSession, blocker_id: uuid.UUID, blocked_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(
                UserBlock.blocker_id == blocker_id, UserBlock.blocked_id == blocked_id
            )
        )
    )


# --- Messages --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConversationRow:
    id: uuid.UUID
    last_seq: int


async def conversation(session: AsyncSession, a: uuid.UUID, b: uuid.UUID) -> ConversationRow | None:
    """The conversation of the (unordered) pair ``a``, ``b``."""
    low, high = sorted((a, b))
    row = (
        await session.execute(
            sa.select(DmConversation.id, DmConversation.last_seq).where(
                DmConversation.user_low_id == low, DmConversation.user_high_id == high
            )
        )
    ).first()
    return ConversationRow(id=row.id, last_seq=row.last_seq) if row is not None else None


async def message_id(
    session: AsyncSession, sender_id: uuid.UUID, client_message_id: uuid.UUID
) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.select(DirectMessage.id).where(
            DirectMessage.sender_id == sender_id,
            DirectMessage.client_message_id == client_message_id,
        )
    )
    return found


async def participant_read_state(
    session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[int, int] | None:
    """``(last_read_seq, unread_count)`` of a participant."""
    row = (
        await session.execute(
            sa.select(DmParticipant.last_read_seq, DmParticipant.unread_count).where(
                DmParticipant.conversation_id == conversation_id,
                DmParticipant.user_id == user_id,
            )
        )
    ).first()
    return (row.last_read_seq, row.unread_count) if row is not None else None


# --- Moderation and support ------------------------------------------------------------------


async def report_exists(
    session: AsyncSession, reporter_id: uuid.UUID, target_id: uuid.UUID
) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(
                ModerationReport.reporter_id == reporter_id,
                ModerationReport.target_id == target_id,
            )
        )
    )


async def ticket(
    session: AsyncSession, user_id: uuid.UUID, subject: str
) -> tuple[uuid.UUID, str, str | None] | None:
    """``(id, status, response)`` of the user's ticket with this subject."""
    row = (
        await session.execute(
            sa.select(SupportTicket.id, SupportTicket.status, SupportTicket.response)
            .where(SupportTicket.user_id == user_id, SupportTicket.subject == subject)
            .order_by(SupportTicket.created_at)
            .limit(1)
        )
    ).first()
    return (row.id, str(row.status), row.response) if row is not None else None


# --- Contests, events, announcements, badges -------------------------------------------------


async def prize_badge_id(session: AsyncSession, code: str) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(sa.select(Badge.id).where(Badge.code == code))
    return found


async def contest(
    session: AsyncSession, slug: str
) -> tuple[uuid.UUID, str, datetime | None] | None:
    """``(id, status, finalized_at)`` of the contest ``slug``."""
    row = (
        await session.execute(
            sa.select(Contest.id, Contest.status, Contest.finalized_at).where(Contest.slug == slug)
        )
    ).first()
    return (row.id, str(row.status), row.finalized_at) if row is not None else None


async def participant_exists(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(
                ContestParticipant.contest_id == contest_id, ContestParticipant.user_id == user_id
            )
        )
    )


async def event(session: AsyncSession, slug: str) -> tuple[uuid.UUID, str] | None:
    row = (
        await session.execute(
            sa.select(CommunityEvent.id, CommunityEvent.status).where(CommunityEvent.slug == slug)
        )
    ).first()
    return (row.id, str(row.status)) if row is not None else None


async def event_gallery_media(session: AsyncSession, event_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await session.scalars(
        sa.select(EventMedia.media_id).where(EventMedia.event_id == event_id)
    )
    return set(rows)


async def announcement(
    session: AsyncSession, title: str
) -> tuple[uuid.UUID, datetime | None] | None:
    """``(id, published_at)`` of the announcement titled ``title``."""
    row = (
        await session.execute(
            sa.select(Announcement.id, Announcement.published_at)
            .where(Announcement.title == title)
            .order_by(Announcement.created_at)
            .limit(1)
        )
    ).first()
    return (row.id, row.published_at) if row is not None else None


async def badge_code_holders(session: AsyncSession, code: str) -> set[uuid.UUID]:
    """Users holding a live (not revoked) award of the badge ``code``."""
    rows = await session.scalars(
        sa.select(UserBadge.user_id)
        .join(Badge, Badge.id == UserBadge.badge_id)
        .where(Badge.code == code, UserBadge.revoked_at.is_(None))
    )
    return set(rows)


async def user_badges(session: AsyncSession, user_ids: Collection[uuid.UUID]) -> list[uuid.UUID]:
    """Ids of every ``user_badges`` row of these users."""
    rows = await session.scalars(
        sa.select(UserBadge.id).where(UserBadge.user_id.in_(list(user_ids)))
    )
    return list(rows)


# --- Outbox ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OutboxProgress:
    """Outbox rows recorded since a moment: what is not finished, by event type."""

    rows: int
    dead: tuple[str, ...]
    unfinished: tuple[str, ...]  # pending, or published but not claimed by every consumer

    @property
    def settled(self) -> bool:
        return not self.dead and not self.unfinished


async def outbox_progress(session: AsyncSession, *, since: datetime) -> OutboxProgress:
    """Whether every outbox row recorded at or after ``since`` is published and
    claimed by every consumer subscribed to its event type."""
    rows = (
        await session.execute(
            sa.select(OutboxEvent.id, OutboxEvent.event_type, OutboxEvent.status).where(
                OutboxEvent.occurred_at >= since
            )
        )
    ).all()
    claims: dict[uuid.UUID, set[str]] = {}
    if rows:
        claimed = await session.execute(
            sa.select(ProcessedEvent.event_id, ProcessedEvent.consumer).where(
                ProcessedEvent.event_id.in_([row.id for row in rows])
            )
        )
        for event_id, consumer in claimed:
            claims.setdefault(event_id, set()).add(consumer)
    dead: list[str] = []
    unfinished: list[str] = []
    for row in rows:
        status = OutboxStatus(row.status)
        if status is OutboxStatus.DEAD:
            dead.append(row.event_type)
            continue
        expected = {subscription.consumer for subscription in subscriptions_for(row.event_type)}
        if status is not OutboxStatus.PUBLISHED or not expected <= claims.get(row.id, set()):
            unfinished.append(row.event_type)
    return OutboxProgress(
        rows=len(rows), dead=tuple(sorted(set(dead))), unfinished=tuple(sorted(set(unfinished)))
    )


# --- Self-verification -----------------------------------------------------------------------


async def contest_award_codes(
    session: AsyncSession, user_id: uuid.UUID, contest_id: uuid.UUID
) -> set[str]:
    """Codes of the live awards a user received for one contest."""
    rows = await session.scalars(
        sa.select(Badge.code)
        .join(UserBadge, UserBadge.badge_id == Badge.id)
        .where(
            UserBadge.user_id == user_id,
            UserBadge.contest_id == contest_id,
            UserBadge.revoked_at.is_(None),
        )
    )
    return set(rows)


async def unannounced_badges(
    session: AsyncSession, user_ids: Collection[uuid.UUID], *, awarded_since: datetime
) -> int:
    """``user_badges`` rows of these users awarded since ``awarded_since`` without a
    ``badge.awarded`` outbox row (published outbox rows are purged after their
    retention, so older awards are not checked)."""
    announced = sa.exists().where(
        OutboxEvent.event_type == "badge.awarded",
        OutboxEvent.payload["user_badge_id"].astext == sa.cast(UserBadge.id, sa.Text),
    )
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(UserBadge)
        .where(
            UserBadge.user_id.in_(list(user_ids)),
            UserBadge.awarded_at >= awarded_since,
            ~announced,
        )
    )
    return int(count or 0)


async def post_status(session: AsyncSession, post: uuid.UUID) -> str | None:
    status = await session.scalar(sa.select(Post.status).where(Post.id == post))
    return str(status) if status is not None else None


async def open_system_report(session: AsyncSession, target_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True)).where(
                ModerationReport.target_id == target_id,
                ModerationReport.source == "system",
                ModerationReport.status.in_(("open", "reviewing")),
            )
        )
    )
