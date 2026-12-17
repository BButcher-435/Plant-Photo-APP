"""Fixtures for the infrastructure integration tests.

Redis tests use a unique key prefix per test and delete only their own keys,
so they never interfere with other suites sharing the test database.

Object storage tests run against the session's S3 backends
(``tests/integration/conftest.py``: moto, plus the real server named by
``CIRCUIF_TEST_S3_ENDPOINT_URL``). Every test uses fresh, uniquely named
buckets and removes them afterwards.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
import redis
from redis.asyncio import Redis

from app.core.config import Settings, StorageSettings
from app.core.redis import RedisManager
from app.core.storage import ObjectStorage
from app.workers.heartbeat import heartbeat_key
from tests.integration.conftest import S3Backend, drop_buckets


@pytest.fixture
def key_prefix() -> str:
    return f"circuif-test-{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def redis_client(settings: Settings, key_prefix: str) -> AsyncIterator[Redis]:
    manager = RedisManager()
    manager.init(settings.redis)
    client = manager.client
    try:
        yield client
    finally:
        keys = [key async for key in client.scan_iter(match=f"{key_prefix}:*")]
        if keys:
            await client.delete(*keys)
        await manager.close()


@pytest.fixture
def heartbeat_hash(settings: Settings) -> Iterator[tuple[redis.Redis, str]]:
    """The worker heartbeat hash of the test key prefix, emptied around the test."""
    client = redis.Redis.from_url(settings.redis.url)
    key = heartbeat_key(settings.redis.key_prefix)
    client.delete(key)
    try:
        yield client, key
    finally:
        client.delete(key)
        client.close()


@pytest.fixture
def storage_settings(moto_backend: S3Backend) -> StorageSettings:
    """Fresh buckets on moto (``test_storage.py`` overrides this per backend)."""
    return moto_backend.settings()


@pytest.fixture
async def storage(storage_settings: StorageSettings) -> AsyncIterator[ObjectStorage]:
    instance = ObjectStorage()
    await instance.init(storage_settings)
    try:
        yield instance
    finally:
        try:
            await drop_buckets(instance)
        finally:
            await instance.close()
