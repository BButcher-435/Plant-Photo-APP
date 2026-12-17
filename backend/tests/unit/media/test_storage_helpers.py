"""Guards of ``ObjectStorage.get_object_bytes`` and ``copy_object`` against a fake S3 client.

The real-server behaviour is covered by
``tests/integration/media/test_storage_helpers.py``; these tests pin what a
real server cannot easily produce (a lying or missing ``Content-Length``).
"""

from __future__ import annotations

from types import TracebackType
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.core.config import StorageSettings
from app.core.storage import (
    Bucket,
    ObjectNotFoundError,
    ObjectStorage,
    ObjectTooLargeError,
)


class _Stream:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.requested: list[int | None] = []
        self.closed = False

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.closed = True

    async def read(self, amount: int | None = None) -> bytes:
        self.requested.append(amount)
        size = len(self._data) if amount is None else amount
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk


class _FakeClient:
    def __init__(self, data: bytes = b"", *, declared: int | None = None) -> None:
        self.stream = _Stream(data)
        self.declared = declared
        self.copies: list[dict[str, Any]] = []
        self.error: ClientError | None = None

    async def get_object(self, **params: Any) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        response: dict[str, Any] = {"Body": self.stream}
        if self.declared is not None:
            response["ContentLength"] = self.declared
        return response

    async def copy_object(self, **params: Any) -> None:
        if self.error is not None:
            raise self.error
        self.copies.append(params)


def _storage(client: _FakeClient) -> ObjectStorage:
    storage = ObjectStorage()
    storage._client = client
    storage._settings = StorageSettings(originals_bucket="orig", public_bucket="pub")
    return storage


def _missing(code: str = "NoSuchKey", status: int = 404) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject"
    )


async def test_reads_an_object_within_the_limit() -> None:
    client = _FakeClient(b"x" * 10, declared=10)

    assert await _storage(client).get_object_bytes(
        Bucket.ORIGINALS, "ingested/a", max_bytes=10
    ) == (b"x" * 10)
    assert client.stream.closed


async def test_declared_length_over_the_limit_is_refused_before_reading() -> None:
    client = _FakeClient(b"x" * 11, declared=11)

    with pytest.raises(ObjectTooLargeError):
        await _storage(client).get_object_bytes(Bucket.ORIGINALS, "ingested/a", max_bytes=10)
    assert client.stream.requested == []
    assert client.stream.closed


@pytest.mark.parametrize("declared", [None, 5])
async def test_body_longer_than_declared_is_cut_off(declared: int | None) -> None:
    client = _FakeClient(b"x" * 5000, declared=declared)

    with pytest.raises(ObjectTooLargeError):
        await _storage(client).get_object_bytes(Bucket.ORIGINALS, "ingested/a", max_bytes=100)
    # Never asked for more than one byte past the limit.
    assert sum(amount or 0 for amount in client.stream.requested) <= 101


async def test_missing_object_raises_not_found() -> None:
    client = _FakeClient()
    client.error = _missing()

    with pytest.raises(ObjectNotFoundError):
        await _storage(client).get_object_bytes(Bucket.ORIGINALS, "ingested/a", max_bytes=10)


async def test_other_client_errors_propagate() -> None:
    client = _FakeClient()
    client.error = _missing("AccessDenied", 403)

    with pytest.raises(ClientError):
        await _storage(client).get_object_bytes(Bucket.ORIGINALS, "ingested/a", max_bytes=10)


async def test_upload_keys_are_never_read() -> None:
    with pytest.raises(ValueError, match="never read"):
        await _storage(_FakeClient()).get_object_bytes(
            Bucket.ORIGINALS, "uploads/observation/a.jpg", max_bytes=10
        )
    with pytest.raises(ValueError, match="max_bytes"):
        await _storage(_FakeClient()).get_object_bytes(Bucket.ORIGINALS, "ingested/a", max_bytes=0)


async def test_copy_replaces_metadata_and_keeps_the_key() -> None:
    client = _FakeClient()

    await _storage(client).copy_object(
        Bucket.ORIGINALS,
        "derived/observation/x/thumb_256.webp",
        Bucket.PUBLIC,
        content_type="image/webp",
        cache_control="public, max-age=3600",
    )

    assert client.copies == [
        {
            "Bucket": "pub",
            "Key": "derived/observation/x/thumb_256.webp",
            "CopySource": {"Bucket": "orig", "Key": "derived/observation/x/thumb_256.webp"},
            "MetadataDirective": "REPLACE",
            "ContentType": "image/webp",
            "CacheControl": "public, max-age=3600",
        }
    ]


@pytest.mark.parametrize(
    "key", ["ingested/observation/a.jpg", "uploads/observation/a.jpg", "badge/a.webp"]
)
async def test_only_derivatives_are_copied(key: str) -> None:
    client = _FakeClient()

    with pytest.raises(ValueError, match="derived/"):
        await _storage(client).copy_object(
            Bucket.ORIGINALS, key, Bucket.PUBLIC, content_type="image/jpeg"
        )
    assert client.copies == []


async def test_copy_needs_two_different_buckets_and_reports_missing_sources() -> None:
    client = _FakeClient()
    storage = _storage(client)
    with pytest.raises(ValueError, match="equal"):
        await storage.copy_object(
            Bucket.PUBLIC, "derived/a.webp", Bucket.PUBLIC, content_type="image/webp"
        )

    client.error = _missing()
    with pytest.raises(ObjectNotFoundError):
        await storage.copy_object(
            Bucket.ORIGINALS, "derived/a.webp", Bucket.PUBLIC, content_type="image/webp"
        )
