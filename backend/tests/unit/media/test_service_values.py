"""Value types, request validation and guards of the media service (no I/O)."""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.schemas import PublicSchema, RequestSchema
from app.core.storage import Bucket
from app.modules.media import service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.schemas import PresignedForm, UploadPurpose, UploadRequest, UploadResponse
from app.modules.media.service import (
    CLIENT_UPLOAD_PURPOSES,
    PRIVATE_CACHE_CONTROL,
    PUBLIC_CACHE_CONTROL,
    MediaBrief,
    VariantLocation,
    cache_control_for,
    other_bucket,
    parse_variants,
    variant_url,
)


def _brief(variants: dict[str, Any] | None = None) -> MediaBrief:
    return MediaBrief(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        purpose=MediaPurpose.OBSERVATION,
        status=MediaStatus.PROCESSED,
        content_type="image/jpeg",
        width=640,
        height=480,
        variants=parse_variants(variants),
        sha256=None,
        phash=None,
        dhash=None,
    )


def test_media_brief_never_carries_exif_or_location() -> None:
    names = {field.name for field in dataclasses.fields(MediaBrief)}

    assert names == {
        "id",
        "owner_id",
        "purpose",
        "status",
        "content_type",
        "width",
        "height",
        "variants",
        "sha256",
        "phash",
        "dhash",
    }


def test_variants_parse_into_immutable_locations() -> None:
    variants = parse_variants(
        {
            "thumb_256": {"bucket": "public", "key": "derived/a/thumb_256.webp"},
            "display_1280": {"bucket": "originals", "key": "derived/a/display_1280.webp"},
        }
    )

    assert variants["thumb_256"] == VariantLocation(Bucket.PUBLIC, "derived/a/thumb_256.webp")
    assert variants["display_1280"].to_json() == {
        "bucket": "originals",
        "key": "derived/a/display_1280.webp",
    }
    with pytest.raises(TypeError):
        variants["x"] = variants["thumb_256"]  # type: ignore[index]
    assert parse_variants(None) == {}


def test_variant_buckets() -> None:
    brief = _brief(
        {
            "thumb_256": {"bucket": "public", "key": "derived/a/t.webp"},
            "display_1280": {"bucket": "public", "key": "derived/a/d.webp"},
        }
    )

    assert brief.variant_buckets == frozenset({Bucket.PUBLIC})
    assert _brief().variant_buckets == frozenset()


def test_cache_control_by_bucket() -> None:
    assert cache_control_for(Bucket.PUBLIC) == PUBLIC_CACHE_CONTROL == "public, max-age=3600"
    assert cache_control_for(Bucket.ORIGINALS) == PRIVATE_CACHE_CONTROL
    assert other_bucket(Bucket.PUBLIC) is Bucket.ORIGINALS
    assert other_bucket(Bucket.ORIGINALS) is Bucket.PUBLIC


async def test_variant_url_of_a_missing_variant_is_none() -> None:
    assert await variant_url(_brief(), "thumb_256") is None


@pytest.mark.parametrize(
    "key", ["ingested/observation/2026/04/u/m.jpg", "uploads/observation/x.jpg", "other/x"]
)
async def test_variant_url_never_serves_anything_but_derivatives(key: str) -> None:
    brief = _brief({"thumb_256": {"bucket": "originals", "key": key}})

    with pytest.raises(ValueError, match="derived/"):
        await variant_url(brief, "thumb_256")


def test_client_upload_purposes_match_the_request_schema() -> None:
    assert {MediaPurpose(purpose.value) for purpose in UploadPurpose} == CLIENT_UPLOAD_PURPOSES
    assert MediaPurpose.SPECIES_REFERENCE not in CLIENT_UPLOAD_PURPOSES


def test_upload_request_validation() -> None:
    request = UploadRequest.model_validate(
        {"purpose": "observation", "content_type": "image/jpeg", "byte_size": 1}
    )
    assert request.purpose is UploadPurpose.OBSERVATION
    assert issubclass(UploadRequest, RequestSchema)

    invalid: list[dict[str, Any]] = [
        {"purpose": "species_reference", "content_type": "image/jpeg", "byte_size": 10},
        {"purpose": "observation", "content_type": "image/jpeg", "byte_size": 0},
        {"purpose": "observation", "content_type": "", "byte_size": 10},
        {"purpose": "observation", "content_type": "x" * 101, "byte_size": 10},
        {"purpose": "observation", "content_type": "image/jpeg", "byte_size": 10, "owner": "x"},
    ]
    for body in invalid:
        with pytest.raises(ValidationError):
            UploadRequest.model_validate(body)


def test_responses_are_public_schemas() -> None:
    assert issubclass(UploadResponse, PublicSchema)
    assert issubclass(PresignedForm, PublicSchema)


def test_error_codes_are_stable() -> None:
    assert service.MediaNotFoundError().code == "media_not_found"
    assert service.MediaNotFoundError.status_code == 404
    assert service.MediaNotReadyError().code == "media_not_ready"
    assert service.MediaChangedError().code == "media_changed"
    assert service.UnsupportedUploadTypeError().code == "unsupported_content_type"
    too_large = service.UploadTooLargeError(1024)
    assert too_large.code == "upload_too_large"
    assert too_large.extensions == {"max_bytes": 1024}
    assert service.UploadPurposeNotAllowedError().code == "purpose_not_allowed"
    assert service.UploadMissingError().code == "upload_missing"
    assert service.UploadMissingError.status_code == 422
    assert service.UploadInvalidError().code == "upload_invalid"
    assert service.UploadChangedConflictError().code == "upload_changed"
    assert service.UploadChangedConflictError.status_code == 409
