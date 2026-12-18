"""Moderation admin API (prefix ``/admin``, tags ``moderation admin``; contract 7.10.3, 15.4, 15.7).

Permissions (decision D25, separation of duties): ``report:handle`` covers
the queue, resolutions, bans and unbans; ``content:moderate`` covers the
direct remove and restore of posts and comments. Users and experts get 403
``permission_denied``. Nobody moderates themselves (422
``cannot_moderate_self``; a direct ban of oneself is 422
``cannot_target_self``) and moderators cannot be banned (403
``cannot_target_staff``).

* ``GET /admin/reports?status&target_type&reason&source&cursor&limit``: open
  and reviewing reports (no ``status``, or ``open``/``reviewing``) by
  priority, then age; handled ones (``actioned``, ``dismissed``) newest
  first. Items carry the reporter, the target's owner and the handling
  moderator as ``{id, username, role, status}`` and the number of open
  reports on the target.
* ``GET /admin/reports/{report_id}``: the report and a preview of its target
  (404 ``report_not_found``).
* ``POST /admin/reports/{report_id}/resolve`` ``{action, note?}``: one
  transaction over the whole target (all its open reports). ``dismiss``
  publishes a held target; ``remove_content`` takes it down (a user target:
  its profile content); ``ban_user`` removes it and bans its owner. 409
  ``report_already_resolved``.
* ``POST /admin/posts/{post_id}/remove|restore`` and
  ``POST /admin/comments/{comment_id}/remove|restore`` ``{note?}``: 204; the
  target's open reports are closed (``actioned`` or ``dismissed``); 404 for
  an unknown target.
* ``POST /admin/users/{user_id}/ban`` and ``/unban``: 204 (banning a banned
  account too); 409 ``not_banned``; 404 ``user_not_found``.

After each commit: the relay kick, the auth-state invalidation of a banned
or unbanned account, and the media and realtime follow-ups of the resolvers.
Every answer carries ``Cache-Control: no-store``. The object is mounted by
``app.api.router``.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodecDep, CursorPage
from app.core.security import Permission
from app.events.publisher import schedule_relay
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import Principal, require_permission
from app.modules.social import reports
from app.modules.social.api_deps import (
    CursorParam,
    LimitParam,
    ReadSessionDep,
    SessionDep,
    page_limit,
)
from app.modules.social.enums import ReportReason, ReportSource, ReportStatus, ReportTargetType
from app.modules.social.report_router import ResolversDep
from app.modules.social.report_schemas import (
    AdminReportDetailOut,
    AdminReportOut,
    ModerationNoteIn,
    ResolutionOut,
    ResolveRequest,
)
from app.modules.social.report_targets import AfterCommit, ReportTargetResolver, admin_user_out

admin_router = APIRouter(prefix="/admin", tags=["moderation admin"])
_routes = APIRouter(route_class=NoStoreRoute)

ReportHandlerDep = Annotated[Principal, Depends(require_permission(Permission.REPORT_HANDLE))]
ContentModeratorDep = Annotated[Principal, Depends(require_permission(Permission.CONTENT_MODERATE))]
NoteBody = Annotated[ModerationNoteIn | None, Body()]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _now() -> datetime:
    return datetime.now(UTC)


async def _render(session: AsyncSession, rows: Sequence[reports.ReportRow]) -> list[AdminReportOut]:
    """The queue items with their accounts and open-report counts (two batched queries)."""
    accounts = {
        user_id
        for row in rows
        for user_id in (row.reporter_id, row.target_owner_id, row.handled_by_id)
        if user_id is not None
    }
    briefs = await auth_service.get_admin_user_briefs(session, accounts)
    counts = await reports.open_report_counts(
        session, {(row.target_type, row.target_id) for row in rows}
    )
    return [
        AdminReportOut(
            id=row.id,
            source=row.source,
            target_type=row.target_type,
            target_id=row.target_id,
            reason=row.reason,
            priority=row.priority,
            details=row.details,
            rule_name=row.rule_name,
            status=row.status,
            action=row.action,
            created_at=row.created_at,
            handled_at=row.handled_at,
            resolution_note=row.resolution_note,
            reporter=admin_user_out(briefs.get(row.reporter_id)) if row.reporter_id else None,
            target_owner=(
                admin_user_out(briefs.get(row.target_owner_id)) if row.target_owner_id else None
            ),
            handled_by=(
                admin_user_out(briefs.get(row.handled_by_id)) if row.handled_by_id else None
            ),
            open_reports_on_target=counts.get((row.target_type, row.target_id), 0),
        )
        for row in rows
    ]


# --- Queue ----------------------------------------------------------------------------------


@_routes.get("/reports", response_model=CursorPage[AdminReportOut])
async def list_reports(
    principal: ReportHandlerDep,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    report_status: Annotated[
        ReportStatus | None,
        Query(
            alias="status",
            description="open or reviewing (default: both, by priority); actioned or dismissed "
            "(newest first)",
        ),
    ] = None,
    target_type: ReportTargetType | None = None,
    reason: ReportReason | None = None,
    source: ReportSource | None = None,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[AdminReportOut]:
    """The moderation queue (open reports by priority) or the handled history."""
    rows, next_cursor = await reports.list_queue(
        session,
        reports.QueueFilter(
            status=report_status, target_type=target_type, reason=reason, source=source
        ),
        limit=page_limit(_settings(request), limit),
        codec=codec,
        cursor=cursor,
    )
    return CursorPage[AdminReportOut](items=await _render(session, rows), next_cursor=next_cursor)


@_routes.get("/reports/{report_id}", response_model=AdminReportDetailOut)
async def get_report(
    report_id: uuid.UUID,
    principal: ReportHandlerDep,
    session: ReadSessionDep,
    resolvers: ResolversDep,
) -> AdminReportDetailOut:
    """A report with a preview of its target (only the reported message of a conversation)."""
    row = await reports.get_report(session, report_id)
    (rendered,) = await _render(session, [row])
    target = await resolvers.get(row.target_type).preview(session, row.target_id)
    return AdminReportDetailOut(report=rendered, target=target)


@_routes.post("/reports/{report_id}/resolve", response_model=ResolutionOut)
async def resolve_report(
    report_id: uuid.UUID,
    body: ResolveRequest,
    principal: ReportHandlerDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    resolvers: ResolversDep,
) -> ResolutionOut:
    """Resolve every open report of the report's target with one action."""
    settings = _settings(request)
    effects = AfterCommit()
    resolution = await reports.resolve_report(
        session,
        resolver_for=resolvers.get,
        report_id=report_id,
        action=body.action,
        moderator_id=principal.user_id,
        note=body.note,
        now=_now(),
        effects=effects,
    )
    await session.commit()
    schedule_relay(background_tasks, settings)
    if resolution.banned_user_id is not None:
        await auth_service.invalidate_auth_state(
            resolution.banned_user_id, settings=settings.security
        )
    await effects.run()
    return ResolutionOut(
        action=resolution.action,
        target_type=resolution.target_type,
        target_id=resolution.target_id,
        resolved_reports=resolution.resolved_reports,
    )


# --- Direct moderation of posts and comments ------------------------------------------------


async def _moderate(
    session: AsyncSession,
    *,
    resolver: ReportTargetResolver,
    target_id: uuid.UUID,
    moderator_id: uuid.UUID,
    restore: bool,
    note: ModerationNoteIn | None,
    settings: Settings,
    background_tasks: BackgroundTasks,
) -> None:
    effects = AfterCommit()
    await reports.moderate_content(
        session,
        resolver=resolver,
        target_id=target_id,
        moderator_id=moderator_id,
        restore=restore,
        note=note.note if note is not None else None,
        now=_now(),
        effects=effects,
    )
    await session.commit()
    schedule_relay(background_tasks, settings)
    await effects.run()


@_routes.post("/posts/{post_id}/remove", status_code=status.HTTP_204_NO_CONTENT)
async def remove_post(
    post_id: uuid.UUID,
    principal: ContentModeratorDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    resolvers: ResolversDep,
    body: NoteBody = None,
) -> None:
    """Take a post down (its open reports become ``actioned``)."""
    await _moderate(
        session,
        resolver=resolvers.get(ReportTargetType.POST),
        target_id=post_id,
        moderator_id=principal.user_id,
        restore=False,
        note=body,
        settings=_settings(request),
        background_tasks=background_tasks,
    )


@_routes.post("/posts/{post_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_post(
    post_id: uuid.UUID,
    principal: ContentModeratorDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    resolvers: ResolversDep,
    body: NoteBody = None,
) -> None:
    """Publish a held or removed post again (its open reports become ``dismissed``)."""
    await _moderate(
        session,
        resolver=resolvers.get(ReportTargetType.POST),
        target_id=post_id,
        moderator_id=principal.user_id,
        restore=True,
        note=body,
        settings=_settings(request),
        background_tasks=background_tasks,
    )


@_routes.post("/comments/{comment_id}/remove", status_code=status.HTTP_204_NO_CONTENT)
async def remove_comment(
    comment_id: uuid.UUID,
    principal: ContentModeratorDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    resolvers: ResolversDep,
    body: NoteBody = None,
) -> None:
    """Take a comment down (its open reports become ``actioned``)."""
    await _moderate(
        session,
        resolver=resolvers.get(ReportTargetType.COMMENT),
        target_id=comment_id,
        moderator_id=principal.user_id,
        restore=False,
        note=body,
        settings=_settings(request),
        background_tasks=background_tasks,
    )


@_routes.post("/comments/{comment_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_comment(
    comment_id: uuid.UUID,
    principal: ContentModeratorDep,
    session: SessionDep,
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    resolvers: ResolversDep,
    body: NoteBody = None,
) -> None:
    """Publish a held or removed comment again (its open reports become ``dismissed``)."""
    await _moderate(
        session,
        resolver=resolvers.get(ReportTargetType.COMMENT),
        target_id=comment_id,
        moderator_id=principal.user_id,
        restore=True,
        note=body,
        settings=_settings(request),
        background_tasks=background_tasks,
    )


# --- Bans -----------------------------------------------------------------------------------


@_routes.post("/users/{user_id}/ban", status_code=status.HTTP_204_NO_CONTENT)
async def ban_user(
    user_id: uuid.UUID, principal: ReportHandlerDep, session: SessionDep, request: Request
) -> None:
    """Ban an account (idempotent); every token of it stops working at once."""
    await auth_service.ban_account(session, actor_id=principal.user_id, user_id=user_id)
    await session.commit()
    await auth_service.invalidate_auth_state(user_id, settings=_settings(request).security)


@_routes.post("/users/{user_id}/unban", status_code=status.HTTP_204_NO_CONTENT)
async def unban_user(
    user_id: uuid.UUID, principal: ReportHandlerDep, session: SessionDep, request: Request
) -> None:
    """Lift a ban (409 ``not_banned`` when the account is not banned)."""
    await auth_service.unban_account(session, actor_id=principal.user_id, user_id=user_id)
    await session.commit()
    await auth_service.invalidate_auth_state(user_id, settings=_settings(request).security)


admin_router.include_router(_routes)
