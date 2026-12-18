"""Social notifications of the ``notifications`` consumer: follows, likes,
comments, messages and support answers; actors, actor-keyed dedupe, the skip
rules, and the service functions the messages and account modules call."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.events import (
    CommentPublished,
    FollowAccepted,
    FollowCreated,
    MessageSent,
    PostLiked,
    SupportTicketAnswered,
)
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.notifications import service
from app.modules.notifications.consumers import HandlingOutcome, NotificationDeps, handle
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.models import Notification
from app.modules.settings.enums import TicketStatus
from app.modules.social.enums import ContentStatus
from tests.factories.auth import auth_headers, create_user
from tests.factories.events import envelope
from tests.factories.messages import add_message, create_conversation, set_participant
from tests.factories.notifications import create_notification, notifications_of
from tests.factories.settings import create_ticket, set_user_settings
from tests.factories.social import block, create_comment, create_post
from tests.privacy import assert_no_personal_data

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


async def _set_status(session: AsyncSession, user_id: uuid.UUID, status: UserStatus) -> None:
    await session.execute(sa.update(User).where(User.id == user_id).values(status=status))
    await session.commit()


def _summary(rows: list[Notification]) -> list[tuple[NotificationKind, uuid.UUID | None]]:
    return [(row.kind, row.actor_id) for row in rows]


# --- Follows --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind"),
    [("accepted", NotificationKind.NEW_FOLLOWER), ("pending", NotificationKind.FOLLOW_REQUEST)],
)
async def test_a_follow_notifies_the_followee_once(
    session: AsyncSession,
    deps: NotificationDeps,
    recipient: User,
    *,
    status: Any,
    kind: NotificationKind,
) -> None:
    follower = await create_user(session)
    event = FollowCreated(follower_id=follower.id, followee_id=recipient.id, status=status)

    first = await handle(envelope(event), deps=deps)
    # Follow, unfollow, follow again: a new event with the same actor.
    again = await handle(envelope(event), deps=deps)

    assert (first, again) == (HandlingOutcome.APPLIED, HandlingOutcome.SKIPPED)
    (row,) = await notifications_of(session, recipient.id)
    assert (row.kind, row.actor_id, row.payload) == (kind, follower.id, {})
    assert row.dedupe_key == f"{kind.value}:{follower.id}"


async def test_an_accepted_request_notifies_the_follower(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    followee = await create_user(session)

    outcome = await handle(
        envelope(FollowAccepted(follower_id=recipient.id, followee_id=followee.id)), deps=deps
    )

    assert outcome is HandlingOutcome.APPLIED
    (row,) = await notifications_of(session, recipient.id)
    assert (row.kind, row.actor_id, row.payload) == (
        NotificationKind.FOLLOW_ACCEPTED,
        followee.id,
        {},
    )
    assert row.dedupe_key == f"follow_accepted:{followee.id}"


# --- Likes ----------------------------------------------------------------------------


async def test_likes_notify_the_author_once_per_liker(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    post = await create_post(session, author_id=recipient.id)
    liker = await create_user(session)
    other = await create_user(session)

    def liked(user_id: uuid.UUID) -> PostLiked:
        return PostLiked(post_id=post.id, author_id=recipient.id, user_id=user_id)

    outcomes = [
        await handle(envelope(liked(liker.id)), deps=deps),
        await handle(envelope(liked(liker.id)), deps=deps),
        await handle(envelope(liked(other.id)), deps=deps),
    ]

    assert outcomes == [
        HandlingOutcome.APPLIED,
        HandlingOutcome.SKIPPED,
        HandlingOutcome.APPLIED,
    ]
    rows = await notifications_of(session, recipient.id)
    assert _summary(rows) == [
        (NotificationKind.POST_LIKED, liker.id),
        (NotificationKind.POST_LIKED, other.id),
    ]
    assert rows[0].payload == {"post_id": str(post.id)}
    assert rows[0].dedupe_key == f"post_liked:{post.id}:{liker.id}"


@pytest.mark.parametrize(
    "post_state",
    [
        {"deleted": True},
        {"status": ContentStatus.HELD, "moderation_reason": "rule:test"},
        {"status": ContentStatus.REMOVED, "moderation_reason": "moderator"},
    ],
    ids=["deleted", "held", "removed"],
)
async def test_likes_of_unpublished_posts_notify_nobody(
    session: AsyncSession, deps: NotificationDeps, recipient: User, post_state: dict[str, Any]
) -> None:
    post = await create_post(session, author_id=recipient.id, **post_state)
    liker = await create_user(session)

    outcome = await handle(
        envelope(PostLiked(post_id=post.id, author_id=recipient.id, user_id=liker.id)), deps=deps
    )

    assert outcome is HandlingOutcome.SKIPPED
    assert await notifications_of(session, recipient.id) == []


# --- Comments -------------------------------------------------------------------------


async def test_a_comment_notifies_the_post_author(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    post = await create_post(session, author_id=recipient.id)
    commenter = await create_user(session)
    comment = await create_comment(session, post_id=post.id, author_id=commenter.id)
    event = CommentPublished(
        comment_id=comment.id,
        post_id=post.id,
        post_author_id=recipient.id,
        author_id=commenter.id,
        parent_id=None,
        parent_author_id=None,
    )
    delivery = envelope(event)

    assert await handle(delivery, deps=deps) is HandlingOutcome.APPLIED

    (row,) = await notifications_of(session, recipient.id)
    assert (row.kind, row.actor_id) == (NotificationKind.POST_COMMENTED, commenter.id)
    assert row.payload == {"post_id": str(post.id), "comment_id": str(comment.id)}
    assert row.dedupe_key == f"{delivery['event_id']}:post_commented"


async def test_a_reply_notifies_the_parent_author_and_the_post_author(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    post_author = await create_user(session)
    replier = await create_user(session)
    post = await create_post(session, author_id=post_author.id)
    parent = await create_comment(session, post_id=post.id, author_id=recipient.id)
    reply = await create_comment(
        session, post_id=post.id, author_id=replier.id, parent_id=parent.id
    )

    outcome = await handle(
        envelope(
            CommentPublished(
                comment_id=reply.id,
                post_id=post.id,
                post_author_id=post_author.id,
                author_id=replier.id,
                parent_id=parent.id,
                parent_author_id=recipient.id,
            )
        ),
        deps=deps,
    )

    assert outcome is HandlingOutcome.APPLIED
    (replied,) = await notifications_of(session, recipient.id)
    assert (replied.kind, replied.actor_id) == (NotificationKind.COMMENT_REPLIED, replier.id)
    assert replied.payload == {
        "post_id": str(post.id),
        "comment_id": str(reply.id),
        "parent_id": str(parent.id),
    }
    (commented,) = await notifications_of(session, post_author.id)
    assert commented.kind is NotificationKind.POST_COMMENTED


async def test_a_reply_to_the_post_author_notifies_them_once(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    replier = await create_user(session)
    post = await create_post(session, author_id=recipient.id)
    parent = await create_comment(session, post_id=post.id, author_id=recipient.id)
    reply = await create_comment(
        session, post_id=post.id, author_id=replier.id, parent_id=parent.id
    )

    await handle(
        envelope(
            CommentPublished(
                comment_id=reply.id,
                post_id=post.id,
                post_author_id=recipient.id,
                author_id=replier.id,
                parent_id=parent.id,
                parent_author_id=recipient.id,
            )
        ),
        deps=deps,
    )

    rows = await notifications_of(session, recipient.id)
    assert _summary(rows) == [(NotificationKind.COMMENT_REPLIED, replier.id)]


@pytest.mark.parametrize(
    "comment_state",
    [{"deleted": True}, {"status": ContentStatus.HELD, "moderation_reason": "rule:test"}],
    ids=["deleted", "held"],
)
async def test_a_comment_gone_at_handling_time_notifies_nobody(
    session: AsyncSession,
    deps: NotificationDeps,
    recipient: User,
    comment_state: dict[str, Any],
) -> None:
    post = await create_post(session, author_id=recipient.id)
    commenter = await create_user(session)
    comment = await create_comment(
        session, post_id=post.id, author_id=commenter.id, **comment_state
    )

    outcome = await handle(
        envelope(
            CommentPublished(
                comment_id=comment.id,
                post_id=post.id,
                post_author_id=recipient.id,
                author_id=commenter.id,
                parent_id=None,
                parent_author_id=None,
            )
        ),
        deps=deps,
    )

    assert outcome is HandlingOutcome.SKIPPED
    assert await notifications_of(session, recipient.id) == []


# --- Messages -------------------------------------------------------------------------


async def _sent(
    session: AsyncSession, sender: User, recipient: User, **message: Any
) -> tuple[MessageSent, uuid.UUID]:
    conversation = await create_conversation(session, sender.id, recipient.id)
    sent = await add_message(session, conversation.id, sender.id, **message)
    event = MessageSent(
        message_id=sent.id,
        conversation_id=conversation.id,
        sender_id=sender.id,
        recipient_id=recipient.id,
        sent_at=NOW,
    )
    return event, conversation.id


async def test_a_message_notifies_its_recipient(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    sender = await create_user(session)
    event, conversation_id = await _sent(session, sender, recipient, body="Gizli metin")

    assert await handle(envelope(event), deps=deps) is HandlingOutcome.APPLIED

    (row,) = await notifications_of(session, recipient.id)
    assert (row.kind, row.actor_id) == (NotificationKind.MESSAGE_RECEIVED, sender.id)
    assert row.payload == {"conversation_id": str(conversation_id)}
    assert_no_personal_data(row.payload, strings=("Gizli metin", str(sender.id)))


@pytest.mark.parametrize("state", ["muted", "read", "cleared", "deleted"])
async def test_a_message_the_recipient_cannot_need_notifies_nobody(
    session: AsyncSession, deps: NotificationDeps, recipient: User, state: str
) -> None:
    sender = await create_user(session)
    event, conversation_id = await _sent(session, sender, recipient, deleted=state == "deleted")
    if state == "muted":
        await set_participant(session, conversation_id, recipient.id, is_muted=True)
    elif state == "read":
        await set_participant(session, conversation_id, recipient.id, last_read_seq=1)
    elif state == "cleared":
        await set_participant(
            session, conversation_id, recipient.id, last_read_seq=1, cleared_through_seq=1
        )

    assert await handle(envelope(event), deps=deps) is HandlingOutcome.SKIPPED
    assert await notifications_of(session, recipient.id) == []


# --- Support answers ------------------------------------------------------------------


async def test_an_answered_ticket_notifies_its_author_without_an_actor(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    ticket = await create_ticket(
        session,
        user_id=recipient.id,
        status=TicketStatus.RESOLVED,
        response="Sorununuz çözüldü.",
    )
    event = SupportTicketAnswered(
        ticket_id=ticket.id, user_id=recipient.id, status="resolved", answered_at=NOW
    )

    assert await handle(envelope(event), deps=deps) is HandlingOutcome.APPLIED

    (row,) = await notifications_of(session, recipient.id)
    assert (row.kind, row.actor_id) == (NotificationKind.SUPPORT_TICKET_ANSWERED, None)
    assert row.payload == {"ticket_id": str(ticket.id), "status": "resolved"}
    assert_no_personal_data(row.payload, strings=("Sorununuz", ticket.subject))


# --- Skip rules -----------------------------------------------------------------------


async def test_liking_your_own_post_notifies_nobody(
    session: AsyncSession, deps: NotificationDeps, recipient: User
) -> None:
    post = await create_post(session, author_id=recipient.id)

    outcome = await handle(
        envelope(PostLiked(post_id=post.id, author_id=recipient.id, user_id=recipient.id)),
        deps=deps,
    )

    assert outcome is HandlingOutcome.SKIPPED
    assert await notifications_of(session, recipient.id) == []


@pytest.mark.parametrize(
    "case", ["recipient_frozen", "actor_banned", "actor_deleted", "blocked", "blocking", "opt_out"]
)
async def test_skip_rules(
    session: AsyncSession, deps: NotificationDeps, recipient: User, case: str
) -> None:
    actor = await create_user(
        session, status=UserStatus.DELETED if case == "actor_deleted" else UserStatus.ACTIVE
    )
    if case == "recipient_frozen":
        await _set_status(session, recipient.id, UserStatus.FROZEN)
    elif case == "actor_banned":
        await _set_status(session, actor.id, UserStatus.BANNED)
    elif case == "blocked":
        await block(session, recipient.id, actor.id)
    elif case == "blocking":
        await block(session, actor.id, recipient.id)
    elif case == "opt_out":
        await set_user_settings(
            session, recipient.id, notification_preferences={"new_follower": {"in_app": False}}
        )

    outcome = await handle(
        envelope(FollowCreated(follower_id=actor.id, followee_id=recipient.id, status="accepted")),
        deps=deps,
    )

    assert outcome is HandlingOutcome.SKIPPED
    assert await notifications_of(session, recipient.id) == []


# --- Reading, message read markers and erasure ----------------------------------------


async def test_the_inbox_renders_actors_and_hides_block_related_ones(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, recipient: User
) -> None:
    friend = await create_user(session, username="dost_kullanici", display_name="Dost")
    gone = await create_user(session)
    blocked = await create_user(session)
    for actor in (friend, gone, blocked):
        await create_notification(
            session, user_id=recipient.id, kind=NotificationKind.NEW_FOLLOWER, actor_id=actor.id
        )
    await create_notification(session, user_id=recipient.id)
    await _set_status(session, gone.id, UserStatus.BANNED)
    await block(session, blocked.id, recipient.id)
    headers = auth_headers(api_settings, recipient)

    listed = (await client.get("/api/v1/notifications", headers=headers)).json()["items"]
    unread = (await client.get("/api/v1/notifications/unread-count", headers=headers)).json()

    actors = [item["actor"] for item in listed]
    assert actors == [
        None,
        None,
        {
            "id": str(friend.id),
            "username": "dost_kullanici",
            "display_name": "Dost",
            "avatar_url": None,
        },
    ]
    assert [item["kind"] for item in listed] == [
        "observation_verified",
        "new_follower",
        "new_follower",
    ]
    assert unread == {"count": 3}


async def test_opening_a_conversation_marks_its_message_notifications_read(
    session: AsyncSession, recipient: User
) -> None:
    conversation_id = uuid.uuid4()
    other_conversation = uuid.uuid4()

    async def message_notification(conversation: uuid.UUID) -> Notification:
        return await create_notification(
            session,
            user_id=recipient.id,
            kind=NotificationKind.MESSAGE_RECEIVED,
            payload={"conversation_id": str(conversation)},
        )

    mine = [await message_notification(conversation_id) for _ in range(2)]
    elsewhere = await message_notification(other_conversation)
    already = await create_notification(
        session,
        user_id=recipient.id,
        kind=NotificationKind.MESSAGE_RECEIVED,
        payload={"conversation_id": str(conversation_id)},
        read_at=NOW,
    )

    marked = await service.mark_message_notifications_read(
        session, recipient.id, conversation_id, now=datetime.now(UTC)
    )
    await session.commit()

    assert marked == 2
    rows = {row.id: row for row in await notifications_of(session, recipient.id)}
    assert all(rows[row.id].read_at is not None for row in mine)
    assert rows[elsewhere.id].read_at is None
    assert rows[already.id].read_at == NOW


async def test_erasure_deletes_own_notifications_in_batches(
    session: AsyncSession, recipient: User
) -> None:
    other = await create_user(session)
    for _ in range(3):
        await create_notification(session, user_id=recipient.id)
    # Caused by the erased user: stays, its actor renders as null.
    caused = await create_notification(
        session, user_id=other.id, kind=NotificationKind.NEW_FOLLOWER, actor_id=recipient.id
    )

    batches = []
    while True:
        deleted = await service.erase_user_notifications(session, recipient.id, limit=2)
        await session.commit()
        batches.append(deleted)
        if deleted == 0:
            break

    assert batches == [2, 1, 0]
    assert await notifications_of(session, recipient.id) == []
    assert [row.id for row in await notifications_of(session, other.id)] == [caused.id]
