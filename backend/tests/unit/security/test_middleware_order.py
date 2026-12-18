"""Order of the application's middleware where it matters for resource use.

An overloaded process must answer 503 ``overloaded`` at once
(``app.core.overload``): the load shedder sits outside the body limit, so a
shed request's chunked body is never read. The stack is built from
``create_app``'s own middleware list around a test application, so the test
follows the real order and arguments. No backing service is needed.
"""

from __future__ import annotations

import asyncio

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import jsoncodec
from app.core.body_limit import RequestBodyLimitMiddleware
from app.core.config import Settings
from app.core.overload import OVERLOADED_CODE, InFlightLimitMiddleware
from app.main import create_app

_CHUNK = b"x" * 65536


class HeldApp:
    """Answers 204 once ``release`` is set; ``entered`` is set by the first request."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.entered.set()
        await self.release.wait()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})


def _user_stack(settings: Settings, inner: ASGIApp) -> ASGIApp:
    """``inner`` wrapped in the user middleware of ``create_app(settings)``, in order."""
    stack = inner
    for cls, args, kwargs in reversed(create_app(settings).user_middleware):
        stack = cls(stack, *args, **kwargs)
    return stack


def _scope() -> Scope:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/posts",
        "raw_path": b"/api/v1/posts",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"test"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 50000),
        "server": ("test", 80),
    }


def test_the_load_shedder_wraps_the_body_limit(settings: Settings) -> None:
    order = [item.cls for item in create_app(settings).user_middleware]

    assert order.index(InFlightLimitMiddleware) < order.index(RequestBodyLimitMiddleware)


async def test_an_overloaded_process_sheds_a_chunked_request_without_reading_it(
    settings: Settings,
) -> None:
    configured = settings.model_copy(
        update={"http": settings.http.model_copy(update={"max_in_flight_requests": 1})}
    )
    inner = HeldApp()
    stack = _user_stack(configured, inner)

    async def held_receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def discard(message: Message) -> None:
        return None

    holder = asyncio.create_task(stack(_scope(), held_receive, discard))
    await inner.entered.wait()

    chunks_read = 0

    async def chunked_receive() -> Message:
        nonlocal chunks_read
        chunks_read += 1
        return {"type": "http.request", "body": _CHUNK, "more_body": True}

    sent: list[Message] = []

    async def collect(message: Message) -> None:
        sent.append(message)

    await stack(_scope(), chunked_receive, collect)
    inner.release.set()
    await holder

    start = next(message for message in sent if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in sent[1:])
    assert start["status"] == 503
    assert jsoncodec.loads(body)["code"] == OVERLOADED_CODE
    assert chunks_read == 0
