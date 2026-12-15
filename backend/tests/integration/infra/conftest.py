"""Fixtures for the infrastructure integration tests.

Redis tests use a unique key prefix per test and delete only their own keys,
so they never interfere with other suites sharing the test database (db 15).

Object storage runs against an in-process moto S3 server. The storage suite
(``test_storage.py``) additionally runs against a real S3 compatible server
when ``CIRCUIF_TEST_S3_ENDPOINT_URL`` is set, e.g. the compose RustFS::

    CIRCUIF_TEST_S3_ENDPOINT_URL=http://127.0.0.1:9000
    CIRCUIF_TEST_S3_ACCESS_KEY=circuif            # default
    CIRCUIF_TEST_S3_SECRET_KEY=circuif-dev-secret # default

moto enforces no POST policy conditions, bucket policies or copy conditions; the tests
that depend on enforcement only run against the real server. Every test uses
fresh, uniquely named buckets and removes them afterwards.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import pytest
import redis
from botocore.exceptions import ClientError
from moto.server import ThreadedMotoServer
from pydantic import SecretStr
from redis.asyncio import Redis

from app.core.config import Settings, StorageSettings
from app.core.redis import RedisManager
from app.core.storage import Bucket, ObjectStorage
from app.workers.heartbeat import heartbeat_key

_REAL_S3_ENDPOINT = os.environ.get("CIRCUIF_TEST_S3_ENDPOINT_URL")
_REAL_S3_ACCESS_KEY = os.environ.get("CIRCUIF_TEST_S3_ACCESS_KEY", "circuif")
_REAL_S3_SECRET_KEY = os.environ.get("CIRCUIF_TEST_S3_SECRET_KEY", "circuif-dev-secret")
_LOOPBACK_ALIASES = {"127.0.0.1": "localhost", "localhost": "127.0.0.1"}


def _alias_host(host: str) -> str | None:
    """Another host name of the same S3 server, if there is one.

    Lets the tests prove that presigned URLs are signed for (and work through)
    the client-facing endpoint rather than the server-side one. A loopback
    endpoint (host-side runs) swaps localhost and 127.0.0.1; a service name
    (``rustfs`` inside docker compose) is also reachable by its IP address.
    """
    if host in _LOOPBACK_ALIASES:
        return _LOOPBACK_ALIASES[host]
    try:
        address = socket.gethostbyname(host)
    except OSError:
        return None
    return address if address != host else None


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


@dataclass(frozen=True, slots=True)
class S3Backend:
    """An S3 API the storage tests run against."""

    name: str
    endpoint_url: str
    access_key: str
    secret_key: str
    # Whether POST policy conditions and bucket policies are enforced.
    enforces_policies: bool

    def settings(self, **overrides: object) -> StorageSettings:
        """Settings with fresh, uniquely named buckets."""
        suffix = uuid.uuid4().hex[:12]
        parts = urlsplit(self.endpoint_url)
        alias = _alias_host(parts.hostname) if parts.hostname else None
        presign = (
            urlunsplit(parts._replace(netloc=f"{alias}:{parts.port}"))
            if alias and parts.port
            else None
        )
        values: dict[str, object] = {
            "endpoint_url": self.endpoint_url,
            "presign_endpoint_url": presign,
            "access_key": SecretStr(self.access_key),
            "secret_key": SecretStr(self.secret_key),
            "originals_bucket": f"originals-{suffix}",
            "public_bucket": f"public-{suffix}",
            "max_upload_bytes": 4096,
        }
        values.update(overrides)
        return StorageSettings.model_validate(values)


@pytest.fixture(scope="session")
def moto_endpoint() -> Iterator[str]:
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    try:
        yield f"http://{host}:{port}"
    finally:
        server.stop()


@pytest.fixture(scope="session")
def moto_backend(moto_endpoint: str) -> S3Backend:
    return S3Backend("moto", moto_endpoint, "testing", "testing", enforces_policies=False)


@pytest.fixture(scope="session", params=["moto", "s3"] if _REAL_S3_ENDPOINT else ["moto"])
def s3_backend(request: pytest.FixtureRequest) -> S3Backend:
    """moto, plus the real server named by ``CIRCUIF_TEST_S3_ENDPOINT_URL`` if set."""
    if request.param == "moto":
        backend: S3Backend = request.getfixturevalue("moto_backend")
        return backend
    assert _REAL_S3_ENDPOINT is not None
    return S3Backend(
        "s3", _REAL_S3_ENDPOINT, _REAL_S3_ACCESS_KEY, _REAL_S3_SECRET_KEY, enforces_policies=True
    )


@pytest.fixture
def storage_settings(moto_backend: S3Backend) -> StorageSettings:
    """Fresh buckets on moto (``test_storage.py`` overrides this per backend)."""
    return moto_backend.settings()


async def _drop_buckets(storage: ObjectStorage) -> None:
    for bucket in Bucket:
        name = storage.bucket_name(bucket)
        try:
            pages = storage.client.get_paginator("list_objects_v2").paginate(Bucket=name)
            async for page in pages:
                for item in page.get("Contents", []):
                    await storage.client.delete_object(Bucket=name, Key=item["Key"])
            await storage.client.delete_bucket(Bucket=name)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "NoSuchBucket":
                raise


@pytest.fixture
async def storage(storage_settings: StorageSettings) -> AsyncIterator[ObjectStorage]:
    instance = ObjectStorage()
    await instance.init(storage_settings)
    try:
        yield instance
    finally:
        try:
            await _drop_buckets(instance)
        finally:
            await instance.close()
