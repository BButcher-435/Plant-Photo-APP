"""The functions the report queue uses for ``message`` targets (section 5.7, 15.7)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.messages import service
from app.modules.messages.models import DirectMessage, DmConversation
from app.modules.social.enums import ReportStatus, ReportTargetType
from app.modules.social.models import ModerationReport
from tests.factories.media import create_uploaded_media
from tests.factories.social import create_report
from tests.integration.messages.conftest import (
    API,
    ActorFactory,
    chat,
    conversation,
    history,
    send,
    send_text,
    sync_page,
)
from tests.locks import backend_pid, wait_until_blocked


async def test_report_target_requires_a_visible_message_of_the_other_participant(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, outsider = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    rude = await send_text(client, mehmet, conversation_id, "Seni her yerde bulurum.")
    own = await send_text(client, ayse, conversation_id, "Bana boyle yazma")
    deleted = await send_text(client, mehmet, conversation_id, "Silinecek")
    await client.delete(
        f"{API}/conversations/{conversation_id}/messages/{deleted['id']}", headers=mehmet.headers
    )
    async with db.session() as reader:
        target = service.report_target
        assert (
            await target(reader, reporter_id=ayse.id, message_id=uuid.UUID(rude["id"])) == mehmet.id
        )
        assert await target(reader, reporter_id=ayse.id, message_id=uuid.UUID(own["id"])) is None
        assert (
            await target(reader, reporter_id=outsider.id, message_id=uuid.UUID(rude["id"])) is None
        )
        assert (
            await target(reader, reporter_id=ayse.id, message_id=uuid.UUID(deleted["id"])) is None
        )
        assert await target(reader, reporter_id=ayse.id, message_id=uuid.uuid4()) is None
    await client.delete(f"{API}/conversations/{conversation_id}", headers=ayse.headers)
    async with db.session() as reader:
        assert (
            await service.report_target(
                reader, reporter_id=ayse.id, message_id=uuid.UUID(rude["id"])
            )
            is None
        )


async def test_moderation_preview_shows_only_the_reported_message(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id, "Baska bir mesaj")
    rude = await send_text(client, mehmet, conversation_id, "Kaba mesaj")
    async with db.session() as moderator:
        preview = await service.moderation_preview(moderator, uuid.UUID(rude["id"]))
        assert await service.moderation_preview(moderator, uuid.uuid4()) is None
    assert preview is not None
    assert preview.message_id == uuid.UUID(rude["id"])
    assert preview.sender_id == mehmet.id
    assert preview.body == "Kaba mesaj"
    assert "Kaba mesaj" not in repr(preview)
    assert preview.deleted is False


async def test_remove_by_moderator_wipes_for_both_and_returns_notices(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    media_id = await create_uploaded_media(
        session, owner_id=mehmet.id, purpose=MediaPurpose.MESSAGE
    )
    photo = await send(client, mehmet, conversation_id, kind="image", media_id=media_id)
    ayse_cursor = (await sync_page(client, ayse))["cursor"]
    message_id = uuid.UUID(photo.json()["id"])
    async with db.session() as moderator:
        await service.lock_message(moderator, message_id)
        notices = await service.remove_by_moderator(moderator, message_id, now=photo_time())
        await moderator.commit()
    assert set(notices) == {ayse.id, mehmet.id}
    async with db.session() as moderator:
        assert await service.remove_by_moderator(moderator, message_id, now=photo_time()) == {}
        assert await service.remove_by_moderator(moderator, uuid.uuid4(), now=photo_time()) == {}
        await service.lock_message(moderator, uuid.uuid4())
        await moderator.commit()
    item = (await history(client, ayse, conversation_id))["items"][0]
    assert item["deleted"] is True and item["attachment"] is None
    assert (await conversation(client, ayse, conversation_id))["unread_count"] == 0
    synced = (await sync_page(client, ayse, ayse_cursor))["items"]
    assert [entry["message"]["deleted"] for entry in synced] == [True]
    status = await session.scalar(sa.select(MediaAsset.status).where(MediaAsset.id == media_id))
    assert status is MediaStatus.DELETED


async def test_release_purges_a_kept_message_both_sides_cleared(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    rude = await send_text(client, mehmet, conversation_id, "Kaba")
    report = await create_report(
        session,
        target_type=ReportTargetType.MESSAGE,
        target_id=uuid.UUID(rude["id"]),
        reporter_id=ayse.id,
        target_owner_id=mehmet.id,
    )
    for actor in (ayse, mehmet):
        await client.delete(f"{API}/conversations/{conversation_id}", headers=actor.headers)
    async with db.session() as moderator:
        # Still reported: nothing happens.
        assert await service.release_reported_message(moderator, uuid.UUID(rude["id"])) == {}
        await moderator.commit()
    assert await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage)) == 1
    await session.execute(
        sa.update(ModerationReport)
        .where(ModerationReport.id == report.id)
        .values(status=ReportStatus.ACTIONED, action="remove_content", handled_at=sa.func.now())
    )
    await session.commit()
    async with db.session() as moderator:
        await service.release_reported_message(moderator, uuid.UUID(rude["id"]))
        await moderator.commit()
    assert await session.scalar(sa.select(sa.func.count()).select_from(DirectMessage)) == 0
    assert await session.scalar(sa.select(sa.func.count()).select_from(DmConversation)) == 1


async def test_lock_message_serialises_with_an_unsend(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    rude = await send_text(client, mehmet, conversation_id, "Kaba")
    async with db.session() as moderator:
        await service.lock_message(moderator, uuid.UUID(rude["id"]))
        unsend = asyncio.create_task(
            client.delete(
                f"{API}/conversations/{conversation_id}/messages/{rude['id']}",
                headers=mehmet.headers,
            )
        )
        await wait_until_blocked(session, unsend, holder_pid=await backend_pid(moderator))
        await moderator.commit()
    assert (await unsend).status_code == 204


def photo_time() -> datetime:
    return datetime.now(UTC)
