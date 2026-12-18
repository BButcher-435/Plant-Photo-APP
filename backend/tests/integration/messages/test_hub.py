"""``DeliveryHub`` over the real Redis: subscriptions, wake-ups and reconnects."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.orm import uuid7
from app.modules.messages.realtime import DeliveryHub, announce, user_channel
from tests.integration.messages.conftest import with_messages


@contextlib.asynccontextmanager
async def running_hub(settings: Settings) -> AsyncIterator[DeliveryHub]:
    hub = DeliveryHub(settings)
    await hub.start()
    try:
        for _ in range(100):
            if hub.redis_client_id is not None:
                break
            await asyncio.sleep(0.02)
        yield hub
    finally:
        await hub.stop()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis.url)
    try:
        yield client
    finally:
        await client.aclose()


async def test_one_announce_wakes_listeners_in_two_hubs(settings: Settings, redis: Redis) -> None:
    user_id = uuid7()
    prefix = settings.redis.key_prefix
    async with running_hub(settings) as first, running_hub(settings) as second:
        async with first.listen(user_id) as waker_one, second.listen(user_id) as waker_two:
            assert user_channel(prefix, user_id) in first.subscribed_channels
            await announce({user_id: 7}, redis=redis, key_prefix=prefix)
            assert await waker_one.wait(2.0)
            assert await waker_two.wait(2.0)
            assert waker_one.consume() and waker_two.consume()
            assert waker_one.seq == waker_two.seq == 7
        assert user_channel(prefix, user_id) not in first.subscribed_channels


async def test_other_users_and_other_prefixes_are_not_woken(
    settings: Settings, redis: Redis
) -> None:
    user_id, other_id = uuid7(), uuid7()
    async with running_hub(settings) as hub, hub.listen(user_id) as waker:
        await announce({other_id: 1}, redis=redis, key_prefix=settings.redis.key_prefix)
        await announce({user_id: 1}, redis=redis, key_prefix="another-environment")
        assert not await waker.wait(0.3)


async def test_listeners_of_one_channel_share_one_subscription(
    settings: Settings, redis: Redis
) -> None:
    user_id = uuid7()
    async with (
        running_hub(settings) as hub,
        hub.listen(user_id) as first,
        hub.listen(user_id) as second,
    ):
        await announce({user_id: 3}, redis=redis, key_prefix=settings.redis.key_prefix)
        assert await first.wait(2.0)
        assert await second.wait(2.0)
        channels = await redis.pubsub_numsub(user_channel(settings.redis.key_prefix, user_id))
        assert channels[0][1] == 1


async def test_a_killed_connection_reconnects_resubscribes_and_wakes_everyone(
    settings: Settings, redis: Redis
) -> None:
    user_id = uuid7()
    fast = with_messages(settings, hub_reconnect_max_seconds=0.2)
    async with running_hub(fast) as hub, hub.listen(user_id) as waker:
        old_id = hub.redis_client_id
        assert old_id is not None
        name = await redis.execute_command("CLIENT", "LIST", "ID", old_id)
        assert b"circuif-dmhub-" in name
        await redis.execute_command("CLIENT", "KILL", "ID", old_id)
        # The reconnect wakes the listener although nothing was announced.
        assert await waker.wait(3.0)
        assert waker.consume()
        assert hub.redis_client_id not in (None, old_id)
        await announce({user_id: 9}, redis=redis, key_prefix=settings.redis.key_prefix)
        assert await waker.wait(2.0)
        assert waker.seq == 9


async def test_announce_never_raises(settings: Settings) -> None:
    broken = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    try:
        await announce({uuid.uuid4(): 1}, redis=broken, key_prefix="x")
    finally:
        await broken.aclose()
    await announce({}, redis=broken, key_prefix="x")


async def test_listen_returns_after_the_confirm_timeout_without_redis(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.messages import realtime  # noqa: PLC0415

    monkeypatch.setattr(realtime, "SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS", 0.2)
    unreachable = settings.model_copy(
        update={"redis": settings.redis.model_copy(update={"url": "redis://127.0.0.1:1/0"})}
    )
    async with running_hub(with_messages(unreachable, hub_reconnect_max_seconds=0.1)) as hub:
        assert hub.redis_client_id is None
        async with hub.listen(uuid7()) as waker:
            assert not await waker.wait(0.05)
