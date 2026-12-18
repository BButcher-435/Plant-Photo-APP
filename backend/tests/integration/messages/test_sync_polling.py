"""Polling ``GET /messages/sync``: bootstrap, progression, coalescing, cursors and expiry."""

from __future__ import annotations

from datetime import timedelta

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.pagination import cursor_codec
from app.modules.messages.models import DmSyncEvent, DmSyncState
from tests.integration.messages.conftest import API, ActorFactory, chat, send_text, sync_page


async def test_bootstrap_progression_and_has_more(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    bootstrap = await sync_page(client, mehmet)
    assert bootstrap["items"] == []
    assert bootstrap["has_more"] is False
    sent = [await send_text(client, ayse, conversation_id, f"Mesaj {i}") for i in range(3)]
    first = await sync_page(client, mehmet, bootstrap["cursor"], limit=2)
    assert first["has_more"] is True
    assert [item["message"]["id"] for item in first["items"]] == [m["id"] for m in sent[:2]]
    second = await sync_page(client, mehmet, first["cursor"], limit=2)
    assert second["has_more"] is False
    assert [item["message"]["id"] for item in second["items"]] == [sent[2]["id"]]
    idle = await sync_page(client, mehmet, second["cursor"])
    assert idle == {"items": [], "cursor": second["cursor"], "has_more": False}
    response = await client.get(f"{API}/sync", headers=mehmet.headers)
    assert response.headers["cache-control"] == "private, no-store"


async def test_entries_about_one_entity_coalesce_and_render_per_viewer(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    ayse_cursor = (await sync_page(client, ayse))["cursor"]
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]
    sent = await send_text(client, ayse, conversation_id, "Bir")
    await client.delete(
        f"{API}/conversations/{conversation_id}/messages/{sent['id']}", headers=ayse.headers
    )
    second = await send_text(client, ayse, conversation_id, "Iki")
    ayse_items = (await sync_page(client, ayse, ayse_cursor))["items"]
    mehmet_items = (await sync_page(client, mehmet, mehmet_cursor))["items"]
    # Three entries (send, unsend, send) become two items, the first one deleted.
    for items in (ayse_items, mehmet_items):
        assert [item["message"]["id"] for item in items] == [sent["id"], second["id"]]
        assert items[0]["message"]["deleted"] is True
    assert [item["message"]["is_mine"] for item in ayse_items] == [True, True]
    assert [item["message"]["is_mine"] for item in mehmet_items] == [False, False]
    assert mehmet_items[1]["message"]["client_message_id"] is None


async def test_a_cleared_message_is_skipped_but_the_cursor_moves_past_it(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    cursor = (await sync_page(client, mehmet))["cursor"]
    await send_text(client, ayse, conversation_id, "Gizlenecek")
    await client.delete(f"{API}/conversations/{conversation_id}", headers=mehmet.headers)
    page = await sync_page(client, mehmet, cursor)
    assert [item["type"] for item in page["items"]] == ["conversation"]
    assert page["cursor"] != cursor


async def test_foreign_tampered_and_other_scope_cursors_are_422(
    client: httpx.AsyncClient,
    session: AsyncSession,
    actors: ActorFactory,
    api_settings: Settings,
) -> None:
    ayse, mehmet = await actors(), await actors()
    await chat(client, session, ayse, mehmet)
    ayse_cursor = (await sync_page(client, ayse))["cursor"]
    codec = cursor_codec(api_settings.security)
    for cursor in (
        ayse_cursor,
        ayse_cursor[:-3] + "abc",
        codec.encode("messages.history", [mehmet.id, 0]),
        codec.encode("messages.sync", [mehmet.id, 99]),
    ):
        response = await client.get(
            f"{API}/sync", params={"cursor": cursor}, headers=mehmet.headers
        )
        assert response.status_code == 422, cursor
        assert response.json()["code"] == "invalid_cursor"


async def test_an_expired_cursor_is_410_after_the_lazy_purge(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    old_cursor = (await sync_page(client, mehmet))["cursor"]
    await send_text(client, ayse, conversation_id, "Eski")
    await send_text(client, ayse, conversation_id, "Eski 2")
    current = await sync_page(client, mehmet, old_cursor)
    await session.execute(
        sa.update(DmSyncEvent)
        .where(DmSyncEvent.user_id == mehmet.id)
        .values(created_at=DmSyncEvent.created_at - timedelta(days=31))
    )
    await session.commit()
    # The next entry written for Mehmet purges the expired prefix of his log.
    fresh = await send_text(client, ayse, conversation_id, "Yeni")
    purged = await session.scalar(
        sa.select(DmSyncState.purged_through_seq).where(DmSyncState.user_id == mehmet.id)
    )
    assert purged == 2
    expired = await client.get(f"{API}/sync", params={"cursor": old_cursor}, headers=mehmet.headers)
    assert expired.status_code == 410
    assert expired.json()["code"] == "sync_cursor_expired"
    items = (await sync_page(client, mehmet, current["cursor"]))["items"]
    assert [item["message"]["id"] for item in items] == [fresh["id"]]
