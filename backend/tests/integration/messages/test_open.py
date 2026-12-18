"""Opening conversations: targets, the send rule for new conversations, consent (D75)."""

from __future__ import annotations

import asyncio

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.enums import UserStatus
from app.modules.messages.models import DmConversation, DmParticipant
from app.modules.settings.enums import MessagePermission
from app.modules.social.enums import FollowStatus
from tests.factories.settings import set_user_settings
from tests.factories.social import block, follow
from tests.integration.messages.conftest import (
    API,
    ActorFactory,
    open_conversation,
    send,
    send_text,
    sync_page,
)


async def _problem(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


async def test_opening_a_conversation_with_oneself_is_422(
    client: httpx.AsyncClient, actors: ActorFactory
) -> None:
    ayse = await actors()
    response = await client.post(
        f"{API}/conversations", json={"user_id": str(ayse.id)}, headers=ayse.headers
    )
    await _problem(response, 422, "cannot_message_self")


async def test_unknown_frozen_anonymised_and_blocked_targets_are_404(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    frozen = await actors(status=UserStatus.FROZEN)
    banned = await actors(status=UserStatus.BANNED)
    deleted = await actors(status=UserStatus.DELETED)
    blocked_by_ayse = await actors()
    blocking_ayse = await actors()
    await block(session, ayse.id, blocked_by_ayse.id)
    await block(session, blocking_ayse.id, ayse.id)
    for target in (frozen, banned, deleted, blocked_by_ayse, blocking_ayse):
        await set_user_settings(session, target.id, messages_from=MessagePermission.EVERYONE)
        response = await client.post(
            f"{API}/conversations", json={"user_id": str(target.id)}, headers=ayse.headers
        )
        await _problem(response, 404, "user_not_found")
    unknown = "0190e7a0-0000-7000-8000-000000000000"
    response = await client.post(
        f"{API}/conversations", json={"user_id": unknown}, headers=ayse.headers
    )
    await _problem(response, 404, "user_not_found")
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DmConversation))) == 0


async def test_the_recipients_policy_decides_whether_a_conversation_may_be_created(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    sender = await actors()
    nobody = await actors()
    followers = await actors()
    pending = await actors()
    accepted = await actors()
    everyone = await actors()
    await set_user_settings(session, nobody.id, messages_from=MessagePermission.NOBODY)
    await set_user_settings(session, everyone.id, messages_from=MessagePermission.EVERYONE)
    await follow(session, sender.id, pending.id, status=FollowStatus.PENDING)
    await follow(session, sender.id, accepted.id)
    # A follower of nobody: following does not override "nobody".
    await follow(session, sender.id, nobody.id)

    for refused in (nobody, followers, pending):
        response = await client.post(
            f"{API}/conversations", json={"user_id": str(refused.id)}, headers=sender.headers
        )
        await _problem(response, 403, "messaging_not_allowed")
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DmConversation))) == 0

    first = await open_conversation(client, sender, accepted, expect=201)
    assert first["can_send"] is True
    assert first["counterpart"]["id"] == str(accepted.id)
    assert first["last_message"] is None
    assert (await open_conversation(client, sender, everyone, expect=201))["can_send"] is True
    again = await open_conversation(client, sender, accepted, expect=200)
    assert again["id"] == first["id"]
    # The recipient may open the conversation back (and is then the opener).
    reverse = await open_conversation(client, accepted, sender, expect=200)
    assert reverse["id"] == first["id"]


async def test_an_existing_conversation_is_returned_even_when_sending_is_refused(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.EVERYONE)
    opened = await open_conversation(client, ayse, mehmet, expect=201)
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.NOBODY)
    again = await open_conversation(client, ayse, mehmet, expect=200)
    assert again["id"] == opened["id"]
    assert again["can_send"] is False
    response = await send(client, ayse, opened["id"], body="Merhaba")
    await _problem(response, 403, "messaging_not_allowed")


async def test_concurrent_opens_from_both_sides_give_one_conversation(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()
    await set_user_settings(session, ayse.id, messages_from=MessagePermission.EVERYONE)
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.EVERYONE)
    first, second = await asyncio.gather(
        client.post(f"{API}/conversations", json={"user_id": str(mehmet.id)}, headers=ayse.headers),
        client.post(f"{API}/conversations", json={"user_id": str(ayse.id)}, headers=mehmet.headers),
    )
    assert {first.status_code, second.status_code} <= {200, 201}
    assert first.json()["id"] == second.json()["id"]
    assert (await session.scalar(sa.select(sa.func.count()).select_from(DmConversation))) == 1
    accepted = await session.scalar(
        sa.select(sa.func.count())
        .select_from(DmParticipant)
        .where(DmParticipant.accepted_at.is_not(None))
    )
    assert accepted == 2


async def test_opening_is_consent_and_clearing_withdraws_it(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()  # default policy: followers; Ayse does not follow Mehmet
    await set_user_settings(session, ayse.id, messages_from=MessagePermission.EVERYONE)
    opened = await open_conversation(client, mehmet, ayse, expect=201)
    assert (await open_conversation(client, ayse, mehmet, expect=200))["can_send"] is True
    first = await send_text(client, ayse, opened["id"], "Selam, gozlemini gordum.")

    clear = await client.delete(f"{API}/conversations/{opened['id']}", headers=mehmet.headers)
    assert clear.status_code == 204
    response = await send(client, ayse, opened["id"], body="Tekrar merhaba")
    await _problem(response, 403, "messaging_not_allowed")

    ayse_cursor = (await sync_page(client, ayse))["cursor"]
    await open_conversation(client, mehmet, ayse, expect=200)
    # Mehmet's renewed consent reaches Ayse's devices: she can see messages there.
    items = (await sync_page(client, ayse, ayse_cursor))["items"]
    assert [item["type"] for item in items] == ["conversation"]
    assert items[0]["conversation"]["can_send"] is True
    second = await send(client, ayse, opened["id"], body="Tekrar merhaba")
    assert second.status_code == 201, second.text
    assert second.json()["seq"] == first["seq"] + 1


async def test_opening_an_empty_conversation_writes_nothing_for_the_counterpart(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.EVERYONE)
    await set_user_settings(session, ayse.id, messages_from=MessagePermission.EVERYONE)
    mehmet_cursor = (await sync_page(client, mehmet))["cursor"]
    opened = await open_conversation(client, ayse, mehmet, expect=201)
    await open_conversation(client, mehmet, ayse, expect=200)
    assert (await sync_page(client, mehmet, mehmet_cursor))["items"] == []
    inbox = await client.get(f"{API}/conversations", headers=mehmet.headers)
    assert inbox.json()["items"] == []
    assert opened["last_message_at"] is None


async def test_a_reply_is_consent_that_outlives_a_stricter_policy(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory
) -> None:
    ayse = await actors()
    mehmet = await actors()
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.EVERYONE)
    opened = await open_conversation(client, ayse, mehmet, expect=201)
    await send_text(client, ayse, opened["id"], "Merhaba")
    # Mehmet answers without opening the conversation explicitly: his reply accepts it.
    await send_text(client, mehmet, opened["id"], "Selam")
    await set_user_settings(session, mehmet.id, messages_from=MessagePermission.NOBODY)
    assert (await send(client, ayse, opened["id"], body="Hala yazabiliyorum")).status_code == 201
    shown = await client.get(f"{API}/conversations/{opened['id']}", headers=ayse.headers)
    assert shown.json()["can_send"] is True
