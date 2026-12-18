"""The data set and harness of the Phase 4 latency tests (design contract section 12.5).

:func:`seed_social_world` fills PostgreSQL straight through multi-row inserts
(no HTTP): 200 members with public profiles, 3,000 accepted follows (every
member follows the next 15), 5,000 public posts (4,000 notes and 1,000 photo
posts with one processed, attached photo each, its derivatives in the private
bucket), 50,000 likes (10 per post), 10,000 comments (two per post, 2,000 of
them replies), 2,000 post bookmarks (100 per acting member), 100
conversations of 100 messages each, 300 open user reports for the moderation
queue and 20 private members with 5 pending follow requests each. Every
counter (likes, comments, bookmarks, followers, following, posts) matches the
rows, so the invariants of ``tests/invariants.py`` hold.

The acting members are the first :data:`ACTORS` members: task ``t`` of the
harness acts as ``members[t]``, chats with ``members[t + 100]`` in
``conversations[t]`` and accepts requests as ``private_members[t]``.

:func:`raised_limits` returns settings with every rate limiter raised (the
harness sends thousands of writes per minute from a few accounts; the limits
are not under test there; ``test_dm_send_keeps_its_default_limit`` keeps
the default).
"""

# Turkish texts: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import RateLimitRule, Settings
from app.core.enums import ContentVisibility, UserRole
from app.core.orm import uuid7
from app.core.security import AccessTokenCodec
from app.core.storage import Bucket
from app.modules.auth.models import User, UserProfile
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages.enums import MessageKind
from app.modules.messages.models import DirectMessage, DmConversation, DmParticipant
from app.modules.settings.enums import MessagePermission, ProfileVisibility
from app.modules.settings.models import UserSettings
from app.modules.social.enums import (
    ContentStatus,
    FollowStatus,
    PostKind,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)
from app.modules.social.models import (
    Bookmark,
    Comment,
    Follow,
    Like,
    ModerationReport,
    Post,
    PostMedia,
)
from tests.integration.perf.seed import INSERT_BATCH, create_users

MEMBERS: Final = 200
ACTORS: Final = 20
FOLLOWS_PER_MEMBER: Final = 15
POSTS: Final = 5_000
PHOTO_EVERY: Final = 5  # every fifth post is a photo post: 1,000
LIKES_PER_POST: Final = 10
BOOKMARKS_PER_ACTOR: Final = 100
CONVERSATIONS: Final = 100
MESSAGES_PER_CONVERSATION: Final = 100
OPEN_REPORTS: Final = 300
# One request per measured round plus the warm-up round.
PENDING_PER_PRIVATE_MEMBER: Final = 6
# Accounts of the Argon2 group (password change, freeze, deletion request).
ARGON2_TASKS: Final = 5
ARGON2_ROUNDS: Final = 20
# Far above what the harness sends per window (limits are not under test there).
PERF_LIMIT: Final = 1_000_000
POST_SPAN: Final = timedelta(days=10)
NOTE_TEXT: Final = "Bugün vadide yürüdük, dere kenarında çok sayıda kuş vardı."
COMMENT_TEXT: Final = "Çok güzel bir gözlem, paylaştığın için teşekkürler."
MESSAGE_TEXT: Final = "Hafta sonu yürüyüşe gelecek misin?"
ANALYZED: Final = (
    "users",
    "user_profiles",
    "user_settings",
    "follows",
    "posts",
    "post_media",
    "media_assets",
    "likes",
    "comments",
    "bookmarks",
    "moderation_reports",
    "dm_conversations",
    "dm_participants",
    "direct_messages",
)


def _raise_limits(section: BaseModel) -> BaseModel:
    updates: dict[str, Any] = {}
    for name in type(section).model_fields:
        value = getattr(section, name)
        if isinstance(value, RateLimitRule):
            updates[name] = value.model_copy(update={"limit": PERF_LIMIT})
        elif name.endswith("_per_window") and isinstance(value, int):
            updates[name] = PERF_LIMIT
    return section.model_copy(update=updates) if updates else section


def raised_limits(settings: Settings) -> Settings:
    """``settings`` with every limiter raised to :data:`PERF_LIMIT` (every
    :class:`RateLimitRule` field and every ``*_per_window`` count of every section)."""
    updates: dict[str, Any] = {}
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, BaseModel):
            raised = _raise_limits(value)
            if raised is not value:
                updates[name] = raised
    return settings.model_copy(update=updates)


def bearer(settings: Settings, user_id: uuid.UUID, role: UserRole = UserRole.USER) -> str:
    """An access token of a seeded account (token version 0)."""
    return (
        AccessTokenCodec(settings.security).issue(user_id=user_id, role=role, token_version=0).token
    )


@dataclass(frozen=True, slots=True)
class Conversation:
    id: uuid.UUID
    member: uuid.UUID
    partner: uuid.UUID


@dataclass(frozen=True, slots=True)
class SocialWorld:
    """What :func:`seed_social_world` created."""

    members: list[uuid.UUID]
    moderator: uuid.UUID
    posts: list[uuid.UUID]
    photo_posts: list[uuid.UUID]
    posts_by_author: dict[uuid.UUID, list[uuid.UUID]]
    conversations: list[Conversation]
    private_members: list[uuid.UUID]
    pending: dict[uuid.UUID, list[uuid.UUID]]
    password_accounts: list[uuid.UUID]
    freeze_accounts: list[uuid.UUID]
    delete_accounts: list[uuid.UUID]
    counts: dict[str, int]


async def insert_rows(session: AsyncSession, model: Any, rows: Sequence[dict[str, Any]]) -> None:
    for start in range(0, len(rows), INSERT_BATCH):
        await session.execute(sa.insert(model), list(rows[start : start + INSERT_BATCH]))


def photo_media_row(owner_id: uuid.UUID, created_at: datetime) -> dict[str, Any]:
    """A processed, attached post photo whose derivatives are in the private bucket."""
    media_id = uuid7()
    folder = f"derived/post/{created_at:%Y/%m}/{media_id}"
    return {
        "id": media_id,
        "owner_id": owner_id,
        "purpose": MediaPurpose.POST,
        "status": MediaStatus.PROCESSED,
        "bucket": Bucket.ORIGINALS.value,
        "object_key": f"ingested/post/perf/{media_id}.jpg",
        "content_type": "image/jpeg",
        "byte_size": 1,
        "width": 1280,
        "height": 960,
        "variants": {
            "thumb_256": {"bucket": Bucket.ORIGINALS.value, "key": f"{folder}/thumb_256.webp"},
            "display_1280": {
                "bucket": Bucket.ORIGINALS.value,
                "key": f"{folder}/display_1280.webp",
            },
        },
        "attached_at": created_at,
        "original_purged_at": created_at,
    }


def post_rows(
    authors: Sequence[uuid.UUID], count: int, *, now: datetime, photo_every: int = PHOTO_EVERY
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """``count`` public posts round-robin over ``authors`` (every ``photo_every``-th a photo
    post with one photo): ``(posts, media, post_media)`` rows."""
    posts: list[dict[str, Any]] = []
    media: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    for index in range(count):
        author = authors[index % len(authors)]
        created_at = now - POST_SPAN * (index / count)
        post_id = uuid7()
        photo = index % photo_every == 0
        posts.append(
            {
                "id": post_id,
                "author_id": author,
                "kind": PostKind.PHOTO if photo else PostKind.NOTE,
                "body": "Sabah sisinde çekildi." if photo else NOTE_TEXT,
                "visibility": ContentVisibility.PUBLIC,
                "status": ContentStatus.PUBLISHED,
                "created_at": created_at,
                "updated_at": created_at,
            }
        )
        if photo:
            row = photo_media_row(author, created_at)
            media.append(row)
            links.append({"post_id": post_id, "media_id": row["id"], "position": 0})
    return posts, media, links


async def _seed_graph(
    session: AsyncSession, members: list[uuid.UUID], private_members: list[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Accepted follows (each member follows the next 15) and pending requests to the
    private members; returns the requesters of each private member."""
    now = datetime.now(UTC)
    rows = [
        {
            "follower_id": member,
            "followee_id": members[(index + step) % len(members)],
            "status": FollowStatus.ACCEPTED,
            "accepted_at": now,
        }
        for index, member in enumerate(members)
        for step in range(1, FOLLOWS_PER_MEMBER + 1)
    ]
    pending: dict[uuid.UUID, list[uuid.UUID]] = {}
    for index, private in enumerate(private_members):
        requesters = [
            members[(ACTORS + index * PENDING_PER_PRIVATE_MEMBER + offset) % len(members)]
            for offset in range(PENDING_PER_PRIVATE_MEMBER)
        ]
        pending[private] = requesters
        rows.extend(
            {"follower_id": requester, "followee_id": private, "status": FollowStatus.PENDING}
            for requester in requesters
        )
    await insert_rows(session, Follow, rows)
    await insert_rows(
        session,
        UserSettings,
        [
            {"user_id": private, "profile_visibility": ProfileVisibility.PRIVATE}
            for private in private_members
        ]
        + [{"user_id": member, "messages_from": MessagePermission.EVERYONE} for member in members],
    )
    return pending


async def _seed_reactions(
    session: AsyncSession, members: list[uuid.UUID], posts: list[uuid.UUID]
) -> dict[str, Counter[uuid.UUID]]:
    """Likes, comments, bookmarks; returns the per-post counters."""
    now = datetime.now(UTC)
    likes = [
        {"user_id": members[(index * 7 + step * 13) % len(members)], "post_id": post}
        for index, post in enumerate(posts)
        for step in range(LIKES_PER_POST)
    ]
    comments: list[dict[str, Any]] = []
    for index, post in enumerate(posts):
        first = uuid7()
        comments.append(
            {
                "id": first,
                "post_id": post,
                "author_id": members[(index * 3) % len(members)],
                "body": COMMENT_TEXT,
                "created_at": now - timedelta(minutes=2),
            }
        )
        comments.append(
            {
                "id": uuid7(),
                "post_id": post,
                "author_id": members[(index * 3 + 1) % len(members)],
                "parent_id": first if index % 5 < 2 else None,
                "body": COMMENT_TEXT,
                "created_at": now - timedelta(minutes=1),
            }
        )
    bookmarks = [
        {
            "id": uuid7(),
            "user_id": members[actor],
            "post_id": posts[(actor * 211 + step) % len(posts)],
        }
        for actor in range(ACTORS)
        for step in range(BOOKMARKS_PER_ACTOR)
    ]
    await insert_rows(session, Like, likes)
    await insert_rows(session, Comment, comments)
    await insert_rows(session, Bookmark, bookmarks)
    return {
        "like_count": Counter(row["post_id"] for row in likes),
        "comment_count": Counter(row["post_id"] for row in comments),
        "bookmark_count": Counter(row["post_id"] for row in bookmarks),
    }


async def _seed_conversations(
    session: AsyncSession, members: list[uuid.UUID]
) -> list[Conversation]:
    """100 conversations (member i with member i + 100) of 100 messages, all read."""
    now = datetime.now(UTC)
    conversations: list[Conversation] = []
    rows: list[dict[str, Any]] = []
    participants: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    for index in range(CONVERSATIONS):
        member, partner = members[index], members[index + MEMBERS // 2]
        low, high = sorted((member, partner))
        conversation_id = uuid7()
        conversations.append(Conversation(conversation_id, member, partner))
        rows.append(
            {
                "id": conversation_id,
                "user_low_id": low,
                "user_high_id": high,
                "last_seq": MESSAGES_PER_CONVERSATION,
                "last_message_at": now,
            }
        )
        participants.extend(
            {
                "conversation_id": conversation_id,
                "user_id": user,
                "last_read_seq": MESSAGES_PER_CONVERSATION,
                "accepted_at": now,
                "last_message_at": now,
            }
            for user in (low, high)
        )
        messages.extend(
            {
                "id": uuid7(),
                "conversation_id": conversation_id,
                "sender_id": member if seq % 2 else partner,
                "seq": seq,
                "client_message_id": uuid.uuid4(),
                "kind": MessageKind.TEXT,
                "body": MESSAGE_TEXT,
                "created_at": now - timedelta(seconds=MESSAGES_PER_CONVERSATION - seq),
            }
            for seq in range(1, MESSAGES_PER_CONVERSATION + 1)
        )
    await insert_rows(session, DmConversation, rows)
    await insert_rows(session, DmParticipant, participants)
    await insert_rows(session, DirectMessage, messages)
    return conversations


async def _seed_reports(
    session: AsyncSession,
    members: list[uuid.UUID],
    posts: list[uuid.UUID],
    authors: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Open user reports (the moderation queue)."""
    reasons = (ReportReason.SPAM, ReportReason.HARASSMENT, ReportReason.INAPPROPRIATE)
    priorities = {ReportReason.SPAM: 3, ReportReason.HARASSMENT: 1, ReportReason.INAPPROPRIATE: 2}
    rows = []
    for index in range(OPEN_REPORTS):
        post = posts[-(index + 1)]
        reason = reasons[index % len(reasons)]
        rows.append(
            {
                "id": uuid7(),
                "source": ReportSource.USER,
                "reporter_id": members[(index + 50) % len(members)],
                "target_type": ReportTargetType.POST,
                "target_id": post,
                "target_owner_id": authors[post],
                "reason": reason,
                "priority": priorities[reason],
                "status": ReportStatus.OPEN,
            }
        )
    await insert_rows(session, ModerationReport, rows)


async def _apply_counters(session: AsyncSession, counters: dict[str, Counter[uuid.UUID]]) -> None:
    """Store the post and profile counters the rows imply."""
    for column, counts in counters.items():
        await session.execute(
            sa.text(
                f"UPDATE posts AS p SET {column} = c.n "  # noqa: S608 - fixed column names
                "FROM unnest(CAST(:ids AS uuid[]), CAST(:ns AS integer[])) AS c(id, n) "
                "WHERE p.id = c.id"
            ),
            {"ids": list(counts), "ns": list(counts.values())},
        )
    await session.execute(
        sa.text(
            "UPDATE user_profiles AS u SET "
            "follower_count = (SELECT count(*) FROM follows f "
            "  WHERE f.followee_id = u.user_id AND f.status = 'accepted'), "
            "following_count = (SELECT count(*) FROM follows f "
            "  WHERE f.follower_id = u.user_id AND f.status = 'accepted'), "
            "post_count = (SELECT count(*) FROM posts p "
            "  WHERE p.author_id = u.user_id AND p.deleted_at IS NULL "
            "  AND p.status = 'published')"
        )
    )


async def seed_social_world(session: AsyncSession) -> SocialWorld:
    """Seed the data set of the module docstring and commit it (with ``ANALYZE``)."""
    members = await create_users(session, MEMBERS, prefix="member")
    private_members = await create_users(session, ACTORS, prefix="private")
    (moderator,) = await create_users(session, 1, prefix="mod")
    argon2_accounts = ARGON2_TASKS * ARGON2_ROUNDS
    password_accounts = await create_users(session, ARGON2_TASKS, prefix="pw")
    freeze_accounts = await create_users(session, argon2_accounts, prefix="frz")
    delete_accounts = await create_users(session, argon2_accounts, prefix="del")
    await session.execute(
        sa.update(User).where(User.id == moderator).values(role=UserRole.MODERATOR)
    )
    pending = await _seed_graph(session, members, private_members)
    now = datetime.now(UTC)
    posts, media, links = post_rows(members, POSTS, now=now)
    await insert_rows(session, Post, posts)
    await insert_rows(session, MediaAsset, media)
    await insert_rows(session, PostMedia, links)
    post_ids = [row["id"] for row in posts]
    authors = {row["id"]: row["author_id"] for row in posts}
    posts_by_author: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row in posts:
        posts_by_author.setdefault(row["author_id"], []).append(row["id"])
    counters = await _seed_reactions(session, members, post_ids)
    conversations = await _seed_conversations(session, members)
    await _seed_reports(session, members, post_ids, authors)
    await _apply_counters(session, counters)
    await session.commit()
    for table in ANALYZED:
        await session.execute(sa.text(f"ANALYZE {table}"))
    await session.commit()
    profiles = await session.scalar(sa.select(sa.func.count()).select_from(UserProfile))
    await session.commit()
    return SocialWorld(
        members=members,
        moderator=moderator,
        posts=post_ids,
        photo_posts=[row["post_id"] for row in links],
        posts_by_author=posts_by_author,
        conversations=conversations,
        private_members=private_members,
        pending=pending,
        password_accounts=password_accounts,
        freeze_accounts=freeze_accounts,
        delete_accounts=delete_accounts,
        counts={
            "members": MEMBERS,
            "accounts": int(profiles or 0),
            "posts": len(posts),
            "likes": sum(counters["like_count"].values()),
            "comments": sum(counters["comment_count"].values()),
            "bookmarks": sum(counters["bookmark_count"].values()),
            "conversations": len(conversations),
            "messages": len(conversations) * MESSAGES_PER_CONVERSATION,
            "follows": MEMBERS * FOLLOWS_PER_MEMBER,
        },
    )


# --- The departing member (account-deletion cleanup, contract 12.5) ----------------------------

DEPARTING_POSTS: Final = 200  # half of them photo posts: 100 media
DEPARTING_LIKES: Final = 1_000
DEPARTING_CONVERSATIONS: Final = 5
DEPARTING_MESSAGES_PER_CONVERSATION: Final = 100


@dataclass(frozen=True, slots=True)
class DepartingMember:
    """An account with 200 posts (100 photos), 1,000 likes and 500 messages."""

    user_id: uuid.UUID
    others: list[uuid.UUID]
    counts: dict[str, int]


async def seed_departing_member(session: AsyncSession) -> DepartingMember:
    """The account the cleanup target is measured on: its 200 posts (every second one a
    photo post with one photo), 1,000 likes on the posts of 50 other members and 500
    messages, 100 in each of 5 conversations (every message its own)."""
    (member,) = await create_users(session, 1, prefix="departing")
    others = await create_users(session, 50, prefix="neighbour")
    now = datetime.now(UTC)
    posts, media, links = post_rows([member], DEPARTING_POSTS, now=now, photo_every=2)
    their_posts, _, _ = post_rows(others, DEPARTING_LIKES, now=now, photo_every=DEPARTING_LIKES + 1)
    for row in their_posts:
        row["like_count"] = 1
    await insert_rows(session, Post, [*posts, *their_posts])
    await insert_rows(session, MediaAsset, media)
    await insert_rows(session, PostMedia, links)
    await insert_rows(
        session, Like, [{"user_id": member, "post_id": row["id"]} for row in their_posts]
    )
    conversations: list[dict[str, Any]] = []
    participants: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    for partner in others[:DEPARTING_CONVERSATIONS]:
        low, high = sorted((member, partner))
        conversation_id = uuid7()
        conversations.append(
            {
                "id": conversation_id,
                "user_low_id": low,
                "user_high_id": high,
                "last_seq": DEPARTING_MESSAGES_PER_CONVERSATION,
                "last_message_at": now,
            }
        )
        participants.extend(
            {
                "conversation_id": conversation_id,
                "user_id": user,
                "last_read_seq": DEPARTING_MESSAGES_PER_CONVERSATION if user == member else 0,
                "unread_count": 0 if user == member else DEPARTING_MESSAGES_PER_CONVERSATION,
                "accepted_at": now if user == member else None,
                "last_message_at": now,
            }
            for user in (low, high)
        )
        messages.extend(
            {
                "id": uuid7(),
                "conversation_id": conversation_id,
                "sender_id": member,
                "seq": seq,
                "client_message_id": uuid.uuid4(),
                "kind": MessageKind.TEXT,
                "body": MESSAGE_TEXT,
                "created_at": now - timedelta(seconds=DEPARTING_MESSAGES_PER_CONVERSATION - seq),
            }
            for seq in range(1, DEPARTING_MESSAGES_PER_CONVERSATION + 1)
        )
    await insert_rows(session, DmConversation, conversations)
    await insert_rows(session, DmParticipant, participants)
    await insert_rows(session, DirectMessage, messages)
    await session.execute(
        sa.update(UserProfile)
        .where(UserProfile.user_id == member)
        .values(post_count=DEPARTING_POSTS)
    )
    await session.commit()
    return DepartingMember(
        user_id=member,
        others=others,
        counts={
            "posts": len(posts),
            "media": len(media),
            "likes": len(their_posts),
            "messages": len(messages),
        },
    )
