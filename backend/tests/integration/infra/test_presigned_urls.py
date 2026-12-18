"""Presigned GET URLs computed locally equal botocore's, byte for byte.

:class:`app.core.storage.QueryPresigner` replaces botocore's per-call
``generate_presigned_url("get_object")`` on the hot paths (a page of post
photos signs dozens of URLs; botocore's request machinery costs about a
millisecond per URL). These tests freeze botocore's clock and compare both
results for the configured endpoint and for path-style and virtual-host
addressing, keys with characters that need encoding, several lifetimes and
a midnight boundary; and they fetch an object through a locally signed URL
from every configured backend (the real S3 server checks the signature).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime

import httpx
import pytest
from botocore import auth as botocore_auth

from app.core.config import StorageSettings
from app.core.storage import (
    Bucket,
    ObjectStorage,
    PresignLayout,
    QueryPresigner,
    build_derivative_key,
)
from tests.integration.conftest import S3Backend

MOMENTS = (
    datetime(2026, 12, 17, 9, 30, 5, tzinfo=UTC),
    datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC),
    datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC),
)
KEYS = (
    "derived/post/2026/12/01a283d4-0d47-7b46-a2a8-01a27359254e/display_1280.webp",
    "derived/message/2026/12/a b+c~d/thumb_256.webp",
    "derived/avatar/2026/12/ğüşıöç/thumb_256.webp",
)


async def _storage(settings: StorageSettings) -> AsyncIterator[ObjectStorage]:
    store = ObjectStorage()
    await store.init(settings)
    try:
        yield store
    finally:
        await store.close()


@pytest.fixture(params=["path", "virtual"])
async def storage(
    request: pytest.FixtureRequest, s3_backend: S3Backend
) -> AsyncIterator[ObjectStorage]:
    """Signing only (virtual-host URLs of a local endpoint resolve nowhere)."""
    async for store in _storage(s3_backend.settings(addressing_style=request.param)):
        yield store


@pytest.fixture
async def path_storage(s3_backend: S3Backend) -> AsyncIterator[ObjectStorage]:
    async for store in _storage(s3_backend.settings()):
        yield store


@pytest.fixture
def frozen_botocore(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    """botocore's signing clock, set by appending to the yielded list."""
    moments: list[datetime] = []
    monkeypatch.setattr(
        botocore_auth,
        "get_current_datetime",
        lambda remove_tzinfo=True: moments[-1].replace(tzinfo=None),
    )
    yield moments


async def test_local_urls_equal_botocore_urls(
    storage: ObjectStorage, frozen_botocore: list[datetime]
) -> None:
    settings = storage.settings
    presigner = QueryPresigner(
        access_key=settings.access_key.get_secret_value(),
        secret_key=settings.secret_key.get_secret_value(),
        region=settings.region,
    )
    signer = storage._signer  # the presign client (white box: the reference result)
    name = storage.bucket_name(Bucket.ORIGINALS)
    frozen_botocore.append(MOMENTS[0])
    probe = await signer.generate_presigned_url(
        "get_object", Params={"Bucket": name, "Key": "probe"}, ExpiresIn=60
    )
    layout = PresignLayout.from_url(str(probe), "probe")
    for moment in MOMENTS:
        frozen_botocore.append(moment)
        for key in KEYS:
            for ttl in (1, 60, 900):
                expected = await signer.generate_presigned_url(
                    "get_object", Params={"Bucket": name, "Key": key}, ExpiresIn=ttl
                )
                assert presigner.url(layout, key, expires_in=ttl, now=moment) == expected


def test_the_signed_host_drops_only_default_ports() -> None:
    assert PresignLayout("http", "localhost:9000", "/b/").host == "localhost:9000"
    assert PresignLayout("http", "localhost:80", "/b/").host == "localhost"
    assert PresignLayout("https", "s3.example.org:443", "/").host == "s3.example.org"
    assert PresignLayout("https", "s3.example.org:8443", "/").host == "s3.example.org:8443"
    with pytest.raises(ValueError, match="layout"):
        PresignLayout.from_url("http://localhost/b/other?x=1", "probe")


async def test_a_locally_signed_url_downloads_the_object(path_storage: ObjectStorage) -> None:
    storage = path_storage
    await storage.ensure_buckets()
    key = build_derivative_key(
        purpose="post", media_id=uuid.uuid4(), variant="display_1280", content_type="image/webp"
    )
    await storage.put_object(Bucket.ORIGINALS, key, b"post-photo", content_type="image/webp")
    url = await storage.presigned_download_url(Bucket.ORIGINALS, key, ttl_seconds=60)
    async with httpx.AsyncClient(trust_env=False) as http:
        response = await http.get(url)
    assert response.status_code == 200, response.text
    assert response.content == b"post-photo"
