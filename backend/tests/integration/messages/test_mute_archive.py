"""Mute and archive (D41): unread totals, the inbox, un-archiving and empty updates."""

from __future__ import annotations

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.messages.models import DmSyncEvent
from tests.integration.messages.conftest import API, ActorFactory, chat, send_text


async def test_mute_archive_and_unarchive_on_a_new_message(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id)
    url = f"{API}/conversations/{conversation_id}"
    for _ in range(3):
        muted = await client.patch(url, json={"is_muted": True}, headers=mehmet.headers)
        assert muted.status_code == 200
        assert muted.json()["is_muted"] is True
    entries = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DmSyncEvent)
        .where(DmSyncEvent.user_id == mehmet.id, DmSyncEvent.kind == "conversation")
    )
    assert entries == 1
    assert (await client.get(f"{API}/unread-count", headers=mehmet.headers)).json() == {
        "conversations": 0,
        "messages": 0,
    }
    for _ in range(2):
        archived = await client.patch(url, json={"is_archived": True}, headers=mehmet.headers)
        assert archived.json()["is_archived"] is True
    entries = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DmSyncEvent)
        .where(DmSyncEvent.user_id == mehmet.id, DmSyncEvent.kind == "conversation")
    )
    assert entries == 2
    inbox = (await client.get(f"{API}/conversations", headers=mehmet.headers)).json()
    assert inbox["items"] == []
    archive = (
        await client.get(f"{API}/conversations", params={"archived": True}, headers=mehmet.headers)
    ).json()
    assert [item["id"] for item in archive["items"]] == [conversation_id]
    await send_text(client, ayse, conversation_id, "Hala orada misin?")
    inbox = (await client.get(f"{API}/conversations", headers=mehmet.headers)).json()
    assert [item["id"] for item in inbox["items"]] == [conversation_id]
    assert inbox["items"][0]["is_archived"] is False
    assert inbox["items"][0]["is_muted"] is True
    unmuted = await client.patch(url, json={"is_muted": False}, headers=mehmet.headers)
    assert unmuted.json()["is_muted"] is False
    assert (await client.get(f"{API}/unread-count", headers=mehmet.headers)).json() == {
        "conversations": 1,
        "messages": 2,
    }


async def test_an_empty_update_is_422_and_strangers_404(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet, outsider = await actors(), await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    url = f"{API}/conversations/{conversation_id}"
    empty = await client.patch(url, json={}, headers=ayse.headers)
    assert empty.status_code == 422
    assert empty.json()["code"] == "empty_update"
    nulls = await client.patch(url, json={"is_muted": None}, headers=ayse.headers)
    assert nulls.json()["code"] == "empty_update"
    unknown = await client.patch(url, json={"pinned": True}, headers=ayse.headers)
    assert unknown.status_code == 422
    stranger = await client.patch(url, json={"is_muted": True}, headers=outsider.headers)
    assert stranger.status_code == 404
    assert stranger.headers["cache-control"] == "private, no-store"


async def test_the_inbox_pages_by_latest_activity(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    others = [await actors() for _ in range(3)]
    chats = [await chat(client, session, ayse, other) for other in others]
    for index, conversation_id in enumerate(chats):
        await send_text(client, others[index], conversation_id, f"Merhaba {index}")
    await send_text(client, others[0], chats[0], "Yine ben")
    first = (
        await client.get(f"{API}/conversations", params={"limit": 2}, headers=ayse.headers)
    ).json()
    assert [item["id"] for item in first["items"]] == [chats[0], chats[2]]
    assert first["sync_cursor"]
    second = (
        await client.get(
            f"{API}/conversations",
            params={"limit": 2, "cursor": first["next_cursor"]},
            headers=ayse.headers,
        )
    ).json()
    assert [item["id"] for item in second["items"]] == [chats[1]]
    assert second["next_cursor"] is None
