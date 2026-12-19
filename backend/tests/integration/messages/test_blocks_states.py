"""Blocks and account states (D37, D46): history stays, identities and receipts go, sends stop."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.enums import UserStatus
from tests.factories.social import block
from tests.integration.messages.conftest import (
    API,
    ActorFactory,
    chat,
    conversation,
    history,
    send,
    send_text,
    set_status,
)


async def test_a_block_stops_new_messages_both_ways_but_keeps_history(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, ayse, conversation_id, "Once")
    await send_text(client, mehmet, conversation_id, "Sonra")
    await block(session, ayse.id, mehmet.id)
    for sender in (ayse, mehmet):
        refused = await send(client, sender, conversation_id, body="Merhaba")
        assert refused.status_code == 403
        assert refused.json()["code"] == "messaging_not_allowed"
    reopened = await client.post(
        f"{API}/conversations", json={"user_id": str(ayse.id)}, headers=mehmet.headers
    )
    assert reopened.status_code == 404
    assert reopened.json()["code"] == "user_not_found"
    for viewer in (ayse, mehmet):
        assert len((await history(client, viewer, conversation_id))["items"]) == 2
        shown = await conversation(client, viewer, conversation_id)
        assert shown["counterpart"] is None
        assert shown["counterpart_last_read_seq"] is None
        assert shown["can_send"] is False


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED])
async def test_a_non_active_participant_is_hidden_and_restored(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory, status: UserStatus
) -> None:
    ayse, mehmet = await actors(), await actors()
    conversation_id = await chat(client, session, ayse, mehmet)
    await send_text(client, mehmet, conversation_id, "Gorusuruz")
    await set_status(session, mehmet.user, status)
    shown = await conversation(client, ayse, conversation_id)
    assert shown["counterpart"] is None
    assert shown["can_send"] is False
    assert len((await history(client, ayse, conversation_id))["items"]) == 1
    refused = await send(client, ayse, conversation_id, body="Orada misin?")
    assert refused.status_code == 403
    assert (await client.get(f"{API}/conversations", headers=mehmet.headers)).status_code == 401
    await set_status(session, mehmet.user, UserStatus.ACTIVE)
    restored = await conversation(client, ayse, conversation_id)
    assert restored["counterpart"]["id"] == str(mehmet.id)
    assert restored["can_send"] is True


async def test_an_anonymised_counterpart_is_404_to_open(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse, deleted = await actors(), await actors(status=UserStatus.DELETED)
    response = await client.post(
        f"{API}/conversations", json={"user_id": str(deleted.id)}, headers=ayse.headers
    )
    assert response.status_code == 404
    assert response.json()["code"] == "user_not_found"
