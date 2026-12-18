"""A conversation from opening to polling, through the real API."""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from tests.factories.social import follow
from tests.integration.messages.conftest import (
    ActorFactory,
    history,
    open_conversation,
    send_text,
    sync_page,
)


async def test_open_send_read_and_poll(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()
    await follow(session, ayse.id, mehmet.id)

    bootstrap = await sync_page(client, mehmet)
    opened = await open_conversation(client, ayse, mehmet, expect=201)
    message = await send_text(client, ayse, opened["id"])
    assert message["is_mine"] is True
    page = await history(client, mehmet, opened["id"])
    assert [item["id"] for item in page["items"]] == [message["id"]]
    assert page["items"][0]["is_mine"] is False
    polled = await sync_page(client, mehmet, bootstrap["cursor"])
    # Ayse accepted the conversation by opening it: no acceptance entry for Mehmet.
    assert [item["type"] for item in polled["items"]] == ["message"]
    assert polled["items"][0]["message"]["id"] == message["id"]
