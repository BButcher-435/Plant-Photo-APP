"""``process_media`` against PostgreSQL and object storage."""

from __future__ import annotations

import asyncio
import contextvars
import io
import uuid
import zlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings
from app.core.db import create_engine
from app.core.enums import ContentVisibility
from app.core.storage import Bucket, build_derivative_key, object_storage
from app.modules.auth.models import User
from app.modules.media.dedup import compute_hashes
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding
from app.modules.media.processing import (
    FILE_TOO_LARGE,
    TOO_MANY_PIXELS,
    UNSUPPORTED_FORMAT,
    ImageRejected,
    ProcessedMedia,
    process_media,
)
from app.modules.media.service import (
    DISPLAY_VARIANT,
    PRIVATE_CACHE_CONTROL,
    PUBLIC_CACHE_CONTROL,
    THUMBNAIL_VARIANT,
    MediaNotFoundError,
    MediaNotReadyError,
    VariantLocation,
    parse_variants,
    set_visibility,
)
from app.modules.observations.enums import RejectionReason
from tests.factories.media import (
    create_uploaded_media,
    image_bytes,
    insert_media_asset,
    photo_exif,
    synthetic_picture,
)

pytestmark = pytest.mark.usefixtures("worker_resources")

_POINT = (38.6123, 27.4321, 512.5)


async def _row(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .options(undefer(MediaAsset.exif))
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    await session.commit()
    return asset


async def _head(bucket: Bucket, key: str) -> dict[str, Any] | None:
    info = await object_storage.head_object(bucket, key)
    if info is None:
        return None
    response: dict[str, Any] = await object_storage.client.head_object(
        Bucket=object_storage.bucket_name(bucket), Key=key
    )
    return response


async def _process(
    session: AsyncSession,
    media_id: uuid.UUID,
    settings: Settings,
    visibility: ContentVisibility = ContentVisibility.PRIVATE,
) -> ProcessedMedia:
    processed = await process_media(session, media_id, visibility=visibility, settings=settings)
    await session.commit()
    return processed


async def test_processes_an_observation_photo_privately(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    data = image_bytes(51, size=(800, 600), exif=photo_exif(gps=_POINT, orientation=6))
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=data)

    processed = await _process(session, media_id, worker_resources)

    # Orientation 6: the upright picture is portrait.
    assert (processed.width, processed.height) == (600, 800)
    assert processed.image.size == (600, 800)
    assert processed.meets_min_size
    assert processed.purpose is MediaPurpose.OBSERVATION
    assert processed.content_type == "image/jpeg"
    assert processed.embedding_model_version == "v1"
    assert len(processed.embedding) == 512
    assert processed.sha256 == compute_hashes(data, processed.image).sha256

    asset = await _row(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert (asset.width, asset.height) == (600, 800)
    assert (asset.sha256, asset.phash, asset.dhash) == (
        processed.sha256,
        processed.phash,
        processed.dhash,
    )
    assert asset.byte_size == len(data)
    assert asset.exif is not None
    assert asset.exif["gps"] == {
        "latitude": pytest.approx(_POINT[0], abs=1e-6),
        "longitude": pytest.approx(_POINT[1], abs=1e-6),
        "altitude_m": pytest.approx(_POINT[2]),
    }
    assert "SN-0042-SECRET" not in repr(asset.exif)
    assert asset.captured_at == datetime(2026, 4, 12, 7, 31, tzinfo=UTC)

    for name, longest in ((THUMBNAIL_VARIANT, 256), (DISPLAY_VARIANT, 800)):
        location = processed.variants[name]
        assert location.bucket is Bucket.ORIGINALS
        assert location.key == build_derivative_key(
            purpose="observation",
            media_id=media_id,
            variant=name,
            content_type="image/webp",
            now=asset.created_at,
        )
        assert asset.variants[name] == location.to_json()
        head = await _head(Bucket.ORIGINALS, location.key)
        assert head is not None
        assert head["ContentType"] == "image/webp"
        assert head["CacheControl"] == PRIVATE_CACHE_CONTROL
        assert await _head(Bucket.PUBLIC, location.key) is None
        body = await object_storage.get_object_bytes(
            Bucket.ORIGINALS, location.key, max_bytes=10_000_000
        )
        with Image.open(io.BytesIO(body)) as derivative:
            assert derivative.format == "WEBP"
            assert max(derivative.size) == longest
            assert len(derivative.getexif()) == 0
            assert "exif" not in derivative.info

    embedding = await session.scalar(
        sa.select(MediaEmbedding).where(MediaEmbedding.media_id == media_id)
    )
    assert embedding is not None
    assert embedding.model_version == "v1"
    assert [pytest.approx(value) for value in embedding.embedding] == list(processed.embedding)


@pytest.mark.parametrize(
    ("purpose", "visibility", "bucket"),
    [
        (MediaPurpose.OBSERVATION, ContentVisibility.PUBLIC, Bucket.PUBLIC),
        (MediaPurpose.POST, ContentVisibility.FOLLOWERS, Bucket.ORIGINALS),
        (MediaPurpose.POST, ContentVisibility.PUBLIC, Bucket.ORIGINALS),
        (MediaPurpose.AVATAR, ContentVisibility.PRIVATE, Bucket.ORIGINALS),
        (MediaPurpose.AVATAR, ContentVisibility.PUBLIC, Bucket.PUBLIC),
        (MediaPurpose.MESSAGE, ContentVisibility.PUBLIC, Bucket.ORIGINALS),
    ],
)
async def test_derivatives_go_where_the_visibility_says(
    session: AsyncSession,
    worker_resources: Settings,
    owner: User,
    *,
    purpose: MediaPurpose,
    visibility: ContentVisibility,
    bucket: Bucket,
) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id, purpose=purpose)

    processed = await _process(session, media_id, worker_resources, visibility)

    for location in processed.variants.values():
        assert location.bucket is bucket
        head = await _head(bucket, location.key)
        assert head is not None
        expected = PUBLIC_CACHE_CONTROL if bucket is Bucket.PUBLIC else PRIVATE_CACHE_CONTROL
        assert head["CacheControl"] == expected


async def test_heic_photo_is_processed(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    data = image_bytes(52, fmt="HEIF", gps=_POINT)
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, data=data, content_type="image/heic"
    )

    processed = await _process(session, media_id, worker_resources)

    assert (processed.width, processed.height) == (640, 480)
    asset = await _row(session, media_id)
    assert asset.exif is not None
    assert asset.exif["gps"]["longitude"] == pytest.approx(_POINT[1], abs=1e-6)


async def test_processing_again_is_idempotent(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=image_bytes(53))
    first = await _process(session, media_id, worker_resources)
    etags = {
        name: (await object_storage.head_object(location.bucket, location.key))
        for name, location in first.variants.items()
    }
    updated_before = (await _row(session, media_id)).variants

    # Another visibility does not move derivatives of a processed asset.
    second = await _process(session, media_id, worker_resources, ContentVisibility.PUBLIC)

    assert second == first
    assert (await _row(session, media_id)).variants == updated_before
    for name, location in second.variants.items():
        assert location.bucket is Bucket.ORIGINALS
        assert await object_storage.head_object(location.bucket, location.key) == etags[name]
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(MediaEmbedding)
        .where(MediaEmbedding.media_id == media_id)
    )
    assert count == 1


async def test_leftovers_of_a_crashed_run_in_the_other_bucket_are_removed(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id)
    asset = await _row(session, media_id)
    # An earlier run with public visibility wrote the derivatives, then crashed
    # before its commit.
    leftover = build_derivative_key(
        purpose="observation",
        media_id=media_id,
        variant=THUMBNAIL_VARIANT,
        content_type="image/webp",
        now=asset.created_at,
    )
    await object_storage.put_object(Bucket.PUBLIC, leftover, b"stale", content_type="image/webp")

    processed = await _process(session, media_id, worker_resources)

    assert processed.variants[THUMBNAIL_VARIANT] == VariantLocation(Bucket.ORIGINALS, leftover)
    assert await object_storage.head_object(Bucket.PUBLIC, leftover) is None


async def test_a_private_only_purpose_never_touches_the_public_bucket(
    session: AsyncSession, worker_resources: Settings, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post and message derivatives can only ever be in the private bucket, so processing
    them skips the clean-up of the other bucket (two storage requests per photo)."""
    media_id = await create_uploaded_media(session, owner_id=owner.id, purpose=MediaPurpose.POST)
    touched: list[Bucket] = []
    original_delete = object_storage.delete_object

    async def recording_delete(bucket: Bucket, key: str) -> None:
        touched.append(bucket)
        await original_delete(bucket, key)

    monkeypatch.setattr(object_storage, "delete_object", recording_delete)

    processed = await _process(session, media_id, worker_resources)

    assert {location.bucket for location in processed.variants.values()} == {Bucket.ORIGINALS}
    assert touched == []


async def test_small_images_do_not_meet_the_minimum_size(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, data=image_bytes(54, size=(400, 200))
    )

    processed = await _process(session, media_id, worker_resources)

    assert not processed.meets_min_size


async def _assert_rejected(
    session: AsyncSession,
    media_id: uuid.UUID,
    settings: Settings,
    explanation: str,
) -> None:
    with pytest.raises(ImageRejected) as caught:
        await process_media(
            session, media_id, visibility=ContentVisibility.PRIVATE, settings=settings
        )
    await session.rollback()
    assert caught.value.reason is RejectionReason.LOW_QUALITY
    assert caught.value.explanation == explanation
    asset = await _row(session, media_id)
    assert asset.status is MediaStatus.UPLOADED
    assert asset.variants == {}
    assert asset.sha256 is None


async def test_a_png_stored_as_jpeg_is_rejected(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, data=image_bytes(55, fmt="PNG"), content_type="image/jpeg"
    )

    await _assert_rejected(session, media_id, worker_resources, UNSUPPORTED_FORMAT)


async def test_a_decompression_bomb_is_rejected(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    buffer = io.BytesIO()
    Image.new("L", (1500, 1000), 77).save(buffer, "PNG")
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, data=buffer.getvalue(), content_type="image/png"
    )
    settings = worker_resources.model_copy(
        update={"media": worker_resources.media.model_copy(update={"max_image_pixels": 1_000_000})}
    )

    await _assert_rejected(session, media_id, settings, TOO_MANY_PIXELS)


async def test_an_original_over_the_size_limit_is_rejected(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    data = image_bytes(56)
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=data)
    settings = worker_resources.model_copy(
        update={
            "storage": worker_resources.storage.model_copy(
                update={"max_upload_bytes": len(data) - 1}
            )
        }
    )

    await _assert_rejected(session, media_id, settings, FILE_TOO_LARGE)


async def test_pending_uploads_are_not_ready(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await insert_media_asset(
        session, owner_id=owner.id, status=MediaStatus.PENDING_UPLOAD
    )

    with pytest.raises(MediaNotReadyError):
        await process_media(
            session, media_id, visibility=ContentVisibility.PRIVATE, settings=worker_resources
        )


@pytest.mark.parametrize("deleted", [False, True])
async def test_unknown_and_deleted_media_are_not_found(
    session: AsyncSession, worker_resources: Settings, owner: User, deleted: bool
) -> None:
    media_id = (
        await insert_media_asset(session, owner_id=owner.id, deleted=True)
        if deleted
        else uuid.uuid4()
    )

    with pytest.raises(MediaNotFoundError):
        await process_media(
            session, media_id, visibility=ContentVisibility.PRIVATE, settings=worker_resources
        )


async def test_the_result_matches_what_was_decoded(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=image_bytes(57))

    processed = await _process(session, media_id, worker_resources)

    reference = synthetic_picture(57)
    assert processed.image.mode == "RGB"
    assert processed.image.size == reference.size
    assert processed.image.info == {}


async def _poll(condition: Callable[[], Awaitable[bool]], *, attempts: int = 600) -> None:
    """Wait until ``condition()`` holds (every 50 ms, 30 s at most)."""
    for _ in range(attempts):
        if await condition():
            return
        await asyncio.sleep(0.05)
    pytest.fail("the condition was not reached in time")


async def _waits_for_a_visibility_lock(session: AsyncSession) -> bool:
    waiting = await session.scalar(
        sa.text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
            "AND classid::bigint = CAST(:lock_class AS bigint)"
        ),
        {"lock_class": 0x4D454449},
    )
    await session.commit()
    return bool(waiting)


async def test_a_stale_processing_never_undoes_a_concurrent_publication(
    session: AsyncSession,
    worker_resources: Settings,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two deliveries of one verification: the stale one is still writing its
    # private derivatives while the other one processes, is verified and
    # publishes the photo.
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=image_bytes(58))
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    stale = contextvars.ContextVar("stale", default=False)
    paused = asyncio.Event()
    release = asyncio.Event()
    delete_object = object_storage.delete_object

    async def pause_the_stale_attempt(bucket: Bucket, key: str, *args: Any, **kwargs: Any) -> Any:
        # The stale attempt has written its derivatives to the private bucket
        # and is about to remove copies of the same keys from the public one.
        if stale.get() and bucket is Bucket.PUBLIC and not paused.is_set():
            paused.set()
            await release.wait()
        return await delete_object(bucket, key, *args, **kwargs)

    monkeypatch.setattr(object_storage, "delete_object", pause_the_stale_attempt)

    async def stale_attempt() -> None:
        stale.set(True)
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as own:
            await process_media(
                own, media_id, visibility=ContentVisibility.PRIVATE, settings=worker_resources
            )
            await own.commit()

    async def winning_attempt() -> None:
        async with AsyncSession(engine, expire_on_commit=False, autoflush=False) as own:
            await process_media(
                own, media_id, visibility=ContentVisibility.PRIVATE, settings=worker_resources
            )
            await own.commit()
            await set_visibility(own, media_id, ContentVisibility.PUBLIC)

    try:
        first = asyncio.create_task(stale_attempt())
        await asyncio.wait_for(paused.wait(), 30)
        second = asyncio.create_task(winning_attempt())

        async def winner_done_or_waiting() -> bool:
            return second.done() or await _waits_for_a_visibility_lock(session)

        # The winner either runs to its end meanwhile or waits for the lock
        # the stale attempt holds while it writes.
        await _poll(winner_done_or_waiting)
        release.set()
        await asyncio.wait_for(first, 30)
        await asyncio.wait_for(second, 30)
    finally:
        release.set()
        await engine.dispose()

    variants = parse_variants((await _row(session, media_id)).variants)
    assert set(variants) == {THUMBNAIL_VARIANT, DISPLAY_VARIANT}
    for location in variants.values():
        # Published, and every object exists exactly where the row says.
        assert location.bucket is Bucket.PUBLIC
        assert await object_storage.head_object(Bucket.PUBLIC, location.key) is not None
        assert await object_storage.head_object(Bucket.ORIGINALS, location.key) is None


async def test_processing_writes_nothing_while_a_visibility_change_holds_the_lock(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id, data=image_bytes(59))
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    object_id = zlib.crc32(media_id.bytes) - (1 << 31)

    try:
        async with (
            engine.connect() as holder,
            AsyncSession(engine, expire_on_commit=False, autoflush=False) as worker,
        ):
            transaction = await holder.begin()
            await holder.execute(sa.select(sa.func.pg_advisory_xact_lock(0x4D454449, object_id)))
            processing = asyncio.create_task(_process(worker, media_id, worker_resources))
            await _poll(lambda: _waits_for_a_visibility_lock(session))

            assert not processing.done()
            assert (await _row(session, media_id)).variants == {}
            await transaction.commit()
            processed = await asyncio.wait_for(processing, 30)
    finally:
        await engine.dispose()

    assert (await _row(session, media_id)).status is MediaStatus.PROCESSED
    for location in processed.variants.values():
        assert location.bucket is Bucket.ORIGINALS
        assert await object_storage.head_object(Bucket.ORIGINALS, location.key) is not None
