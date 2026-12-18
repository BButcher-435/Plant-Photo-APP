"""Media API (``/api/v1/media``).

* ``POST /media/uploads`` - register an upload and get a presigned POST form
  for it (201). Bearer required; purpose ``observation`` also needs the
  ``observation:submit`` permission. Rate limited per user
  (``media.uploads_per_window`` per ``media.upload_window_seconds``).
  Avatars are capped at ``account.avatar_max_bytes``.

The upload is confirmed by the feature that uses the file (e.g. observation
create calls :func:`app.modules.media.service.confirm_upload`), not here.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.errors import PermissionDeniedError
from app.core.security import Permission
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.media import service
from app.modules.media.enums import MediaPurpose
from app.modules.media.schemas import PresignedForm, UploadRequest, UploadResponse

router = APIRouter(prefix="/media", tags=["media"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]

# The answer holds a signed form: never store it in a shared cache.
_NO_STORE: Final = "no-store"


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
async def request_upload(
    body: UploadRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    response: Response,
) -> UploadResponse:
    """Register an upload: POST the file to the returned form, then use ``media_id``."""
    purpose = MediaPurpose(body.purpose.value)
    if purpose is MediaPurpose.OBSERVATION and not principal.has_permission(
        Permission.OBSERVATION_SUBMIT
    ):
        raise PermissionDeniedError
    settings = _settings(request)
    await service.admit_upload(principal.user_id, settings=settings.media)
    ticket = await service.create_upload(
        session,
        owner_id=principal.user_id,
        purpose=purpose,
        content_type=body.content_type,
        byte_size=body.byte_size,
        max_bytes=settings.account.avatar_max_bytes if purpose is MediaPurpose.AVATAR else None,
    )
    await session.commit()
    response.headers["Cache-Control"] = _NO_STORE
    return UploadResponse(
        media_id=ticket.media_id,
        upload=PresignedForm(
            url=ticket.upload.url,
            fields=ticket.upload.fields,
            expires_at=ticket.upload.expires_at,
        ),
        max_bytes=ticket.max_bytes,
    )
