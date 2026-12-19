"""Delivery hub units without Redis: channels, wakers and the pub/sub reply handling."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.core.config import Settings
from app.modules.messages import realtime
from app.modules.messages.realtime import DeliveryHub, Waker, user_channel

USER = uuid.UUID("01900000-0000-7000-8000-0000000000c1")


def test_channels_are_namespaced_by_prefix_and_user() -> None:
    assert user_channel("circuif", USER) == f"circuif:dm:user:{USER}"
    assert user_channel("a", USER) != user_channel("b", USER)


async def test_a_waker_coalesces_wake_ups_and_tells_nudges_apart() -> None:
    waker = Waker()
    assert not await waker.wait(0.01)
    assert not waker.consume()
    waker.wake(3)
    waker.wake(2)
    assert waker.seq == 3
    assert await waker.wait(1.0)
    assert waker.consume()
    assert not waker.consume()
    waker.nudge()
    assert await waker.wait(1.0)
    assert not waker.consume()
    # The flag is cleared by wait: a second wait times out.
    assert not await waker.wait(0.01)


async def test_listen_waits_for_the_subscription_and_messages_wake_listeners() -> None:
    hub = DeliveryHub(Settings())
    channel = user_channel(Settings().redis.key_prefix, USER)

    async def confirm_soon() -> None:
        await asyncio.sleep(0.05)
        hub._handle([b"subscribe", channel.encode(), 1])

    confirmer = asyncio.create_task(confirm_soon())
    async with hub.listen(USER) as waker:
        assert confirmer.done()
        assert channel in hub.subscribed_channels
        hub._handle([b"message", channel.encode(), b"12"])
        assert waker.consume()
        assert waker.seq == 12
        hub._handle([b"message", channel.encode(), b"not-a-number"])
        assert waker.consume()
        hub._handle([b"message", b"circuif:dm:user:someone-else", b"1"])
        hub._handle("garbage")
        hub._handle([b"pong"])
        assert not waker.consume()
        hub.wake_all()
        assert waker.consume()
    assert channel not in hub.subscribed_channels
    assert ("SUBSCRIBE", channel) in hub._commands
    assert ("UNSUBSCRIBE", channel) in hub._commands


async def test_listen_gives_up_waiting_after_the_confirm_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(realtime, "SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS", 0.05)
    hub = DeliveryHub(Settings())
    async with hub.listen(USER) as waker:
        assert isinstance(waker, Waker)
    assert hub.redis_client_id is None
    assert hub.local_connections == 0


async def test_stop_closes_local_connections_with_1001() -> None:
    hub = DeliveryHub(Settings())
    closed: list[tuple[int, str]] = []

    class Connection:
        def request_close(self, code: int, reason: str) -> None:
            closed.append((code, reason))

    connection = Connection()
    with hub.register(connection):
        assert hub.local_connections == 1
        stopping = asyncio.create_task(hub.stop())
        await asyncio.sleep(0.05)
        assert closed == [(1001, "going_away")]
        assert not stopping.done()
    await asyncio.wait_for(stopping, 1.0)
    assert hub.local_connections == 0
