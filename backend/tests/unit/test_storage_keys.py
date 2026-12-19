"""Object keys, derivative placement, presigning and URL building (no network).

Presigning is a local HMAC computation, so these tests run against endpoints
that do not exist.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr

from app.core.config import StorageSettings
from app.core.enums import ContentVisibility
from app.core.storage import (
    Bucket,
    KeySpace,
    ObjectStorage,
    StorageNotInitializedError,
    UnsupportedContentTypeError,
    build_derivative_key,
    build_upload_key,
    derivative_bucket,
    derivative_buckets,
    ingested_key,
    normalize_content_type,
    public_read_policy,
)
from app.modules.media.enums import MediaPurpose

_MEDIA_ID = uuid.UUID("0190c3a8-7b1e-7c2d-8e3f-4a5b6c7d8e9f")
_OWNER_ID = uuid.UUID("0190c3a8-0000-7000-8000-000000000001")
_NOW = datetime(2026, 3, 7, 12, 0, tzinfo=UTC)

# How the API container reaches the store vs. how phones and browsers do.
_INTERNAL_ENDPOINT = "http://rustfs:9000"
_CLIENT_ENDPOINT = "http://192.168.1.20:9000"


def _upload_key(
    *, purpose: str = "observation", content_type: str = "image/jpeg", now: datetime = _NOW
) -> str:
    return build_upload_key(
        purpose=purpose, media_id=_MEDIA_ID, content_type=content_type, owner_id=_OWNER_ID, now=now
    )


# --- keys ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [
        ("image/jpeg", "jpg"),
        ("image/png", "png"),
        ("image/webp", "webp"),
        ("image/heic", "heic"),
        ("IMAGE/JPEG; charset=binary", "jpg"),
    ],
)
def test_upload_key_layout(content_type: str, extension: str) -> None:
    key = _upload_key(content_type=content_type)

    assert key == f"uploads/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.{extension}"


def test_ingested_key_keeps_the_path_under_a_server_only_prefix() -> None:
    upload = _upload_key()

    assert ingested_key(upload) == f"ingested/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg"


@pytest.mark.parametrize(
    "key",
    [
        f"ingested/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg",
        f"derived/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}/thumb.jpg",
        f"observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg",
        f"uploads/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.gif",
        f"uploads/observation/2026/03/../{_MEDIA_ID}.jpg",
        f"uploads/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg/../../x.jpg",
        f"uploads/Observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg",
        f"uploads/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg\n",
    ],
)
def test_only_upload_keys_can_be_promoted(key: str) -> None:
    with pytest.raises(ValueError, match="not an upload key"):
        ingested_key(key)


def test_system_assets_have_no_owner() -> None:
    key = build_upload_key(
        purpose="badge_icon", media_id=_MEDIA_ID, content_type="image/png", now=_NOW
    )

    assert key == f"uploads/badge_icon/2026/03/system/{_MEDIA_ID}.png"
    assert ingested_key(key) == f"ingested/badge_icon/2026/03/system/{_MEDIA_ID}.png"


def test_object_key_date_is_utc() -> None:
    late_evening_utc_minus_5 = datetime(2026, 1, 31, 22, 0, tzinfo=timezone(timedelta(hours=-5)))

    key = _upload_key(purpose="post", content_type="image/webp", now=late_evening_utc_minus_5)

    assert key.startswith("uploads/post/2026/02/")


def test_derivative_key_layout() -> None:
    key = build_derivative_key(
        purpose="message",
        media_id=_MEDIA_ID,
        variant="display_1280",
        content_type="image/webp",
        now=_NOW,
    )

    assert key == f"derived/message/2026/03/{_MEDIA_ID}/display_1280.webp"


@pytest.mark.parametrize("purpose", list(MediaPurpose))
@pytest.mark.parametrize("variant", ["thumb_256", "display_1280"])
def test_derivative_keys_never_carry_the_owner_id(purpose: MediaPurpose, variant: str) -> None:
    """Derivatives are served: a URL must not attribute content to its author."""
    key = build_derivative_key(
        purpose=purpose.value,
        media_id=_MEDIA_ID,
        variant=variant,
        content_type="image/webp",
        now=_NOW,
    )
    upload = build_upload_key(
        purpose=purpose.value,
        media_id=_MEDIA_ID,
        content_type="image/jpeg",
        owner_id=_OWNER_ID,
        now=_NOW,
    )

    assert key == f"derived/{purpose.value}/2026/03/{_MEDIA_ID}/{variant}.webp"
    assert str(_OWNER_ID) not in key
    # Upload and ingested keys keep the owner segment (never served).
    assert str(_OWNER_ID) in upload


def test_derivative_key_cannot_take_an_owner() -> None:
    with pytest.raises(TypeError):
        build_derivative_key(  # type: ignore[call-arg]
            purpose="post",
            media_id=_MEDIA_ID,
            variant="thumb_256",
            content_type="image/webp",
            owner_id=_OWNER_ID,
        )


def test_key_spaces_are_distinct_top_level_prefixes() -> None:
    keys = {
        KeySpace.UPLOADS: _upload_key(),
        KeySpace.INGESTED: ingested_key(_upload_key()),
        KeySpace.DERIVED: build_derivative_key(
            purpose="observation", media_id=_MEDIA_ID, variant="thumb", content_type="image/jpeg"
        ),
    }

    for space, key in keys.items():
        assert key.split("/", 1)[0] == space.value
    assert len({space.value for space in KeySpace}) == len(KeySpace)


@pytest.mark.parametrize("content_type", ["image/gif", "image/svg+xml", "text/html", ""])
def test_unsupported_content_types_are_rejected(content_type: str) -> None:
    with pytest.raises(UnsupportedContentTypeError):
        normalize_content_type(content_type)


@pytest.mark.parametrize("purpose", ["", "../etc", "Observation", "a/b", "x" * 33, "1st"])
def test_purpose_cannot_inject_path_segments(purpose: str) -> None:
    with pytest.raises(ValueError, match="purpose"):
        build_upload_key(purpose=purpose, media_id=_MEDIA_ID, content_type="image/png")


@pytest.mark.parametrize("variant", ["", "../thumb", "Thumb", "a/b", "x" * 33])
def test_variant_cannot_inject_path_segments(variant: str) -> None:
    with pytest.raises(ValueError, match="variant"):
        build_derivative_key(
            purpose="post", media_id=_MEDIA_ID, variant=variant, content_type="image/webp"
        )


def test_public_read_policy_allows_get_object_only() -> None:
    policy = public_read_policy("circuif-public")

    (statement,) = policy["Statement"]
    assert statement["Effect"] == "Allow"
    assert statement["Principal"] == "*"
    assert statement["Action"] == ["s3:GetObject"]
    assert statement["Resource"] == ["arn:aws:s3:::circuif-public/*"]


# --- derivative placement -----------------------------------------------------


@pytest.mark.parametrize("purpose", [MediaPurpose.MESSAGE, MediaPurpose.POST])
@pytest.mark.parametrize("visibility", [*ContentVisibility, None])
def test_message_and_post_derivatives_are_never_public(
    purpose: MediaPurpose, visibility: ContentVisibility | None
) -> None:
    assert derivative_bucket(purpose, visibility) is Bucket.ORIGINALS


@pytest.mark.parametrize("purpose", [MediaPurpose.OBSERVATION, MediaPurpose.AVATAR])
@pytest.mark.parametrize(
    ("visibility", "bucket"),
    [
        (ContentVisibility.PUBLIC, Bucket.PUBLIC),
        (ContentVisibility.FOLLOWERS, Bucket.ORIGINALS),
        (ContentVisibility.PRIVATE, Bucket.ORIGINALS),
    ],
)
def test_user_content_is_public_only_when_visibility_is_public(
    purpose: MediaPurpose, visibility: ContentVisibility, bucket: Bucket
) -> None:
    assert derivative_bucket(purpose, visibility) is bucket


@pytest.mark.parametrize(
    "purpose",
    [
        MediaPurpose.SPECIES_REFERENCE,
        MediaPurpose.BADGE_ICON,
        MediaPurpose.CONTEST_COVER,
        MediaPurpose.EVENT_GALLERY,
    ],
)
def test_system_assets_are_public(purpose: MediaPurpose) -> None:
    assert derivative_bucket(purpose, None) is Bucket.PUBLIC


def test_every_media_purpose_has_a_placement() -> None:
    for purpose in MediaPurpose:
        assert derivative_bucket(purpose, ContentVisibility.PRIVATE) in set(Bucket)


@pytest.mark.parametrize("purpose", [MediaPurpose.OBSERVATION, MediaPurpose.AVATAR])
def test_visibility_is_required_for_visibility_scoped_content(purpose: MediaPurpose) -> None:
    with pytest.raises(ValueError, match="visibility"):
        derivative_bucket(purpose, None)


def test_unknown_purpose_fails_closed() -> None:
    with pytest.raises(ValueError, match="unknown media purpose"):
        derivative_bucket("brand_new_purpose", ContentVisibility.PUBLIC)


@pytest.mark.parametrize("purpose", list(MediaPurpose))
def test_derivative_buckets_hold_every_placement_of_a_purpose(purpose: MediaPurpose) -> None:
    placements = {derivative_bucket(purpose, visibility) for visibility in ContentVisibility}
    assert derivative_buckets(purpose) == frozenset(placements)


def test_only_visibility_scoped_purposes_can_have_derivatives_in_both_buckets() -> None:
    both = {purpose for purpose in MediaPurpose if derivative_buckets(purpose) == set(Bucket)}
    assert both == {MediaPurpose.OBSERVATION, MediaPurpose.AVATAR}
    assert derivative_buckets(MediaPurpose.POST) == {Bucket.ORIGINALS}
    assert derivative_buckets(MediaPurpose.MESSAGE) == {Bucket.ORIGINALS}
    assert derivative_buckets(MediaPurpose.SPECIES_REFERENCE) == {Bucket.PUBLIC}


# --- presigning and URLs ------------------------------------------------------


def _storage_settings(**overrides: object) -> StorageSettings:
    values: dict[str, object] = {
        "endpoint_url": _INTERNAL_ENDPOINT,
        "access_key": SecretStr("key"),
        "secret_key": SecretStr("secret"),
    }
    values.update(overrides)
    return StorageSettings.model_validate(values)


async def _open(settings: StorageSettings) -> ObjectStorage:
    storage = ObjectStorage()
    await storage.init(settings)
    return storage


@pytest.fixture
async def storage() -> AsyncIterator[ObjectStorage]:
    instance = await _open(_storage_settings(presign_endpoint_url=_CLIENT_ENDPOINT))
    yield instance
    await instance.close()


def _netloc(url: str) -> str:
    return urlsplit(url).netloc


async def test_presigned_post_targets_the_client_endpoint(storage: ObjectStorage) -> None:
    upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")

    assert _netloc(upload.url) == _netloc(_CLIENT_ENDPOINT)
    assert upload.url == f"{_CLIENT_ENDPOINT}/circuif-originals"


async def test_presigned_get_is_signed_for_the_client_endpoint(storage: ObjectStorage) -> None:
    url = await storage.presigned_download_url(Bucket.ORIGINALS, ingested_key(_upload_key()))

    parts = urlsplit(url)
    assert parts.netloc == _netloc(_CLIENT_ENDPOINT)
    assert parts.path.startswith("/circuif-originals/ingested/")
    # SigV4 signs the host header: the URL is only valid for this host.
    assert parse_qs(parts.query)["X-Amz-SignedHeaders"] == ["host"]


async def test_presigned_urls_fall_back_to_the_server_endpoint() -> None:
    storage = await _open(_storage_settings())
    try:
        upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")
        url = await storage.presigned_download_url(Bucket.PUBLIC, "derived/x/y.webp")
    finally:
        await storage.close()

    assert _netloc(upload.url) == _netloc(_INTERNAL_ENDPOINT)
    assert _netloc(url) == _netloc(_INTERNAL_ENDPOINT)


async def test_presigned_get_serves_private_derivatives(storage: ObjectStorage) -> None:
    key = build_derivative_key(
        purpose="message", media_id=_MEDIA_ID, variant="display", content_type="image/webp"
    )

    url = await storage.presigned_download_url(Bucket.ORIGINALS, key, ttl_seconds=60)

    query = parse_qs(urlsplit(url).query)
    assert query["X-Amz-Expires"] == ["60"]
    assert urlsplit(url).path == f"/circuif-originals/{key}"


async def test_presigned_get_refuses_client_writable_keys(storage: ObjectStorage) -> None:
    with pytest.raises(ValueError, match="never served"):
        await storage.presigned_download_url(Bucket.ORIGINALS, _upload_key())


@pytest.mark.parametrize("ttl", [0, -1, 301])
async def test_presigned_get_ttl_is_bounded(storage: ObjectStorage, ttl: int) -> None:
    with pytest.raises(ValueError, match="ttl_seconds"):
        await storage.presigned_download_url(Bucket.ORIGINALS, "ingested/x.jpg", ttl_seconds=ttl)


async def test_presigned_get_defaults_to_configured_ttl(storage: ObjectStorage) -> None:
    url = await storage.presigned_download_url(Bucket.ORIGINALS, "ingested/x.jpg")

    expected = str(storage.settings.presign_ttl_seconds)
    assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == [expected]


async def test_upload_form_uses_the_upload_ttl() -> None:
    storage = await _open(_storage_settings(upload_presign_ttl_seconds=120))
    try:
        before = datetime.now(UTC)
        upload = await storage.create_presigned_upload(key=_upload_key(), content_type="image/jpeg")
        with pytest.raises(ValueError, match="ttl_seconds"):
            await storage.create_presigned_upload(
                key=_upload_key(), content_type="image/jpeg", ttl_seconds=121
            )
    finally:
        await storage.close()

    policy = json.loads(base64.b64decode(upload.fields["policy"]))
    expiration = datetime.fromisoformat(policy["expiration"].replace("Z", "+00:00"))
    assert timedelta(seconds=118) <= expiration - before <= timedelta(seconds=122)
    assert timedelta(seconds=118) <= upload.expires_at - before <= timedelta(seconds=122)


@pytest.mark.parametrize(
    "key",
    [
        f"ingested/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg",
        f"derived/observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}/thumb.jpg",
        f"observation/2026/03/{_OWNER_ID}/{_MEDIA_ID}.jpg",
        "uploads/anything.jpg",
    ],
)
async def test_upload_forms_only_target_upload_keys(storage: ObjectStorage, key: str) -> None:
    with pytest.raises(ValueError, match="build_upload_key"):
        await storage.create_presigned_upload(key=key, content_type="image/jpeg")


async def test_upload_form_content_type_must_match_key(storage: ObjectStorage) -> None:
    with pytest.raises(ValueError, match="extension"):
        await storage.create_presigned_upload(key=_upload_key(), content_type="image/png")


async def test_public_url_falls_back_to_the_client_endpoint(storage: ObjectStorage) -> None:
    assert storage.public_url("derived/post/2026/03/x/y.webp") == (
        f"{_CLIENT_ENDPOINT}/circuif-public/derived/post/2026/03/x/y.webp"
    )


async def test_public_url_uses_endpoint_when_no_client_endpoint_is_set() -> None:
    storage = await _open(_storage_settings())
    try:
        assert storage.public_url("k.png") == f"{_INTERNAL_ENDPOINT}/circuif-public/k.png"
    finally:
        await storage.close()


async def test_public_url_prefers_cdn_base_url() -> None:
    storage = await _open(_storage_settings(public_base_url="https://cdn.circuif.example/"))
    try:
        assert storage.public_url("a b/c.png") == "https://cdn.circuif.example/a%20b/c.png"
    finally:
        await storage.close()


async def test_public_url_without_endpoint_targets_aws() -> None:
    storage = await _open(_storage_settings(endpoint_url=None, region="eu-central-1"))
    try:
        assert storage.public_url("k.png") == (
            "https://circuif-public.s3.eu-central-1.amazonaws.com/k.png"
        )
    finally:
        await storage.close()


async def test_bucket_names_come_from_settings(storage: ObjectStorage) -> None:
    assert storage.bucket_name(Bucket.ORIGINALS) == "circuif-originals"
    assert storage.bucket_name(Bucket.PUBLIC) == "circuif-public"


def test_buckets_must_differ() -> None:
    with pytest.raises(ValueError, match="must differ"):
        _storage_settings(originals_bucket="circuif", public_bucket="circuif")


async def test_use_before_init_fails_loudly() -> None:
    storage = ObjectStorage()

    assert not storage.is_initialized
    with pytest.raises(StorageNotInitializedError):
        storage.public_url("k.png")
    with pytest.raises(StorageNotInitializedError):
        await storage.ping()
    with pytest.raises(StorageNotInitializedError):
        await storage.presigned_download_url(Bucket.PUBLIC, "k.png")
