"""Request and response bodies of the media API."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import Field

from app.core.schemas import PublicSchema, RequestSchema


class UploadPurpose(StrEnum):
    """Purposes a client may request an upload for (system asset purposes are not offered)."""

    OBSERVATION = "observation"
    POST = "post"
    MESSAGE = "message"
    AVATAR = "avatar"


class UploadRequest(RequestSchema):
    """Body of ``POST /media/uploads``."""

    purpose: UploadPurpose
    content_type: str = Field(
        min_length=1,
        max_length=100,
        description="Media type of the file: image/jpeg, image/png, image/webp or image/heic",
    )
    byte_size: int = Field(ge=1, description="Exact size of the file in bytes")


class PresignedForm(PublicSchema):
    """A presigned POST form: send ``fields`` and then the file (field ``file``) to ``url``."""

    url: str
    fields: dict[str, str]
    expires_at: datetime


class UploadResponse(PublicSchema):
    """A registered upload; pass ``media_id`` to the feature that uses the file."""

    media_id: uuid.UUID
    upload: PresignedForm
    max_bytes: int
