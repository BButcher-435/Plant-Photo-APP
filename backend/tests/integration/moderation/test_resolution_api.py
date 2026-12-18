"""Resolving reports and direct moderation (contract 7.10.3, 15.4, 15.7; D24, D25, D78)."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility, UserRole
from app.core.storage import Bucket, object_storage
from app.events.models import OutboxEvent
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import User, UserProfile
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages.models import DirectMessage
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.models import Observation
from app.modules.social.enums import ContentStatus, ModerationAction, ReportStatus, ReportTargetType
from app.modules.social.models import Comment, Post
from tests.factories.media import create_processed_media
from tests.factories.messages import add_message, create_conversation
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.moderation.helpers import (
    API,
    HOLD,
    Actor,
    ActorFactory,
    comment,
    moderator,
    note,
    open_reports,
    post_row,
    problem,
    report,
    reports_of,
    resolve,
)

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def _post_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    await session.commit()
    count = await session.scalar(
        sa.select(UserProfile.post_count).where(UserProfile.user_id == user_id)
    )
    return int(count or 0)


async def _events(session: AsyncSession, event_type: str) -> list[dict[str, Any]]:
    await session.commit()
    rows = await session.scalars(
        sa.select(OutboxEvent.payload)
        .where(OutboxEvent.event_type == event_type)
        .order_by(OutboxEvent.id)
    )
    return [dict(row) for row in rows]


async def _status(session: AsyncSession, user_id: uuid.UUID) -> UserStatus | None:
    await session.commit()
    return await auth_service.account_status(session, user_id)


# --- Report actions -------------------------------------------------------------------------


async def test_dismiss_publishes_a_held_target_and_closes_every_report(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, mod = await actors(), await moderator(session, api_settings)
    held = await note(session, author.id, hold=HOLD)
    (system,) = await open_reports(session, ReportTargetType.POST, held.id)
    assert await _post_count(session, author.id) == 0

    result = await resolve(client, mod, system.id, "dismiss", note=" yanlış alarm ")

    assert result == {
        "action": "dismiss",
        "target_type": "post",
        "target_id": str(held.id),
        "resolved_reports": 1,
    }
    assert (await post_row(session, held.id)).status is ContentStatus.PUBLISHED
    assert await _post_count(session, author.id) == 1
    (closed,) = await reports_of(session, ReportTargetType.POST, held.id)
    assert (closed.status, closed.action, closed.handled_by_id) == (
        ReportStatus.DISMISSED,
        ModerationAction.DISMISS,
        mod.id,
    )
    assert closed.resolution_note == "yanlış alarm"
    assert closed.handled_at is not None
    assert [event["change"] for event in await _events(session, "post.state_changed")] == [
        "restored"
    ]


async def test_dismiss_leaves_a_published_target_published(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter, mod = await actors(), await actors(), await moderator(session, api_settings)
    post = await note(session, author.id)
    filed = await report(client, reporter, "post", post.id)

    await resolve(client, mod, filed["id"], "dismiss")

    assert (await post_row(session, post.id)).status is ContentStatus.PUBLISHED
    changes = [event["change"] for event in await _events(session, "post.state_changed")]
    assert changes == ["published"]


async def test_remove_content_acts_on_every_open_report_of_the_target(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, first, second = await actors(), await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    one = await report(client, first, "post", post.id, reason="spam")
    await report(client, second, "post", post.id, reason="harassment")

    result = await resolve(client, mod, one["id"], "remove_content")

    assert result["resolved_reports"] == 2
    removed = await post_row(session, post.id)
    assert (removed.status, removed.moderation_reason) == (ContentStatus.REMOVED, "moderator")
    assert await _post_count(session, author.id) == 0
    reports = await reports_of(session, ReportTargetType.POST, post.id)
    assert {(row.status, row.action) for row in reports} == {
        (ReportStatus.ACTIONED, ModerationAction.REMOVE_CONTENT)
    }
    again = await client.post(
        f"{API}/admin/reports/{one['id']}/resolve",
        json={"action": "dismiss"},
        headers=mod.headers,
    )
    assert problem(again) == (409, "report_already_resolved")


async def test_ban_user_removes_the_content_and_bans_its_author(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)
    filed = await report(client, reporter, "comment", reply.id, reason="harassment")
    assert (await client.get(f"{API}/auth/me", headers=author.headers)).status_code == 200

    result = await resolve(client, mod, filed["id"], "ban_user")

    assert result["action"] == "ban_user"
    assert await _status(session, author.id) is UserStatus.BANNED
    await session.commit()
    stored = await session.scalar(sa.select(Comment.status).where(Comment.id == reply.id))
    assert stored is ContentStatus.REMOVED
    assert (await client.get(f"{API}/auth/me", headers=author.headers)).status_code == 401
    (closed,) = await reports_of(session, ReportTargetType.COMMENT, reply.id)
    assert closed.action is ModerationAction.BAN_USER


async def test_moderators_cannot_moderate_their_own_content(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    mod, reporter = await moderator(session, api_settings), await actors()
    post = await note(session, mod.id)
    reply = await comment(session, post, mod.id)
    filed = await report(client, reporter, "post", post.id)

    for response in (
        await client.post(
            f"{API}/admin/reports/{filed['id']}/resolve",
            json={"action": "dismiss"},
            headers=mod.headers,
        ),
        await client.post(f"{API}/admin/posts/{post.id}/remove", headers=mod.headers),
        await client.post(f"{API}/admin/comments/{reply.id}/restore", headers=mod.headers),
    ):
        assert problem(response) == (422, "cannot_moderate_self")
    ban_self = await client.post(f"{API}/admin/users/{mod.id}/ban", headers=mod.headers)
    assert problem(ban_self) == (422, "cannot_target_self")
    assert len(await open_reports(session, ReportTargetType.POST, post.id)) == 1


async def test_a_moderator_cannot_be_banned(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    staff, mod, reporter = (
        await moderator(session, api_settings),
        await moderator(session, api_settings),
        await actors(),
    )
    post = await note(session, staff.id)
    filed = await report(client, reporter, "post", post.id)

    via_report = await client.post(
        f"{API}/admin/reports/{filed['id']}/resolve",
        json={"action": "ban_user"},
        headers=mod.headers,
    )
    direct = await client.post(f"{API}/admin/users/{staff.id}/ban", headers=mod.headers)

    assert problem(via_report) == (403, "cannot_target_staff")
    assert problem(direct) == (403, "cannot_target_staff")
    assert (await post_row(session, post.id)).status is ContentStatus.PUBLISHED
    assert len(await open_reports(session, ReportTargetType.POST, post.id)) == 1
    assert await _status(session, staff.id) is UserStatus.ACTIVE


async def test_ban_and_unban(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user, mod = await actors(), await moderator(session, api_settings)
    url = f"{API}/admin/users/{user.id}"

    not_banned = await client.post(f"{url}/unban", headers=mod.headers)
    first = await client.post(f"{url}/ban", headers=mod.headers)
    second = await client.post(f"{url}/ban", headers=mod.headers)
    banned_status = await _status(session, user.id)
    lifted = await client.post(f"{url}/unban", headers=mod.headers)
    unknown = await client.post(f"{API}/admin/users/{uuid.uuid4()}/ban", headers=mod.headers)

    assert problem(not_banned) == (409, "not_banned")
    assert (first.status_code, second.status_code, lifted.status_code) == (204, 204, 204)
    assert first.headers["cache-control"] == "no-store"
    assert banned_status is UserStatus.BANNED
    assert await _status(session, user.id) is UserStatus.ACTIVE
    assert problem(unknown) == (404, "user_not_found")


# --- Content deleted while reported ---------------------------------------------------------


async def test_release_wipes_a_post_its_author_deleted_while_reported(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter, mod = await actors(), await actors(), await moderator(session, api_settings)
    post = await note(session, author.id, body="Kanıt olarak kalacak metin")
    filed = await report(client, reporter, "post", post.id)
    deleted = await client.delete(f"{API}/posts/{post.id}", headers=author.headers)
    assert deleted.status_code == 204
    await session.commit()
    kept = await session.scalar(sa.select(Post.body).where(Post.id == post.id))
    assert kept == "Kanıt olarak kalacak metin"
    detail = await client.get(f"{API}/admin/reports/{filed['id']}", headers=mod.headers)
    assert detail.json()["target"]["post"]["deleted"] is True
    assert detail.json()["target"]["post"]["body"] == "Kanıt olarak kalacak metin"

    await resolve(client, mod, filed["id"], "dismiss")

    await session.commit()
    assert await session.scalar(sa.select(Post.body).where(Post.id == post.id)) == ""


async def test_release_wipes_a_comment_its_author_deleted_while_reported(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, commenter = await actors(), await actors()
    reporter, mod = await actors(), await moderator(session, api_settings)
    post = await note(session, author.id)
    reply = await comment(session, post, commenter.id, body="Saklanacak yorum")
    filed = await report(client, reporter, "comment", reply.id)
    deleted = await client.delete(f"{API}/comments/{reply.id}", headers=commenter.headers)
    assert deleted.status_code == 204
    await session.commit()
    assert await session.scalar(sa.select(Comment.body).where(Comment.id == reply.id)) == (
        "Saklanacak yorum"
    )

    await resolve(client, mod, filed["id"], "remove_content")

    await session.commit()
    assert await session.scalar(sa.select(Comment.body).where(Comment.id == reply.id)) == ""


async def test_release_wipes_a_message_its_sender_unsent_while_reported(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    sender, recipient, mod = await actors(), await actors(), await moderator(session, api_settings)
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id, body="Sana zarar veririm.")
    filed = await report(client, recipient, "message", message.id, reason="harassment")
    unsent = await client.delete(
        f"{API}/messages/conversations/{conversation.id}/messages/{message.id}",
        headers=sender.headers,
    )
    assert unsent.status_code == 204, unsent.text
    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is not None
    assert (row.deleted_at is not None, row.body) == (True, "Sana zarar veririm.")
    detail = await client.get(f"{API}/admin/reports/{filed['id']}", headers=mod.headers)
    assert detail.json()["target"]["message"]["body"] == "Sana zarar veririm."

    await resolve(client, mod, filed["id"], "dismiss")

    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is None or row.body is None


# --- Direct moderation of posts and comments ------------------------------------------------


async def test_direct_remove_and_restore_of_a_post(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter, mod = await actors(), await actors(), await moderator(session, api_settings)
    post = await note(session, author.id)
    filed = await report(client, reporter, "post", post.id)

    removed = await client.post(
        f"{API}/admin/posts/{post.id}/remove", json={"note": "spam"}, headers=mod.headers
    )
    restored = await client.post(f"{API}/admin/posts/{post.id}/restore", headers=mod.headers)
    unknown = await client.post(f"{API}/admin/posts/{uuid.uuid4()}/remove", headers=mod.headers)

    assert (removed.status_code, restored.status_code) == (204, 204)
    assert removed.headers["cache-control"] == "no-store"
    assert problem(unknown) == (404, "post_not_found")
    assert (await post_row(session, post.id)).status is ContentStatus.PUBLISHED
    (closed,) = await reports_of(session, ReportTargetType.POST, post.id)
    assert (closed.id, closed.status, closed.action, closed.resolution_note) == (
        uuid.UUID(filed["id"]),
        ReportStatus.ACTIONED,
        ModerationAction.REMOVE_CONTENT,
        "spam",
    )
    assert [event["change"] for event in await _events(session, "post.state_changed")] == [
        "published",
        "removed",
        "restored",
    ]


async def test_a_direct_restore_dismisses_the_open_reports_of_a_held_post(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, mod = await actors(), await moderator(session, api_settings)
    held = await note(session, author.id, hold=HOLD)

    response = await client.post(f"{API}/admin/posts/{held.id}/restore", headers=mod.headers)

    assert response.status_code == 204
    assert (await post_row(session, held.id)).status is ContentStatus.PUBLISHED
    (closed,) = await reports_of(session, ReportTargetType.POST, held.id)
    assert (closed.status, closed.action) == (ReportStatus.DISMISSED, ModerationAction.DISMISS)


async def test_direct_remove_and_restore_of_comments_keep_counts_exact(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, commenter, mod = await actors(), await actors(), await moderator(session, api_settings)
    post = await note(session, author.id)
    top = await comment(session, post, commenter.id)
    await comment(session, post, author.id, parent_id=top.id)
    await comment(session, post, commenter.id, parent_id=top.id)
    assert (await post_row(session, post.id)).comment_count == 3

    removed = await client.post(f"{API}/admin/comments/{top.id}/remove", headers=mod.headers)
    after_remove = (await post_row(session, post.id)).comment_count
    restored = await client.post(f"{API}/admin/comments/{top.id}/restore", headers=mod.headers)
    unknown = await client.post(f"{API}/admin/comments/{uuid.uuid4()}/remove", headers=mod.headers)

    assert (removed.status_code, restored.status_code) == (204, 204)
    assert after_remove == 0
    assert (await post_row(session, post.id)).comment_count == 3
    assert problem(unknown) == (404, "comment_not_found")


# --- User targets (profile content, decision D78) -------------------------------------------


async def _avatar(session: AsyncSession, settings: Settings, user: Actor) -> uuid.UUID:
    processed = await create_processed_media(
        session,
        owner_id=user.id,
        purpose=MediaPurpose.AVATAR,
        visibility=ContentVisibility.PUBLIC,
        settings=settings,
        store_exif=False,
        store_embedding=False,
    )
    await auth_service.replace_avatar(
        session,
        user.id,
        media_id=processed.media_id,
        avatar_key=processed.variants[media_service.THUMBNAIL_VARIANT].key,
    )
    await media_service.mark_attached(session, [processed.media_id])
    await session.commit()
    return processed.media_id


async def _keys_of(media_id: uuid.UUID) -> set[str]:
    keys: set[str] = set()
    for bucket in (Bucket.PUBLIC, Bucket.ORIGINALS):
        pages = object_storage.client.get_paginator("list_objects_v2").paginate(
            Bucket=object_storage.bucket_name(bucket)
        )
        async for page in pages:
            keys.update(
                item["Key"] for item in page.get("Contents", []) if str(media_id) in item["Key"]
            )
    return keys


async def _profile(session: AsyncSession, user_id: uuid.UUID) -> UserProfile:
    await session.commit()
    profile = await session.get(UserProfile, user_id, populate_existing=True)
    assert profile is not None
    return profile


async def test_remove_content_clears_a_reported_profile_and_purges_the_avatar(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors(display_name="Kaba Ad", bio="Kaba biyografi", location_label="Bir yer")
    reporter, mod = await actors(), await moderator(session, api_settings)
    avatar = await _avatar(session, api_settings, user)
    assert await _keys_of(avatar)
    filed = await report(client, reporter, "user", user.id, reason="inappropriate")

    result = await resolve(client, mod, filed["id"], "remove_content")

    assert result["resolved_reports"] == 1
    profile = await _profile(session, user.id)
    assert (
        profile.display_name,
        profile.bio,
        profile.location_label,
        profile.avatar_media_id,
        profile.avatar_key,
    ) == (None, None, None, None, None)
    assert await _keys_of(avatar) == set()
    asset = await session.get(MediaAsset, avatar, populate_existing=True)
    assert asset is not None
    assert asset.status is MediaStatus.DELETED
    assert await _status(session, user.id) is UserStatus.ACTIVE


async def test_ban_user_on_a_profile_report_clears_and_bans_and_unban_keeps_it_cleared(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors(display_name="Sahte Hesap", bio="Reklam")
    reporter, mod = await actors(), await moderator(session, api_settings)
    filed = await report(client, reporter, "user", user.id)

    await resolve(client, mod, filed["id"], "ban_user")
    lifted = await client.post(f"{API}/admin/users/{user.id}/unban", headers=mod.headers)

    assert lifted.status_code == 204
    assert await _status(session, user.id) is UserStatus.ACTIVE
    profile = await _profile(session, user.id)
    assert (profile.display_name, profile.bio) == (None, None)


async def test_a_frozen_users_profile_can_be_cleared(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    user = await actors(bio="Dondurulmuş ama kaba", status=UserStatus.FROZEN)
    reporter, mod = await actors(), await moderator(session, api_settings)
    filed = await report(client, reporter, "user", user.id)

    await resolve(client, mod, filed["id"], "remove_content")

    assert (await _profile(session, user.id)).bio is None
    assert await _status(session, user.id) is UserStatus.FROZEN


# --- Observations and messages --------------------------------------------------------------


async def test_remove_content_deletes_a_reported_observation(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    owner, reporter, mod = await actors(), await actors(), await moderator(session, api_settings)
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=owner.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    filed = await report(
        client, reporter, "observation", observation.id, reason="sensitive_location"
    )

    result = await resolve(client, mod, filed["id"], "remove_content")
    detail = await client.get(f"{API}/admin/reports/{filed['id']}", headers=mod.headers)

    assert result["resolved_reports"] == 1
    await session.commit()
    deleted_at = await session.scalar(
        sa.select(Observation.deleted_at).where(Observation.id == observation.id)
    )
    assert deleted_at is not None
    assert [event["observation_id"] for event in await _events(session, "observation.deleted")] == [
        str(observation.id)
    ]
    assert detail.json()["target"]["observation"]["deleted"] is True
    visible = await client.get(f"{API}/observations/{observation.id}", headers=reporter.headers)
    assert visible.status_code == 404


async def test_remove_content_wipes_a_reported_message_for_both_participants(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    sender, recipient, mod = await actors(), await actors(), await moderator(session, api_settings)
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id, body="Tehdit içeren mesaj")
    filed = await report(client, recipient, "message", message.id, reason="harassment")

    await resolve(client, mod, filed["id"], "remove_content")

    for participant in (sender, recipient):
        history = await client.get(
            f"{API}/messages/conversations/{conversation.id}/messages",
            headers=participant.headers,
        )
        assert history.status_code == 200, history.text
        (item,) = history.json()["items"]
        assert (item["id"], item["deleted"], item["body"]) == (str(message.id), True, None)
    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is not None
    assert row.body is None
    (closed,) = await reports_of(session, ReportTargetType.MESSAGE, message.id)
    assert closed.action is ModerationAction.REMOVE_CONTENT


async def test_a_resolution_survives_a_target_that_no_longer_exists(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    author, reporter, mod = await actors(), await actors(), await moderator(session, api_settings)
    post = await note(session, author.id)
    filed = await report(client, reporter, "post", post.id)
    async with db.sessionmaker() as work:
        await work.execute(sa.delete(Post).where(Post.id == post.id))
        await work.execute(
            sa.update(UserProfile)
            .where(UserProfile.user_id == author.id)
            .values(post_count=UserProfile.post_count - 1)
        )
        await work.commit()

    result = await resolve(client, mod, filed["id"], "remove_content")

    assert result["resolved_reports"] == 1
    roles = await session.scalar(sa.select(User.role).where(User.id == mod.id))
    assert roles is UserRole.MODERATOR
