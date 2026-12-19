"""A first-come, first-served connection pool for the async engine.

SQLAlchemy's :class:`~sqlalchemy.pool.AsyncAdaptedQueuePool` waits for a
connection on an :class:`asyncio.Queue`. A connection returned to that queue
wakes the oldest waiter, but any coroutine that asks for a connection before
the woken waiter runs takes it instead, and the waiter queues again at the
END of the line. While the event loop is busy (a burst of cold requests, each
running a few statements), new statements keep overtaking the requests that
already wait: the average wait stays short, but the oldest waiters are passed
over again and again until ``pool_timeout`` ends them with 503
``service_unavailable``, although connections were returned all the time.

:class:`FairAsyncAdaptedQueue` hands a returned connection straight to the
oldest waiter, so no later request can take it first: a connection is taken
from the idle queue only when nobody waits, every waiter is served in arrival
order, and ``pool_timeout`` measures the real backlog of the pool.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from typing import TypeVar

from sqlalchemy.pool import AsyncAdaptedQueuePool, ConnectionPoolEntry
from sqlalchemy.util.concurrency import await_
from sqlalchemy.util.queue import Empty, Full, QueueCommon

__all__ = ["FairAsyncAdaptedQueue", "FairAsyncAdaptedQueuePool"]

_T = TypeVar("_T")


class FairAsyncAdaptedQueue(QueueCommon[_T]):
    """The queue of idle connections, with first-come, first-served waiters.

    Invariant: idle items and waiters never coexist (:meth:`put_nowait` hands
    an item to the oldest waiter if there is one), so :meth:`get` takes an
    idle item only when nobody waits. Used from one event loop (the pool's).
    """

    def __init__(self, maxsize: int = 0, use_lifo: bool = False) -> None:
        self.maxsize = maxsize
        self.use_lifo = use_lifo
        self._items: deque[_T] = deque()
        self._waiters: deque[asyncio.Future[_T]] = deque()

    def empty(self) -> bool:
        return not self._items

    def full(self) -> bool:
        return 0 < self.maxsize <= len(self._items)

    def qsize(self) -> int:
        return len(self._items)

    def waiters(self) -> int:
        """How many callers wait for an item."""
        return sum(1 for waiter in self._waiters if not waiter.done())

    def put_nowait(self, item: _T) -> None:
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(item)
                return
        if self.full():
            raise Full
        self._items.append(item)

    def put(self, item: _T, block: bool = True, timeout: float | None = None) -> None:
        # The pool returns connections without blocking (an overflow connection
        # that finds the queue full is closed instead): there is never a put to wait for.
        self.put_nowait(item)

    def get_nowait(self) -> _T:
        if not self._items:
            raise Empty
        return self._items.pop() if self.use_lifo else self._items.popleft()

    def get(self, block: bool = True, timeout: float | None = None) -> _T:
        if self._items or not block:
            return self.get_nowait()
        return await_(self._wait(deadline_after=timeout))

    async def _wait(self, *, deadline_after: float | None) -> _T:
        waiter: asyncio.Future[_T] = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            async with asyncio.timeout(deadline_after):
                return await waiter
        except BaseException as error:
            if waiter.done() and not waiter.cancelled():
                # Handed an item just as the wait ended (timeout or cancellation):
                # pass it on to the next waiter or back to the idle queue.
                self.put_nowait(waiter.result())
            else:
                waiter.cancel()
                with contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)
            if isinstance(error, TimeoutError):
                raise Empty from None
            raise


class FairAsyncAdaptedQueuePool(AsyncAdaptedQueuePool):
    """:class:`~sqlalchemy.pool.AsyncAdaptedQueuePool` whose waiters are served in order."""

    _queue_class: type[QueueCommon[ConnectionPoolEntry]] = FairAsyncAdaptedQueue
    # Log under SQLAlchemy's pool loggers (WARNING unless configured), like the stock pool.
    _sqla_logger_namespace = "sqlalchemy.pool.impl.FairAsyncAdaptedQueuePool"
