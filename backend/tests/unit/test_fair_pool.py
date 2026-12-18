"""The first-come, first-served connection queue (``app.core.fair_pool``, no I/O).

SQLAlchemy's asyncio queue lets a caller that asks for a connection right
after one was returned take it before the waiter that was woken for it; the
waiter then queues again at the end. Under a burst the oldest waiters were
passed over until the pool timeout answered them 503. These tests drive the
queue the way the pool does (``get`` inside a greenlet).
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlalchemy.util.concurrency import greenlet_spawn
from sqlalchemy.util.queue import Empty, Full

from app.core.fair_pool import FairAsyncAdaptedQueue, FairAsyncAdaptedQueuePool


async def _get(queue: FairAsyncAdaptedQueue[str], *, give_up_after: float = 5.0) -> str:
    return await greenlet_spawn(queue.get, True, give_up_after)


async def _until_waiting(queue: FairAsyncAdaptedQueue[str], count: int) -> None:
    """Let the other tasks run until ``count`` callers wait (one loop pass at a time)."""
    for _ in range(1000):
        if queue.waiters() >= count:
            return
        await asyncio.sleep(0)
    raise AssertionError(f"{count} waiters expected, {queue.waiters()} wait")


async def test_a_returned_item_goes_to_the_oldest_waiter_not_to_a_later_caller() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=1)
    first = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 1)
    second = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 2)

    queue.put_nowait("a")
    # A caller asking right after the return, before the woken waiter ran, does not get
    # the item (the asyncio queue would hand it over and send ``first`` to the back).
    with pytest.raises(Empty):
        queue.get_nowait()
    late = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 2)
    queue.put_nowait("b")
    queue.put_nowait("c")

    assert [await first, await second, await late] == ["a", "b", "c"]
    assert queue.qsize() == 0
    assert queue.waiters() == 0


async def test_an_idle_item_is_taken_at_once_when_nobody_waits() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=2)
    queue.put_nowait("a")
    queue.put_nowait("b")
    assert queue.full()
    with pytest.raises(Full):
        queue.put_nowait("c")
    assert await _get(queue) == "a"
    assert queue.get(block=False) == "b"
    assert queue.empty()
    with pytest.raises(Empty):
        queue.get(block=False)


async def test_lifo_hands_out_the_most_recently_returned_idle_item() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=2, use_lifo=True)
    queue.put_nowait("a")
    queue.put_nowait("b")
    assert queue.get_nowait() == "b"


async def test_a_waiter_that_times_out_leaves_the_line() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=1)
    with pytest.raises(Empty):
        await _get(queue, give_up_after=0.05)
    assert queue.waiters() == 0
    # Nobody waits any more: the next returned item is idle, not handed to a ghost.
    queue.put_nowait("a")
    assert queue.qsize() == 1


async def test_an_item_handed_to_a_cancelled_waiter_passes_to_the_next_one() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=1)
    first = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 1)
    second = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 2)

    # The item reaches ``first`` and ``first`` is cancelled before it resumes (a client
    # that went away): the item must not be lost with it.
    queue.put_nowait("a")
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second == "a"


async def test_an_item_handed_to_a_cancelled_last_waiter_becomes_idle() -> None:
    queue: FairAsyncAdaptedQueue[str] = FairAsyncAdaptedQueue(maxsize=1)
    waiter = asyncio.create_task(_get(queue))
    await _until_waiting(queue, 1)
    queue.put_nowait("a")
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert queue.qsize() == 1
    assert queue.get_nowait() == "a"


def test_the_pool_uses_the_fair_queue() -> None:
    assert issubclass(FairAsyncAdaptedQueuePool, AsyncAdaptedQueuePool)
    assert FairAsyncAdaptedQueuePool._queue_class is FairAsyncAdaptedQueue


def test_the_pool_logs_under_the_sqlalchemy_pool_loggers() -> None:
    """Like the stock pool: its INFO lines (dispose, recreate) stay below SQLAlchemy's
    default WARNING level instead of reaching the application log."""
    pool = FairAsyncAdaptedQueuePool(lambda: None, pool_size=1)
    assert pool.logger.name == "sqlalchemy.pool.impl.FairAsyncAdaptedQueuePool"
