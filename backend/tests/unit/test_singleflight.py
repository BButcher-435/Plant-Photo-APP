"""``app.core.singleflight``: concurrent identical work shared within one event loop."""

from __future__ import annotations

import asyncio

import pytest

from app.core.singleflight import SingleFlight, loop_lock


async def test_concurrent_calls_with_one_key_share_one_computation() -> None:
    flights: SingleFlight[int] = SingleFlight()
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[int] = []

    async def compute() -> int:
        calls.append(1)
        started.set()
        await release.wait()
        return 42

    leader = asyncio.create_task(flights.run("key", compute))
    await started.wait()
    followers = [asyncio.create_task(flights.run("key", compute)) for _ in range(5)]
    await asyncio.sleep(0)
    assert flights.in_flight("key")
    release.set()

    assert await leader == 42
    assert [await follower for follower in followers] == [42] * 5
    assert calls == [1]
    assert not flights.in_flight("key")


async def test_other_keys_and_later_calls_compute_again() -> None:
    flights: SingleFlight[str] = SingleFlight()
    calls: list[str] = []

    async def compute(value: str) -> str:
        calls.append(value)
        await asyncio.sleep(0)
        return value

    assert await asyncio.gather(
        flights.run("a", lambda: compute("a")), flights.run("b", lambda: compute("b"))
    ) == ["a", "b"]
    assert await flights.run("a", lambda: compute("again")) == "again"
    assert calls == ["a", "b", "again"]


async def test_the_leaders_exception_reaches_every_follower() -> None:
    flights: SingleFlight[int] = SingleFlight()
    release = asyncio.Event()

    async def fail() -> int:
        await release.wait()
        msg = "boom"
        raise RuntimeError(msg)

    tasks = [asyncio.create_task(flights.run("key", fail)) for _ in range(3)]
    await asyncio.sleep(0)
    release.set()
    for task in tasks:
        with pytest.raises(RuntimeError, match="boom"):
            await task
    assert not flights.in_flight("key")


async def test_a_cancelled_leader_hands_the_work_to_a_follower() -> None:
    flights: SingleFlight[int] = SingleFlight()
    calls: list[str] = []
    leader_started = asyncio.Event()

    async def slow_leader() -> int:
        calls.append("leader")
        leader_started.set()
        await asyncio.sleep(3600)
        return 0

    async def follower_work() -> int:
        calls.append("follower")
        return 7

    leader = asyncio.create_task(flights.run("key", slow_leader))
    await leader_started.wait()
    follower = asyncio.create_task(flights.run("key", follower_work))
    await asyncio.sleep(0)
    leader.cancel()

    assert await follower == 7
    with pytest.raises(asyncio.CancelledError):
        await leader
    assert calls == ["leader", "follower"]


async def test_a_cancelled_follower_leaves_the_leader_alone() -> None:
    flights: SingleFlight[int] = SingleFlight()
    release = asyncio.Event()

    async def compute() -> int:
        await release.wait()
        return 5

    leader = asyncio.create_task(flights.run("key", compute))
    await asyncio.sleep(0)
    follower = asyncio.create_task(flights.run("key", compute))
    await asyncio.sleep(0)
    follower.cancel()
    release.set()

    assert await leader == 5
    with pytest.raises(asyncio.CancelledError):
        await follower


async def test_loop_lock_is_one_lock_per_name_and_loop() -> None:
    assert loop_lock("a") is loop_lock("a")
    assert loop_lock("a") is not loop_lock("b")
