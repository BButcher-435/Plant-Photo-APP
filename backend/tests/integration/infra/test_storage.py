"""Object storage against S3 APIs: moto always, a real server when configured.

moto validates presigned POST signatures but enforces neither POST policy
conditions (size range, exact Content-Type), bucket policies nor
``x-amz-copy-source-if-match``. Against moto those guarantees are asserted on
the signed policy document and the stored bucket policy; the ``real_s3`` tests
check that a real server enforces them.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from app.core.config import StorageSettings
from app.core.storage import (
    UPLOAD_EXPIRY_DAYS,
    Bucket,
    InvalidUploadError,
    ObjectDeletionError,
    ObjectInfo,
    ObjectStorage,
    PresignedUpload,
    UnsupportedContentTypeError,
    UploadChangedError,
    UploadNotFoundError,
    build_derivative_key,
    build_upload_key,
    ingested_key,
    originals_lifecycle,
    public_read_policy,
)
from tests.integration.conftest import S3Backend

pytestmark = pytest.mark.integration

_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"
_OTHER_JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 90 + b"\xff\xd9"


@pytest.fixture
def storage_settings(s3_backend: S3Backend) -> StorageSettings:
    """Run every test of this module once per configured S3 backend."""
    return s3_backend.settings()


@pytest.fixture
def real_s3(s3_backend: S3Backend) -> S3Backend:
    if not s3_backend.enforces_policies:
        pytest.skip(f"{s3_backend.name} enforces no POST/bucket policies or copy conditions")
    return s3_backend


def _upload_key(content_type: str = "image/jpeg") -> str:
    return build_upload_key(
        purpose="observation",
        media_id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        content_type=content_type,
    )


async def _bucket_exists(storage: ObjectStorage, name: str) -> bool:
    try:
        await storage.client.head_bucket(Bucket=name)
    except ClientError:
        return False
    return True


async def _post_form(
    upload: PresignedUpload,
    body: bytes,
    *,
    content_type: str | None = None,
    fields: Mapping[str, str] | None = None,
) -> httpx.Response:
    async with httpx.AsyncClient() as http:
        return await http.post(
            upload.url,
            data=dict(fields if fields is not None else upload.fields),
            files={"file": ("photo.jpg", body, content_type or upload.content_type)},
        )


async def _uploaded(storage: ObjectStorage, body: bytes = _JPEG) -> PresignedUpload:
    upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")
    response = await _post_form(upload, body)
    assert response.status_code == 204, response.text
    return upload


# --- buckets --------------------------------------------------------------------


async def test_ensure_buckets_creates_both_buckets(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    assert not await _bucket_exists(storage, storage_settings.originals_bucket)

    await storage.ensure_buckets()

    assert await _bucket_exists(storage, storage_settings.originals_bucket)
    assert await _bucket_exists(storage, storage_settings.public_bucket)


async def test_ensure_buckets_is_idempotent(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    await storage.put_object(Bucket.PUBLIC, "keep/me.png", b"png", content_type="image/png")

    await storage.ensure_buckets()

    assert await storage.head_object(Bucket.PUBLIC, "keep/me.png") is not None


async def test_only_public_bucket_has_a_policy(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    await storage.ensure_buckets()

    policy = await storage.client.get_bucket_policy(Bucket=storage_settings.public_bucket)
    assert json.loads(policy["Policy"]) == public_read_policy(storage_settings.public_bucket)

    with pytest.raises(ClientError) as exc_info:
        await storage.client.get_bucket_policy(Bucket=storage_settings.originals_bucket)
    assert exc_info.value.response["Error"]["Code"] == "NoSuchBucketPolicy"


async def test_ensure_buckets_removes_a_policy_from_originals(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    originals = storage_settings.originals_bucket
    await storage.ensure_buckets()
    # E.g. someone ran "mc anonymous set download" on the wrong bucket.
    await storage.client.put_bucket_policy(
        Bucket=originals, Policy=json.dumps(public_read_policy(originals))
    )

    await storage.ensure_buckets()

    with pytest.raises(ClientError) as exc_info:
        await storage.client.get_bucket_policy(Bucket=originals)
    assert exc_info.value.response["Error"]["Code"] == "NoSuchBucketPolicy"


async def test_unconfirmed_uploads_expire(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    await storage.ensure_buckets()
    await storage.ensure_buckets()

    lifecycle = await storage.client.get_bucket_lifecycle_configuration(
        Bucket=storage_settings.originals_bucket
    )

    (rule,) = lifecycle["Rules"]
    (expected,) = originals_lifecycle()["Rules"]
    assert rule["ID"] == expected["ID"]
    assert rule["Status"] == "Enabled"
    assert rule["Filter"] == {"Prefix": "uploads/"}
    assert rule["Expiration"] == {"Days": UPLOAD_EXPIRY_DAYS}


async def test_anonymous_reads_only_reach_the_public_bucket(
    real_s3: S3Backend, storage: ObjectStorage
) -> None:
    await storage.ensure_buckets()
    await storage.put_object(Bucket.PUBLIC, "derived/a.webp", b"pub", content_type="image/webp")
    await storage.put_object(Bucket.ORIGINALS, "ingested/a.jpg", _JPEG, content_type="image/jpeg")
    endpoint = real_s3.endpoint_url.rstrip("/")

    async with httpx.AsyncClient() as http:
        public = await http.get(f"{endpoint}/{storage.bucket_name(Bucket.PUBLIC)}/derived/a.webp")
        original = await http.get(
            f"{endpoint}/{storage.bucket_name(Bucket.ORIGINALS)}/ingested/a.jpg"
        )
        listing = await http.get(f"{endpoint}/{storage.bucket_name(Bucket.PUBLIC)}")

    assert public.status_code == 200
    assert public.content == b"pub"
    assert original.status_code == 403
    assert listing.status_code == 403


# --- presigned uploads ----------------------------------------------------------


async def test_presigned_post_policy_pins_key_type_and_size(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    await storage.ensure_buckets()
    key = _upload_key()

    upload = await storage.create_presigned_upload(key=key, content_type="image/jpeg")

    policy = json.loads(base64.b64decode(upload.fields["policy"]))
    conditions = policy["conditions"]
    assert ["content-length-range", 1, storage_settings.max_upload_bytes] in conditions
    assert {"Content-Type": "image/jpeg"} in conditions
    assert {"bucket": storage_settings.originals_bucket} in conditions
    assert {"key": key} in conditions
    assert upload.fields["Content-Type"] == "image/jpeg"
    assert upload.fields["key"] == key
    assert upload.max_bytes == storage_settings.max_upload_bytes


async def test_presigned_urls_use_the_client_endpoint(
    storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    if storage_settings.presign_endpoint_url is None:
        pytest.skip(f"no second host name reaches {storage_settings.endpoint_url}")
    client_host = urlsplit(storage_settings.presign_endpoint_url).netloc
    assert client_host != urlsplit(str(storage_settings.endpoint_url)).netloc
    await storage.ensure_buckets()

    upload = await _uploaded(storage)
    info = await storage.promote_upload(upload.key)
    url = await storage.presigned_download_url(Bucket.ORIGINALS, info.key)

    assert urlsplit(upload.url).netloc == client_host
    assert urlsplit(url).netloc == client_host
    async with httpx.AsyncClient() as http:
        download = await http.get(url)
    assert download.status_code == 200
    assert download.content == _JPEG


async def test_upload_promote_and_download(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    upload = await _uploaded(storage)

    info = await storage.promote_upload(upload.key)

    assert info.key == ingested_key(upload.key)
    assert info.size == len(_JPEG)
    assert info.content_type == "image/jpeg"
    assert info.etag
    # The client-writable key is gone; only the server-only copy remains.
    assert await storage.head_object(Bucket.ORIGINALS, upload.key) is None
    async with httpx.AsyncClient() as http:
        download = await http.get(await storage.presigned_download_url(Bucket.ORIGINALS, info.key))
    assert download.status_code == 200
    assert download.content == _JPEG


async def test_replaying_the_form_cannot_touch_the_ingested_copy(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    upload = await _uploaded(storage)
    promoted = await storage.promote_upload(upload.key)

    # The form is still valid: the replay lands on the upload key only.
    replay = await _post_form(upload, _OTHER_JPEG)
    assert replay.status_code == 204, replay.text

    after = await storage.head_object(Bucket.ORIGINALS, promoted.key)
    assert after is not None
    assert after.etag == promoted.etag
    assert after.size == len(_JPEG)


async def test_upload_overwritten_during_promotion_is_rejected(
    real_s3: S3Backend, storage: ObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    await storage.ensure_buckets()
    upload = await _uploaded(storage)
    original_head = storage.head_object

    async def head_then_overwrite(bucket: Bucket, key: str) -> ObjectInfo | None:
        info = await original_head(bucket, key)
        if key == upload.key:
            # A replayed form lands between the metadata check and the copy.
            response = await _post_form(upload, _OTHER_JPEG)
            assert response.status_code == 204, response.text
        return info

    monkeypatch.setattr(storage, "head_object", head_then_overwrite)

    with pytest.raises(UploadChangedError):
        await storage.promote_upload(upload.key)

    monkeypatch.undo()
    assert await storage.head_object(Bucket.ORIGINALS, ingested_key(upload.key)) is None


async def test_promoting_a_missing_upload_fails(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()

    with pytest.raises(UploadNotFoundError):
        await storage.promote_upload(_upload_key())


async def test_promotion_rechecks_type_and_size(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    wrong_type = _upload_key()
    await storage.put_object(Bucket.ORIGINALS, wrong_type, _JPEG, content_type="text/html")
    too_large = _upload_key()
    oversized = b"\xff" * (storage.settings.max_upload_bytes + 1)
    await storage.put_object(Bucket.ORIGINALS, too_large, oversized, content_type="image/jpeg")

    with pytest.raises(InvalidUploadError, match="content type"):
        await storage.promote_upload(wrong_type)
    with pytest.raises(InvalidUploadError, match="size"):
        await storage.promote_upload(too_large)


async def test_server_enforces_the_upload_size_limit(
    real_s3: S3Backend, storage: ObjectStorage
) -> None:
    await storage.ensure_buckets()
    upload = await storage.create_presigned_upload(
        key=_upload_key(), content_type="image/jpeg", max_bytes=64
    )

    response = await _post_form(upload, b"\xff" * 65)

    assert response.status_code == 400
    assert "EntityTooLarge" in response.text
    assert await storage.head_object(Bucket.ORIGINALS, upload.key) is None


async def test_server_enforces_the_content_type(real_s3: S3Backend, storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")
    tampered = {**upload.fields, "Content-Type": "text/html"}

    response = await _post_form(upload, _JPEG, fields=tampered, content_type="text/html")

    assert response.status_code in {400, 403}, response.text
    assert await storage.head_object(Bucket.ORIGINALS, upload.key) is None


async def test_server_enforces_the_key(real_s3: S3Backend, storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")
    target = ingested_key(upload.key)

    response = await _post_form(upload, _JPEG, fields={**upload.fields, "key": target})

    assert response.status_code in {400, 403}, response.text
    assert await storage.head_object(Bucket.ORIGINALS, target) is None


async def test_presigned_upload_rejects_out_of_policy_requests(storage: ObjectStorage) -> None:
    with pytest.raises(UnsupportedContentTypeError):
        await storage.create_presigned_upload(key=_upload_key(), content_type="image/gif")
    with pytest.raises(ValueError, match="max_bytes"):
        await storage.create_presigned_upload(
            key=_upload_key(), content_type="image/jpeg", max_bytes=10**9
        )


# --- derivatives ----------------------------------------------------------------


async def test_private_derivatives_are_served_by_presigned_get(
    storage: ObjectStorage, s3_backend: S3Backend
) -> None:
    await storage.ensure_buckets()
    key = build_derivative_key(
        purpose="message", media_id=uuid.uuid4(), variant="display", content_type="image/webp"
    )
    await storage.put_object(Bucket.ORIGINALS, key, b"dm-image", content_type="image/webp")

    async with httpx.AsyncClient() as http:
        signed = await http.get(
            await storage.presigned_download_url(Bucket.ORIGINALS, key, ttl_seconds=60)
        )
        anonymous = await http.get(
            f"{s3_backend.endpoint_url.rstrip('/')}/{storage.bucket_name(Bucket.ORIGINALS)}/{key}"
        )

    assert signed.status_code == 200
    assert signed.content == b"dm-image"
    if s3_backend.enforces_policies:
        assert anonymous.status_code == 403


async def test_public_objects_are_served_from_public_url(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    key = build_derivative_key(
        purpose="species_reference",
        media_id=uuid.uuid4(),
        variant="thumb",
        content_type="image/webp",
    )

    await storage.put_object(
        Bucket.PUBLIC,
        key,
        b"webp-bytes",
        content_type="image/webp",
        cache_control="public, max-age=31536000, immutable",
    )

    async with httpx.AsyncClient() as http:
        response = await http.get(storage.public_url(key))
    assert response.status_code == 200
    assert response.content == b"webp-bytes"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


# --- object operations ----------------------------------------------------------


async def test_head_and_delete_object(storage: ObjectStorage) -> None:
    await storage.ensure_buckets()
    await storage.put_object(Bucket.ORIGINALS, "a/b.png", b"png", content_type="image/png")

    assert await storage.head_object(Bucket.ORIGINALS, "missing.png") is None
    await storage.delete_object(Bucket.ORIGINALS, "a/b.png")
    await storage.delete_object(Bucket.ORIGINALS, "a/b.png")

    assert await storage.head_object(Bucket.ORIGINALS, "a/b.png") is None


async def test_delete_objects_removes_a_batch_with_one_request(
    storage: ObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    await storage.ensure_buckets()
    keys = [f"derived/post/2026/01/{uuid.uuid4()}/thumb_256.webp" for _ in range(3)]
    for key in keys:
        await storage.put_object(Bucket.ORIGINALS, key, b"webp", content_type="image/webp")
    calls: list[str] = []
    batch = storage.client.delete_objects
    single = storage.client.delete_object

    async def count_batch(**kwargs: Any) -> Any:
        calls.append("batch")
        return await batch(**kwargs)

    async def count_single(**kwargs: Any) -> Any:
        calls.append("single")
        return await single(**kwargs)

    monkeypatch.setattr(storage.client, "delete_objects", count_batch)
    monkeypatch.setattr(storage.client, "delete_object", count_single)

    # A missing key is no error, like a single delete of a missing object.
    await storage.delete_objects(Bucket.ORIGINALS, [*keys, "derived/post/missing.webp"])
    await storage.delete_objects(Bucket.ORIGINALS, [keys[0]])
    await storage.delete_objects(Bucket.ORIGINALS, [])

    assert calls == ["batch", "single"]
    for key in keys:
        assert await storage.head_object(Bucket.ORIGINALS, key) is None


async def test_delete_objects_reports_refusals_without_the_keys(
    storage: ObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = [f"ingested/post/2026/01/{uuid.uuid4()}/{uuid.uuid4()}.jpg" for _ in range(2)]

    async def refuse(**kwargs: Any) -> dict[str, Any]:
        return {"Errors": [{"Key": keys[1], "Code": "AccessDenied", "Message": "denied"}]}

    monkeypatch.setattr(storage.client, "delete_objects", refuse)
    with pytest.raises(ObjectDeletionError) as raised:
        await storage.delete_objects(Bucket.ORIGINALS, keys)
    assert "AccessDenied" in str(raised.value)
    assert "1 of 2" in str(raised.value)
    assert all(key not in str(raised.value) for key in keys)
    assert "ingested/" not in str(raised.value)


async def test_ping_requires_both_buckets(storage: ObjectStorage) -> None:
    with pytest.raises(ClientError):
        await storage.ping()

    await storage.ensure_buckets()

    await storage.ping()


async def test_ping_fails_fast_when_storage_is_down(storage_settings: StorageSettings) -> None:
    storage = ObjectStorage()
    await storage.init(storage_settings.model_copy(update={"endpoint_url": "http://127.0.0.1:1"}))
    started = time.perf_counter()
    try:
        with pytest.raises(EndpointConnectionError):
            await storage.ping()
    finally:
        await storage.close()

    # The main client's retries with backoff took 3-5 s here; the probe
    # client makes a single attempt.
    assert time.perf_counter() - started < 1.0


async def test_init_is_idempotent_and_close_resets(
    storage_settings: StorageSettings,
) -> None:
    storage = ObjectStorage()
    await storage.init(storage_settings)
    client = storage.client
    await storage.init(storage_settings)

    assert storage.client is client
    await storage.close()
    assert not storage.is_initialized
