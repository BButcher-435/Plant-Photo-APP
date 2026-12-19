"""Coalescing of concurrent identical work inside one process (thundering herds).

When many requests of one process need the same expensive result at the same
moment (a cold feed timeline every viewer reads, the metadata of the same
posts), :class:`SingleFlight` lets the first caller compute it while the
others wait for that result instead of repeating the work, and
:func:`loop_lock` serialises a critical section whose followers re-check
what the leader produced. Both are per event loop: an asyncio object must not
be shared between loops (test sessions, forked workers).

Neither replaces a cross-process lock: they only keep one process from
stampeding itself (and Redis or PostgreSQL) while a cross-process mechanism
(a Redis lock, ``ON CONFLICT``, create-only writes) keeps the result
consistent between processes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from typing import Any, Generic, TypeVar
from weakref import WeakKeyDictionary

T = TypeVar("T")


class _LeaderCancelledError(Exception):
    """The caller computing a result was cancelled; its followers compute their own."""


def _retrieve(future: asyncio.Future[Any]) -> None:
    # A leader's exception may have no follower to read it: mark it retrieved so
    # asyncio does not log "exception was never retrieved".
    if not future.cancelled():
        future.exception()


class SingleFlight(Generic[T]):
    """Concurrent :meth:`run` calls with the same key share one computation.

    The first caller (the leader) awaits ``compute()``; callers that arrive
    while it runs await the same outcome: its result, or the exception it
    raised. A follower that is cancelled does not disturb the leader; a
    leader that is cancelled makes its followers compute their own result
    (one of them becomes the next leader). Keys are forgotten as soon as the
    computation ends: nothing is cached.
    """

    def __init__(self) -> None:
        self._flights: WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[Hashable, asyncio.Future[T]]
        ] = WeakKeyDictionary()

    def in_flight(self, key: Hashable) -> bool:
        """Whether a computation of ``key`` is running in the current event loop."""
        flights = self._flights.get(asyncio.get_running_loop())
        return flights is not None and key in flights

    async def run(self, key: Hashable, compute: Callable[[], Awaitable[T]]) -> T:
        loop = asyncio.get_running_loop()
        flights = self._flights.setdefault(loop, {})
        while (current := flights.get(key)) is not None:
            try:
                return await asyncio.shield(current)
            except _LeaderCancelledError:
                continue
        future: asyncio.Future[T] = loop.create_future()
        future.add_done_callback(_retrieve)
        flights[key] = future
        try:
            result = await compute()
        except asyncio.CancelledError:
            future.set_exception(_LeaderCancelledError())
            raise
        except Exception as error:
            future.set_exception(error)
            raise
        else:
            future.set_result(result)
            return result
        finally:
            if flights.get(key) is future:
                del flights[key]


_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[Hashable, asyncio.Lock]] = (
    WeakKeyDictionary()
)


def loop_lock(name: Hashable) -> asyncio.Lock:
    """The :class:`asyncio.Lock` called ``name`` of the running event loop."""
    locks = _locks.setdefault(asyncio.get_running_loop(), {})
    lock = locks.get(name)
    if lock is None:
        lock = locks[name] = asyncio.Lock()
    return lock
