"""Delivery across two real API processes (``uvicorn``), resume after a process stops."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.modules.settings.enums import MessagePermission
from tests.factories.auth import create_user
from tests.factories.settings import set_user_settings
from tests.integration.messages.conftest import API, issue_token
from tests.servers import Server, uvicorn_server

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("flush_redis")]

SERVER_ENVIRONMENT = {
    "CIRCUIF_MESSAGES__WS_HEARTBEAT_SECONDS": "1",
    "CIRCUIF_MESSAGES__WS_IDLE_TIMEOUT_SECONDS": "3",
    "CIRCUIF_MESSAGES__WS_SAFETY_POLL_SECONDS": "2",
    "CIRCUIF_OUTBOX__KICK_ON_COMMIT": "false",
}
DELIVERY_SECONDS = 2.0


def _ws_url(server: Server) -> str:
    return server.base_url.replace("http://", "ws://", 1) + f"{API}/ws"


class Listener:
    """A socket that answers pings, acknowledges every batch and records the items."""

    def __init__(self, socket: ClientConnection) -> None:
        self.socket = socket
        self.items: list[dict[str, Any]] = []
        self.acked: str | None = None
        self.changed = asyncio.Event()
        self.closed_code: int | None = None

    async def run(self) -> None:
        try:
            async for raw in self.socket:
                frame = json.loads(raw)
                if frame["type"] == "ping":
                    await self.socket.send(json.dumps({"type": "pong"}))
                elif frame["type"] == "events":
                    self.items.extend(frame["items"])
                    await self.socket.send(json.dumps({"type": "ack", "cursor": frame["cursor"]}))
                    self.acked = frame["cursor"]
                    self.changed.set()
        except ConnectionClosed:
            pass
        self.closed_code = self.socket.close_code
        self.changed.set()

    async def wait_for(self, count: int, within: float) -> None:
        async with asyncio.timeout(within):
            while len(self.items) < count:
                self.changed.clear()
                await self.changed.wait()


async def _open(server: Server, token: str, cursor: str | None) -> tuple[ClientConnection, str]:
    socket = await connect(_ws_url(server), proxy=None, open_timeout=10)
    await socket.send(json.dumps({"type": "hello", "token": token, "cursor": cursor}))
    ready = json.loads(await socket.recv())
    assert ready["type"] == "ready", ready
    cursor_out: str = ready["cursor"]
    return socket, cursor_out


async def test_delivery_across_processes_and_resume_after_one_stops(
    api_settings: Settings, session: AsyncSession, tmp_path: Path
) -> None:
    ayse = await create_user(session)
    mehmet = await create_user(session)
    for user in (ayse, mehmet):
        await set_user_settings(session, user.id, messages_from=MessagePermission.EVERYONE)
    ayse_headers = {"Authorization": f"Bearer {issue_token(api_settings, ayse)}"}
    mehmet_token = issue_token(api_settings, mehmet)
    mehmet_headers = {"Authorization": f"Bearer {mehmet_token}"}

    with (
        uvicorn_server(
            api_settings,
            tmp_path / "p1.log",
            extra_args=["--ws-max-size", "65536"],
            environment=SERVER_ENVIRONMENT,
        ) as p1,
        uvicorn_server(
            api_settings,
            tmp_path / "p2.log",
            extra_args=["--ws-max-size", "65536"],
            environment=SERVER_ENVIRONMENT,
        ) as p2,
    ):
        async with httpx.AsyncClient(base_url=p2.base_url, trust_env=False, timeout=10) as http:
            opened = await http.post(
                f"{API}/conversations", json={"user_id": str(mehmet.id)}, headers=ayse_headers
            )
            assert opened.status_code == 201, opened.text
            conversation_id = opened.json()["id"]

            socket, _ = await _open(p1, mehmet_token, None)
            listener = Listener(socket)
            reader = asyncio.create_task(listener.run())
            sent: list[str] = []
            for index in range(5):
                response = await http.post(
                    f"{API}/conversations/{conversation_id}/messages",
                    json={
                        "client_message_id": str(uuid.uuid4()),
                        "kind": "text",
                        "body": f"Surec arasi {index}",
                    },
                    headers=ayse_headers,
                )
                assert response.status_code == 201, response.text
                sent.append(response.json()["id"])
                await listener.wait_for(index + 1, DELIVERY_SECONDS)
            assert [item["message"]["id"] for item in listener.items] == sent
            last_acked = listener.acked
            assert last_acked is not None

            os.killpg(p1.process_group, signal.SIGTERM)
            await asyncio.wait_for(reader, 15)
            assert listener.closed_code in {1001, 1012}

            missed: list[str] = []
            for index in range(3):
                response = await http.post(
                    f"{API}/conversations/{conversation_id}/messages",
                    json={
                        "client_message_id": str(uuid.uuid4()),
                        "kind": "text",
                        "body": f"Kopukken {index}",
                    },
                    headers=ayse_headers,
                )
                missed.append(response.json()["id"])

            socket, _ = await _open(p2, mehmet_token, last_acked)
            resumed = Listener(socket)
            reader = asyncio.create_task(resumed.run())
            await resumed.wait_for(3, DELIVERY_SECONDS)
            await asyncio.sleep(0.3)
            assert [item["message"]["id"] for item in resumed.items] == missed
            await socket.close()
            await asyncio.wait_for(reader, 5)

            polled = await http.get(
                f"{API}/sync", params={"cursor": last_acked}, headers=mehmet_headers
            )
            assert [item["message"]["id"] for item in polled.json()["items"]] == missed
