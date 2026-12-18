"""Report API: user reports of users, posts, comments, observations and messages.

Routes (Phase 4 section 7.10.2; prefix-less, tags ``reports``):

* ``POST /reports`` (``social-report`` limiter, checked before any database
  work): report a target. 404 ``report_target_not_found`` when it does not
  exist or the caller may not see it (blocks ignored: reporting stays
  possible both ways); 422 ``cannot_report_own_content``. A repeated report
  returns the open one. 202 ``ReportReceiptOut``.
* ``GET /me/reports`` - the caller's own reports, newest first (never the
  resolution note or anyone else's reports).

Every answer carries ``Cache-Control: no-store`` (problem documents
included). The object is mounted by ``app.api.router``; the moderators' side
is :mod:`app.modules.social.admin_router`.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, status

from app.core.config import Settings
from app.core.limits import enforce_user_limit
from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodecDep, CursorPage
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.social import reports
from app.modules.social.api_deps import (
    CursorParam,
    LimitParam,
    ReadSessionDep,
    SessionDep,
    page_limit,
)
from app.modules.social.report_schemas import MyReportOut, ReportCreate, ReportReceiptOut
from app.modules.social.report_targets import ResolverRegistry, default_resolvers

__all__ = ["REPORT_LIMITER", "ResolversDep", "report_resolvers", "router"]

REPORT_LIMITER: Final = "social-report"


async def report_resolvers(request: Request) -> ResolverRegistry:
    """FastAPI dependency: the application's report target resolvers (built once per app).

    A coroutine although it awaits nothing: FastAPI runs a plain function
    dependency in its thread pool, a thread hop on every request.
    """
    registry = getattr(request.app.state, "report_resolvers", None)
    if not isinstance(registry, ResolverRegistry):
        settings: Settings = request.app.state.settings
        registry = default_resolvers(settings.messages)
        request.app.state.report_resolvers = registry
    return registry


ResolversDep = Annotated[ResolverRegistry, Depends(report_resolvers)]

router = APIRouter(tags=["reports"])
_routes = APIRouter(route_class=NoStoreRoute)


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@_routes.post("/reports", status_code=status.HTTP_202_ACCEPTED, response_model=ReportReceiptOut)
async def create_report(
    body: ReportCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    resolvers: ResolversDep,
) -> ReportReceiptOut:
    """Report an account or a piece of content the caller can see."""
    settings = _settings(request)
    await enforce_user_limit(REPORT_LIMITER, settings.social.report_limit, principal.user_id)
    report = await reports.create_report(
        session,
        resolver=resolvers.get(body.target_type),
        reporter_id=principal.user_id,
        target_id=body.target_id,
        reason=body.reason,
        details=body.details,
    )
    await session.commit()
    return ReportReceiptOut(id=report.id, status=report.status, created_at=report.created_at)


@_routes.get("/me/reports", response_model=CursorPage[MyReportOut])
async def list_my_reports(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    request: Request,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
) -> CursorPage[MyReportOut]:
    """The caller's own reports, newest first."""
    rows, next_cursor = await reports.list_own_reports(
        session,
        principal.user_id,
        limit=page_limit(_settings(request), limit),
        codec=codec,
        cursor=cursor,
    )
    return CursorPage[MyReportOut](
        items=[
            MyReportOut(
                id=row.id,
                target_type=row.target_type,
                target_id=row.target_id,
                reason=row.reason,
                status=row.status,
                created_at=row.created_at,
                handled_at=row.handled_at,
            )
            for row in rows
        ],
        next_cursor=next_cursor,
    )


router.include_router(_routes)
