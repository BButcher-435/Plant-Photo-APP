"""``message.sent``: recorded once per unread burst and never for a muted conversation (D40)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OutboxEvent
from app.modules.notifications.models import Notification
from tests.integration.messages.conftest import API, ActorFactory, chat, send_text


async def _sent_events(session: AsyncSession) -> list[dict[str, object]]:
    rows = (
        await session.scalars(
            sa.select(OutboxEvent.payload)
            .where(OutboxEvent.event_type == "message.sent")
            .order_by(OutboxEvent.id)
        )
    ).all()
    await session.commit()
    return [dict(row) for row in rows]


async def _notifications(session: AsyncSession, user_id: uuid.UUID) -> tuple[int, int]:
    """(all, unread) message notifications of the user."""
    row = (
        await session.execute(
            sa.select(
                sa.func.count(), sa.func.count().filter(Notification.read_at.is_(None))
            ).where(Notification.user_id == user_id)
        )
    ).one()
    await session.commit()
    return int(row[0]), int(row[1])


async def test_one_event_per_unread_burst(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    drain: Callable[[], Awaitable[int]],
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    first = await send_text(client, ayse, conversation_id, "Bir")
    await send_text(client, ayse, conversation_id, "Iki")
    await send_text(client, ayse, conversation_id, "Uc")
    events = await _sent_events(session)
    assert len(events) == 1
    assert events[0]["message_id"] == first["id"]
    assert events[0]["recipient_id"] == str(mehmet.id)
    assert set(events[0]) == {
        "message_id",
        "conversation_id",
        "sender_id",
        "recipient_id",
        "sent_at",
    }
    await drain()
    assert await _notifications(session, mehmet.id) == (1, 1)
    await client.post(
        f"{API}/conversations/{conversation_id}/read", json={"up_to_seq": 3}, headers=mehmet.headers
    )
    assert await _notifications(session, mehmet.id) == (1, 0)
    await send_text(client, ayse, conversation_id, "Dort")
    assert len(await _sent_events(session)) == 2
    await drain()
    assert await _notifications(session, mehmet.id) == (2, 1)
    # Mehmet's reply notifies Ayse (her unread count was zero) and reads "Dort" for him.
    await send_text(client, mehmet, conversation_id, "Tamam")
    assert len(await _sent_events(session)) == 3
    await drain()
    assert await _notifications(session, ayse.id) == (1, 1)


async def test_a_muted_conversation_records_nothing(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    muted = await client.patch(
        f"{API}/conversations/{conversation_id}", json={"is_muted": True}, headers=mehmet.headers
    )
    assert muted.status_code == 200
    await send_text(client, ayse, conversation_id)
    assert await _sent_events(session) == []
