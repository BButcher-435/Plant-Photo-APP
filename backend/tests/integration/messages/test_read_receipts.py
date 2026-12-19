"""Read markers: monotonic and clamped, unread recounts, receipts and their limits (D35, D80)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.enums import UserStatus
from app.modules.messages.models import DmSyncEvent
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.models import Notification
from tests.factories.social import block
from tests.integration.messages.conftest import (
    API,
    Actor,
    ActorFactory,
    chat,
    conversation,
    send_text,
    set_status,
    sync_page,
)


async def _read(
    client: httpx.AsyncClient, actor: Actor, conversation_id: str, up_to_seq: int
) -> dict[str, int]:
    response = await client.post(
        f"{API}/conversations/{conversation_id}/read",
        json={"up_to_seq": up_to_seq},
        headers=actor.headers,
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body: dict[str, int] = response.json()
    return body


async def _read_events(session: AsyncSession, user: Actor) -> int:
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DmSyncEvent)
        .where(DmSyncEvent.user_id == user.id, DmSyncEvent.kind == "read")
    )
    await session.commit()
    return int(count or 0)


async def test_the_marker_is_clamped_monotonic_and_recounts_unread(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    messages = [await send_text(client, ayse, conversation_id, f"Mesaj {i}") for i in range(4)]
    assert (await conversation(client, mehmet, conversation_id))["unread_count"] == 4
    assert await _read(client, mehmet, conversation_id, 2) == {
        "last_read_seq": 2,
        "unread_count": 2,
    }
    # Backwards is a no-op; beyond the end is clamped to the last sequence.
    assert await _read(client, mehmet, conversation_id, 1) == {
        "last_read_seq": 2,
        "unread_count": 2,
    }
    deleted = await client.delete(
        f"{API}/conversations/{conversation_id}/messages/{messages[3]['id']}", headers=ayse.headers
    )
    assert deleted.status_code == 204
    # The unsent message no longer counts as unread.
    assert (await conversation(client, mehmet, conversation_id))["unread_count"] == 1
    assert await _read(client, mehmet, conversation_id, 99) == {
        "last_read_seq": 4,
        "unread_count": 0,
    }
    assert (await client.get(f"{API}/unread-count", headers=mehmet.headers)).json() == {
        "conversations": 0,
        "messages": 0,
    }


async def test_receipts_reach_the_readers_devices_and_the_counterpart_once(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id)
    ayse_cursor = (await sync_page(client, ayse))["cursor"]
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]
    for _ in range(3):
        await _read(client, mehmet, conversation_id, 1)
    assert await _read_events(session, mehmet) == 1
    assert await _read_events(session, ayse) == 1
    receipt = (await sync_page(client, ayse, ayse_cursor))["items"]
    assert receipt == [
        {
            "type": "read",
            "conversation_id": conversation_id,
            "last_read_seq": 1,
            "unread_count": 0,
            "counterpart_last_read_seq": 1,
        }
    ]
    own = (await sync_page(client, mehmet, mehmet_cursor))["items"]
    assert own[0]["type"] == "read"
    assert own[0]["last_read_seq"] == 1
    assert own[0]["unread_count"] == 0
    # Ayse's own marker is her last sent message.
    assert own[0]["counterpart_last_read_seq"] == 1


async def test_no_receipt_crosses_a_block_or_reaches_an_inactive_counterpart(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, zeynep = await actors(), await actors(), await actors()
    blocked_chat = await chat(client, session, ayse, mehmet)
    frozen_chat = await chat(client, session, ayse, zeynep)
    await send_text(client, mehmet, blocked_chat)
    await send_text(client, zeynep, frozen_chat)
    await block(session, mehmet.id, ayse.id)
    await set_status(session, zeynep.user, UserStatus.FROZEN)
    before_mehmet = await _read_events(session, mehmet)
    before_zeynep = await _read_events(session, zeynep)
    await _read(client, ayse, blocked_chat, 1)
    await _read(client, ayse, frozen_chat, 1)
    assert await _read_events(session, mehmet) == before_mehmet
    assert await _read_events(session, zeynep) == before_zeynep
    assert await _read_events(session, ayse) == 2
    shown = await conversation(client, ayse, blocked_chat)
    assert shown["counterpart"] is None
    assert shown["counterpart_last_read_seq"] is None


async def test_reading_marks_the_conversations_notifications_read(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    drain: Callable[[], Awaitable[int]],
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id)
    assert await drain() == 1
    notification = await session.scalar(
        sa.select(Notification).where(Notification.user_id == mehmet.id)
    )
    assert notification is not None
    assert notification.kind is NotificationKind.MESSAGE_RECEIVED
    assert notification.actor_id == ayse.id
    assert notification.payload == {"conversation_id": conversation_id}
    assert notification.read_at is None
    await session.commit()
    await _read(client, mehmet, conversation_id, 1)
    read_at = await session.scalar(
        sa.select(Notification.read_at).where(Notification.id == notification.id)
    )
    assert read_at is not None


async def test_reading_before_the_consumer_runs_creates_no_unread_notification(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    drain: Callable[[], Awaitable[int]],
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id)
    await _read(client, mehmet, conversation_id, 1)
    await drain()
    unread = await session.scalar(
        sa.select(sa.func.count())
        .select_from(Notification)
        .where(Notification.user_id == mehmet.id, Notification.read_at.is_(None))
    )
    assert unread == 0


async def test_a_reply_reads_what_the_counterpart_sent(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    drain: Callable[[], Awaitable[int]],
) -> None:
    """Regression: a reply moved the sender's marker past the unread messages but kept
    their count, which a later read (a marker that does not move, D80) never cleared."""
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    for index in range(2):
        await send_text(client, ayse, conversation_id, f"Soru {index}")
    assert await drain() == 1
    assert (await conversation(client, mehmet, conversation_id))["unread_count"] == 2
    ayse_cursor = (await sync_page(client, ayse))["cursor"]

    reply = await send_text(client, mehmet, conversation_id, "Cevabim hazir.")

    shown = await conversation(client, mehmet, conversation_id)
    assert (shown["unread_count"], shown["last_read_seq"]) == (0, reply["seq"])
    totals = await client.get(f"{API}/unread-count", headers=mehmet.headers)
    assert totals.json() == {"conversations": 0, "messages": 0}
    unread_notifications = await session.scalar(
        sa.select(sa.func.count())
        .select_from(Notification)
        .where(Notification.user_id == mehmet.id, Notification.read_at.is_(None))
    )
    await session.commit()
    assert unread_notifications == 0
    # Ayse's devices get the receipt with the message.
    items = (await sync_page(client, ayse, ayse_cursor))["items"]
    receipts = [item for item in items if item["type"] == "read"]
    assert [item["counterpart_last_read_seq"] for item in receipts] == [reply["seq"]]
    # A read of everything is now a no-op and the count stays 0.
    assert await _read(client, mehmet, conversation_id, reply["seq"]) == {
        "last_read_seq": reply["seq"],
        "unread_count": 0,
    }
