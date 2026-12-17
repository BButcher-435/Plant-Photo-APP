"""``get_object_bytes`` and ``copy_object`` against moto and, if configured, a real S3 server."""

from __future__ import annotations

import pytest

from app.core.storage import (
    Bucket,
    ObjectNotFoundError,
    ObjectStorage,
    ObjectTooLargeError,
)

_KEY = "derived/observation/2026/04/owner/media/thumb_256.webp"


async def test_get_object_bytes_reads_the_whole_object(storage: ObjectStorage) -> None:
    body = bytes(range(256)) * 40
    await storage.put_object(Bucket.ORIGINALS, "ingested/a/b.jpg", body, content_type="image/jpeg")

    assert (
        await storage.get_object_bytes(Bucket.ORIGINALS, "ingested/a/b.jpg", max_bytes=len(body))
        == body
    )


async def test_get_object_bytes_refuses_objects_over_the_limit(storage: ObjectStorage) -> None:
    await storage.put_object(
        Bucket.ORIGINALS, "ingested/a/b.jpg", b"x" * 101, content_type="image/jpeg"
    )

    with pytest.raises(ObjectTooLargeError):
        await storage.get_object_bytes(Bucket.ORIGINALS, "ingested/a/b.jpg", max_bytes=100)


async def test_get_object_bytes_of_a_missing_object(storage: ObjectStorage) -> None:
    with pytest.raises(ObjectNotFoundError):
        await storage.get_object_bytes(Bucket.ORIGINALS, "ingested/missing.jpg", max_bytes=100)


async def test_copy_object_sets_type_and_cache_control(storage: ObjectStorage) -> None:
    await storage.put_object(
        Bucket.ORIGINALS,
        _KEY,
        b"webp",
        content_type="image/webp",
        cache_control="private, no-store",
    )

    await storage.copy_object(
        Bucket.ORIGINALS,
        _KEY,
        Bucket.PUBLIC,
        content_type="image/webp",
        cache_control="public, max-age=3600",
    )

    head = await storage.client.head_object(Bucket=storage.bucket_name(Bucket.PUBLIC), Key=_KEY)
    assert head["ContentType"] == "image/webp"
    assert head["CacheControl"] == "public, max-age=3600"
    assert await storage.get_object_bytes(Bucket.PUBLIC, _KEY, max_bytes=10) == b"webp"
    # A copy, not a move: the source stays until the caller deletes it.
    assert await storage.head_object(Bucket.ORIGINALS, _KEY) is not None


async def test_copy_object_of_a_missing_source(storage: ObjectStorage) -> None:
    with pytest.raises(ObjectNotFoundError):
        await storage.copy_object(Bucket.ORIGINALS, _KEY, Bucket.PUBLIC, content_type="image/webp")


async def test_originals_can_never_be_copied_to_the_public_bucket(storage: ObjectStorage) -> None:
    await storage.put_object(Bucket.ORIGINALS, "ingested/a/b.jpg", b"x", content_type="image/jpeg")

    with pytest.raises(ValueError, match="derived/"):
        await storage.copy_object(
            Bucket.ORIGINALS, "ingested/a/b.jpg", Bucket.PUBLIC, content_type="image/jpeg"
        )
    assert await storage.head_object(Bucket.PUBLIC, "ingested/a/b.jpg") is None
