"""Phase 4 media lifecycle against PostgreSQL and object storage.

Processing without EXIF or embedding, attachment, discarding, the object
purges of the media GC, purged originals and the per-purpose upload cap.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility
from app.core.moderation import ContentSurface
from app.core.storage import Bucket, KeySpace, object_storage
from app.modules.auth.models import User
from app.modules.media import service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding
from app.modules.media.processing import image_subject, process_media
from app.modules.media.service import (
    DISPLAY_VARIANT,
    THUMBNAIL_VARIANT,
    VARIANT_NAMES,
    MediaNotFoundError,
    MediaNotReadyError,
    UploadTooLargeError,
    parse_variants,
)
from app.workers.maintenance import media_gc_run
from tests.factories.auth import auth_headers
from tests.factories.media import (
    create_processed_media,
    create_uploaded_media,
    image_bytes,
    insert_media_asset,
)
from tests.locks import backend_pid, wait_until_blocked

pytestmark = pytest.mark.usefixtures("worker_resources")

_GPS = (38.6123, 27.4321, 512.5)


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


async def _exists(bucket: Bucket, key: str) -> bool:
    return await object_storage.head_object(bucket, key) is not None


async def _embeddings(session: AsyncSession, media_id: uuid.UUID) -> int:
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(MediaEmbedding)
        .where(MediaEmbedding.media_id == media_id)
    )
    await session.commit()
    return int(count or 0)


async def _set(session: AsyncSession, media_id: uuid.UUID, **values: object) -> None:
    await session.execute(sa.update(MediaAsset).where(MediaAsset.id == media_id).values(**values))
    await session.commit()


# --- Processing without EXIF and embedding ----------------------------------------


async def test_post_photos_are_processed_without_exif_or_embedding(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    media_id = await create_uploaded_media(
        session, owner_id=owner.id, purpose=MediaPurpose.POST, data=image_bytes(71, gps=_GPS)
    )

    processed = await process_media(
        session,
        media_id,
        visibility=ContentVisibility.PRIVATE,
        settings=worker_resources,
        store_exif=False,
        store_embedding=False,
    )
    await session.commit()
    asset = await _row(session, media_id)

    assert asset.status is MediaStatus.PROCESSED
    assert asset.exif is None
    assert asset.captured_at is None
    assert asset.sha256 == processed.sha256
    assert await _embeddings(session, media_id) == 0
    # The embedding is still computed and returned.
    assert len(processed.embedding) > 0
    assert {location.bucket for location in processed.variants.values()} == {Bucket.ORIGINALS}
    subject = image_subject(processed, surface=ContentSurface.POST, author_id=owner.id)
    assert (subject.media_id, subject.sha256, subject.width) == (
        media_id,
        processed.sha256,
        processed.width,
    )


async def test_observation_photos_keep_exif_and_embedding_by_default(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await create_processed_media(
        session, owner_id=owner.id, data=image_bytes(72, gps=_GPS), settings=worker_resources
    )
    asset = await _row(session, processed.media_id)

    assert asset.exif is not None
    assert await _embeddings(session, processed.media_id) == 1


# --- Upload cap ---------------------------------------------------------------------


async def test_create_upload_caps_at_the_smaller_limit(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    storage_cap = worker_resources.storage.max_upload_bytes
    owner_id = owner.id

    ticket = await service.create_upload(
        session,
        owner_id=owner_id,
        purpose=MediaPurpose.AVATAR,
        content_type="image/jpeg",
        byte_size=2048,
        max_bytes=2048,
    )
    await session.rollback()
    assert ticket.max_bytes == 2048
    with pytest.raises(UploadTooLargeError) as caught:
        await service.create_upload(
            session,
            owner_id=owner_id,
            purpose=MediaPurpose.AVATAR,
            content_type="image/jpeg",
            byte_size=2049,
            max_bytes=2048,
        )
    assert caught.value.extensions == {"max_bytes": 2048}
    with pytest.raises(UploadTooLargeError) as caught:
        await service.create_upload(
            session,
            owner_id=owner_id,
            purpose=MediaPurpose.POST,
            content_type="image/jpeg",
            byte_size=storage_cap + 1,
            max_bytes=storage_cap * 2,
        )
    assert caught.value.extensions == {"max_bytes": storage_cap}
    await session.rollback()


async def test_avatar_uploads_are_capped_by_the_account_setting(
    client: httpx.AsyncClient, api_settings: Settings, owner: User
) -> None:
    headers = auth_headers(api_settings, owner)
    size = api_settings.account.avatar_max_bytes + 1

    avatar = await client.post(
        "/api/v1/media/uploads",
        headers=headers,
        json={"purpose": "avatar", "content_type": "image/jpeg", "byte_size": size},
    )
    post = await client.post(
        "/api/v1/media/uploads",
        headers=headers,
        json={"purpose": "post", "content_type": "image/jpeg", "byte_size": size},
    )

    assert avatar.status_code == 422
    assert avatar.json()["code"] == "upload_too_large"
    assert avatar.json()["max_bytes"] == api_settings.account.avatar_max_bytes
    assert post.status_code == 201


# --- Attachment and discarding ------------------------------------------------------


async def test_mark_attached_sets_the_marker_once(session: AsyncSession, owner: User) -> None:
    first = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)
    second = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)

    async with db.sessionmaker() as attaching:
        await service.mark_attached(attaching, [first])
        await attaching.commit()
    attached_at = (await _row(session, first)).attached_at
    async with db.sessionmaker() as attaching:
        await service.mark_attached(attaching, [first, second])
        await attaching.commit()

    assert attached_at is not None
    assert (await _row(session, first)).attached_at == attached_at
    assert (await _row(session, second)).attached_at is not None


async def test_mark_attached_refuses_unknown_and_deleted_media(
    session: AsyncSession, owner: User
) -> None:
    live = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)
    deleted = await insert_media_asset(
        session,
        purpose=MediaPurpose.POST,
        owner_id=owner.id,
        status=MediaStatus.DELETED,
        deleted=True,
    )

    for ids in ([live, uuid.uuid4()], [live, deleted]):
        async with db.sessionmaker() as attaching:
            with pytest.raises(MediaNotFoundError):
                await service.mark_attached(attaching, ids)
            await attaching.rollback()

    assert (await _row(session, live)).attached_at is None


async def test_discard_media_hides_the_asset_in_the_callers_transaction(
    session: AsyncSession, owner: User
) -> None:
    media_id = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)

    async with db.sessionmaker() as discarding:
        assert await service.discard_media(discarding, [media_id]) == 1
        assert await service.discard_media(discarding, [media_id]) == 0
        await discarding.rollback()
    assert (await _row(session, media_id)).status is MediaStatus.PROCESSED

    async with db.sessionmaker() as discarding:
        assert await service.discard_media(discarding, [media_id, uuid.uuid4()]) == 1
        await discarding.commit()
    asset = await _row(session, media_id)
    assert asset.status is MediaStatus.DELETED
    assert asset.deleted_at is not None
    assert asset.objects_purged_at is None
    assert await service.get_media_brief(session, media_id) is None


async def test_discard_unattached_media_skips_attached_ones(
    session: AsyncSession, owner: User
) -> None:
    attached = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)
    free = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)
    await _set(session, attached, attached_at=datetime.now(UTC))

    async with db.sessionmaker() as discarding:
        assert await service.discard_unattached_media(discarding, [attached, free]) == 1
        await discarding.commit()

    assert (await _row(session, attached)).status is MediaStatus.PROCESSED
    assert (await _row(session, free)).status is MediaStatus.DELETED


async def test_an_attach_committed_first_wins_over_a_failing_request(
    session: AsyncSession, owner: User
) -> None:
    media_id = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)

    async with db.sessionmaker() as attaching, db.sessionmaker() as discarding:
        await service.mark_attached(attaching, [media_id])

        async def discard() -> object:
            discarded = await service.discard_unattached_media(discarding, [media_id])
            await discarding.commit()
            return discarded

        task: asyncio.Task[object] = asyncio.create_task(discard())
        await wait_until_blocked(session, task, holder_pid=await backend_pid(attaching))
        await attaching.commit()
        assert await task == 0

    asset = await _row(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert asset.attached_at is not None


async def test_a_discard_committed_first_makes_the_attach_fail(
    session: AsyncSession, owner: User
) -> None:
    media_id = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)

    async with db.sessionmaker() as attaching, db.sessionmaker() as discarding:
        assert await service.discard_unattached_media(discarding, [media_id]) == 1

        async def attach() -> object:
            await service.mark_attached(attaching, [media_id])
            return None

        task: asyncio.Task[object] = asyncio.create_task(attach())
        await wait_until_blocked(session, task, holder_pid=await backend_pid(discarding))
        await discarding.commit()
        with pytest.raises(MediaNotFoundError):
            await task
        await attaching.rollback()

    asset = await _row(session, media_id)
    assert asset.status is MediaStatus.DELETED
    assert asset.attached_at is None


# --- Purging --------------------------------------------------------------------------


async def test_purge_discarded_media_removes_every_object_and_keeps_the_row(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await create_processed_media(
        session,
        owner_id=owner.id,
        purpose=MediaPurpose.POST,
        data=image_bytes(73, gps=_GPS),
        settings=worker_resources,
    )
    media_id = processed.media_id
    asset = await _row(session, media_id)
    original = asset.object_key
    keys = [location.key for location in processed.variants.values()]
    # A leftover of an interrupted move in the other bucket.
    await object_storage.put_object(Bucket.PUBLIC, keys[0], b"stale", content_type="image/webp")
    async with db.sessionmaker() as discarding:
        await service.discard_media(discarding, [media_id])
        await discarding.commit()

    purged = await service.purge_discarded_media(db.sessionmaker, batch_size=10)
    again = await service.purge_discarded_media(db.sessionmaker, batch_size=10)
    asset = await _row(session, media_id)

    assert (purged, again) == (1, 0)
    assert not await _exists(Bucket.ORIGINALS, original)
    for key in keys:
        assert not await _exists(Bucket.ORIGINALS, key)
        assert not await _exists(Bucket.PUBLIC, key)
    assert asset.status is MediaStatus.DELETED
    assert asset.objects_purged_at is not None
    assert asset.variants == {}
    assert (asset.exif, asset.captured_at, asset.sha256, asset.phash, asset.dhash) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert await _embeddings(session, media_id) == 0


async def test_purge_discarded_media_can_target_given_media(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    wanted = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.AVATAR, seed=74, settings=worker_resources
    )
    other = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.AVATAR, seed=75, settings=worker_resources
    )
    async with db.sessionmaker() as discarding:
        await service.discard_media(discarding, [wanted.media_id, other.media_id])
        await discarding.commit()

    assert await service.purge_discarded_media(db.sessionmaker, batch_size=10, media_ids=[]) == 0
    purged = await service.purge_discarded_media(
        db.sessionmaker, batch_size=10, media_ids=[wanted.media_id]
    )

    assert purged == 1
    assert (await _row(session, wanted.media_id)).objects_purged_at is not None
    assert (await _row(session, other.media_id)).objects_purged_at is None
    for location in other.variants.values():
        assert await _exists(location.bucket, location.key)


async def test_purge_original_keeps_only_the_derivatives(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await create_processed_media(
        session,
        owner_id=owner.id,
        purpose=MediaPurpose.MESSAGE,
        data=image_bytes(76, gps=_GPS),
        settings=worker_resources,
    )
    original = (await _row(session, processed.media_id)).object_key

    assert await service.purge_original(db.sessionmaker, processed.media_id) is True
    assert await service.purge_original(db.sessionmaker, processed.media_id) is False
    asset = await _row(session, processed.media_id)

    assert original.startswith(f"{KeySpace.INGESTED}/")
    assert not await _exists(Bucket.ORIGINALS, original)
    assert asset.original_purged_at is not None
    assert (asset.exif, asset.captured_at) == (None, None)
    assert asset.status is MediaStatus.PROCESSED
    for location in processed.variants.values():
        assert await _exists(location.bucket, location.key)
    assert await service.purge_original(db.sessionmaker, uuid.uuid4()) is False


async def test_purge_original_refuses_media_without_complete_derivatives(
    session: AsyncSession, owner: User
) -> None:
    uploaded = await create_uploaded_media(session, owner_id=owner.id, purpose=MediaPurpose.POST)
    original = (await _row(session, uploaded)).object_key

    assert await service.purge_original(db.sessionmaker, uploaded) is False
    assert await _exists(Bucket.ORIGINALS, original)


async def test_processing_a_purged_original_reuses_complete_derivatives(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await create_processed_media(
        session,
        owner_id=owner.id,
        purpose=MediaPurpose.POST,
        seed=77,
        settings=worker_resources,
        store_exif=False,
        store_embedding=False,
    )
    assert await service.purge_original(db.sessionmaker, processed.media_id) is True

    again = await process_media(
        session, processed.media_id, visibility=ContentVisibility.PRIVATE, settings=worker_resources
    )
    await session.commit()

    assert (again.sha256, again.phash, again.dhash) == (
        processed.sha256,
        processed.phash,
        processed.dhash,
    )
    assert again.variants == processed.variants
    assert again.image.size[0] > 0


async def test_processing_a_purged_original_without_derivatives_is_not_ready(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    processed = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.POST, seed=78, settings=worker_resources
    )
    assert await service.purge_original(db.sessionmaker, processed.media_id) is True
    await _set(session, processed.media_id, variants={})

    with pytest.raises(MediaNotReadyError):
        await process_media(
            session,
            processed.media_id,
            visibility=ContentVisibility.PRIVATE,
            settings=worker_resources,
        )
    await session.rollback()


# --- Garbage collection jobs ----------------------------------------------------------


async def test_orphaned_uploads_are_discarded_after_the_grace(
    session: AsyncSession, owner: User
) -> None:
    old = datetime.now(UTC) - timedelta(days=2)
    orphans = {
        purpose: await insert_media_asset(session, purpose=purpose, owner_id=owner.id)
        for purpose in (MediaPurpose.POST, MediaPurpose.MESSAGE, MediaPurpose.AVATAR)
    }
    attached = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=owner.id)
    young = await insert_media_asset(session, purpose=MediaPurpose.MESSAGE, owner_id=owner.id)
    observation = await insert_media_asset(
        session, purpose=MediaPurpose.OBSERVATION, owner_id=owner.id
    )
    for media_id in (*orphans.values(), attached, observation):
        await _set(session, media_id, created_at=old)
    await _set(session, attached, attached_at=old)

    discarded = await service.discard_orphaned_media(
        db.sessionmaker, created_before=datetime.now(UTC) - timedelta(days=1), batch_size=2
    )

    assert discarded == 3
    for media_id in orphans.values():
        assert (await _row(session, media_id)).status is MediaStatus.DELETED
    for media_id in (attached, young, observation):
        assert (await _row(session, media_id)).status is MediaStatus.PROCESSED


async def test_attached_originals_are_purged_after_attachment(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    due = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.POST, seed=79, settings=worker_resources
    )
    recent = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.POST, seed=80, settings=worker_resources
    )
    observation = await create_processed_media(
        session, owner_id=owner.id, seed=81, settings=worker_resources
    )
    old = datetime.now(UTC) - timedelta(hours=1)
    await _set(session, due.media_id, attached_at=old)
    await _set(session, observation.media_id, attached_at=old)
    await _set(session, recent.media_id, attached_at=datetime.now(UTC))
    due_original = (await _row(session, due.media_id)).object_key

    purged = await service.purge_attached_originals(
        db.sessionmaker, attached_before=datetime.now(UTC) - timedelta(minutes=10), batch_size=1
    )

    assert purged == 1
    assert not await _exists(Bucket.ORIGINALS, due_original)
    assert (await _row(session, due.media_id)).original_purged_at is not None
    assert (await _row(session, recent.media_id)).original_purged_at is None
    assert (await _row(session, observation.media_id)).original_purged_at is None
    for name in VARIANT_NAMES:
        location = due.variants[name]
        assert await _exists(location.bucket, location.key)


async def test_one_gc_tick_runs_every_job(
    session: AsyncSession, worker_resources: Settings, owner: User
) -> None:
    orphan = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.MESSAGE, seed=82, settings=worker_resources
    )
    attached = await create_processed_media(
        session, owner_id=owner.id, purpose=MediaPurpose.AVATAR, seed=83, settings=worker_resources
    )
    long_ago = datetime.now(UTC) - timedelta(days=3)
    await _set(session, orphan.media_id, created_at=long_ago)
    await _set(session, attached.media_id, attached_at=long_ago)

    counts = await media_gc_run(worker_resources)

    assert counts == {"discarded": 1, "originals_purged": 1, "objects_purged": 1}
    orphan_row = await _row(session, orphan.media_id)
    assert orphan_row.status is MediaStatus.DELETED
    assert orphan_row.objects_purged_at is not None
    assert (await _row(session, attached.media_id)).original_purged_at is not None
    thumb = parse_variants((await _row(session, attached.media_id)).variants)[THUMBNAIL_VARIANT]
    assert await _exists(thumb.bucket, thumb.key)
    assert DISPLAY_VARIANT in attached.variants
