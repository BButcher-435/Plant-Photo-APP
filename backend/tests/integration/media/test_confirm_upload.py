"""``confirm_upload``: promotion, idempotency, crash recovery and storage outcomes."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.core.storage import (
    Bucket,
    ObjectInfo,
    UploadChangedError,
    ingested_key,
    object_storage,
)
from app.modules.auth.models import User
from app.modules.media import service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.media.service import (
    MediaNotFoundError,
    UploadChangedConflictError,
    UploadInvalidError,
    UploadMissingError,
    UploadTicket,
)
from tests.factories.media import image_bytes
from tests.integration.conftest import UploadToPresigned

pytestmark = pytest.mark.usefixtures("worker_resources")

_DATA = image_bytes(41)


async def _pending(
    session: AsyncSession,
    owner: User,
    *,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
    data: bytes = _DATA,
) -> UploadTicket:
    ticket = await service.create_upload(
        session, owner_id=owner.id, purpose=purpose, content_type="image/jpeg", byte_size=len(data)
    )
    await session.commit()
    return ticket


async def _uploaded(
    session: AsyncSession, owner: User, upload_to_presigned: UploadToPresigned
) -> UploadTicket:
    ticket = await _pending(session, owner)
    await upload_to_presigned(ticket.upload, _DATA, "image/jpeg")
    return ticket


async def _row(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    await session.commit()
    return asset


async def _confirm(
    session: AsyncSession,
    ticket: UploadTicket,
    owner: User,
    purpose: MediaPurpose = MediaPurpose.OBSERVATION,
) -> service.MediaBrief:
    return await service.confirm_upload(
        session, media_id=ticket.media_id, owner_id=owner.id, purpose=purpose
    )


async def test_confirm_promotes_the_upload(
    session: AsyncSession, owner: User, upload_to_presigned: UploadToPresigned
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)

    brief = await _confirm(session, ticket, owner)

    assert brief.id == ticket.media_id
    assert brief.status is MediaStatus.UPLOADED
    assert brief.owner_id == owner.id
    assert brief.purpose is MediaPurpose.OBSERVATION
    assert brief.content_type == "image/jpeg"
    asset = await _row(session, ticket.media_id)
    assert asset.object_key == ingested_key(ticket.upload.key)
    assert asset.byte_size == len(_DATA)
    assert await object_storage.head_object(Bucket.ORIGINALS, ticket.upload.key) is None
    stored = await object_storage.get_object_bytes(
        Bucket.ORIGINALS, asset.object_key, max_bytes=len(_DATA)
    )
    assert stored == _DATA


async def test_confirm_is_idempotent_without_touching_storage(
    session: AsyncSession,
    owner: User,
    upload_to_presigned: UploadToPresigned,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)
    first = await _confirm(session, ticket, owner)

    async def must_not_promote(upload_key: str) -> ObjectInfo:
        raise AssertionError("an uploaded asset is not promoted again")

    monkeypatch.setattr(object_storage, "promote_upload", must_not_promote)
    second = await _confirm(session, ticket, owner)

    assert second == first


async def test_promotion_that_was_never_committed_is_recovered(
    session: AsyncSession, owner: User, upload_to_presigned: UploadToPresigned
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)
    # An earlier request promoted the upload and crashed before its UPDATE.
    await object_storage.promote_upload(ticket.upload.key)
    assert (await _row(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD

    brief = await _confirm(session, ticket, owner)

    assert brief.status is MediaStatus.UPLOADED
    asset = await _row(session, ticket.media_id)
    assert asset.object_key == ingested_key(ticket.upload.key)
    assert asset.byte_size == len(_DATA)


async def test_concurrent_confirmations_agree(
    session: AsyncSession,
    owner: User,
    upload_to_presigned: UploadToPresigned,
    worker_resources: Settings,
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)
    engine = create_engine(
        worker_resources.database, application_name="circuif-tests", null_pool=True
    )
    try:
        async with (
            AsyncSession(engine, expire_on_commit=False) as first,
            AsyncSession(engine, expire_on_commit=False) as second,
        ):
            results = await asyncio.gather(
                _confirm(first, ticket, owner),
                _confirm(second, ticket, owner),
                return_exceptions=True,
            )
    finally:
        await engine.dispose()

    assert all(isinstance(result, service.MediaBrief) for result in results), results
    assert {result.status for result in results if isinstance(result, service.MediaBrief)} == {
        MediaStatus.UPLOADED
    }
    assert (await _row(session, ticket.media_id)).object_key == ingested_key(ticket.upload.key)


async def test_other_owner_or_purpose_is_not_found(
    session: AsyncSession,
    owner: User,
    other_user: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)

    with pytest.raises(MediaNotFoundError):
        await _confirm(session, ticket, other_user)
    with pytest.raises(MediaNotFoundError):
        await _confirm(session, ticket, owner, MediaPurpose.POST)
    with pytest.raises(MediaNotFoundError):
        await service.confirm_upload(
            session, media_id=uuid.uuid4(), owner_id=owner.id, purpose=MediaPurpose.OBSERVATION
        )
    # Nothing was promoted by the refused attempts.
    assert (await _row(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD


@pytest.mark.parametrize(
    "status", [MediaStatus.FAILED, MediaStatus.QUARANTINED, MediaStatus.DELETED]
)
async def test_unusable_statuses_are_not_found(
    session: AsyncSession, owner: User, status: MediaStatus
) -> None:
    ticket = await _pending(session, owner)
    await session.execute(
        sa.update(MediaAsset).where(MediaAsset.id == ticket.media_id).values(status=status)
    )
    await session.commit()

    with pytest.raises(MediaNotFoundError):
        await _confirm(session, ticket, owner)


async def test_soft_deleted_media_is_not_found(session: AsyncSession, owner: User) -> None:
    ticket = await _pending(session, owner)
    await session.execute(
        sa.update(MediaAsset)
        .where(MediaAsset.id == ticket.media_id)
        .values(deleted_at=datetime.now(UTC))
    )
    await session.commit()

    with pytest.raises(MediaNotFoundError):
        await _confirm(session, ticket, owner)


async def test_nothing_uploaded_is_upload_missing(session: AsyncSession, owner: User) -> None:
    ticket = await _pending(session, owner)

    with pytest.raises(UploadMissingError) as caught:
        await _confirm(session, ticket, owner)

    assert caught.value.status_code == 422
    assert (await _row(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD


async def test_an_upload_violating_the_policy_is_upload_invalid(
    session: AsyncSession, owner: User
) -> None:
    ticket = await _pending(session, owner)
    # A store that ignored the form's Content-Type condition.
    await object_storage.put_object(
        Bucket.ORIGINALS, ticket.upload.key, image_bytes(41, fmt="PNG"), content_type="image/png"
    )

    with pytest.raises(UploadInvalidError):
        await _confirm(session, ticket, owner)

    assert (await _row(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD
    assert (
        await object_storage.head_object(Bucket.ORIGINALS, ingested_key(ticket.upload.key)) is None
    )


async def test_an_upload_changed_during_promotion_is_a_conflict(
    session: AsyncSession,
    owner: User,
    upload_to_presigned: UploadToPresigned,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = await _uploaded(session, owner, upload_to_presigned)

    async def replayed(upload_key: str) -> ObjectInfo:
        raise UploadChangedError(upload_key)

    monkeypatch.setattr(object_storage, "promote_upload", replayed)

    with pytest.raises(UploadChangedConflictError) as caught:
        await _confirm(session, ticket, owner)

    assert caught.value.status_code == 409
    assert (await _row(session, ticket.media_id)).status is MediaStatus.PENDING_UPLOAD
