"""Notifications API (``/api/v1/notifications``); every route needs authentication
and touches only the caller's own rows.

* ``GET /notifications`` - newest first (``created_at DESC, id DESC``),
  ``unread_only`` filter, keyset cursor (scope ``notifications``).
* ``GET /notifications/unread-count`` - ``{"count": n}``.
* ``POST /notifications/{id}/read`` - 204; idempotent (a read notification
  keeps its first ``read_at``). Another user's notification is the same 404
  ``notification_not_found`` as an unknown id.
* ``POST /notifications/read-all`` - 204; marks every unread one read.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_session
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.notifications import service
from app.modules.notifications.schemas import NotificationOut, UnreadCountOut

router = APIRouter(prefix="/notifications", tags=["notifications"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("", response_model=CursorPage[NotificationOut])
async def list_notifications(
    principal: CurrentPrincipal,
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    unread_only: Annotated[bool, Query(description="Only unread notifications")] = False,
) -> CursorPage[NotificationOut]:
    """The caller's notifications, newest first."""
    rows, next_cursor = await service.list_notifications(
        session,
        principal.user_id,
        unread_only=unread_only,
        limit=page.limit,
        codec=codec,
        cursor=page.cursor,
    )
    return CursorPage[NotificationOut](
        items=[NotificationOut.model_validate(row) for row in rows], next_cursor=next_cursor
    )


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_count(principal: CurrentPrincipal, session: SessionDep) -> UnreadCountOut:
    """How many of the caller's notifications are unread."""
    return UnreadCountOut(count=await service.unread_count(session, principal.user_id))


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(principal: CurrentPrincipal, session: SessionDep) -> Response:
    """Mark every unread notification of the caller read."""
    await service.mark_all_read(session, principal.user_id, now=datetime.now(UTC))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    notification_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> Response:
    """Mark one of the caller's notifications read (idempotent); else 404."""
    await service.mark_read(session, principal.user_id, notification_id, now=datetime.now(UTC))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
