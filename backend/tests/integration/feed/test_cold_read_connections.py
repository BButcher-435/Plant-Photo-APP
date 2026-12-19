"""Cold feed reads never pin a pooled connection while they wait for other requests.

A cold home read waits for the per-process locks that fill missing celebrity
flags and post hashes one request at a time, and for another request's (or
process's) rebuild of a timeline. Holding the read session's connection
through such a wait starved the pool after a cold start: the waiters held
every connection while the requests behind them timed out on the pool (503
``service_unavailable`` in the 500-user load test). The reader now gives the
connection back before each of these waits (``app.core.db.release_read_connection``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import TracebackType

import httpx
import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.db import db
from app.core.singleflight import loop_lock
from app.modules.auth.models import User
from app.modules.feed import service as feed_service
from app.modules.social.models import Post
from tests.factories.auth import create_user
from tests.integration.feed.conftest import FeedWorld
from tests.integration.feed.helpers import create_post, fetch, follow, item_ids

FEED_API = "/api/v1/feed"
WAIT_SECONDS = 10.0


class _SignallingLock:
    """A loop lock that reports when a request starts waiting for it."""

    def __init__(self, inner: asyncio.Lock, waiting: asyncio.Event) -> None:
        self._inner = inner
        self._waiting = waiting

    async def __aenter__(self) -> None:
        self._waiting.set()
        await self._inner.acquire()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._inner.release()


async def _viewer_of_a_new_note(world: FeedWorld) -> tuple[User, Post]:
    author = await create_user(world.session, settings=world.security)
    viewer = await create_user(world.session, settings=world.security)
    await follow(world.session, viewer.id, author.id)
    # No fan-out: the viewer's home timeline, the author's celebrity flag and the
    # post's hash are all missing, so the first home read is a cold one.
    note = await create_post(world.session, author_id=author.id, body="Soğuk bir okuma.")
    return viewer, note


def _checked_out() -> int:
    checked_out: Callable[[], int] = db.engine.sync_engine.pool.checkedout  # type: ignore[attr-defined]
    return checked_out()


@pytest.mark.parametrize(
    "lock_name", [feed_service.CELEBRITY_FLAGS_LOCK, feed_service.POST_METAS_LOCK]
)
async def test_a_cold_read_waiting_for_a_rebuild_lock_holds_no_connection(
    client: httpx.AsyncClient,
    world: FeedWorld,
    api_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    lock_name: str,
) -> None:
    viewer, note = await _viewer_of_a_new_note(world)
    waiting = asyncio.Event()
    original = feed_service.loop_lock

    def signalling(name: str) -> _SignallingLock | asyncio.Lock:
        lock = original(name)
        return _SignallingLock(lock, waiting) if name == lock_name else lock

    monkeypatch.setattr(feed_service, "loop_lock", signalling)

    async with loop_lock(lock_name):
        # Another request of this process holds the lock: the read queues behind it.
        request = asyncio.create_task(fetch(client, FEED_API, settings=api_settings, viewer=viewer))
        await asyncio.wait_for(waiting.wait(), timeout=WAIT_SECONDS)
        await asyncio.sleep(0.05)
        assert not request.done()
        assert _checked_out() == 0
    response = await asyncio.wait_for(request, timeout=WAIT_SECONDS)

    assert item_ids(response) == [str(note.id)]


async def test_a_cold_read_waiting_for_another_rebuild_of_its_timeline_holds_no_connection(
    client: httpx.AsyncClient, world: FeedWorld, redis: Redis, api_settings: Settings
) -> None:
    viewer, note = await _viewer_of_a_new_note(world)
    # Another process is rebuilding the viewer's home timeline: the read polls for it.
    await redis.set(world.store.home(viewer.id).lock_key, "someone-else", px=10_000)

    request = asyncio.create_task(fetch(client, FEED_API, settings=api_settings, viewer=viewer))
    await asyncio.sleep(0.5)
    assert not request.done()
    assert _checked_out() == 0
    response = await asyncio.wait_for(request, timeout=WAIT_SECONDS)

    # The rebuild never finished: the page came from PostgreSQL rows.
    assert item_ids(response) == [str(note.id)]
