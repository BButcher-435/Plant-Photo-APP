"""Image processing of confirmed uploads (verification pipeline, server-side only).

:func:`process_media` reads the immutable ``ingested/`` original of an asset
and

1. decodes it with Pillow in a worker thread, strictly as the format its
   content type names (:data:`FORMAT_BY_CONTENT_TYPE`), rejecting images with
   more than ``media.max_image_pixels`` pixels before any pixel data is
   decoded (decompression bombs), and keeps frame 0 of multi-frame images;
2. applies the EXIF orientation and converts to RGB (transparency is
   composited over white);
3. extracts a whitelisted EXIF subset into the sensitive ``exif`` column
   (GPS latitude/longitude/altitude, DateTimeOriginal with its offset, Make,
   Model, LensModel; never serial numbers or any other tag) and
   ``captured_at`` (only when the camera recorded the UTC offset: a wall
   clock time without one is ambiguous);
4. computes the SHA-256 of the stored bytes, the pHash/dHash
   (:mod:`app.modules.media.dedup`) and the embedding
   (:mod:`app.modules.media.embedding`, upserted into ``media_embeddings``);
5. writes EXIF-free WebP derivatives (``thumb_256``, ``display_1280``; longest
   side ``media.thumbnail_px`` / ``media.display_px``, never upscaled) to
   ``derivative_bucket(purpose, visibility)``, under the asset's visibility
   lock (see :func:`process_media`).

Nothing here commits; the caller commits the asset update (status
``processed``) and the embedding. Raw EXIF and GPS values are never logged
and never part of :class:`ProcessedMedia`.
"""

from __future__ import annotations

import functools
import io
import math
import re
import uuid
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any, Final

import anyio
import pillow_heif
import sqlalchemy as sa
import structlog
from PIL import ExifTags, Image
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MediaSettings, Settings
from app.core.enums import ContentVisibility
from app.core.storage import (
    Bucket,
    ObjectTooLargeError,
    build_derivative_key,
    derivative_bucket,
    object_storage,
)
from app.modules.media.dedup import ImageHashes, compute_hashes
from app.modules.media.embedding import GrayscaleThumbnailEmbedder, ImageEmbedder
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL_VERSIONS,
    MediaAsset,
    MediaEmbedding,
)
from app.modules.media.service import (
    CONFIRMED_STATUSES,
    DERIVATIVE_CONTENT_TYPE,
    DISPLAY_VARIANT,
    THUMBNAIL_VARIANT,
    VARIANT_NAMES,
    MediaNotFoundError,
    MediaNotReadyError,
    VariantLocation,
    cache_control_for,
    lock_visibility_until_transaction_end,
    other_bucket,
    parse_variants,
)
from app.modules.observations.enums import RejectionReason

logger = structlog.get_logger(__name__)

# The only Pillow decoder each accepted media type may be opened with.
FORMAT_BY_CONTENT_TYPE: Final[Mapping[str, str]] = MappingProxyType(
    {
        "image/jpeg": "JPEG",
        "image/png": "PNG",
        "image/webp": "WEBP",
        "image/heic": "HEIF",
        "image/heif": "HEIF",
    }
)

DERIVATIVE_FORMAT: Final = "WEBP"
DERIVATIVE_QUALITY: Final = 82
# Background for transparent images (hashes and derivatives need RGB).
_BACKGROUND: Final = (255, 255, 255)

# Fixed explanations of ImageRejected (safe to persist and show).
UNSUPPORTED_FORMAT: Final = "unsupported format"
UNDECODABLE_IMAGE: Final = "undecodable image"
TOO_MANY_PIXELS: Final = "image has too many pixels"
FILE_TOO_LARGE: Final = "file too large"

# EXIF orientation -> the transpose that displays the image upright.
_ORIENTATION_TRANSPOSE: Final[Mapping[int, Image.Transpose]] = MappingProxyType(
    {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_270,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_90,
    }
)

# EXIF whitelist (everything else, serial numbers included, is dropped).
_MAX_EXIF_TEXT: Final = 64
_EXIF_TEXT_TAGS: Final = MappingProxyType(
    {ExifTags.Base.Make: "make", ExifTags.Base.Model: "model"}
)
_EXIF_DATE_FORMAT: Final = "%Y:%m:%d %H:%M:%S"
_EXIF_OFFSET = re.compile(r"(?P<sign>[+-])(?P<hours>\d{2}):(?P<minutes>\d{2})")
_MAX_OFFSET: Final = timedelta(hours=14)
_MAX_ALTITUDE_M: Final = 100_000.0
_ARC_MINUTES: Final = 60.0
_ARC_SECONDS: Final = 3600.0
_MAX_LATITUDE: Final = 90.0
_MAX_LONGITUDE: Final = 180.0
_BELOW_SEA_LEVEL: Final = 1


class ImageRejected(Exception):  # noqa: N818 - a domain outcome, named by the contract
    """The original can never be processed (not the store's or the server's fault).

    ``explanation`` is one of the fixed texts above, never derived from the
    file. The verification pipeline rejects the observation with ``reason``.
    """

    def __init__(self, reason: RejectionReason, explanation: str) -> None:
        self.reason = reason
        self.explanation = explanation
        super().__init__(explanation)


@dataclass(frozen=True, slots=True)
class ExifSummary:
    """The whitelisted EXIF subset (``media_assets.exif``) and the capture time."""

    fields: dict[str, Any] | None
    captured_at: datetime | None


@dataclass(frozen=True, slots=True)
class ImageAnalysis:
    """Everything computed from an original's bytes (pure, no I/O)."""

    image: Image.Image = field(repr=False, compare=False)
    width: int
    height: int
    hashes: ImageHashes
    exif: ExifSummary = field(repr=False)
    embedding: tuple[float, ...] = field(repr=False)
    derivatives: Mapping[str, bytes] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ProcessedMedia:
    """Result of :func:`process_media`: facts the verification rules need (never EXIF).

    ``image`` is an EXIF-transposed RGB copy, in memory and server-side only.
    """

    media_id: uuid.UUID
    purpose: MediaPurpose
    content_type: str
    sha256: str
    phash: int
    dhash: int
    width: int
    height: int
    embedding: tuple[float, ...] = field(repr=False)
    embedding_model_version: str
    image: Image.Image = field(repr=False, compare=False)
    variants: Mapping[str, VariantLocation]
    meets_min_size: bool


@functools.cache
def default_embedder() -> ImageEmbedder:
    """The process-wide default embedder."""
    return GrayscaleThumbnailEmbedder()


@functools.cache
def register_decoders() -> None:
    """Register the HEIF/HEIC decoder with Pillow (once per process)."""
    pillow_heif.register_heif_opener()


# --- Decoding -------------------------------------------------------------------


def _to_rgb(image: Image.Image) -> Image.Image:
    if image.mode in {"RGBA", "LA", "PA"} or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, _BACKGROUND)
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _orientation(exif: Image.Exif) -> int:
    value = exif.get(ExifTags.Base.Orientation)
    return value if isinstance(value, int) else 1


def _read_exif(image: Image.Image) -> Image.Exif:
    try:
        return image.getexif()
    except Exception:  # malformed EXIF is ignored, never fatal
        return Image.Exif()


def decode_image(
    data: bytes, content_type: str, *, max_pixels: int
) -> tuple[Image.Image, Image.Exif]:
    """Decode an original: its upright RGB frame 0 (no metadata) and its raw EXIF.

    Raises :class:`ImageRejected` (``low_quality``) for an unsupported or
    mismatched format, more than ``max_pixels`` pixels (checked before the
    pixel data is decoded; Pillow's decompression-bomb warning is an error
    here too) or undecodable data. CPU bound: run it in a worker thread.
    """
    pillow_format = FORMAT_BY_CONTENT_TYPE.get(content_type.split(";", 1)[0].strip().lower())
    if pillow_format is None:
        raise ImageRejected(RejectionReason.LOW_QUALITY, UNSUPPORTED_FORMAT)
    register_decoders()
    Image.MAX_IMAGE_PIXELS = max_pixels
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            opened = Image.open(io.BytesIO(data), formats=[pillow_format])
        except (Image.DecompressionBombWarning, Image.DecompressionBombError):
            raise ImageRejected(RejectionReason.LOW_QUALITY, TOO_MANY_PIXELS) from None
        except Exception:  # unidentified, mismatched or malformed headers
            raise ImageRejected(RejectionReason.LOW_QUALITY, UNSUPPORTED_FORMAT) from None
        with opened:
            width, height = opened.size
            if width < 1 or height < 1:
                raise ImageRejected(RejectionReason.LOW_QUALITY, UNDECODABLE_IMAGE)
            if width * height > max_pixels:
                raise ImageRejected(RejectionReason.LOW_QUALITY, TOO_MANY_PIXELS)
            try:
                opened.seek(0)
                opened.load()
                exif = _read_exif(opened)
                rgb = _to_rgb(opened)
            except Exception:  # truncated or corrupt pixel data
                raise ImageRejected(RejectionReason.LOW_QUALITY, UNDECODABLE_IMAGE) from None
    transpose = _ORIENTATION_TRANSPOSE.get(_orientation(exif))
    upright = rgb.transpose(transpose) if transpose is not None else rgb.copy()
    upright.info.clear()
    return upright, exif


# --- EXIF -----------------------------------------------------------------------


def _ifd(exif: Image.Exif, tag: int) -> Mapping[int, Any]:
    try:
        return exif.get_ifd(tag)
    except Exception:  # a malformed sub-IFD is ignored
        return {}


def _text(value: Any) -> str | None:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="ignore")
    if not isinstance(value, str):
        return None
    cleaned = "".join(char for char in value if char.isprintable()).strip()
    return cleaned[:_MAX_EXIF_TEXT] or None


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return number if math.isfinite(number) else None


def _degrees(value: Any, reference: Any, *, negative: str, limit: float) -> float | None:
    if not isinstance(value, tuple | list) or len(value) != 3:
        return None
    parts = [_number(part) for part in value]
    if any(part is None or part < 0 for part in parts):
        return None
    degrees, minutes, seconds = (part or 0.0 for part in parts)
    result = degrees + minutes / _ARC_MINUTES + seconds / _ARC_SECONDS
    if _text(reference) == negative:
        result = -result
    return result if abs(result) <= limit else None


def _altitude(value: Any, reference: Any) -> float | None:
    altitude = _number(value)
    if altitude is None or abs(altitude) > _MAX_ALTITUDE_M:
        return None
    below = reference[0] if isinstance(reference, bytes) and reference else reference
    return -abs(altitude) if below == _BELOW_SEA_LEVEL else altitude


def _gps(exif: Image.Exif) -> dict[str, float] | None:
    gps = _ifd(exif, ExifTags.IFD.GPSInfo)
    latitude = _degrees(
        gps.get(ExifTags.GPS.GPSLatitude),
        gps.get(ExifTags.GPS.GPSLatitudeRef),
        negative="S",
        limit=_MAX_LATITUDE,
    )
    longitude = _degrees(
        gps.get(ExifTags.GPS.GPSLongitude),
        gps.get(ExifTags.GPS.GPSLongitudeRef),
        negative="W",
        limit=_MAX_LONGITUDE,
    )
    if latitude is None or longitude is None:
        return None
    result = {"latitude": latitude, "longitude": longitude}
    altitude = _altitude(gps.get(ExifTags.GPS.GPSAltitude), gps.get(ExifTags.GPS.GPSAltitudeRef))
    if altitude is not None:
        result["altitude_m"] = altitude
    return result


def _offset(value: Any) -> tuple[timezone, str] | None:
    """An EXIF ``OffsetTime*`` value as a time zone and its ``+HH:MM`` text."""
    text = _text(value)
    match = _EXIF_OFFSET.fullmatch(text) if text else None
    if match is None:
        return None
    delta = timedelta(hours=int(match["hours"]), minutes=int(match["minutes"]))
    if delta > _MAX_OFFSET:
        return None
    zone = timezone(-delta if match["sign"] == "-" else delta)
    return zone, f"{match['sign']}{match['hours']}:{match['minutes']}"


def extract_exif(exif: Image.Exif) -> ExifSummary:
    """The whitelisted subset of ``exif`` (``None`` when nothing is left) and the capture time.

    Stored keys: ``make``, ``model``, ``lens_model`` (printable text, at most
    64 characters), ``date_time_original`` (ISO 8601 local time),
    ``offset_time_original`` (``+HH:MM``) and ``gps`` (``latitude``,
    ``longitude`` in signed decimal degrees, optional ``altitude_m``;
    dropped unless both coordinates are valid). Values that do not parse are
    left out.
    """
    fields: dict[str, Any] = {}
    for tag, name in _EXIF_TEXT_TAGS.items():
        text = _text(exif.get(tag))
        if text:
            fields[name] = text
    details = _ifd(exif, ExifTags.IFD.Exif)
    lens = _text(details.get(ExifTags.Base.LensModel))
    if lens:
        fields["lens_model"] = lens
    captured_at: datetime | None = None
    original = _text(details.get(ExifTags.Base.DateTimeOriginal))
    if original:
        try:
            local = datetime.strptime(original[:19], _EXIF_DATE_FORMAT)  # noqa: DTZ007 - offset applied below
        except ValueError:
            local = None
        if local is not None:
            fields["date_time_original"] = local.isoformat()
            offset = _offset(details.get(ExifTags.Base.OffsetTimeOriginal))
            if offset is not None:
                zone, fields["offset_time_original"] = offset
                captured_at = local.replace(tzinfo=zone)
    gps = _gps(exif)
    if gps is not None:
        fields["gps"] = gps
    return ExifSummary(fields=fields or None, captured_at=captured_at)


# --- Derivatives and analysis ---------------------------------------------------


def encode_derivative(image: Image.Image, longest_side: int) -> bytes:
    """An EXIF-free WebP of ``image`` whose longest side is at most ``longest_side``."""
    derivative = image.copy()
    derivative.thumbnail((longest_side, longest_side), Image.Resampling.LANCZOS)
    derivative.info.clear()
    buffer = io.BytesIO()
    derivative.save(buffer, DERIVATIVE_FORMAT, quality=DERIVATIVE_QUALITY, method=4)
    return buffer.getvalue()


def _checked_embedding(embedder: ImageEmbedder, vector: list[float]) -> tuple[float, ...]:
    if len(vector) != embedder.dimension or not all(math.isfinite(value) for value in vector):
        msg = f"embedder {embedder.model_name!r} returned an invalid vector"
        raise ValueError(msg)
    return tuple(float(value) for value in vector)


def analyse_image(
    data: bytes, content_type: str, *, media: MediaSettings, embedder: ImageEmbedder
) -> ImageAnalysis:
    """Decode ``data`` and compute EXIF, hashes, embedding and derivatives (pure, CPU bound)."""
    image, raw_exif = decode_image(data, content_type, max_pixels=media.max_image_pixels)
    width, height = image.size
    derivatives = {
        THUMBNAIL_VARIANT: encode_derivative(image, media.thumbnail_px),
        DISPLAY_VARIANT: encode_derivative(image, media.display_px),
    }
    return ImageAnalysis(
        image=image,
        width=width,
        height=height,
        hashes=compute_hashes(data, image),
        exif=extract_exif(raw_exif),
        embedding=_checked_embedding(embedder, embedder.embed(image)),
        derivatives=MappingProxyType(derivatives),
    )


def _check_embedder(embedder: ImageEmbedder) -> None:
    if embedder.dimension != EMBEDDING_DIM:
        msg = f"embeddings are stored with {EMBEDDING_DIM} dimensions, not {embedder.dimension}"
        raise ValueError(msg)
    if embedder.model_version not in EMBEDDING_MODEL_VERSIONS:
        msg = f"embedding model version {embedder.model_version!r} has no HNSW index"
        raise ValueError(msg)


async def _write_derivatives(
    asset: MediaAsset, derivatives: Mapping[str, bytes], target: Bucket
) -> dict[str, VariantLocation]:
    placed: dict[str, VariantLocation] = {}
    for name in VARIANT_NAMES:
        key = build_derivative_key(
            purpose=asset.purpose.value,
            media_id=asset.id,
            variant=name,
            content_type=DERIVATIVE_CONTENT_TYPE,
            owner_id=asset.owner_id,
            now=asset.created_at,
        )
        await object_storage.put_object(
            target,
            key,
            derivatives[name],
            content_type=DERIVATIVE_CONTENT_TYPE,
            cache_control=cache_control_for(target),
        )
        placed[name] = VariantLocation(target, key)
    # A crashed earlier run may have written the same keys to the other
    # bucket (with another visibility). The caller holds the visibility lock
    # and the asset has no complete committed variants, so nothing committed
    # references them and no move of them can be under way.
    for location in placed.values():
        await object_storage.delete_object(other_bucket(target), location.key)
    return placed


async def _current_asset(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    """The asset as committed now (identity-map copy refreshed), if it can be processed."""
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .execution_options(populate_existing=True)
    )
    if asset is None or asset.deleted_at is not None or asset.status is MediaStatus.DELETED:
        raise MediaNotFoundError
    if asset.status not in CONFIRMED_STATUSES:
        raise MediaNotReadyError
    return asset


async def process_media(
    session: AsyncSession,
    media_id: uuid.UUID,
    *,
    visibility: ContentVisibility,
    settings: Settings,
    embedder: ImageEmbedder | None = None,
) -> ProcessedMedia:
    """Process a confirmed upload (see the module docstring); idempotent, commits nothing.

    The asset must be ``uploaded`` or ``processed`` (else 409
    ``media_not_ready``; unknown or deleted: 404 ``media_not_found``). The
    asset row is written only after the storage I/O, so no row lock is held
    while downloading or uploading; the caller commits.

    The original is downloaded and analysed without any lock. Then the
    asset's visibility lock is taken in the caller's transaction
    (:func:`app.modules.media.service.lock_visibility_until_transaction_end`)
    and the asset is read again: one that is already processed with every
    derivative keeps its derivatives where they are (moving them is
    :func:`app.modules.media.service.set_visibility`'s job, and a concurrent
    attempt may already have published them); otherwise the derivatives are
    written and ``variants`` set while the lock is held. The lock lasts until
    the caller's transaction ends, so a concurrent processing of the same
    asset or a visibility change waits for the commit and then sees the
    committed ``variants``: the caller must commit (or roll back) promptly,
    and before it changes the asset's visibility through another session.
    Hashes and the embedding are recomputed (deterministically) every time.

    Raises :class:`ImageRejected` for an original that can never be
    processed; storage and database errors propagate (transient: retry).
    """
    embedder = embedder or default_embedder()
    _check_embedder(embedder)
    asset = await _current_asset(session, media_id)
    try:
        data = await object_storage.get_object_bytes(
            Bucket(asset.bucket), asset.object_key, max_bytes=settings.storage.max_upload_bytes
        )
    except ObjectTooLargeError:
        raise ImageRejected(RejectionReason.LOW_QUALITY, FILE_TOO_LARGE) from None
    analysis = await anyio.to_thread.run_sync(
        functools.partial(
            analyse_image,
            data,
            asset.content_type,
            media=settings.media,
            embedder=embedder,
        )
    )
    await lock_visibility_until_transaction_end(session, media_id)
    asset = await _current_asset(session, media_id)
    existing = parse_variants(asset.variants)
    if asset.status is MediaStatus.PROCESSED and set(VARIANT_NAMES) <= set(existing):
        variants: Mapping[str, VariantLocation] = existing
    else:
        target = derivative_bucket(asset.purpose.value, visibility)
        variants = await _write_derivatives(asset, analysis.derivatives, target)
        asset.variants = {name: location.to_json() for name, location in variants.items()}

    asset.status = MediaStatus.PROCESSED
    asset.byte_size = len(data)
    asset.width = analysis.width
    asset.height = analysis.height
    asset.sha256 = analysis.hashes.sha256
    asset.phash = analysis.hashes.phash
    asset.dhash = analysis.hashes.dhash
    asset.exif = analysis.exif.fields
    asset.captured_at = analysis.exif.captured_at
    upsert = pg_insert(MediaEmbedding).values(
        media_id=asset.id,
        model_version=embedder.model_version,
        model_name=embedder.model_name,
        embedding=list(analysis.embedding),
    )
    await session.execute(
        upsert.on_conflict_do_update(
            index_elements=[MediaEmbedding.media_id, MediaEmbedding.model_version],
            set_={
                "model_name": upsert.excluded.model_name,
                "embedding": upsert.excluded.embedding,
            },
        )
    )
    await session.flush()
    logger.info(
        "media_processed",
        media_id=str(asset.id),
        purpose=asset.purpose.value,
        width=analysis.width,
        height=analysis.height,
    )
    return ProcessedMedia(
        media_id=asset.id,
        purpose=asset.purpose,
        content_type=asset.content_type,
        sha256=analysis.hashes.sha256,
        phash=analysis.hashes.phash,
        dhash=analysis.hashes.dhash,
        width=analysis.width,
        height=analysis.height,
        embedding=analysis.embedding,
        embedding_model_version=embedder.model_version,
        image=analysis.image,
        variants=MappingProxyType(dict(variants)),
        meets_min_size=min(analysis.width, analysis.height) >= settings.media.min_image_side_px,
    )
