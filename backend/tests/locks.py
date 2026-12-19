"""Condition-based lock-wait checks for the concurrency tests.

A race test holds a transaction open and starts a second one that must wait
for the first one's row or advisory lock. Sleeping a fixed time and then
asserting that the second task is not done proves nothing when the task has
not even reached its first statement yet (a busy machine): the interleaving
under test silently never happens. :func:`wait_until_blocked` instead polls
``pg_stat_activity`` until a backend actually waits for a lock the holder's
transaction holds (``pg_blocking_pids``), and fails when the waiting task
finishes first or never blocks.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

__all__ = ["backend_pid", "wait_until_blocked"]

# How long a started transaction may take to reach the lock it must wait for.
LOCK_WAIT_TIMEOUT_SECONDS: Final = 10.0
_POLL_SECONDS: Final = 0.02
_BLOCKED_BY = sa.text(
    "SELECT count(*) FROM pg_stat_activity"
    " WHERE datname = current_database() AND CAST(:holder AS integer) = ANY(pg_blocking_pids(pid))"
)


async def backend_pid(session: AsyncSession) -> int:
    """The server process id of the session's connection (inside its open transaction)."""
    pid = await session.scalar(sa.text("SELECT pg_backend_pid()"))
    assert isinstance(pid, int)
    return pid


async def wait_until_blocked(
    observer: AsyncSession,
    waiter: asyncio.Task[Any],
    *,
    holder_pid: int,
    within: float = LOCK_WAIT_TIMEOUT_SECONDS,
) -> None:
    """Return once some backend waits for a lock held by ``holder_pid``.

    ``observer`` is a session outside the race (each poll ends its
    transaction, so every read sees the current activity). Fails when
    ``waiter`` finished before blocking (it did not wait for the holder) or
    nothing blocked within ``within`` seconds.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    while True:
        if waiter.done():
            pytest.fail("the second transaction finished without waiting for the first")
        blocked = await observer.scalar(_BLOCKED_BY, {"holder": holder_pid})
        await observer.commit()
        if blocked:
            return
        if loop.time() >= deadline:
            pytest.fail("the second transaction never waited for the first one's lock")
        await asyncio.sleep(_POLL_SECONDS)
