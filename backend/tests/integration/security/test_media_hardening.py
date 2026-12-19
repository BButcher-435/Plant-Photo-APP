"""Upload and image hardening: presigned forms, hostile files, derivatives and originals.

The form ``POST /media/uploads`` hands out is pinned to one bucket, one key under
``uploads/<purpose>/<yyyy>/<mm>/<owner_id>/``, one content type, a size range and
a short expiry, and a real S3 server refuses anything outside it. An original is
decoded only as its declared format and re-encoded: nothing of the uploaded bytes
but the picture reaches a derivative (no EXIF, XMP, ICC profile, comment or
trailing payload), and no original is ever readable anonymously.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import struct
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pillow_heif
import pytest
from PIL import Image, ImageCms
from PIL.PngImagePlugin import PngInfo
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.storage import Bucket, KeySpace, build_upload_key, ingested_key, object_storage
from app.modules.auth.models import User
from app.modules.media import service
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import (
    TOO_MANY_PIXELS,
    UNSUPPORTED_FORMAT,
    ImageRejected,
    process_media,
)
from tests.factories.auth import auth_headers, create_user
from tests.factories.media import create_uploaded_media, image_bytes, photo_exif, synthetic_picture
from tests.integration.conftest import S3Backend, UploadToPresigned

UPLOADS = "/api/v1/media/uploads"
_POINT = (38.6123, 27.4321, 512.5)
# Bytes of the uploaded file that must never reach a derivative.
_PAYLOAD = b"<html><script>alert('polyglot')</script></html>PK\x03\x04polyglot.zip"
_XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
    b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description '
    b'xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="38,36.738N" '
    b'exif:GPSLongitude="27,25.926E"/></rdf:RDF></x:xmpmeta>'
)
_LEAKS = (
    b"polyglot",
    b"<script",
    b"PK\x03\x04",
    b"xmpmeta",
    b"GPSLatitude",
    b"38,36.738N",
    b"Exif",
    b"acsp",
    b"SN-0042-SECRET",
    b"Field Camera",
    b"Circuif",
)
_PURPOSES = (
    (MediaPurpose.OBSERVATION, ContentVisibility.PUBLIC),
    (MediaPurpose.OBSERVATION, ContentVisibility.PRIVATE),
    (MediaPurpose.POST, ContentVisibility.PRIVATE),
    (MediaPurpose.MESSAGE, ContentVisibility.PRIVATE),
    (MediaPurpose.AVATAR, ContentVisibility.PUBLIC),
)


@pytest.fixture
async def user(session: AsyncSession) -> User:
    return await create_user(session)


def _policy(fields: dict[str, str]) -> dict[str, Any]:
    policy: dict[str, Any] = json.loads(base64.b64decode(fields["policy"]))
    return policy


def _endpoint(settings: Settings) -> str:
    endpoint = settings.storage.endpoint_url
    assert endpoint is not None
    return endpoint.rstrip("/")


async def _request_upload(
    client: httpx.AsyncClient,
    settings: Settings,
    owner: User,
    *,
    purpose: str = "observation",
    byte_size: int = 2000,
) -> dict[str, Any]:
    response = await client.post(
        UPLOADS,
        json={"purpose": purpose, "content_type": "image/jpeg", "byte_size": byte_size},
        headers=auth_headers(settings, owner),
    )
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body: dict[str, Any] = response.json()
    return body


def _require_policies(backend: S3Backend) -> None:
    if not backend.enforces_policies:
        pytest.skip(f"{backend.name} enforces no POST policy conditions or bucket policies")


# --- Presigned forms ------------------------------------------------------------------------


@pytest.mark.parametrize("purpose", ["observation", "post", "message", "avatar"])
async def test_the_form_is_bound_to_owner_purpose_type_size_and_expiry(
    client: httpx.AsyncClient, api_settings: Settings, user: User, purpose: str
) -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    body = await _request_upload(client, api_settings, user, purpose=purpose)

    fields: dict[str, str] = body["upload"]["fields"]
    key = fields["key"]
    pattern = rf"uploads/{purpose}/[0-9]{{4}}/[0-9]{{2}}/{user.id}/{body['media_id']}\.jpg"
    assert re.fullmatch(pattern, key), key
    policy = _policy(fields)
    conditions = policy["conditions"]
    assert {"key": key} in conditions
    assert {"bucket": api_settings.storage.originals_bucket} in conditions
    assert {"Content-Type": "image/jpeg"} in conditions
    assert ["content-length-range", 1, body["max_bytes"]] in conditions
    # Only exact matches: no condition lets a form choose another key or type.
    assert not [c for c in conditions if isinstance(c, list) and c[0] == "starts-with"]
    assert 1 <= body["max_bytes"] <= api_settings.storage.max_upload_bytes
    if purpose == "avatar":
        assert body["max_bytes"] <= api_settings.account.avatar_max_bytes
    expiration = datetime.fromisoformat(policy["expiration"].replace("Z", "+00:00"))
    ttl = timedelta(seconds=api_settings.storage.upload_presign_ttl_seconds)
    assert before < expiration <= datetime.now(UTC) + ttl
    announced = datetime.fromisoformat(body["upload"]["expires_at"])
    assert abs(announced - expiration) < timedelta(seconds=1)


async def test_a_real_server_refuses_forms_outside_their_policy(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    api_settings: Settings,
    api_s3_backend: S3Backend,
    user: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    _require_policies(api_s3_backend)
    data = image_bytes(61)
    body = await _request_upload(client, api_settings, user, byte_size=len(data))
    form = body["upload"]
    key = form["fields"]["key"]
    other = await _request_upload(client, api_settings, await create_user(session))
    other_key = other["upload"]["fields"]["key"]
    stripped = _policy(form["fields"])
    stripped["conditions"] = [
        c
        for c in stripped["conditions"]
        if not (isinstance(c, list) and c[0] == "content-length-range")
    ]
    tampered = base64.b64encode(json.dumps(stripped).encode()).decode()
    attempts: list[dict[str, str]] = [
        # Extra fields that would make the object public, redirect, or add metadata.
        {**form["fields"], "x-amz-acl": "public-read"},
        {**form["fields"], "success_action_redirect": "https://example.org/"},
        {**form["fields"], "x-amz-meta-note": "x"},
        {**form["fields"], "Cache-Control": "public, max-age=31536000"},
        # Another user's key, a server-only key and a policy without its size range.
        {**form["fields"], "key": other_key},
        {**form["fields"], "key": ingested_key(key)},
        {**form["fields"], "policy": tampered},
    ]
    for fields in attempts:
        refused = await upload_to_presigned(
            {"url": form["url"], "fields": fields}, data, "image/jpeg", expect_success=False
        )
        assert refused.status_code in {400, 403}, (fields, refused.text)
    for written in (key, other_key, ingested_key(key)):
        assert await object_storage.head_object(Bucket.ORIGINALS, written) is None

    # A form is valid until its expiry only.
    expired = await object_storage.create_presigned_upload(
        key=build_upload_key(
            purpose="observation",
            media_id=uuid.uuid4(),
            owner_id=user.id,
            content_type="image/jpeg",
        ),
        content_type="image/jpeg",
        ttl_seconds=1,
    )
    await asyncio.sleep(2.2)
    late = await upload_to_presigned(expired, data, "image/jpeg", expect_success=False)
    assert late.status_code == 403, late.text
    assert await object_storage.head_object(Bucket.ORIGINALS, expired.key) is None


# --- Hostile files ----------------------------------------------------------------------------


def _gif() -> bytes:
    buffer = io.BytesIO()
    synthetic_picture(62, size=(400, 400)).save(buffer, "GIF")
    return buffer.getvalue()


def _png_header(width: int, height: int) -> bytes:
    """A tiny PNG whose header announces ``width`` x ``height`` pixels."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 1024))
        + chunk(b"IEND", b"")
    )


def _jpeg_header(width: int, height: int) -> bytes:
    """A small JPEG whose start-of-frame announces ``width`` x ``height`` pixels."""
    data = bytearray(image_bytes(63, size=(64, 48)))
    frame = data.find(b"\xff\xc0")
    struct.pack_into(">HH", data, frame + 5, height, width)
    return bytes(data)


def _webp_header(width: int, height: int) -> bytes:
    """A small extended WebP whose canvas announces ``width`` x ``height`` pixels."""
    buffer = io.BytesIO()
    synthetic_picture(64, size=(64, 48)).save(buffer, "WEBP", exif=photo_exif().tobytes())
    data = bytearray(buffer.getvalue())
    canvas = data.find(b"VP8X") + 12
    data[canvas : canvas + 3] = (width - 1).to_bytes(3, "little")
    data[canvas + 3 : canvas + 6] = (height - 1).to_bytes(3, "little")
    return bytes(data)


async def _derived_keys(media_id: uuid.UUID) -> set[str]:
    keys: set[str] = set()
    for bucket in Bucket:
        pages = object_storage.client.get_paginator("list_objects_v2").paginate(
            Bucket=object_storage.bucket_name(bucket), Prefix=f"{KeySpace.DERIVED}/"
        )
        async for page in pages:
            keys.update(
                item["Key"] for item in page.get("Contents", []) if str(media_id) in item["Key"]
            )
    return keys


async def _rejected(
    session: AsyncSession, settings: Settings, owner: User, data: bytes, content_type: str
) -> str:
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, data=data, content_type=content_type
    )
    with pytest.raises(ImageRejected) as caught:
        await process_media(
            session, media_id, visibility=ContentVisibility.PUBLIC, settings=settings
        )
    await session.rollback()
    assert await _derived_keys(media_id) == set()
    return caught.value.explanation


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (b"<html><body><script>alert(1)</script></body></html>", "image/jpeg"),
        (
            b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>',
            "image/png",
        ),
        (b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF", "image/heic"),
        (b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff", "image/webp"),
        (b"", "image/jpeg"),
        (_gif(), "image/webp"),
        (image_bytes(65), "image/png"),
        (image_bytes(66, fmt="PNG"), "image/webp"),
        (image_bytes(67, fmt="WEBP"), "image/jpeg"),
    ],
    ids=[
        "html",
        "svg",
        "pdf",
        "executable",
        "empty",
        "gif",
        "jpeg-as-png",
        "png-as-webp",
        "webp-as-jpeg",
    ],
)
async def test_a_body_that_is_not_its_declared_image_type_is_rejected(
    session: AsyncSession, worker_resources: Settings, user: User, data: bytes, content_type: str
) -> None:
    explanation = await _rejected(session, worker_resources, user, data, content_type)

    assert explanation == UNSUPPORTED_FORMAT


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (_png_header(100_000, 100_000), "image/png"),
        (_png_header(1, 60_000_000), "image/png"),
        (_png_header(7072, 7072), "image/png"),
        (_jpeg_header(65_000, 65_000), "image/jpeg"),
        (_webp_header(16_384, 16_384), "image/webp"),
    ],
    ids=["png-square", "png-strip", "png-just-over", "jpeg", "webp"],
)
async def test_huge_dimensions_are_rejected_before_decoding(
    session: AsyncSession, worker_resources: Settings, user: User, data: bytes, content_type: str
) -> None:
    # The production limit (50 million pixels), not a test override.
    assert worker_resources.media.max_image_pixels == 50_000_000

    explanation = await _rejected(session, worker_resources, user, data, content_type)

    assert explanation == TOO_MANY_PIXELS


async def test_an_upload_of_a_non_image_is_refused_by_the_api_and_leaves_nothing(
    client: httpx.AsyncClient,
    api_settings: Settings,
    api_s3_backend: S3Backend,
    user: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    html = b"<html><body><script>document.location='https://example.org/'</script></body></html>"
    body = await _request_upload(client, api_settings, user, purpose="avatar", byte_size=len(html))
    await upload_to_presigned(body["upload"], html, "image/jpeg")

    response = await client.put(
        "/api/v1/account/avatar",
        json={"media_id": body["media_id"]},
        headers=auth_headers(api_settings, user),
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_image"
    assert await _derived_keys(uuid.UUID(body["media_id"])) == set()
    profile = await client.get("/api/v1/account", headers=auth_headers(api_settings, user))
    assert profile.status_code == 200, profile.text
    assert profile.json().get("avatar_url") is None


# --- Derivatives --------------------------------------------------------------------------------


def _icc_profile() -> bytes:
    profile: bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return profile


def _tagged_original(fmt: str) -> tuple[bytes, str]:
    """A photo carrying every kind of metadata its format can hold, plus a trailing payload."""
    picture = synthetic_picture(68, size=(800, 600))
    exif = photo_exif(gps=_POINT)
    buffer = io.BytesIO()
    if fmt == "JPEG":
        picture.save(
            buffer,
            "JPEG",
            exif=exif,
            xmp=_XMP,
            icc_profile=_icc_profile(),
            comment=b"<script>polyglot comment</script>",
        )
        return buffer.getvalue() + _PAYLOAD, "image/jpeg"
    if fmt == "PNG":
        info = PngInfo()
        info.add_text("Comment", "<script>polyglot</script>")
        info.add_itxt("XML:com.adobe.xmp", _XMP.decode())
        picture.save(buffer, "PNG", pnginfo=info, exif=exif, icc_profile=_icc_profile())
        return buffer.getvalue() + _PAYLOAD, "image/png"
    if fmt == "WEBP":
        picture.save(buffer, "WEBP", exif=exif, xmp=_XMP, icc_profile=_icc_profile())
        return buffer.getvalue() + _PAYLOAD, "image/webp"
    pillow_heif.register_heif_opener()
    picture.save(buffer, "HEIF", exif=exif, xmp=_XMP)
    return buffer.getvalue(), "image/heic"


def _assert_bare_webp(data: bytes) -> None:
    """A simple-format WebP: one image chunk and nothing else (no VP8X, EXIF, XMP, ICCP)."""
    assert data[:4] == b"RIFF"
    assert data[8:12] == b"WEBP"
    assert data[12:16] in {b"VP8 ", b"VP8L"}
    (size,) = struct.unpack("<I", data[16:20])
    assert len(data) == 20 + size + (size & 1)
    assert struct.unpack("<I", data[4:8])[0] == len(data) - 8
    for leak in _LEAKS:
        assert leak not in data, leak
    with Image.open(io.BytesIO(data)) as decoded:
        assert decoded.format == "WEBP"
        assert len(decoded.getexif()) == 0
        assert not {"exif", "xmp", "icc_profile"} & set(decoded.info)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "HEIF"])
@pytest.mark.parametrize(("purpose", "visibility"), _PURPOSES)
async def test_every_stored_derivative_is_a_bare_re_encoded_picture(
    session: AsyncSession,
    worker_resources: Settings,
    user: User,
    *,
    fmt: str,
    purpose: MediaPurpose,
    visibility: ContentVisibility,
) -> None:
    data, content_type = _tagged_original(fmt)
    media_id = await create_uploaded_media(
        session, owner_id=user.id, purpose=purpose, data=data, content_type=content_type
    )
    observation = purpose is MediaPurpose.OBSERVATION

    processed = await process_media(
        session,
        media_id,
        visibility=visibility,
        settings=worker_resources,
        store_exif=observation,
        store_embedding=observation,
    )
    await session.commit()

    assert set(processed.variants) == {"thumb_256", "display_1280"}
    for location in processed.variants.values():
        stored = await object_storage.get_object_bytes(
            location.bucket, location.key, max_bytes=worker_resources.storage.max_upload_bytes
        )
        _assert_bare_webp(stored)
        head = await object_storage.head_object(location.bucket, location.key)
        assert head is not None
        assert head.content_type == "image/webp"
    assert len(await _derived_keys(media_id)) == 2


# --- Originals ----------------------------------------------------------------------------------


async def _public_keys() -> list[str]:
    keys: list[str] = []
    pages = object_storage.client.get_paginator("list_objects_v2").paginate(
        Bucket=object_storage.bucket_name(Bucket.PUBLIC)
    )
    async for page in pages:
        keys.extend(item["Key"] for item in page.get("Contents", []))
    return keys


async def test_originals_are_never_readable_anonymously_or_public(
    client: httpx.AsyncClient,
    session: AsyncSession,
    *,
    api_settings: Settings,
    api_s3_backend: S3Backend,
    user: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    _require_policies(api_s3_backend)
    data = image_bytes(69, gps=_POINT)
    body = await _request_upload(client, api_settings, user, byte_size=len(data))
    upload_key = body["upload"]["fields"]["key"]
    media_id = uuid.UUID(body["media_id"])
    await upload_to_presigned(body["upload"], data, "image/jpeg")
    endpoint = _endpoint(api_settings)
    originals = object_storage.bucket_name(Bucket.ORIGINALS)
    public = object_storage.bucket_name(Bucket.PUBLIC)

    async with httpx.AsyncClient(trust_env=False) as anonymous:
        uploaded = await anonymous.get(f"{endpoint}/{originals}/{upload_key}")
        assert uploaded.status_code == 403
        await service.confirm_upload(
            session, media_id=media_id, owner_id=user.id, purpose=MediaPurpose.OBSERVATION
        )
        processed = await process_media(
            session, media_id, visibility=ContentVisibility.PUBLIC, settings=api_settings
        )
        await session.commit()
        original_key = ingested_key(upload_key)
        assert await object_storage.head_object(Bucket.ORIGINALS, original_key) is not None
        for url in (
            f"{endpoint}/{originals}/{original_key}",
            f"{endpoint}/{originals}/{upload_key}",
            f"{endpoint}/{originals}?list-type=2",
            f"{endpoint}/{public}?list-type=2",
            object_storage.public_url(original_key),
            object_storage.public_url(upload_key),
        ):
            response = await anonymous.get(url)
            assert response.status_code in {403, 404}, url
            assert data not in response.content
        for location in processed.variants.values():
            assert location.bucket is Bucket.PUBLIC
            served = await anonymous.get(object_storage.public_url(location.key))
            assert served.status_code == 200
            _assert_bare_webp(served.content)

    keys = await _public_keys()
    assert keys
    assert all(key.startswith(f"{KeySpace.DERIVED}/") and key.endswith(".webp") for key in keys)
    assert not [key for key in keys if key.removeprefix(f"{KeySpace.DERIVED}/") in original_key]
