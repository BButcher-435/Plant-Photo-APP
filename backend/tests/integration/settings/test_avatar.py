"""``PUT|DELETE /account/avatar`` (sections 9.3 and 15.4, decision D44).

An avatar is processed into the private bucket without EXIF or embedding,
moderated, and only then moved to the public bucket; its original is deleted
once it is attached, and a replaced or removed avatar's objects go at once.
"""

from __future__ import annotations

import io
import uuid

import httpx
import pytest
import sqlalchemy as sa
from PIL import ExifTags, Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.storage import Bucket, KeySpace, object_storage
from app.modules.auth import service as auth_service
from app.modules.auth.models import UserProfile
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset, MediaEmbedding
from tests import moderation_doubles
from tests.factories.auth import create_user
from tests.factories.media import create_uploaded_media
from tests.factories.moderation import REJECT_ALL_IMAGES, REVIEW_ALL_IMAGES, UNAVAILABLE_IMAGES
from tests.integration.settings.helpers import (
    API,
    bucket_keys,
    headers,
    login,
    media_keys,
    upload_avatar,
)

AVATAR_PREFIX = f"{KeySpace.DERIVED}/avatar/"


@pytest.fixture(autouse=True)
def _forget_moderation_subjects() -> None:
    moderation_doubles.reset()


async def _asset(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset: MediaAsset = (
        await session.scalars(
            sa.select(MediaAsset)
            .where(MediaAsset.id == media_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    return asset


async def _avatar_media(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    value: uuid.UUID | None = await session.scalar(
        sa.select(UserProfile.avatar_media_id).where(UserProfile.user_id == user_id)
    )
    return value


async def _put(
    client: httpx.AsyncClient,
    settings: Settings,
    user_id_headers: dict[str, str],
    media_id: uuid.UUID,
) -> httpx.Response:
    return await client.put(
        f"{API}/account/avatar", json={"media_id": str(media_id)}, headers=user_id_headers
    )


async def test_an_allowed_avatar_is_public_without_exif_and_without_its_original(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    media_id = await upload_avatar(session, user.id)

    response = await _put(client, api_settings, headers(api_settings, user), media_id)

    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    avatar_url = response.json()["avatar_url"]
    assert avatar_url is not None
    assert str(media_id) in avatar_url
    assert str(user.id) not in avatar_url
    briefs = await auth_service.get_user_briefs(session, [user.id])
    assert briefs[user.id].avatar_url == avatar_url
    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.PROCESSED
    assert asset.attached_at is not None
    assert asset.original_purged_at is not None
    assert asset.captured_at is None
    exif = await session.scalar(sa.select(MediaAsset.exif).where(MediaAsset.id == media_id))
    assert exif is None
    embeddings = await session.scalar(
        sa.select(sa.func.count()).where(MediaEmbedding.media_id == media_id)
    )
    assert embeddings == 0
    stored = await media_keys(media_id)
    assert {bucket for bucket, _ in stored} == {Bucket.PUBLIC}
    assert all(key.startswith(AVATAR_PREFIX) for _, key in stored)
    thumbnail = next(key for _, key in stored if "thumb" in key)
    data = await object_storage.get_object_bytes(Bucket.PUBLIC, thumbnail, max_bytes=1 << 22)
    with Image.open(io.BytesIO(data)) as image:
        assert ExifTags.IFD.GPSInfo not in image.getexif()


async def test_replacing_and_removing_delete_the_previous_avatar_at_once(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    auth = headers(api_settings, user)
    first = await upload_avatar(session, user.id, seed=1)
    second = await upload_avatar(session, user.id, seed=2)
    assert (await _put(client, api_settings, auth, first)).status_code == 200

    replaced = await _put(client, api_settings, auth, second)

    assert replaced.status_code == 200
    assert str(second) in replaced.json()["avatar_url"]
    assert (await _asset(session, first)).status is MediaStatus.DELETED
    assert (await _asset(session, first)).objects_purged_at is not None
    assert await media_keys(first) == set()
    assert await _avatar_media(session, user.id) == second

    removed = await client.delete(f"{API}/account/avatar", headers=auth)
    again = await client.delete(f"{API}/account/avatar", headers=auth)

    assert removed.status_code == 204
    assert again.status_code == 204
    assert await _avatar_media(session, user.id) is None
    assert await media_keys(second) == set()
    account = await client.get(f"{API}/account", headers=auth)
    assert account.json()["avatar_url"] is None


async def test_the_own_account_of_every_session_answer_carries_the_avatar(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    """``GET /auth/me`` and the ``user`` of a login show the avatar other users see
    (contract 16.9), and ``null`` once it is removed."""
    user = await create_user(session, settings=api_settings.security)
    assert user.email is not None
    auth = headers(api_settings, user)
    assert (await client.get(f"{API}/auth/me", headers=auth)).json()["avatar_url"] is None
    media_id = await upload_avatar(session, user.id)

    put = await _put(client, api_settings, auth, media_id)

    assert put.status_code == 200, put.text
    avatar_url = put.json()["avatar_url"]
    assert avatar_url is not None
    me = await client.get(f"{API}/auth/me", headers=auth)
    assert me.status_code == 200
    assert me.json()["avatar_url"] == avatar_url
    logged_in = await login(client, user.email)
    assert logged_in.status_code == 200, logged_in.text
    assert logged_in.json()["user"]["avatar_url"] == avatar_url
    briefs = await auth_service.get_user_briefs(session, [user.id])
    assert briefs[user.id].avatar_url == avatar_url

    removed = await client.delete(f"{API}/account/avatar", headers=auth)

    assert removed.status_code == 204
    assert (await client.get(f"{API}/auth/me", headers=auth)).json()["avatar_url"] is None
    assert (await login(client, user.email)).json()["user"]["avatar_url"] is None


@pytest.mark.parametrize("image_rules", [[REJECT_ALL_IMAGES]])
async def test_putting_the_current_avatar_again_changes_nothing(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    media_id = await upload_avatar(session, user.id)
    # The avatar was set before the rule existed (or by an earlier request).
    await session.execute(
        sa.update(UserProfile)
        .where(UserProfile.user_id == user.id)
        .values(avatar_media_id=media_id, avatar_key=None)
    )
    await session.commit()

    response = await _put(client, api_settings, headers(api_settings, user), media_id)

    assert response.status_code == 200
    assert moderation_doubles.RejectAllImages.seen == []
    assert (await _asset(session, media_id)).status is MediaStatus.UPLOADED


@pytest.mark.parametrize("image_rules", [[REJECT_ALL_IMAGES], [REVIEW_ALL_IMAGES]])
async def test_a_refused_avatar_never_reaches_the_public_bucket(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    media_id = await upload_avatar(session, user.id)

    response = await _put(client, api_settings, headers(api_settings, user), media_id)

    assert response.status_code == 422
    assert response.json()["code"] == "content_rejected"
    public = await bucket_keys(Bucket.PUBLIC, AVATAR_PREFIX)
    assert not any(str(media_id) in key for key in public)
    asset = await _asset(session, media_id)
    assert asset.status is MediaStatus.DELETED
    assert asset.attached_at is None
    assert await _avatar_media(session, user.id) is None
    seen = moderation_doubles.RejectAllImages.seen + moderation_doubles.ReviewAllImages.seen
    assert [subject.author_id for subject in seen] == [user.id]


@pytest.mark.parametrize("image_rules", [[UNAVAILABLE_IMAGES]])
async def test_an_unreachable_image_moderation_keeps_the_avatar_private(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    media_id = await upload_avatar(session, user.id)

    response = await _put(client, api_settings, headers(api_settings, user), media_id)

    assert response.status_code == 503
    assert response.json()["code"] == "moderation_unavailable"
    stored = await media_keys(media_id)
    derived = {(bucket, key) for bucket, key in stored if key.startswith(AVATAR_PREFIX)}
    assert derived
    assert {bucket for bucket, _ in derived} == {Bucket.ORIGINALS}
    assert (await _asset(session, media_id)).status is MediaStatus.PROCESSED
    assert await _avatar_media(session, user.id) is None


async def test_an_undecodable_avatar_is_an_invalid_image_and_discarded(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    media_id = await create_uploaded_media(
        session, owner_id=user.id, purpose=MediaPurpose.AVATAR, data=b"not an image at all"
    )

    response = await _put(client, api_settings, headers(api_settings, user), media_id)

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_image"
    assert (await _asset(session, media_id)).status is MediaStatus.DELETED


async def test_another_users_upload_or_another_purpose_is_not_found(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    other = await create_user(session, settings=api_settings.security)
    foreign = await upload_avatar(session, other.id)
    post_photo = await create_uploaded_media(session, owner_id=user.id, purpose=MediaPurpose.POST)

    for media_id in (foreign, post_photo, uuid.uuid4()):
        response = await _put(client, api_settings, headers(api_settings, user), media_id)
        assert response.status_code == 404
        assert response.json()["code"] == "media_not_found"
    assert (await _asset(session, foreign)).status is MediaStatus.UPLOADED


async def test_avatar_uploads_are_capped(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    user = await create_user(session, settings=api_settings.security)
    cap = api_settings.account.avatar_max_bytes

    too_large = await client.post(
        f"{API}/media/uploads",
        json={"purpose": "avatar", "content_type": "image/jpeg", "byte_size": cap + 1},
        headers=headers(api_settings, user),
    )
    fits = await client.post(
        f"{API}/media/uploads",
        json={"purpose": "avatar", "content_type": "image/jpeg", "byte_size": cap},
        headers=headers(api_settings, user),
    )

    assert too_large.status_code == 422
    assert too_large.json()["code"] == "upload_too_large"
    assert fits.status_code == 201
    assert fits.json()["max_bytes"] == cap
