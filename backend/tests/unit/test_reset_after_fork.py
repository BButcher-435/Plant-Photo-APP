"""``reset_after_fork`` of the process-wide resource holders.

A forked pool child inherits the parent's database engine, Redis client and
S3 clients, whose sockets the parent keeps using. The holders forget them
without closing anything (keeping them referenced, so no finalizer runs) and
the next ``init`` creates fresh ones. Clients connect lazily, so no service
is needed here; ``tests/integration/workers/test_async_runtime.py`` proves
with a real fork that the parent's connections survive.
"""

from __future__ import annotations

import gc
import weakref

import pytest

from app.core.config import Settings
from app.core.db import Database, DatabaseNotInitializedError
from app.core.redis import RedisManager, RedisNotInitializedError
from app.core.storage import ObjectStorage, StorageNotInitializedError


async def test_database_forgets_the_engine_without_disposing_it(settings: Settings) -> None:
    database = Database()
    database.reset_after_fork()  # nothing to forget yet
    database.init(settings.database)
    inherited = database.engine
    inherited_pool = inherited.pool

    database.reset_after_fork()

    assert not database.is_initialized
    with pytest.raises(DatabaseNotInitializedError):
        _ = database.engine
    # Kept referenced; its pool was swapped without closing connections.
    assert database._abandoned == [inherited]
    assert inherited.pool is not inherited_pool
    database.init(settings.database)
    assert database.engine is not inherited
    await database.dispose()
    await inherited.dispose()


async def test_database_keeps_the_replaced_pool_alive_through_garbage_collection(
    settings: Settings,
) -> None:
    # dispose(close=False) drops the engine's reference to its pool; if a forked
    # child's garbage collector finalised it, asyncpg would terminate the
    # parent's connections (regression: the parent then hung in epoll_wait).
    database = Database()
    database.init(settings.database)
    inherited = database.engine
    replaced_pool = weakref.ref(inherited.sync_engine.pool)

    database.reset_after_fork()
    gc.collect()

    assert replaced_pool() is not None
    assert database._abandoned_pools == [replaced_pool()]
    await inherited.dispose()


async def test_redis_manager_forgets_the_client_without_closing_it(settings: Settings) -> None:
    manager = RedisManager()
    manager.reset_after_fork()
    manager.init(settings.redis)
    inherited = manager.client

    manager.reset_after_fork()

    assert not manager.is_initialized
    with pytest.raises(RedisNotInitializedError):
        _ = manager.key_prefix
    assert manager._abandoned == [inherited]
    manager.init(settings.redis)
    assert manager.client is not inherited
    assert manager.key("a") == f"{settings.redis.key_prefix}:a"
    await manager.close()
    await inherited.aclose()


async def test_object_storage_forgets_the_clients_without_closing_them(
    settings: Settings,
) -> None:
    storage = ObjectStorage()
    storage.reset_after_fork()
    await storage.init(settings.storage)
    inherited = storage.client
    inherited_stack = storage._stack

    storage.reset_after_fork()

    assert not storage.is_initialized
    with pytest.raises(StorageNotInitializedError):
        _ = storage.settings
    assert storage._abandoned == [inherited_stack]
    await storage.init(settings.storage)
    assert storage.client is not inherited
    await storage.close()
    assert inherited_stack is not None
    await inherited_stack.aclose()
