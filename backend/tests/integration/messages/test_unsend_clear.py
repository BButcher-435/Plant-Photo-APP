"""Unsend (for everyone) and clear (for me), reported messages kept as evidence (D36)."""

from __future__ import annotations

import uuid

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages import service
from app.modules.messages.models import DirectMessage, DmSyncState
from app.modules.social.enums import ReportStatus, ReportTargetType
from app.modules.social.models import ModerationReport
from tests.factories.media import create_uploaded_media
from tests.factories.social import create_report
from tests.integration.messages.conftest import (
    API,
    Actor,
    ActorFactory,
    chat,
    conversation,
    history,
    send,
    send_text,
    sync_page,
)


async def _unsend(
    client: httpx.AsyncClient, actor: Actor, conversation_id: str, message_id: str
) -> httpx.Response:
    return await client.delete(
        f"{API}/conversations/{conversation_id}/messages/{message_id}", headers=actor.headers
    )


async def _last_seq(session: AsyncSession, user: Actor) -> int:
    value = await session.scalar(
        sa.select(DmSyncState.last_seq).where(DmSyncState.user_id == user.id)
    )
    await session.commit()
    return int(value or 0)


async def test_unsend_wipes_the_message_for_both_and_discards_its_photo(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await create_uploaded_media(session, owner_id=ayse.id, purpose=MediaPurpose.MESSAGE)
    photo = await send(client, ayse, conversation_id, kind="image", media_id=media_id, body="Not")
    assert photo.status_code == 201
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]

    forbidden = await _unsend(client, mehmet, conversation_id, photo.json()["id"])
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "not_message_sender"
    assert (await _unsend(client, ayse, conversation_id, photo.json()["id"])).status_code == 204
    seq_after = await _last_seq(session, mehmet)
    assert (await _unsend(client, ayse, conversation_id, photo.json()["id"])).status_code == 204
    assert await _last_seq(session, mehmet) == seq_after

    expected = {"deleted": True, "body": None, "attachment": None}
    for viewer in (ayse, mehmet):
        item = (await history(client, viewer, conversation_id))["items"][0]
        assert {key: item[key] for key in expected} == expected
        last = (await conversation(client, viewer, conversation_id))["last_message"]
        assert {key: last[key] for key in expected} == expected
    synced = (await sync_page(client, mehmet, mehmet_cursor))["items"]
    assert [item["type"] for item in synced] == ["message"]
    assert synced[0]["message"]["deleted"] is True
    assert (await conversation(client, mehmet, conversation_id))["unread_count"] == 0
    row = await session.scalar(
        sa.select(DirectMessage).where(DirectMessage.id == uuid.UUID(photo.json()["id"]))
    )
    assert row is not None
    assert (row.body, row.media_id, row.observation_id) == (None, None, None)
    status = await session.scalar(sa.select(MediaAsset.status).where(MediaAsset.id == media_id))
    assert status is MediaStatus.DELETED
    missing = await _unsend(client, ayse, conversation_id, str(uuid.uuid4()))
    assert missing.json()["code"] == "message_not_found"


async def test_a_reported_message_keeps_its_content_until_released(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    sent = await send_text(client, ayse, conversation_id, "Seni her yerde bulurum.")
    message_id = uuid.UUID(sent["id"])
    report = await create_report(
        session,
        target_type=ReportTargetType.MESSAGE,
        target_id=message_id,
        reporter_id=mehmet.id,
        target_owner_id=ayse.id,
    )
    assert (await _unsend(client, ayse, conversation_id, sent["id"])).status_code == 204
    shown = (await history(client, mehmet, conversation_id))["items"][0]
    assert shown["deleted"] is True
    assert shown["body"] is None
    async with db.session() as moderator:
        preview = await service.moderation_preview(moderator, message_id)
    assert preview is not None
    assert preview.deleted is True
    assert preview.body == "Seni her yerde bulurum."

    await session.execute(
        sa.update(ModerationReport)
        .where(ModerationReport.id == report.id)
        .values(status=ReportStatus.DISMISSED, action="dismiss", handled_at=sa.func.now())
    )
    await session.commit()
    async with db.session() as moderator:
        assert await service.release_reported_message(moderator, message_id) == {}
        await moderator.commit()
    body = await session.scalar(sa.select(DirectMessage.body).where(DirectMessage.id == message_id))
    assert body is None


async def test_clear_hides_history_for_me_and_the_inbox_returns_on_a_new_message(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    first = await send_text(client, ayse, conversation_id, "Bir")
    await send_text(client, mehmet, conversation_id, "Iki")
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]
    for _ in range(2):
        cleared = await client.delete(
            f"{API}/conversations/{conversation_id}", headers=mehmet.headers
        )
        assert cleared.status_code == 204
    seq_after_clears = await _last_seq(session, mehmet)
    items = (await sync_page(client, mehmet, mehmet_cursor))["items"]
    assert [item["type"] for item in items] == ["conversation"]
    cleared_again = await client.delete(
        f"{API}/conversations/{conversation_id}", headers=mehmet.headers
    )
    assert cleared_again.status_code == 204
    assert await _last_seq(session, mehmet) == seq_after_clears
    assert items[0]["conversation"]["cleared_through_seq"] == 2
    assert (await history(client, mehmet, conversation_id))["items"] == []
    hidden = await client.get(
        f"{API}/conversations/{conversation_id}/messages/{first['id']}", headers=mehmet.headers
    )
    assert hidden.json()["code"] == "message_not_found"
    assert (await _unsend(client, mehmet, conversation_id, first["id"])).status_code == 404
    inbox = (await client.get(f"{API}/conversations", headers=mehmet.headers)).json()
    assert inbox["items"] == []
    # Ayse still has everything.
    assert len((await history(client, ayse, conversation_id))["items"]) == 2
    await send_text(client, ayse, conversation_id, "Uc")
    inbox = (await client.get(f"{API}/conversations", headers=mehmet.headers)).json()
    assert [item["id"] for item in inbox["items"]] == [conversation_id]
    assert inbox["items"][0]["last_message"]["seq"] == 3
    assert [item["seq"] for item in (await history(client, mehmet, conversation_id))["items"]] == [
        3
    ]


async def test_messages_both_sides_cleared_are_purged_except_reported_ones(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await create_uploaded_media(session, owner_id=ayse.id, purpose=MediaPurpose.MESSAGE)
    photo = await send(client, ayse, conversation_id, kind="image", media_id=media_id)
    reported = await send_text(client, mehmet, conversation_id, "Rapor edilen")
    await send_text(client, ayse, conversation_id, "Son")
    await create_report(
        session,
        target_type=ReportTargetType.MESSAGE,
        target_id=uuid.UUID(reported["id"]),
        reporter_id=ayse.id,
        target_owner_id=mehmet.id,
    )
    await client.delete(f"{API}/conversations/{conversation_id}", headers=ayse.headers)
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage))) == 3
    await client.delete(f"{API}/conversations/{conversation_id}", headers=mehmet.headers)
    remaining = (await session.scalars(sa.select(DirectMessage.id))).all()
    assert remaining == [uuid.UUID(reported["id"])]
    status = await session.scalar(sa.select(MediaAsset.status).where(MediaAsset.id == media_id))
    assert status is MediaStatus.DELETED
    assert photo.status_code == 201
