"""An in-process WebSocket client for ASGI applications, on asyncio queues.

``WsDriver`` runs the application's ASGI callable with a ``websocket`` scope
in a task and talks to it through two queues: what the client sends becomes
``websocket.receive`` / ``websocket.disconnect`` messages, what the
application sends (``websocket.accept``, ``websocket.send``,
``websocket.close``) is collected. No thread and no synchronous test client
is involved, so the driver shares the test's event loop with the
application's lifespan resources (database, Redis, the delivery hub).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Final

from starlette.types import ASGIApp, Message

WS_PATH: Final = "/api/v1/messages/ws"
DEFAULT_TIMEOUT_SECONDS: Final = 5.0


@dataclass(frozen=True, slots=True)
class Closed:
    """How the application closed the socket."""

    code: int
    reason: str


class WsClosedError(AssertionError):
    """The socket was closed while the test waited for a frame."""

    def __init__(self, closed: Closed) -> None:
        self.closed = closed
        super().__init__(f"socket closed with {closed.code} {closed.reason!r}")


class WsDriver:
    """One WebSocket connection to ``app``."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        path: str = WS_PATH,
        query_string: bytes = b"",
        headers: Sequence[tuple[bytes, bytes]] = (),
        client: tuple[str, int] = ("127.0.0.1", 50123),
        subprotocols: Sequence[str] = (),
    ) -> None:
        self._app = app
        self._scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "scheme": "ws",
            "http_version": "1.1",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query_string,
            "headers": [(b"host", b"test"), *headers],
            "client": client,
            "server": ("test", 80),
            "subprotocols": list(subprotocols),
            "state": {},
            "extensions": {"websocket.http.response": {}},
        }
        self._inbound: asyncio.Queue[Message] = asyncio.Queue()
        self._outbound: asyncio.Queue[Message] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self.accepted = False
        self.accept_message: Message | None = None
        self.closed: Closed | None = None

    async def _receive(self) -> Message:
        return await self._inbound.get()

    async def _send(self, message: Message) -> None:
        await self._outbound.put(message)

    async def _run(self) -> None:
        try:
            await self._app(self._scope, self._receive, self._send)
        finally:
            await self._outbound.put({"type": "driver.app_finished"})

    async def connect(self, within: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        """Start the handshake; waits for the application to accept or close."""
        self._task = asyncio.create_task(self._run())
        await self._inbound.put({"type": "websocket.connect"})
        message = await self._next(within)
        if message["type"] == "websocket.accept":
            self.accepted = True
            self.accept_message = message
            return
        self._record(message)

    def _record(self, message: Message) -> None:
        if message["type"] == "websocket.close":
            self.closed = Closed(int(message.get("code", 1000)), str(message.get("reason") or ""))
        elif message["type"] == "driver.app_finished":
            self.closed = self.closed or Closed(1006, "")
        elif message["type"] == "websocket.http.response.start":
            self.closed = Closed(int(message["status"]), "http")

    async def _next(self, within: float) -> Message:
        return await asyncio.wait_for(self._outbound.get(), within)

    async def send_text(self, text: str) -> None:
        await self._inbound.put({"type": "websocket.receive", "text": text})

    async def send_bytes(self, data: bytes) -> None:
        await self._inbound.put({"type": "websocket.receive", "bytes": data})

    async def send_json(self, value: Any) -> None:
        await self.send_text(json.dumps(value))

    async def receive_json(self, within: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
        """The next frame the application sent (raises :class:`WsClosedError` on a close)."""
        if self.closed is not None:
            raise WsClosedError(self.closed)
        while True:
            message = await self._next(within)
            if message["type"] == "websocket.send":
                text = message.get("text")
                assert text is not None, "the server sent a binary frame"
                frame: dict[str, Any] = json.loads(text)
                return frame
            self._record(message)
            if self.closed is not None:
                raise WsClosedError(self.closed)

    async def receive_frame(
        self, frame_type: str, within: float = DEFAULT_TIMEOUT_SECONDS
    ) -> dict[str, Any]:
        """The next frame of ``frame_type``, skipping heartbeats and other types."""
        deadline = asyncio.get_running_loop().time() + within
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"no {frame_type!r} frame within {within} s")
            frame = await self.receive_json(remaining)
            if frame.get("type") == frame_type:
                return frame

    async def no_frame(self, frame_type: str, within: float) -> None:
        """Assert that no frame of ``frame_type`` arrives within ``within`` seconds."""
        with contextlib.suppress(TimeoutError):
            frame = await self.receive_frame(frame_type, within=within)
            raise AssertionError(f"unexpected {frame_type!r} frame: {frame}")

    async def wait_closed(self, within: float = DEFAULT_TIMEOUT_SECONDS) -> Closed:
        """Wait for the application's close (frames before it are dropped)."""
        deadline = asyncio.get_running_loop().time() + within
        while self.closed is None:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"the socket was not closed within {within} s")
            self._record(await self._next(remaining))
        return self.closed

    async def disconnect(self, code: int = 1000) -> None:
        """The client goes away; waits for the application task to finish."""
        await self._inbound.put({"type": "websocket.disconnect", "code": code})
        await self.finish()

    async def finish(self, within: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        if self._task is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(self._task), within)
        finally:
            if not self._task.done():
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._task

    async def hello(self, token: str, cursor: str | None = None) -> dict[str, Any]:
        """Connect, send ``hello`` and return the ``ready`` frame."""
        if self._task is None:
            await self.connect()
        await self.send_json({"type": "hello", "token": token, "cursor": cursor})
        return await self.receive_frame("ready")

    async def ack(self, cursor: str) -> None:
        await self.send_json({"type": "ack", "cursor": cursor})

    async def events(
        self, within: float = DEFAULT_TIMEOUT_SECONDS, *, ack: bool = True
    ) -> dict[str, Any]:
        """The next ``events`` frame (acknowledged unless ``ack=False``)."""
        frame = await self.receive_frame("events", within)
        if ack:
            await self.ack(frame["cursor"])
        return frame


@contextlib.asynccontextmanager
async def ws_connection(app: ASGIApp, **options: Any) -> AsyncIterator[WsDriver]:
    """A :class:`WsDriver` that is disconnected (and awaited) when the block ends."""
    driver = WsDriver(app, **options)
    try:
        yield driver
    finally:
        if driver._task is not None and not driver._task.done():
            await driver.disconnect()
