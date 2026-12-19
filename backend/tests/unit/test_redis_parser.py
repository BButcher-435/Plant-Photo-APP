"""The Redis client parses replies with hiredis (the ``redis[hiredis]`` dependency).

Regression guard of a Phase 3 latency fix: a feed read parses the metadata of
hundreds of posts; the pure-Python reply parser doubled the CPU of the home
and explore feeds.
"""

from __future__ import annotations

from redis._parsers.hiredis import _AsyncHiredisParser
from redis.utils import HIREDIS_AVAILABLE

from app.core.config import RedisSettings
from app.core.redis import RedisManager


async def test_the_redis_manager_client_parses_with_hiredis() -> None:
    assert HIREDIS_AVAILABLE
    manager = RedisManager()
    manager.init(RedisSettings(url="redis://localhost:6379/0"))
    try:
        connection = manager.client.connection_pool.make_connection()
        assert isinstance(connection._parser, _AsyncHiredisParser)
    finally:
        await manager.close()
