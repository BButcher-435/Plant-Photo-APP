"""The direct-message WebSocket against hostile clients and changing accounts.

Complements ``tests/integration/messages/test_ws.py`` (hello timeout, credentials
outside the hello, caps, flood, cursors, expiry, freeze): every unusable token in
a hello closes 4401 with its HTTP error code; a ban through the moderator API and
a deletion end an open socket within a heartbeat; a socket only ever carries its
own user's conversations; oversized and binary frames close it at any point, and
a real server refuses frames above ``--ws-max-size`` (compressed ones included)
before the application sees them.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.core.enums import UserRole
from app.modules.auth.models import User
from app.modules.settings.enums import MessagePermission
from tests.factories.auth import DEFAULT_PASSWORD, auth_headers, create_user
from tests.factories.settings import set_user_settings
from tests.integration.messages.conftest import API, issue_token, with_messages
from tests.integration.messages.wsdriver import WsDriver, ws_connection
from tests.integration.security.test_authentication_matrix import INVALID, REVOKED
from tests.servers import uvicorn_server

HEARTBEAT = 0.3
UVICORN_WS_MAX_SIZE = 65_536
_TOKEN_CASES = {
    **{name: INVALID[name] for name in ("unsigned", "wrong_signature", "expired")},
    **{name: INVALID[name] for name in ("other_audience", "other_issuer")},
    **REVOKED,
}
_EXPECTED_CODE = {name: "invalid_token" for name in INVALID} | {
    name: "token_revoked" for name in REVOKED
}


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """Sub-second heartbeats and polls, so account changes show within a test."""
    return with_messages(
        api_settings,
        ws_heartbeat_seconds=HEARTBEAT,
        ws_idle_timeout_seconds=1.2,
        ws_safety_poll_seconds=0.6,
        ws_auth_timeout_seconds=0.5,
    )


async def _closed(driver: WsDriver, within: float = 3.0) -> tuple[int, str]:
    closed = await driver.wait_closed(within)
    return closed.code, closed.reason


async def _keep_alive(driver: WsDriver, stop: asyncio.Event) -> None:
    while not stop.is_set():
        await driver.send_json({"type": "pong"})
        await asyncio.sleep(HEARTBEAT / 2)


async def _open_chat(
    client: httpx.AsyncClient, settings: Settings, first: User, second: User
) -> str:
    opened = await client.post(
        f"{API}/conversations",
        json={"user_id": str(second.id)},
        headers=auth_headers(settings, first),
    )
    assert opened.status_code in {200, 201}, opened.text
    conversation_id: str = opened.json()["id"]
    return conversation_id


async def _send(
    client: httpx.AsyncClient, settings: Settings, sender: User, conversation_id: str, text: str
) -> dict[str, Any]:
    response = await client.post(
        f"{API}/conversations/{conversation_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "kind": "text", "body": text},
        headers=auth_headers(settings, sender),
    )
    assert response.status_code == 201, response.text
    message: dict[str, Any] = response.json()
    return message


# --- Hello --------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(_TOKEN_CASES))
async def test_a_hello_with_an_unusable_token_closes_4401_with_its_code(
    app: FastAPI, session: AsyncSession, api_settings: Settings, case: str
) -> None:
    headers = await _TOKEN_CASES[case](session, api_settings)
    token = headers["Authorization"].removeprefix("Bearer ")

    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": token, "cursor": None})

        assert await _closed(driver) == (4401, _EXPECTED_CODE[case])


# --- Account changes on an open socket ------------------------------------------------------------


async def _ban_through_the_api(
    client: httpx.AsyncClient, session: AsyncSession, settings: Settings, user: User
) -> None:
    moderator = await create_user(session, role=UserRole.MODERATOR)
    response = await client.post(
        f"/api/v1/admin/users/{user.id}/ban", headers=auth_headers(settings, moderator)
    )
    assert response.status_code == 204, response.text


async def _delete_through_the_api(
    client: httpx.AsyncClient, _session: AsyncSession, settings: Settings, user: User
) -> None:
    response = await client.post(
        "/api/v1/account/delete",
        json={"password": DEFAULT_PASSWORD},
        headers=auth_headers(settings, user),
    )
    assert response.status_code == 204, response.text


AccountChange = Callable[[httpx.AsyncClient, AsyncSession, Settings, User], Awaitable[None]]


@pytest.mark.parametrize(
    "change", [_ban_through_the_api, _delete_through_the_api], ids=["ban", "deletion"]
)
async def test_a_ban_or_deletion_closes_the_open_socket_within_a_heartbeat(
    app: FastAPI,
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    change: AccountChange,
) -> None:
    user = await create_user(session)
    async with ws_connection(app) as driver:
        await driver.hello(issue_token(api_settings, user))
        stop = asyncio.Event()
        keeper = asyncio.create_task(_keep_alive(driver, stop))
        try:
            await change(client, session, api_settings, user)
            assert await _closed(driver, within=2 * HEARTBEAT + 0.5) == (4401, "token_revoked")
        finally:
            stop.set()
            await keeper
    # A new socket of the account is refused at its hello.
    async with ws_connection(app) as driver:
        await driver.connect()
        await driver.send_json({"type": "hello", "token": issue_token(api_settings, user)})
        assert await _closed(driver) == (4401, "token_revoked")


# --- Cross-user delivery --------------------------------------------------------------------------


async def test_a_socket_never_carries_another_conversation(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    ayse = await create_user(session)
    mehmet = await create_user(session)
    can = await create_user(session)
    for user in (ayse, mehmet, can):
        await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
    with_mehmet = await _open_chat(client, api_settings, ayse, mehmet)
    with_can = await _open_chat(client, api_settings, ayse, can)

    async with ws_connection(app) as mehmet_socket, ws_connection(app) as can_socket:
        await mehmet_socket.hello(issue_token(api_settings, mehmet))
        await can_socket.hello(issue_token(api_settings, can))
        stop = asyncio.Event()
        keepers = [asyncio.create_task(_keep_alive(s, stop)) for s in (mehmet_socket, can_socket)]
        try:
            to_mehmet = await _send(client, api_settings, ayse, with_mehmet, "Sadece Mehmet icin")
            frame = await mehmet_socket.events(within=2.0)
            assert [item["message"]["id"] for item in frame["items"]] == [to_mehmet["id"]]
            await mehmet_socket.ack(frame["cursor"])
            read = await client.post(
                f"{API}/conversations/{with_mehmet}/read",
                json={"up_to_seq": to_mehmet["seq"]},
                headers=auth_headers(api_settings, mehmet),
            )
            assert read.status_code == 200, read.text
            # Mehmet's own read state reaches his socket; Can sees nothing of it.
            frame = await mehmet_socket.events(within=2.0)
            assert {item["conversation_id"] for item in frame["items"]} == {with_mehmet}
            await mehmet_socket.ack(frame["cursor"])
            await can_socket.no_frame("events", within=1.3)

            to_can = await _send(client, api_settings, ayse, with_can, "Sadece Can icin")
            frame = await can_socket.events(within=2.0)
            assert [item["message"]["id"] for item in frame["items"]] == [to_can["id"]]
            text = json.dumps(frame)
            for foreign in (to_mehmet["id"], with_mehmet, "Sadece Mehmet"):
                assert foreign not in text
            await can_socket.ack(frame["cursor"])
            await mehmet_socket.no_frame("events", within=1.3)
        finally:
            stop.set()
            await asyncio.gather(*keepers)


# --- Frames ----------------------------------------------------------------------------------


async def test_oversized_and_binary_frames_after_hello_close_the_socket(
    app: FastAPI, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session)
    token = issue_token(api_settings, user)
    limit = api_settings.messages.ws_max_frame_bytes
    async with ws_connection(app) as driver:
        await driver.hello(token)
        await driver.send_text(json.dumps({"type": "ping", "pad": "x" * limit}))
        assert await _closed(driver) == (1009, "frame_too_large")
    async with ws_connection(app) as driver:
        await driver.hello(token)
        await driver.send_bytes(b"\x00" * 16)
        assert await _closed(driver) == (1003, "binary_frame")


@pytest.mark.slow
@pytest.mark.usefixtures("flush_redis")
async def test_a_real_server_refuses_frames_over_its_size_limit(
    session: AsyncSession, api_settings: Settings, tmp_path: Path
) -> None:
    user = await create_user(session)
    token = issue_token(api_settings, user)
    hello = json.dumps({"type": "hello", "token": token, "cursor": None})
    with uvicorn_server(
        api_settings,
        tmp_path / "api.log",
        extra_args=["--ws-max-size", str(UVICORN_WS_MAX_SIZE)],
    ) as server:
        url = server.base_url.replace("http://", "ws://", 1) + f"{API}/ws"

        async def close_code(payload: str, *, compression: str | None, after_hello: bool) -> int:
            async with connect(url, proxy=None, open_timeout=10, compression=compression) as socket:
                if after_hello:
                    await socket.send(hello)
                    assert json.loads(await socket.recv())["type"] == "ready"
                await socket.send(payload)
                with pytest.raises(ConnectionClosed):
                    while True:
                        await asyncio.wait_for(socket.recv(), 10)
                assert socket.close_code is not None
                return socket.close_code

        too_large = "x" * (UVICORN_WS_MAX_SIZE + 1024)
        # The protocol layer refuses it before the application reads a byte.
        assert await close_code(too_large, compression=None, after_hello=False) == 1009
        # Compressed to a few kilobytes, it is still measured after inflation.
        bomb = json.dumps({"type": "hello", "token": "a" * 4_000_000})
        assert await close_code(bomb, compression="deflate", after_hello=False) == 1009
        # Within the server limit but above the application's frame limit.
        padded = json.dumps({"type": "ping", "pad": "x" * 20_000})
        assert await close_code(padded, compression=None, after_hello=True) == 1009

        # The server keeps serving.
        async with connect(url, proxy=None, open_timeout=10) as socket:
            await socket.send(hello)
            assert json.loads(await socket.recv())["type"] == "ready"
