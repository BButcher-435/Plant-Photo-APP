"""``POST /api/v1/media/uploads`` and the presigned upload flow end to end."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.core.security import Permission
from app.core.storage import Bucket, object_storage
from app.modules.auth import dependencies as auth_dependencies
from app.modules.auth.models import User
from app.modules.media import service
from app.modules.media.enums import MediaPurpose, MediaStatus
from app.modules.media.models import MediaAsset
from app.modules.media.processing import process_media
from tests.factories.auth import auth_headers
from tests.factories.media import image_bytes
from tests.integration.conftest import S3Backend, UploadToPresigned

_URL = "/api/v1/media/uploads"
_POINT = (38.6123, 27.4321, 512.5)


async def _request(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    purpose: str = "observation",
    content_type: str = "image/jpeg",
    byte_size: int = 1000,
) -> httpx.Response:
    return await client.post(
        _URL,
        json={"purpose": purpose, "content_type": content_type, "byte_size": byte_size},
        headers=headers,
    )


async def _asset(session: AsyncSession, media_id: uuid.UUID) -> MediaAsset:
    asset = await session.scalar(
        sa.select(MediaAsset)
        .where(MediaAsset.id == media_id)
        .options(undefer(MediaAsset.exif))
        .execution_options(populate_existing=True)
    )
    assert asset is not None
    await session.commit()
    return asset


async def test_requires_a_bearer_token(client: httpx.AsyncClient) -> None:
    response = await _request(client, {})

    assert response.status_code == 401
    assert response.json()["code"] == "authentication_required"
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


async def test_registers_a_pending_upload(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, owner: User
) -> None:
    response = await _request(
        client, auth_headers(api_settings, owner), content_type="Image/JPEG", byte_size=1234
    )

    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert set(body) == {"media_id", "upload", "max_bytes"}
    assert set(body["upload"]) == {"url", "fields", "expires_at"}
    assert body["max_bytes"] == 1234
    assert datetime.fromisoformat(body["upload"]["expires_at"]) > datetime.now(UTC)
    asset = await _asset(session, uuid.UUID(body["media_id"]))
    assert asset.status is MediaStatus.PENDING_UPLOAD
    assert asset.owner_id == owner.id
    assert asset.purpose is MediaPurpose.OBSERVATION
    assert asset.bucket == Bucket.ORIGINALS.value
    assert asset.object_key.startswith(f"uploads/observation/{asset.created_at:%Y/%m}/{owner.id}/")
    assert asset.object_key.endswith(f"{asset.id}.jpg")
    assert asset.content_type == "image/jpeg"
    assert asset.byte_size == 1234
    assert body["upload"]["fields"]["key"] == asset.object_key
    assert body["upload"]["fields"]["Content-Type"] == "image/jpeg"


@pytest.mark.parametrize("purpose", ["observation", "post", "message", "avatar"])
async def test_every_client_purpose_can_be_requested(
    client: httpx.AsyncClient, api_settings: Settings, owner: User, purpose: str
) -> None:
    response = await _request(client, auth_headers(api_settings, owner), purpose=purpose)

    assert response.status_code == 201


@pytest.mark.parametrize("purpose", ["species_reference", "badge_icon", "unknown"])
async def test_system_purposes_cannot_be_requested(
    client: httpx.AsyncClient, api_settings: Settings, owner: User, purpose: str
) -> None:
    response = await _request(client, auth_headers(api_settings, owner), purpose=purpose)

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


async def test_unsupported_content_type_is_refused(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings, owner: User
) -> None:
    response = await _request(client, auth_headers(api_settings, owner), content_type="image/gif")

    assert response.status_code == 422
    assert response.json()["code"] == "unsupported_content_type"
    assert await session.scalar(sa.select(sa.func.count()).select_from(MediaAsset)) == 0


async def test_files_over_the_upload_limit_are_refused(
    client: httpx.AsyncClient, api_settings: Settings, owner: User
) -> None:
    limit = api_settings.storage.max_upload_bytes

    response = await _request(client, auth_headers(api_settings, owner), byte_size=limit + 1)

    assert response.status_code == 422
    assert response.json()["code"] == "upload_too_large"
    assert response.json()["max_bytes"] == limit
    accepted = await _request(client, auth_headers(api_settings, owner), byte_size=limit)
    assert accepted.status_code == 201


async def test_unknown_fields_are_refused(
    client: httpx.AsyncClient, api_settings: Settings, owner: User
) -> None:
    response = await client.post(
        _URL,
        json={
            "purpose": "observation",
            "content_type": "image/jpeg",
            "byte_size": 10,
            "owner_id": str(uuid.uuid4()),
        },
        headers=auth_headers(api_settings, owner),
    )

    assert response.status_code == 422


async def test_observation_uploads_need_the_submit_permission(
    client: httpx.AsyncClient,
    api_settings: Settings,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def without_submit(role: object, permission: Permission) -> bool:
        return permission is not Permission.OBSERVATION_SUBMIT

    monkeypatch.setattr(auth_dependencies, "has_permission", without_submit)
    headers = auth_headers(api_settings, owner)

    refused = await _request(client, headers, purpose="observation")
    allowed = await _request(client, headers, purpose="post")

    assert refused.status_code == 403
    assert refused.json()["code"] == "permission_denied"
    assert allowed.status_code == 201


@pytest.mark.parametrize("media_overrides", [{"uploads_per_window": 2}])
async def test_uploads_are_rate_limited_per_user(
    client: httpx.AsyncClient, api_settings: Settings, owner: User, other_user: User
) -> None:
    headers = auth_headers(api_settings, owner)
    for _ in range(2):
        assert (await _request(client, headers)).status_code == 201

    limited = await _request(client, headers)

    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1
    assert (await _request(client, auth_headers(api_settings, other_user))).status_code == 201


async def test_upload_confirm_process_and_serve_end_to_end(
    client: httpx.AsyncClient,
    session: AsyncSession,
    api_settings: Settings,
    owner: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    data = image_bytes(31, gps=_POINT)
    response = await _request(client, auth_headers(api_settings, owner), byte_size=len(data))
    assert response.status_code == 201
    body = response.json()
    media_id = uuid.UUID(body["media_id"])
    upload_key = body["upload"]["fields"]["key"]

    await upload_to_presigned(body["upload"], data, "image/jpeg")
    brief = await service.confirm_upload(
        session, media_id=media_id, owner_id=owner.id, purpose=MediaPurpose.OBSERVATION
    )

    assert brief.status is MediaStatus.UPLOADED
    assert await object_storage.head_object(Bucket.ORIGINALS, upload_key) is None
    asset = await _asset(session, media_id)
    assert asset.object_key == "ingested/" + upload_key.removeprefix("uploads/")
    assert asset.byte_size == len(data)

    processed = await process_media(
        session, media_id, visibility=ContentVisibility.PRIVATE, settings=api_settings
    )
    await session.commit()
    brief = await service.get_media_brief(session, media_id)
    assert brief is not None
    assert brief.status is MediaStatus.PROCESSED
    assert brief.sha256 == processed.sha256
    url = await service.variant_url(brief, "display_1280")
    assert url is not None
    async with httpx.AsyncClient(trust_env=False) as http:
        served = await http.get(url)
    assert served.status_code == 200
    with Image.open(io.BytesIO(served.content)) as derivative:
        assert derivative.format == "WEBP"
        assert len(derivative.getexif()) == 0
    stored = await _asset(session, media_id)
    assert stored.exif is not None
    assert stored.exif["gps"]["latitude"] == pytest.approx(_POINT[0], abs=1e-6)


async def test_a_real_server_enforces_the_declared_size(
    client: httpx.AsyncClient,
    api_settings: Settings,
    api_s3_backend: S3Backend,
    owner: User,
    upload_to_presigned: UploadToPresigned,
) -> None:
    if not api_s3_backend.enforces_policies:
        pytest.skip(f"{api_s3_backend.name} enforces no POST policy conditions")
    data = image_bytes(32)
    response = await _request(client, auth_headers(api_settings, owner), byte_size=len(data) - 1)
    body: dict[str, Any] = response.json()

    result = await upload_to_presigned(body["upload"], data, "image/jpeg", expect_success=False)

    assert result.status_code in {400, 403}
