"""Support admin API (prefix ``/admin``, tags ``support admin``; contract 9.9, decision D54).

Moderators only (``support:handle``; users and experts get 403
``permission_denied``):

* ``GET /admin/support/tickets?status&category&cursor&limit`` - every
  user's tickets, oldest first.
* ``GET /admin/support/tickets/{ticket_id}`` - one ticket (404
  ``ticket_not_found``).
* ``PATCH /admin/support/tickets/{ticket_id}`` ``{status?: in_progress |
  resolved | closed, response?}`` - at least one field (422
  ``empty_update``); a closed ticket is 409 ``ticket_closed``. The caller
  becomes the handling moderator; a response is shown to the owner and
  notifies them (``support_ticket_answered``).

Owners and moderators are rendered as ``{id, username, role, status}``,
never with an e-mail address. Every answer carries ``Cache-Control:
no-store``. The object is mounted by ``app.api.router``.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.pagination import CursorCodecDep, CursorPage
from app.core.security import Permission
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import Principal, require_permission
from app.modules.settings import support
from app.modules.settings.enums import SupportCategory, TicketStatus
from app.modules.settings.help_router import (
    CursorParam,
    LimitParam,
    NoStoreRoute,
    ReadSessionDep,
    SessionDep,
    page_limit,
)
from app.modules.settings.support_schemas import AdminTicketOut, SupportUserOut, TicketUpdate

admin_router = APIRouter(prefix="/admin", tags=["support admin"])
_routes = APIRouter(route_class=NoStoreRoute)

SupportHandlerDep = Annotated[Principal, Depends(require_permission(Permission.SUPPORT_HANDLE))]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _user_out(brief: auth_service.AdminUserBrief | None) -> SupportUserOut | None:
    if brief is None:
        return None
    return SupportUserOut(
        id=brief.id, username=brief.username, role=brief.role, status=brief.status
    )


async def _render(
    session: AsyncSession, tickets: Sequence[support.TicketRow]
) -> list[AdminTicketOut]:
    """The tickets with their owners and handling moderators (one batched query)."""
    briefs = await auth_service.get_admin_user_briefs(
        session,
        {ticket.user_id for ticket in tickets}
        | {ticket.handled_by_id for ticket in tickets if ticket.handled_by_id is not None},
    )
    return [
        AdminTicketOut(
            id=ticket.id,
            category=ticket.category,
            subject=ticket.subject,
            body=ticket.body,
            status=ticket.status,
            response=ticket.response,
            responded_at=ticket.responded_at,
            resolved_at=ticket.resolved_at,
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            user=_user_out(briefs.get(ticket.user_id)),
            handled_by=(
                _user_out(briefs.get(ticket.handled_by_id))
                if ticket.handled_by_id is not None
                else None
            ),
        )
        for ticket in tickets
    ]


@_routes.get("/support/tickets", response_model=CursorPage[AdminTicketOut])
async def list_tickets(
    principal: SupportHandlerDep,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    ticket_status: Annotated[TicketStatus | None, Query(alias="status")] = None,
    category: SupportCategory | None = None,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[AdminTicketOut]:
    """Every user's tickets, oldest first."""
    rows, next_cursor = await support.list_tickets(
        session,
        status=ticket_status,
        category=category,
        limit=page_limit(_settings(request), limit),
        codec=codec,
        cursor=cursor,
    )
    return CursorPage[AdminTicketOut](items=await _render(session, rows), next_cursor=next_cursor)


@_routes.get("/support/tickets/{ticket_id}", response_model=AdminTicketOut)
async def get_ticket(
    ticket_id: uuid.UUID, principal: SupportHandlerDep, session: ReadSessionDep
) -> AdminTicketOut:
    """One ticket."""
    (rendered,) = await _render(session, [await support.get_ticket(session, ticket_id)])
    return rendered


@_routes.patch("/support/tickets/{ticket_id}", response_model=AdminTicketOut)
async def update_ticket(
    ticket_id: uuid.UUID,
    body: TicketUpdate,
    principal: SupportHandlerDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
) -> AdminTicketOut:
    """Answer a ticket and/or change its status."""
    ticket = await support.update_ticket(
        session,
        ticket_id,
        handler_id=principal.user_id,
        status=TicketStatus(body.status) if body.status is not None else None,
        response=body.response,
        now=datetime.now(UTC),
    )
    await session.commit()
    schedule_relay(background_tasks, _settings(request))
    (rendered,) = await _render(session, [ticket])
    return rendered


admin_router.include_router(_routes)
