"""``InFlightLimitMiddleware``: at most N requests at once per process, 503 beyond."""

from __future__ import annotations

import asyncio

import httpx
from starlette.types import Receive, Scope, Send

from app.core.overload import OVERLOADED_CODE, InFlightLimitMiddleware


class SlowApp:
    """Answers 200 (``/slow...`` once ``release`` is set); raises for ``/boom``.
    ``all_in`` is set once ``expected`` requests have entered."""

    def __init__(self, expected: int = 0) -> None:
        self.release = asyncio.Event()
        self.all_in = asyncio.Event()
        self.expected = expected
        self.entered = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.entered += 1
        if self.entered >= self.expected:
            self.all_in.set()
        if scope["path"] == "/boom":
            msg = "handler failed"
            raise RuntimeError(msg)
        if scope["path"].startswith("/slow"):
            await self.release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


def _client(app: InFlightLimitMiddleware) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    )


async def test_requests_beyond_the_cap_are_shed_with_503_and_retry_after() -> None:
    inner = SlowApp(expected=2)
    middleware = InFlightLimitMiddleware(inner, max_in_flight=2, retry_after_seconds=3)
    async with _client(middleware) as client:
        slow = [asyncio.create_task(client.get(f"/slow/{index}")) for index in range(2)]
        await inner.all_in.wait()
        assert middleware.in_flight == 2
        shed = await client.get("/api/v1/feed")
        health = await client.get("/health/live")
        inner.release.set()
        answered = await asyncio.gather(*slow)
        after = await client.get("/api/v1/feed")

    assert shed.status_code == 503
    assert shed.headers["retry-after"] == "3"
    assert shed.headers["content-type"] == "application/problem+json"
    assert shed.json()["code"] == OVERLOADED_CODE
    assert shed.json()["retry_after"] == 3
    assert health.status_code == 200
    assert [response.status_code for response in answered] == [200, 200]
    assert after.status_code == 200
    assert middleware.in_flight == 0


async def test_a_failed_request_releases_its_slot() -> None:
    middleware = InFlightLimitMiddleware(SlowApp(), max_in_flight=1, retry_after_seconds=1)
    async with _client(middleware) as client:
        failed = await client.get("/boom")
        ok = await client.get("/fine")

    assert failed.status_code == 500
    assert ok.status_code == 200
    assert middleware.in_flight == 0


async def test_a_zero_cap_admits_everything() -> None:
    inner = SlowApp(expected=5)
    middleware = InFlightLimitMiddleware(inner, max_in_flight=0, retry_after_seconds=1)
    async with _client(middleware) as client:
        slow = [asyncio.create_task(client.get(f"/slow/{index}")) for index in range(5)]
        await inner.all_in.wait()
        inner.release.set()
        answered = await asyncio.gather(*slow)

    assert [response.status_code for response in answered] == [200] * 5
