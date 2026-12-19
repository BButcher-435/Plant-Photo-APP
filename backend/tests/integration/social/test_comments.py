"""Comments (contract 7.5, 15.6): two levels, counts, visibility, moderation and
the comment notifications' visibility skip."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.events.events import CommentPublished
from app.events.outbox import record_event
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User
from app.modules.notifications.enums import NotificationKind
from app.modules.settings.enums import ProfileVisibility
from app.modules.social import service
from app.modules.social.enums import ContentStatus, ReportTargetType
from app.modules.social.models import Comment, Post
from tests.factories.auth import create_user
from tests.factories.moderation import REJECT_ALL_TEXT, REVIEW_ALL_TEXT
from tests.factories.notifications import notifications_of
from tests.factories.settings import set_user_settings
from tests.factories.social import block, create_post, create_report
from tests.integration.social.helpers import (
    API,
    create_comment,
    create_note,
    drain,
    events_of,
    headers,
    recount_profiles,
    system_reports,
)

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _comment_count(session: AsyncSession, post_id: str) -> int:
    count = await session.scalar(sa.select(Post.comment_count).where(Post.id == uuid.UUID(post_id)))
    await session.commit()
    return int(count or 0)


async def _list(
    client: httpx.AsyncClient, settings: Settings, viewer: User | None, path: str, **params: Any
) -> httpx.Response:
    return await client.get(f"{API}{path}", params=params, headers=headers(settings, viewer))


async def _users(session: AsyncSession, settings: Settings, count: int) -> list[User]:
    return [await create_user(session, settings=settings.security) for _ in range(count)]


async def test_two_levels_oldest_first_with_reply_counts(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, first, second = await _users(session, api_settings, 3)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    top = await create_comment(client, api_settings, first, post_id, body="İlk yorum")
    later = await create_comment(client, api_settings, second, post_id, body="İkinci yorum")
    reply = await create_comment(
        client, api_settings, author, post_id, body="Teşekkürler", parent_id=top["id"]
    )

    listed = await _list(client, api_settings, None, f"/posts/{post_id}/comments")
    replies = await _list(client, api_settings, None, f"/comments/{top['id']}/replies")

    assert [item["id"] for item in listed.json()["items"]] == [top["id"], later["id"]]
    assert [item["reply_count"] for item in listed.json()["items"]] == [1, 0]
    assert listed.json()["items"][0]["author"]["id"] == str(first.id)
    assert listed.json()["items"][0]["status"] is None
    assert [item["id"] for item in replies.json()["items"]] == [reply["id"]]
    assert replies.json()["items"][0]["reply_count"] is None
    assert reply["parent_id"] == top["id"]
    assert reply["status"] == "published"
    assert reply["can_delete"] is True
    assert await _comment_count(session, post_id) == 3
    events = await events_of(session, "comment.published")
    assert events[-1] == {
        "comment_id": reply["id"],
        "post_id": post_id,
        "post_author_id": str(author.id),
        "author_id": str(author.id),
        "parent_id": top["id"],
        "parent_author_id": str(first.id),
    }


async def test_a_reply_to_a_reply_or_to_another_post_is_invalid(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter = await _users(session, api_settings, 2)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    other_post = (await create_note(client, api_settings, author, body="Başka bir not"))["post"][
        "id"
    ]
    top = await create_comment(client, api_settings, commenter, post_id)
    reply = await create_comment(client, api_settings, author, post_id, parent_id=top["id"])

    nested = await create_comment(
        client, api_settings, commenter, post_id, parent_id=reply["id"], expect=422
    )
    elsewhere = await create_comment(
        client, api_settings, commenter, other_post, parent_id=top["id"], expect=422
    )
    unknown = await create_comment(
        client, api_settings, commenter, post_id, parent_id=uuid.uuid4(), expect=404
    )

    assert nested["code"] == elsewhere["code"] == "invalid_parent"
    assert unknown["code"] == "comment_not_found"


async def test_deleting_a_top_level_comment_hides_its_replies_and_counts(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter, replier = await _users(session, api_settings, 3)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    top = await create_comment(client, api_settings, commenter, post_id)
    for body in ("Aynen öyle", "Ben de gördüm"):
        await create_comment(client, api_settings, replier, post_id, body=body, parent_id=top["id"])
    single = await create_comment(client, api_settings, replier, post_id, body="Güzel")
    assert await _comment_count(session, post_id) == 4

    # The post author may delete others' comments; a stranger may not.
    refused = await client.delete(
        f"{API}/comments/{top['id']}", headers=headers(api_settings, replier)
    )
    deleted = await client.delete(
        f"{API}/comments/{top['id']}", headers=headers(api_settings, author)
    )
    again = await client.delete(
        f"{API}/comments/{top['id']}", headers=headers(api_settings, author)
    )

    assert (refused.status_code, refused.json()["code"]) == (404, "comment_not_found")
    assert (deleted.status_code, again.status_code) == (204, 204)
    assert await _comment_count(session, post_id) == 1
    listed = await _list(client, api_settings, None, f"/posts/{post_id}/comments")
    assert [item["id"] for item in listed.json()["items"]] == [single["id"]]
    gone = await _list(client, api_settings, None, f"/comments/{top['id']}/replies")
    assert gone.status_code == 404
    stored = await session.scalar(sa.select(Comment.body).where(Comment.id == uuid.UUID(top["id"])))
    assert stored == ""


async def test_deleting_a_reply_by_its_author_counts_one(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter = await _users(session, api_settings, 2)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    top = await create_comment(client, api_settings, commenter, post_id)
    reply = await create_comment(client, api_settings, commenter, post_id, parent_id=top["id"])

    deleted = await client.delete(
        f"{API}/comments/{reply['id']}", headers=headers(api_settings, commenter)
    )

    assert deleted.status_code == 204
    assert await _comment_count(session, post_id) == 1


async def test_a_reported_comment_keeps_its_text_until_released(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter = await _users(session, api_settings, 2)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    comment = await create_comment(client, api_settings, commenter, post_id, body="Delil metni")
    await create_report(
        session,
        target_type=ReportTargetType.COMMENT,
        target_id=uuid.UUID(comment["id"]),
        reporter_id=author.id,
        target_owner_id=commenter.id,
    )

    await client.delete(f"{API}/comments/{comment['id']}", headers=headers(api_settings, commenter))

    body = await session.scalar(
        sa.select(Comment.body).where(Comment.id == uuid.UUID(comment["id"]))
    )
    assert body == "Delil metni"
    await session.commit()
    await service.release_deleted_comment(session, uuid.UUID(comment["id"]))
    await session.commit()
    body = await session.scalar(
        sa.select(Comment.body).where(Comment.id == uuid.UUID(comment["id"]))
    )
    assert body == ""


@pytest.mark.parametrize("text_rules", [[REVIEW_ALL_TEXT]])
async def test_a_held_comment_is_visible_to_its_author_only_and_not_counted(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter = await _users(session, api_settings, 2)
    post = (await create_post(session, author_id=author.id, body="Temiz not")).id
    await recount_profiles(session)

    held = await create_comment(client, api_settings, commenter, str(post), body="Şüpheli")

    assert held["status"] == "held"
    assert await _comment_count(session, str(post)) == 0
    assert len(await system_reports(session, held["id"])) == 1
    assert await events_of(session, "comment.published") == []
    own = await _list(client, api_settings, commenter, f"/posts/{post}/comments")
    others = await _list(client, api_settings, author, f"/posts/{post}/comments")
    assert [item["id"] for item in own.json()["items"]] == [held["id"]]
    assert own.json()["items"][0]["status"] == "held"
    assert others.json()["items"] == []


@pytest.mark.parametrize("text_rules", [[REJECT_ALL_TEXT]])
async def test_a_rejected_comment_stores_nothing(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter = await _users(session, api_settings, 2)
    post = (await create_post(session, author_id=author.id, body="Temiz not")).id
    await recount_profiles(session)

    refused = await create_comment(client, api_settings, commenter, str(post), expect=422)

    assert refused["code"] == "content_rejected"
    assert await session.scalar(sa.select(sa.func.count()).select_from(Comment)) == 0


async def test_moderator_remove_and_restore_apply_the_delta_rule(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter, moderator = await _users(session, api_settings, 3)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    top = await create_comment(client, api_settings, commenter, post_id)
    for body in ("Bir", "Iki"):
        await create_comment(client, api_settings, author, post_id, body=body, parent_id=top["id"])
    assert await _comment_count(session, post_id) == 3

    removed = await service.set_comment_status_by_moderator(
        session, comment_id=uuid.UUID(top["id"]), moderator_id=moderator.id, restore=False
    )
    await session.commit()
    assert removed.status is ContentStatus.REMOVED
    assert await _comment_count(session, post_id) == 0
    restored = await service.set_comment_status_by_moderator(
        session, comment_id=uuid.UUID(top["id"]), moderator_id=moderator.id, restore=True
    )
    await session.commit()
    assert restored.status is ContentStatus.PUBLISHED
    assert await _comment_count(session, post_id) == 3
    unchanged = await service.set_comment_status_by_moderator(
        session, comment_id=uuid.UUID(top["id"]), moderator_id=moderator.id, restore=True
    )
    await session.commit()
    assert unchanged.status is ContentStatus.PUBLISHED
    assert await _comment_count(session, post_id) == 3
    with pytest.raises(service.CommentNotFoundError):
        await service.set_comment_status_by_moderator(
            session, comment_id=uuid.uuid4(), moderator_id=moderator.id, restore=False
        )
    await session.rollback()


async def test_blocked_and_non_active_commenters_are_skipped(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, viewer, blocked, frozen, visible = await _users(session, api_settings, 5)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    for user in (blocked, frozen, visible):
        await create_comment(client, api_settings, user, post_id, body="Bir yorum")
    await block(session, viewer.id, blocked.id)
    await session.execute(
        sa.update(User).where(User.id == frozen.id).values(status=UserStatus.FROZEN)
    )
    await session.commit()

    listed = await _list(client, api_settings, viewer, f"/posts/{post_id}/comments")

    assert [item["author"]["id"] for item in listed.json()["items"]] == [str(visible.id)]
    # The count is not per viewer.
    assert await _comment_count(session, post_id) == 3


async def test_a_private_profiles_comment_is_visible_on_a_post_the_viewer_may_see(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, private, stranger = await _users(session, api_settings, 3)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    comment = await create_comment(client, api_settings, private, post_id)
    await set_user_settings(session, private.id, profile_visibility=ProfileVisibility.PRIVATE)

    for viewer in (stranger, author, None):
        listed = await _list(client, api_settings, viewer, f"/posts/{post_id}/comments")
        assert [item["id"] for item in listed.json()["items"]] == [comment["id"]]
        assert listed.json()["items"][0]["author"]["id"] == str(private.id)


async def test_comments_of_an_invisible_post_are_404(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, stranger = await _users(session, api_settings, 2)
    post_id = (await create_note(client, api_settings, author, visibility="followers"))["post"][
        "id"
    ]

    listed = await _list(client, api_settings, stranger, f"/posts/{post_id}/comments")
    posted = await create_comment(client, api_settings, stranger, post_id, expect=404)

    assert (listed.status_code, listed.json()["code"]) == (404, "post_not_found")
    assert posted["code"] == "post_not_found"


async def _direct_reply(
    session: AsyncSession,
    *,
    post_id: str,
    parent: dict[str, Any],
    author: User,
    parent_author: User,
) -> None:
    """A published reply with its event, as if written just before the change."""
    reply_id = uuid.uuid4()
    await session.execute(
        sa.insert(Comment).values(
            id=reply_id,
            post_id=uuid.UUID(post_id),
            author_id=author.id,
            parent_id=uuid.UUID(parent["id"]),
            body="Cevap",
        )
    )
    await session.execute(
        sa.update(Post)
        .where(Post.id == uuid.UUID(post_id))
        .values(comment_count=Post.comment_count + 1)
    )
    record_event(
        session,
        CommentPublished(
            comment_id=reply_id,
            post_id=uuid.UUID(post_id),
            post_author_id=author.id,
            author_id=author.id,
            parent_id=uuid.UUID(parent["id"]),
            parent_author_id=parent_author.id,
        ),
    )
    await session.commit()


@pytest.mark.parametrize("change", ["follower_removed", "blocked", "blocking", "post_removed"])
async def test_former_participants_lose_the_replies_and_their_notifications(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, change: str
) -> None:
    author, follower = await _users(session, api_settings, 2)
    followed = await client.put(
        f"{API}/users/{author.id}/follow", headers=headers(api_settings, follower)
    )
    assert followed.json() == {"status": "accepted"}
    post_id = (await create_note(client, api_settings, author, visibility="followers"))["post"][
        "id"
    ]
    top = await create_comment(client, api_settings, follower, post_id)
    await drain(api_settings)

    if change == "follower_removed":
        response = await client.delete(
            f"{API}/me/followers/{follower.id}", headers=headers(api_settings, author)
        )
        assert response.status_code == 204
    elif change in {"blocked", "blocking"}:
        blocker, blocked = (author, follower) if change == "blocked" else (follower, author)
        response = await client.put(
            f"{API}/users/{blocked.id}/block", headers=headers(api_settings, blocker)
        )
        assert response.status_code == 204
    else:
        await service.set_post_status_by_moderator(
            session, post_id=uuid.UUID(post_id), moderator_id=author.id, restore=False
        )
        await session.commit()
    # The post author replied to the former participant's comment (written directly
    # when the API no longer lets the author see that comment: a block).
    if change == "follower_removed":
        await create_comment(client, api_settings, author, post_id, parent_id=top["id"])
    else:
        await _direct_reply(
            session, post_id=post_id, parent=top, author=author, parent_author=follower
        )
    await drain(api_settings)

    replies = await _list(client, api_settings, follower, f"/comments/{top['id']}/replies")
    assert (replies.status_code, replies.json()["code"]) == (404, "comment_not_found")
    kinds = [row.kind for row in await notifications_of(session, follower.id)]
    assert NotificationKind.COMMENT_REPLIED not in kinds


async def test_a_visible_reply_notifies_the_parent_and_the_post_author(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    author, commenter, replier = await _users(session, api_settings, 3)
    post_id = (await create_note(client, api_settings, author))["post"]["id"]
    top = await create_comment(client, api_settings, commenter, post_id)
    await create_comment(client, api_settings, replier, post_id, parent_id=top["id"])

    await drain(api_settings)

    to_commenter = [row.kind for row in await notifications_of(session, commenter.id)]
    to_author = [row.kind for row in await notifications_of(session, author.id)]
    assert to_commenter == [NotificationKind.COMMENT_REPLIED]
    assert to_author == [NotificationKind.POST_COMMENTED, NotificationKind.POST_COMMENTED]
