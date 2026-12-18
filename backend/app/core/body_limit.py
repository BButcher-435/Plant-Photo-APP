"""A cap on the size of request bodies.

Uploads never pass through the API (clients send files straight to object
storage with a presigned POST), so every body is a small JSON document. The
server would otherwise read a body of any size into memory before
validation rejects it, which lets one client exhaust a process's memory.

:class:`RequestBodyLimitMiddleware` answers 413 ``payload_too_large`` to a
request whose ``Content-Length`` exceeds ``http.max_request_body_bytes``
before the application reads anything; a body without a length (chunked
transfer) is read up to the limit first and refused as soon as it passes
it. WebSocket frames have their own limit (uvicorn ``--ws-max-size``). A
limit of 0 disables the check.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Final

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import problem_response

logger = structlog.get_logger(__name__)

PAYLOAD_TOO_LARGE_CODE: Final = "payload_too_large"
PAYLOAD_TOO_LARGE_DETAIL: Final = "The request body is too large."


class RequestBodyLimitMiddleware:
    """Pure ASGI middleware refusing HTTP request bodies above ``max_body_bytes``."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.max_body_bytes <= 0:
            await self.app(scope, receive, send)
            return
        declared = _content_length(scope)
        if declared is not None:
            # The server frames the body by Content-Length: it never delivers more.
            if declared > self.max_body_bytes:
                await self._refuse(scope, receive, send, declared)
                return
            await self.app(scope, receive, send)
            return

        # No length (chunked transfer): read up to the limit, then replay.
        messages: list[Message] = []
        received = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                break
            received += len(message.get("body", b""))
            if received > self.max_body_bytes:
                await self._refuse(scope, receive, send, received)
                return
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send, size: int) -> None:
        logger.warning(
            "request_body_too_large", path=scope["path"], size=size, limit=self.max_body_bytes
        )
        response = problem_response(
            status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            code=PAYLOAD_TOO_LARGE_CODE,
            detail=PAYLOAD_TOO_LARGE_DETAIL,
            instance=str(scope["path"]),
            headers={"Connection": "close"},
            extensions={"max_bytes": self.max_body_bytes},
        )
        await response(scope, receive, send)


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", ()):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None
