"""Every direct-message limiter answers 429 with ``Retry-After`` and writes nothing."""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import RateLimitRule, Settings
from app.modules.messages.models import DirectMessage, DmConversation, DmSyncEvent
from app.modules.settings.enums import MessagePermission
from tests.factories.auth import create_user
from tests.factories.settings import set_user_settings
from tests.integration.messages.conftest import API, issue_token, running_app, with_messages

pytestmark = pytest.mark.usefixtures("flush_redis")


def _rule(limit: int) -> RateLimitRule:
    return RateLimitRule(limit=limit, window_seconds=3600)


def _assert_limited(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    assert response.json()["code"] == "rate_limited"
    assert int(response.headers["retry-after"]) >= 1


async def _people(session: AsyncSession, settings: Settings, count: int) -> list[dict[str, str]]:
    headers = []
    for _ in range(count):
        user = await create_user(session)
        await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
        headers.append(
            {"Authorization": f"Bearer {issue_token(settings, user)}", "id": str(user.id)}
        )
    return headers


def _auth(person: dict[str, str]) -> dict[str, str]:
    return {"Authorization": person["Authorization"]}


async def _count(session: AsyncSession, table: type) -> int:
    value = await session.scalar(sa.select(sa.func.count()).select_from(table))
    await session.commit()
    return int(value or 0)


async def test_open_attempts_and_creations_are_limited(
    api_settings: Settings, session: AsyncSession
) -> None:
    settings = with_messages(
        api_settings, open_attempt_limit=_rule(4), new_conversation_limit=_rule(2)
    )
    async with running_app(settings) as (_, http):
        me, *others = await _people(session, settings, 4)
        url = f"{API}/conversations"
        for other in others[:2]:
            created = await http.post(url, json={"user_id": other["id"]}, headers=_auth(me))
            assert created.status_code == 201
        _assert_limited(await http.post(url, json={"user_id": others[2]["id"]}, headers=_auth(me)))
        assert await _count(session, DmConversation) == 2
        # An existing conversation is no creation (attempt 4 of 4)...
        again = await http.post(url, json={"user_id": others[0]["id"]}, headers=_auth(me))
        assert again.status_code == 200
        # ...but every call is an attempt.
        _assert_limited(await http.post(url, json={"user_id": others[0]["id"]}, headers=_auth(me)))


async def test_sends_are_limited_per_minute_and_per_day(
    api_settings: Settings, session: AsyncSession
) -> None:
    for field in ("send_limit", "daily_send_limit"):
        settings = with_messages(api_settings, **{field: _rule(2)})
        async with running_app(settings) as (_, http):
            me, other = await _people(session, settings, 2)
            opened = await http.post(
                f"{API}/conversations", json={"user_id": other["id"]}, headers=_auth(me)
            )
            url = f"{API}/conversations/{opened.json()['id']}/messages"
            before = await _count(session, DirectMessage)
            client_id = str(uuid.uuid4())
            body = {"client_message_id": client_id, "kind": "text", "body": "Selam"}
            assert (await http.post(url, json=body, headers=_auth(me))).status_code == 201
            # Replays count too.
            assert (await http.post(url, json=body, headers=_auth(me))).status_code == 200
            fresh = {**body, "client_message_id": str(uuid.uuid4())}
            _assert_limited(await http.post(url, json=fresh, headers=_auth(me)))
            assert await _count(session, DirectMessage) == before + 1


async def test_state_changes_and_polling_are_limited(
    api_settings: Settings, session: AsyncSession
) -> None:
    settings = with_messages(api_settings, state_limit=_rule(3), sync_limit=_rule(2))
    async with running_app(settings) as (_, http):
        me, other = await _people(session, settings, 2)
        opened = await http.post(
            f"{API}/conversations", json={"user_id": other["id"]}, headers=_auth(me)
        )
        conversation_url = f"{API}/conversations/{opened.json()['id']}"
        sent = await http.post(
            f"{conversation_url}/messages",
            json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": "Selam"},
            headers=_auth(me),
        )
        entries = await _count(session, DmSyncEvent)
        assert (
            await http.post(f"{conversation_url}/read", json={"up_to_seq": 1}, headers=_auth(me))
        ).status_code == 200
        assert (
            await http.patch(conversation_url, json={"is_muted": True}, headers=_auth(me))
        ).status_code == 200
        assert (
            await http.delete(f"{conversation_url}/messages/{sent.json()['id']}", headers=_auth(me))
        ).status_code == 204
        entries = await _count(session, DmSyncEvent)
        _assert_limited(await http.delete(conversation_url, headers=_auth(me)))
        _assert_limited(
            await http.post(f"{conversation_url}/read", json={"up_to_seq": 1}, headers=_auth(me))
        )
        assert await _count(session, DmSyncEvent) == entries
        assert (await http.get(f"{API}/sync", headers=_auth(me))).status_code == 200
        assert (await http.get(f"{API}/sync", headers=_auth(me))).status_code == 200
        _assert_limited(await http.get(f"{API}/sync", headers=_auth(me)))
