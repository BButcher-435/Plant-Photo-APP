"""``set_visibility`` moves derivatives between buckets; briefs and URLs follow them."""

from __future__ import annotations

import asyncio
import uuid
import zlib
from datetime import UTC, datetime
from typing import Any, cast

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.core.enums import ContentVisibility
from app.core.storage import Bucket, object_storage
from app.modules.auth.models import User
from app.modules.media import service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.media.processing import ProcessedMedia
from app.modules.media.service import (
    PRIVATE_CACHE_CONTROL,
    PUBLIC_CACHE_CONTROL,
    MediaChangedError,
    MediaNotFoundError,
    set_visibility,
)
from tests.factories.media import create_processed_media, create_uploaded_media

pytestmark = pytest.mark.usefixtures("worker_resources")


async def _processed(
    session: AsyncSession,
    owner: User,
    settings: Settings,
    *,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    seed: int = 90,
) -> ProcessedMedia:
    return await create_processed_media(
        session, owner_id=owner.id, purpose=purpose, seed=seed, settings=settings
    )


async def _metadata(bucket: Bucket, key: str) -> dict[str, Any] | None:
    if await object_storage.head_object(bucket, key) is None:
        return None
    response: dict[str, Any] = await object_storage.client.head_object(
        Bucket=object_storage.bucket_name(bucket), Key=key
    )
    return response


async def _brief(session: AsyncSession, media_id: uuid.UUID) -> service.MediaBrief:
    brief = await service.get_media_brief(session, media_id)
    await session.commit()
    assert brief is not None
    return brief


async def _assert_stored_in(brief: service.MediaBrief, bucket: Bucket) -> None:
    other = Bucket.ORIGINALS if bucket is Bucket.PUBLIC else Bucket.PUBLIC
    expected = PUBLIC_CACHE_CONTROL if bucket is Bucket.PUBLIC else PRIVATE_CACHE_CONTROL
    assert brief.variant_buckets == {bucket}
    for location in brief.variants.values():
        metadata = await _metadata(bucket, location.key)
        assert metadata is not None, location
        assert metadata["ContentType"] == "image/webp"
        assert metadata["CacheControl"] == expected
        assert await object_storage.head_object(other, location.key) is None


async def _get(url: str) -> httpx.Response:
    async with httpx.AsyncClient(trust_env=False) as http:
        return await http.get(url)


async def test_publishing_moves_derivatives_to_the_public_bucket(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    await _assert_stored_in(await _brief(session, processed.media_id), Bucket.ORIGINALS)

    moved = await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)

    assert moved
    brief = await _brief(session, processed.media_id)
    await _assert_stored_in(brief, Bucket.PUBLIC)
    for name, location in brief.variants.items():
        assert location.key == processed.variants[name].key
        url = await service.variant_url(brief, name)
        assert url == object_storage.public_url(location.key)
        response = await _get(url)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == PUBLIC_CACHE_CONTROL


async def test_publishing_twice_changes_nothing(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    assert await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    brief = await _brief(session, processed.media_id)
    before = {
        name: await object_storage.head_object(Bucket.PUBLIC, location.key)
        for name, location in brief.variants.items()
    }

    assert not await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)

    after = await _brief(session, processed.media_id)
    assert after.variants == brief.variants
    for name, location in after.variants.items():
        assert await object_storage.head_object(Bucket.PUBLIC, location.key) == before[name]


async def test_making_content_private_again_removes_the_public_copies(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    public_urls = [object_storage.public_url(loc.key) for loc in processed.variants.values()]

    moved = await set_visibility(session, processed.media_id, ContentVisibility.PRIVATE)

    assert moved
    brief = await _brief(session, processed.media_id)
    await _assert_stored_in(brief, Bucket.ORIGINALS)
    for url in public_urls:
        assert (await _get(url)).status_code != 200
    presigned = await service.variant_url(brief, "thumb_256", ttl_seconds=60)
    assert presigned is not None
    assert presigned not in public_urls
    assert (await _get(presigned)).status_code == 200


async def test_a_repeated_call_removes_leftovers_of_a_failed_delete(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    for location in processed.variants.values():
        await object_storage.put_object(
            Bucket.PUBLIC, location.key, b"stale", content_type="image/webp"
        )

    moved = await set_visibility(session, processed.media_id, ContentVisibility.PRIVATE)

    assert not moved
    await _assert_stored_in(await _brief(session, processed.media_id), Bucket.ORIGINALS)


async def test_unprocessed_media_has_nothing_to_move(session: AsyncSession, owner: User) -> None:
    media_id = await create_uploaded_media(session, owner_id=owner.id)

    assert not await set_visibility(session, media_id, ContentVisibility.PUBLIC)


async def test_message_photos_never_become_public(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources, purpose=MediaPurpose.MESSAGE)

    assert not await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)

    await _assert_stored_in(await _brief(session, processed.media_id), Bucket.ORIGINALS)


async def test_unknown_media_is_not_found(session: AsyncSession) -> None:
    with pytest.raises(MediaNotFoundError):
        await set_visibility(session, uuid.uuid4(), ContentVisibility.PRIVATE)


async def test_deleted_media_is_never_published_but_can_be_hidden(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    await session.execute(
        sa.update(MediaAsset)
        .where(MediaAsset.id == processed.media_id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()

    assert await set_visibility(session, processed.media_id, ContentVisibility.PRIVATE)
    with pytest.raises(MediaNotFoundError):
        await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)

    keys = [location.key for location in processed.variants.values()]
    for key in keys:
        assert await object_storage.head_object(Bucket.PUBLIC, key) is None
        assert await object_storage.head_object(Bucket.ORIGINALS, key) is not None


async def test_concurrent_opposite_moves_leave_a_consistent_state(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    try:
        for _ in range(8):
            async with (
                AsyncSession(engine, expire_on_commit=False) as first,
                AsyncSession(engine, expire_on_commit=False) as second,
            ):
                await asyncio.gather(
                    set_visibility(first, processed.media_id, ContentVisibility.PUBLIC),
                    set_visibility(second, processed.media_id, ContentVisibility.PRIVATE),
                )
            brief = await _brief(session, processed.media_id)
            # Whichever ran last won, completely: every object is where the
            # row says, and nowhere else.
            (bucket,) = brief.variant_buckets
            await _assert_stored_in(brief, bucket)
    finally:
        await engine.dispose()


async def test_visibility_changes_of_one_asset_are_serialised(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await _processed(session, owner, worker_resources)
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    object_id = zlib.crc32(processed.media_id.bytes) - (1 << 31)
    try:
        async with engine.connect() as holder:
            transaction = await holder.begin()
            await holder.execute(sa.select(sa.func.pg_advisory_xact_lock(0x4D454449, object_id)))
            change = asyncio.create_task(
                set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
            )
            await asyncio.sleep(0.5)
            assert not change.done()
            await transaction.commit()
            assert await asyncio.wait_for(change, timeout=10)
    finally:
        await engine.dispose()


async def test_a_concurrent_change_of_the_variants_is_reported(
    session: AsyncSession,
    worker_resources: Settings,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processed = await _processed(session, owner, worker_resources)
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    rewritten = {"thumb_256": {"bucket": "originals", "key": "derived/other/thumb_256.webp"}}
    copy_object = object_storage.copy_object

    async def copy_then_change_row(*args: Any, **kwargs: Any) -> None:
        await copy_object(*args, **kwargs)
        async with engine.begin() as connection:
            await connection.execute(
                sa.update(MediaAsset)
                .where(MediaAsset.id == processed.media_id)
                .values(variants=rewritten)
            )

    monkeypatch.setattr(object_storage, "copy_object", copy_then_change_row)
    try:
        with pytest.raises(MediaChangedError):
            await set_visibility(session, processed.media_id, ContentVisibility.PUBLIC)
    finally:
        await engine.dispose()

    asset = await session.get(MediaAsset, processed.media_id, populate_existing=True)
    assert asset is not None
    assert asset.variants == rewritten


async def test_briefs_skip_unknown_and_deleted_media(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    kept = await _processed(session, owner, worker_resources, seed=91)
    deleted = await _processed(session, owner, worker_resources, seed=92)
    await session.execute(
        sa.update(MediaAsset)
        .where(MediaAsset.id == deleted.media_id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()

    briefs = await service.get_media_briefs(
        session, [kept.media_id, deleted.media_id, uuid.uuid4()]
    )

    assert set(briefs) == {kept.media_id}
    brief = briefs[kept.media_id]
    assert brief.status is MediaStatus.PROCESSED
    assert (brief.width, brief.height) == (640, 480)
    assert (brief.sha256, brief.phash, brief.dhash) == (kept.sha256, kept.phash, kept.dhash)
    assert brief.variants == kept.variants
    assert not hasattr(brief, "exif")


async def test_briefs_of_nothing_run_no_query() -> None:
    assert await service.get_media_briefs(cast(AsyncSession, object()), []) == {}


async def _visibility_locks(session: AsyncSession) -> int:
    """Advisory locks of the visibility lock class currently held or awaited."""
    count = await session.scalar(
        sa.text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND classid::bigint = CAST(:lock_class AS bigint)"
        ),
        {"lock_class": 0x4D454449},
    )
    await session.commit()
    return int(count or 0)


def _single_connection_engine(settings: Settings) -> Any:
    database = settings.database.model_copy(
        update={"pool_size": 1, "max_overflow": 0, "pool_timeout_seconds": 5}
    )
    return create_engine(database, application_name="circuif-tests")


async def test_a_visibility_change_needs_a_single_pooled_connection(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = [await _processed(session, owner, worker_resources, seed=s) for s in (93, 94, 95)]
    engine = _single_connection_engine(worker_resources)

    async def publish(media_id: uuid.UUID) -> bool:
        async with AsyncSession(engine, expire_on_commit=False) as own:
            return await set_visibility(own, media_id, ContentVisibility.PUBLIC)

    try:
        # A caller whose session still holds its connection (it read the
        # observation first, like sync_media_visibility).
        async with AsyncSession(engine, expire_on_commit=False) as busy:
            await busy.execute(sa.select(1))
            assert await set_visibility(busy, processed[0].media_id, ContentVisibility.PUBLIC)
        # Concurrent calls take turns on the one connection instead of each
        # holding one while waiting for a second.
        moved = await asyncio.gather(
            publish(processed[1].media_id),
            publish(processed[2].media_id),
            publish(processed[0].media_id),
        )
        assert moved == [True, True, False]
        assert engine.pool.checkedout() == 0
    finally:
        await engine.dispose()

    assert await _visibility_locks(session) == 0
    for item in processed:
        await _assert_stored_in(await _brief(session, item.media_id), Bucket.PUBLIC)


async def test_a_failed_change_releases_the_lock_and_returns_the_connection(
    session: AsyncSession, worker_resources: Settings
) -> None:
    engine = _single_connection_engine(worker_resources)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as own:
            with pytest.raises(MediaNotFoundError):
                await set_visibility(own, uuid.uuid4(), ContentVisibility.PUBLIC)
        assert await _visibility_locks(session) == 0
        # The connection went back to the pool (it was not discarded).
        assert engine.pool.checkedin() == 1
    finally:
        await engine.dispose()


async def test_a_cancelled_change_never_leaves_its_lock_behind(
    session: AsyncSession,
    worker_resources: Settings,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processed = await _processed(session, owner, worker_resources)
    engine = _single_connection_engine(worker_resources)
    copying = asyncio.Event()
    copy_object = object_storage.copy_object

    async def hanging_copy(*args: Any, **kwargs: Any) -> None:
        copying.set()
        await asyncio.sleep(60)

    async def released() -> bool:
        return await _visibility_locks(session) == 0

    monkeypatch.setattr(object_storage, "copy_object", hanging_copy)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as own:
            change = asyncio.create_task(
                set_visibility(own, processed.media_id, ContentVisibility.PUBLIC)
            )
            await asyncio.wait_for(copying.wait(), 10)
            assert await _visibility_locks(session) == 1
            change.cancel()
            with pytest.raises(asyncio.CancelledError):
                await change
        # The connection holding the lock was discarded, which ends the lock.
        for _ in range(200):
            if await released():
                break
            await asyncio.sleep(0.05)
        assert await released()
        monkeypatch.setattr(object_storage, "copy_object", copy_object)
        async with AsyncSession(engine, expire_on_commit=False) as own:
            assert await set_visibility(own, processed.media_id, ContentVisibility.PUBLIC)
    finally:
        await engine.dispose()

    assert await _visibility_locks(session) == 0
    await _assert_stored_in(await _brief(session, processed.media_id), Bucket.PUBLIC)
