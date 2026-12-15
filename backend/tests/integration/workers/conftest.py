"""Fixtures for the worker integration tests.

They run against the test vhost only (``test_broker_url`` refuses any vhost
not named ``*_test``), never the development one, and find their own
messages by task id, so leftovers of earlier runs cannot confuse them.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import redis
from kombu import Connection

from app.core.config import Settings
from app.workers.heartbeat import heartbeat_key


@pytest.fixture
def broker_connection(test_broker_url: str) -> Iterator[Connection]:
    with Connection(test_broker_url) as connection:
        connection.ensure_connection(max_retries=3)
        yield connection


@pytest.fixture
def redis_sync(settings: Settings) -> Iterator[redis.Redis]:
    client = redis.Redis.from_url(settings.redis.url)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def heartbeat_hash(redis_sync: redis.Redis, settings: Settings) -> Iterator[str]:
    """The worker heartbeat hash key of the test key prefix, emptied around the test."""
    key = heartbeat_key(settings.redis.key_prefix)
    redis_sync.delete(key)
    try:
        yield key
    finally:
        redis_sync.delete(key)
