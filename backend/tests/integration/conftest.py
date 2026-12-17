"""Shared fixtures of every integration test.

Database
--------
``migrated_database`` rebuilds the test database once per session with the
real migrations (``downgrade base`` + ``upgrade head``), so every integration
test runs against the schema production gets. The database tests
(``tests/integration/db``) keep their rollback-per-test ``db_session``.

API and service tests commit for real and clean up afterwards:
``clean_database`` truncates every application table except the seeded
``taxon_categories`` after the test, once the ``session`` is closed and the
app lifespan has exited (``client``, ``session``, ``app`` and
``worker_resources`` request it, so it is set up before and torn down after
them). The default badge catalogue (``DEFAULT_BADGES``, seeded by revision
0004) is re-inserted in the same transaction, so every test finds it.
``app``, ``client``, ``session`` and ``worker_resources`` are
function-scoped: no pooled engine outlives a test (the migration round-trip
test recreates every table mid-session).

Redis
-----
Keys under the test key prefix are deleted before and after every test that
uses ``app``/``client``/``worker_resources`` (``flush_redis``).

Object storage
--------------
An in-process moto S3 server (``moto_endpoint``), or the real S3 compatible
server named by ``CIRCUIF_TEST_S3_ENDPOINT_URL`` (e.g. the compose RustFS)::

    CIRCUIF_TEST_S3_ENDPOINT_URL=http://127.0.0.1:9000
    CIRCUIF_TEST_S3_ACCESS_KEY=circuif            # default
    CIRCUIF_TEST_S3_SECRET_KEY=circuif-dev-secret # default

API tests use one pair of uniquely named buckets per session
(``api_storage_settings``) on the real server if configured, else moto. The
storage suite (``infra/test_storage.py``) runs against both
(``s3_backend``). moto enforces no POST policy conditions, bucket policies or
copy conditions; tests depending on enforcement only run against the real
server.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from asgi_lifespan import LifespanManager
from botocore.exceptions import ClientError
from fastapi import FastAPI
from moto.server import ThreadedMotoServer
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, StorageSettings
from app.core.db import create_engine, db
from app.core.redis import redis_manager
from app.core.storage import Bucket, ObjectStorage, object_storage
from app.main import create_app
from app.model_registry import metadata
from app.modules.badges.catalogue import DEFAULT_BADGES
from app.modules.badges.models import Badge
from tests.integration.db.helpers import run_alembic

_REAL_S3_ENDPOINT = os.environ.get("CIRCUIF_TEST_S3_ENDPOINT_URL")
_REAL_S3_ACCESS_KEY = os.environ.get("CIRCUIF_TEST_S3_ACCESS_KEY", "circuif")
_REAL_S3_SECRET_KEY = os.environ.get("CIRCUIF_TEST_S3_SECRET_KEY", "circuif-dev-secret")
_LOOPBACK_ALIASES = {"127.0.0.1": "localhost", "localhost": "127.0.0.1"}

# Everything except the seeded lookup table; alembic_version is not in the
# metadata, and PostGIS' spatial_ref_sys is never touched.
TRUNCATED_TABLES = tuple(t.name for t in metadata.sorted_tables if t.name != "taxon_categories")


# --- Database -----------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
async def migrated_database(settings: Settings) -> None:
    database = make_url(settings.database.url).database or ""
    if not database.endswith("_test"):
        pytest.fail(f"refusing to rebuild {database!r}: the test database name must end in _test")
    await run_alembic(command.downgrade, "base")
    await run_alembic(command.upgrade, "head")


def default_badges_insert() -> sa.Insert:
    """``INSERT`` of the default badge catalogue, skipping codes that exist."""
    return (
        pg_insert(Badge)
        .values([badge.as_row() for badge in DEFAULT_BADGES])
        .on_conflict_do_nothing(index_elements=[Badge.code])
    )


async def truncate_application_tables(settings: Settings) -> None:
    """Empty every application table except ``taxon_categories``, then re-insert
    the default badge catalogue (reference data like the categories)."""
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    tables = ", ".join(f'"{name}"' for name in TRUNCATED_TABLES)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
            await connection.execute(sa.text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
            await connection.execute(default_badges_insert())
    finally:
        await engine.dispose()


@pytest.fixture
async def clean_database(settings: Settings) -> AsyncIterator[None]:
    """Truncate the application tables after the test (see the module docstring)."""
    yield
    await truncate_application_tables(settings)


@pytest.fixture
async def session(settings: Settings, clean_database: None) -> AsyncIterator[AsyncSession]:
    """A session that commits for real, on its own unpooled engine.

    For arranging data and asserting results; ``clean_database`` empties the
    tables afterwards.
    """
    engine = create_engine(settings.database, application_name="circuif-tests", null_pool=True)
    try:
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as active:
            yield active
    finally:
        await engine.dispose()


# --- Redis --------------------------------------------------------------------


async def delete_test_keys(settings: Settings) -> None:
    """Delete every key under the test key prefix (rate limits, caches, ...)."""
    client = Redis.from_url(settings.redis.url)
    try:
        keys = [key async for key in client.scan_iter(match=f"{settings.redis.key_prefix}:*")]
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()


@pytest.fixture
async def flush_redis(settings: Settings) -> AsyncIterator[None]:
    await delete_test_keys(settings)
    yield
    await delete_test_keys(settings)


# --- Object storage -------------------------------------------------------------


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


@dataclass(frozen=True, slots=True)
class S3Backend:
    """An S3 API the tests run against."""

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


def _real_s3_backend() -> S3Backend:
    assert _REAL_S3_ENDPOINT is not None
    return S3Backend(
        "s3", _REAL_S3_ENDPOINT, _REAL_S3_ACCESS_KEY, _REAL_S3_SECRET_KEY, enforces_policies=True
    )


@pytest.fixture(scope="session", params=["moto", "s3"] if _REAL_S3_ENDPOINT else ["moto"])
def s3_backend(request: pytest.FixtureRequest) -> S3Backend:
    """moto, plus the real server named by ``CIRCUIF_TEST_S3_ENDPOINT_URL`` if set."""
    if request.param == "moto":
        backend: S3Backend = request.getfixturevalue("moto_backend")
        return backend
    return _real_s3_backend()


@pytest.fixture(scope="session")
def api_s3_backend(request: pytest.FixtureRequest) -> S3Backend:
    """The real S3 server if ``CIRCUIF_TEST_S3_ENDPOINT_URL`` is set, else moto."""
    if _REAL_S3_ENDPOINT:
        return _real_s3_backend()
    backend: S3Backend = request.getfixturevalue("moto_backend")
    return backend


async def drop_buckets(storage: ObjectStorage) -> None:
    """Delete both buckets of ``storage`` with everything in them."""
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


@pytest.fixture(scope="session")
async def api_storage_settings(api_s3_backend: S3Backend) -> AsyncIterator[StorageSettings]:
    """Storage settings with buckets created (policies applied) for this session.

    The upload size limit is the production default, not the small limit of
    the storage suite.
    """
    storage_settings = api_s3_backend.settings(max_upload_bytes=StorageSettings().max_upload_bytes)
    storage = ObjectStorage()
    await storage.init(storage_settings)
    try:
        await storage.ensure_buckets()
        yield storage_settings
        await drop_buckets(storage)
    finally:
        await storage.close()


# --- Application ----------------------------------------------------------------


@pytest.fixture
def api_settings(settings: Settings, api_storage_settings: StorageSettings) -> Settings:
    """Test settings with the session's buckets; relay kicks are off.

    A test that needs kicks enables them:
    ``api_settings.model_copy(update={"outbox": api_settings.outbox.model_copy(
    update={"kick_on_commit": True})})``.
    """
    return settings.model_copy(
        update={
            "storage": api_storage_settings,
            "outbox": settings.outbox.model_copy(update={"kick_on_commit": False}),
        }
    )


@pytest.fixture
async def app(
    api_settings: Settings, clean_database: None, flush_redis: None
) -> AsyncIterator[FastAPI]:
    """The application with its lifespan running (process-wide db/redis/storage)."""
    application = create_app(api_settings)
    async with LifespanManager(application):
        yield application


@pytest.fixture
async def client(app: FastAPI, clean_database: None) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


@pytest.fixture
async def worker_resources(
    api_settings: Settings, clean_database: None, flush_redis: None
) -> AsyncIterator[Settings]:
    """Initialise the process-wide ``db``, ``redis_manager`` and ``object_storage``
    in the test's event loop, like the worker runtime does, for calling task
    handlers directly (``await handler(envelope=...)``). Yields the settings.

    Holders that the ``app`` fixture already initialised are left to it.
    """
    owned: list[Callable[[], Awaitable[None]]] = []
    if not db.is_initialized:
        db.init(api_settings.database, application_name="circuif-tests", null_pool=True)
        owned.append(db.dispose)
    if not redis_manager.is_initialized:
        redis_manager.init(api_settings.redis)
        owned.append(redis_manager.close)
    if not object_storage.is_initialized:
        await object_storage.init(api_settings.storage)
        owned.append(object_storage.close)
    try:
        yield api_settings
    finally:
        for close in reversed(owned):
            await close()


class UploadToPresigned(Protocol):
    async def __call__(
        self,
        upload: Mapping[str, Any] | Any,
        data: bytes,
        content_type: str,
        *,
        expect_success: bool = True,
    ) -> httpx.Response: ...


@pytest.fixture
def upload_to_presigned() -> UploadToPresigned:
    """POST ``data`` to a presigned upload form like a mobile client would.

    ``upload`` is the API's ``upload`` object (``{"url", "fields", ...}``) or a
    :class:`app.core.storage.PresignedUpload`. The file part comes last, as S3
    requires. Asserts a 2xx answer unless ``expect_success=False``.
    """

    async def upload_form(
        upload: Mapping[str, Any] | Any,
        data: bytes,
        content_type: str,
        *,
        expect_success: bool = True,
    ) -> httpx.Response:
        if isinstance(upload, Mapping):
            url, fields = str(upload["url"]), dict(upload["fields"])
        else:
            url, fields = str(upload.url), dict(upload.fields)
        # trust_env=False: never route test uploads through a proxy.
        async with httpx.AsyncClient(trust_env=False, timeout=30) as http:
            response = await http.post(
                url, data=fields, files={"file": ("upload", data, content_type)}
            )
        if expect_success:
            assert response.is_success, (response.status_code, response.text)
        return response

    return upload_form
