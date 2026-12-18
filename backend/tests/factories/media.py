"""Media for tests: deterministic synthetic photos and media assets in every state.

Images
------
``image_bytes(seed)`` encodes ``synthetic_picture(seed)``: a smooth random
colour field (an 8 x 6 grid of random colours, bicubically enlarged) that is
identical for equal seeds. Pictures of different seeds are never duplicates
under the default thresholds (pHash distance > 6, dHash distance > 8,
embedding cosine similarity < 0.97); ``tests/unit/media/test_factories.py``
proves it over 50 seeds. ``reencoded(seed, fmt)`` is the same picture in
another encoding: different bytes (sha256), a near duplicate by every
perceptual signal. ``photo_exif(...)`` builds camera EXIF, GPS included, for
any format (JPEG, PNG, WebP, HEIC).

Assets
------
``insert_media_asset`` inserts a row with given hashes/embedding and touches
no storage (duplicate search tests). ``create_uploaded_media`` stores bytes
as a promoted ``ingested/`` original and registers an ``uploaded`` asset;
``create_processed_media`` then runs the real
``app.modules.media.processing.process_media``. Both need the process-wide
``object_storage`` (the ``worker_resources`` or ``app`` fixture).
"""

from __future__ import annotations

import io
import random
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Literal

import pillow_heif
from PIL import ExifTags, Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.enums import ContentVisibility
from app.core.orm import uuid7
from app.core.storage import Bucket, build_upload_key, ingested_key, object_storage
from app.modules.media.embedding import GrayscaleThumbnailEmbedder
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import EMBEDDING_MODEL_VERSION, MediaAsset, MediaEmbedding
from app.modules.media.processing import ProcessedMedia, process_media

ImageFormat = Literal["JPEG", "PNG", "WEBP", "HEIF"]

CONTENT_TYPE_BY_FORMAT: Final[Mapping[str, str]] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "HEIF": "image/heic",
}
DEFAULT_SIZE: Final = (640, 480)
DEFAULT_QUALITY: Final = 90
# Quality of ``reencoded``: never DEFAULT_QUALITY, so the bytes always differ.
REENCODED_QUALITY: Final = 70
_GRID: Final = (8, 6)

pillow_heif.register_heif_opener()


def synthetic_picture(seed: int, *, size: tuple[int, int] = DEFAULT_SIZE) -> Image.Image:
    """A smooth random colour field, identical for equal seeds (RGB, no metadata)."""
    rng = random.Random(seed)
    columns, rows = _GRID
    grid = Image.new("RGB", (columns, rows))
    grid.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(columns * rows)
        ]
    )
    return grid.resize(size, Image.Resampling.BICUBIC)


def photo_exif(
    *,
    gps: tuple[float, float] | tuple[float, float, float] | None = None,
    make: str | None = "Circuif",
    model: str | None = "Field Camera 2",
    lens_model: str | None = "Macro 60mm",
    serial_number: str | None = "SN-0042-SECRET",
    date_time_original: str | None = "2026:04:12 10:31:00",
    offset_time_original: str | None = "+03:00",
    orientation: int | None = None,
    extra: Mapping[int, Any] | None = None,
) -> Image.Exif:
    """Camera EXIF; ``gps`` is ``(latitude, longitude[, altitude_m])`` in signed degrees.

    ``serial_number`` (BodySerialNumber) and ``extra`` IFD0 tags are there to
    prove they are dropped.
    """
    exif = Image.Exif()
    if make is not None:
        exif[ExifTags.Base.Make] = make
    if model is not None:
        exif[ExifTags.Base.Model] = model
    if orientation is not None:
        exif[ExifTags.Base.Orientation] = orientation
    for tag, value in (extra or {}).items():
        exif[tag] = value
    details: dict[int, Any] = {}
    if date_time_original is not None:
        details[ExifTags.Base.DateTimeOriginal] = date_time_original
    if offset_time_original is not None:
        details[ExifTags.Base.OffsetTimeOriginal] = offset_time_original
    if lens_model is not None:
        details[ExifTags.Base.LensModel] = lens_model
    if serial_number is not None:
        details[ExifTags.Base.BodySerialNumber] = serial_number
    if details:
        exif[ExifTags.IFD.Exif] = details
    if gps is not None:
        exif[ExifTags.IFD.GPSInfo] = _gps_ifd(gps)
    return exif


def _dms(value: float) -> tuple[float, float, float]:
    degrees = int(abs(value))
    minutes_float = (abs(value) - degrees) * 60
    minutes = int(minutes_float)
    seconds = round((minutes_float - minutes) * 60, 4)
    return (float(degrees), float(minutes), seconds)


def _gps_ifd(gps: Sequence[float]) -> dict[int, Any]:
    latitude, longitude = gps[0], gps[1]
    ifd: dict[int, Any] = {
        ExifTags.GPS.GPSLatitudeRef: "N" if latitude >= 0 else "S",
        ExifTags.GPS.GPSLatitude: _dms(latitude),
        ExifTags.GPS.GPSLongitudeRef: "E" if longitude >= 0 else "W",
        ExifTags.GPS.GPSLongitude: _dms(longitude),
    }
    if len(gps) > 2:
        altitude = gps[2]
        ifd[ExifTags.GPS.GPSAltitudeRef] = b"\x00" if altitude >= 0 else b"\x01"
        ifd[ExifTags.GPS.GPSAltitude] = abs(altitude)
    return ifd


def encode(
    picture: Image.Image,
    fmt: ImageFormat = "JPEG",
    *,
    exif: Image.Exif | None = None,
    quality: int = DEFAULT_QUALITY,
) -> bytes:
    """``picture`` encoded as ``fmt`` (with ``exif`` if given)."""
    buffer = io.BytesIO()
    options: dict[str, Any] = {}
    if exif is not None:
        options["exif"] = exif
    if fmt in {"JPEG", "WEBP", "HEIF"}:
        options["quality"] = quality
    picture.save(buffer, fmt, **options)
    return buffer.getvalue()


def image_bytes(
    seed: int = 0,
    *,
    fmt: ImageFormat = "JPEG",
    size: tuple[int, int] = DEFAULT_SIZE,
    exif: Image.Exif | None = None,
    gps: tuple[float, float] | tuple[float, float, float] | None = None,
) -> bytes:
    """The synthetic picture of ``seed`` encoded as ``fmt``.

    ``gps`` adds camera EXIF with that position (``photo_exif(gps=...)``);
    ``exif`` passes complete EXIF instead.
    """
    if exif is None and gps is not None:
        exif = photo_exif(gps=gps)
    return encode(synthetic_picture(seed, size=size), fmt, exif=exif)


def reencoded(
    seed: int,
    fmt: ImageFormat = "JPEG",
    *,
    size: tuple[int, int] = DEFAULT_SIZE,
    quality: int = REENCODED_QUALITY,
) -> bytes:
    """``image_bytes(seed)``'s picture in another encoding: a near duplicate."""
    return encode(synthetic_picture(seed, size=size), fmt, quality=quality)


async def insert_media_asset(
    session: AsyncSession,
    *,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    status: MediaStatus = MediaStatus.PROCESSED,
    owner_id: uuid.UUID | None = None,
    sha256: str | None = None,
    phash: int | None = None,
    dhash: int | None = None,
    embedding: Sequence[float] | None = None,
    variants: Mapping[str, Mapping[str, str]] | None = None,
    deleted: bool = False,
    commit: bool = True,
) -> uuid.UUID:
    """A media asset row (and its embedding) without any stored object."""
    media_id = uuid7()
    session.add(
        MediaAsset(
            id=media_id,
            owner_id=owner_id,
            purpose=purpose,
            status=status,
            bucket=Bucket.ORIGINALS.value,
            object_key=f"ingested/{purpose.value}/test/{media_id}.jpg",
            content_type="image/jpeg",
            byte_size=1,
            sha256=sha256,
            phash=phash,
            dhash=dhash,
            variants={name: dict(value) for name, value in (variants or {}).items()},
            deleted_at=datetime.now(UTC) if deleted else None,
        )
    )
    if embedding is not None:
        session.add(
            MediaEmbedding(
                media_id=media_id,
                model_version=EMBEDDING_MODEL_VERSION,
                model_name=GrayscaleThumbnailEmbedder.model_name,
                embedding=list(embedding),
            )
        )
    await session.flush()
    if commit:
        await session.commit()
    return media_id


async def create_uploaded_media(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID | None = None,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    data: bytes | None = None,
    content_type: str = "image/jpeg",
    commit: bool = True,
) -> uuid.UUID:
    """An ``uploaded`` asset whose bytes are stored as its ``ingested/`` original."""
    media_id = uuid7()
    now = datetime.now(UTC)
    key = ingested_key(
        build_upload_key(
            purpose=purpose.value,
            media_id=media_id,
            content_type=content_type,
            owner_id=owner_id,
            now=now,
        )
    )
    body = image_bytes() if data is None else data
    await object_storage.put_object(Bucket.ORIGINALS, key, body, content_type=content_type)
    session.add(
        MediaAsset(
            id=media_id,
            owner_id=owner_id,
            purpose=purpose,
            status=MediaStatus.UPLOADED,
            bucket=Bucket.ORIGINALS.value,
            object_key=key,
            content_type=content_type,
            byte_size=len(body),
            created_at=now,
        )
    )
    await session.flush()
    if commit:
        await session.commit()
    return media_id


async def create_processed_media(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID | None = None,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    seed: int = 0,
    data: bytes | None = None,
    content_type: str = "image/jpeg",
    visibility: ContentVisibility = ContentVisibility.PRIVATE,
    settings: Settings | None = None,
    store_exif: bool = True,
    store_embedding: bool = True,
    commit: bool = True,
) -> ProcessedMedia:
    """A ``processed`` asset: ``data`` (default ``image_bytes(seed)``) through the real pipeline.

    Post, message and avatar photos are processed with ``store_exif=False``
    and ``store_embedding=False`` in production.
    """
    media_id = await create_uploaded_media(
        session,
        owner_id=owner_id,
        purpose=purpose,
        data=image_bytes(seed) if data is None else data,
        content_type=content_type,
        commit=commit,
    )
    processed = await process_media(
        session,
        media_id,
        visibility=visibility,
        settings=settings or get_settings(),
        store_exif=store_exif,
        store_embedding=store_embedding,
    )
    if commit:
        await session.commit()
    return processed
