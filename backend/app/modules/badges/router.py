"""Badges API.

Public:

* ``GET /badges`` - the active catalogue by ``sort_order`` then ``code``:
  names, descriptions, tier, ``icon_url`` (public bucket) and the
  human-readable criterion ``{"rule_type", "params"}``.
* ``GET /badges/mine`` (authenticated) - the caller's awards, newest first
  (``awarded_at DESC, id DESC``, keyset cursor of scope ``badges.awards``).
* ``GET /users/{user_id}/badges`` - another user's awards (anonymous callers
  allowed; a present but invalid token is still 401). 404 ``user_not_found``
  unless the caller may see the user's profile (``social.can_view_profile``:
  active, no block either way, public profile or accepted follower). For
  callers other than the owner, awards earned in contests are left out when
  the owner hides from leaderboards (a contest's prize, ``contest_winner``
  and ``contest_wins_count`` awards, any badge whose rule a contest result
  triggers or whose rule type is not registered): such an award points at
  the contest, whose leaderboard gives the hidden user's rank and score.

Awards carry the badge brief, ``awarded_at`` and the brief of the contest
the award was earned in (null for drafts and awards without a contest).
Revoked awards are never listed.

The rule registry (:func:`~app.modules.badges.rules.build_rule_registry`: the
built-in rules plus ``badges.rule_plugins``) is built when the application
starts (:func:`lifespan`, merged into the app's lifespan by
``include_router``): a rule plugin that cannot be loaded aborts the start-up
instead of failing every request that validates or filters by rule type.

Moderators (``badge:manage``, else 403 ``permission_denied``; every answer,
problem documents included, carries ``Cache-Control: no-store``):

* ``GET /admin/badges`` - every badge, active or not.
* ``POST /admin/badges`` - create (201). The rule type must be registered and
  the parameters valid for it, else 422 ``invalid_badge_rule`` (with the
  failing fields in ``errors``); 409 ``badge_code_taken``; 422
  ``invalid_icon_key`` for keys of uploads or ingested originals.
* ``PATCH /admin/badges/{badge_id}`` - names, descriptions, tier, icon key,
  parameters (validated against the badge's rule type), active flag, sort
  order; 404 ``badge_not_found``.
* ``DELETE /admin/users/{user_id}/badges/{user_badge_id}`` - revoke an award
  (204, idempotent). The row stays, so the award is never granted again;
  404 ``award_not_found``.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, FastAPI, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_session
from app.core.no_store import NoStoreRoute
from app.core.pagination import CursorCodec, CursorCodecDep, CursorPage, PageRequest, PageRequestDep
from app.core.security import Permission
from app.modules.auth.dependencies import (
    CurrentPrincipal,
    OptionalPrincipal,
    Principal,
    require_permission,
)
from app.modules.badges import service
from app.modules.badges.rules import BadgeRuleRegistry, build_rule_registry
from app.modules.badges.schemas import (
    AdminBadgeList,
    AdminBadgeOut,
    AwardContestOut,
    AwardOut,
    BadgeBriefOut,
    BadgeCatalogueOut,
    BadgeCreateIn,
    BadgeCriterionOut,
    BadgeOut,
    BadgeUpdateIn,
)
from app.modules.contests.service import ContestBrief

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build (and so validate) the badge rule registry before the application serves.

    :class:`~app.core.plugins.PluginLoadError` (a rule plugin that cannot be
    loaded or is not a usable rule) propagates and aborts the start-up.
    """
    registry = build_rule_registry(app.state.settings)
    app.state.badge_rule_registry = registry
    logger.info("badge_rules_ready", rule_types=sorted(registry.rule_types()))
    yield


router = APIRouter(tags=["badges"], lifespan=lifespan)
admin_router = APIRouter(prefix="/admin", tags=["badges admin"], route_class=NoStoreRoute)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
BadgeManagerDep = Annotated[Principal, Depends(require_permission(Permission.BADGE_MANAGE))]


async def get_rule_registry(request: Request) -> BadgeRuleRegistry:
    """FastAPI dependency: the badge rule registry :func:`lifespan` built at start-up.

    A coroutine although it awaits nothing: FastAPI runs a plain function
    dependency in its thread pool, a thread hop on every request.
    """
    registry = getattr(request.app.state, "badge_rule_registry", None)
    if not isinstance(registry, BadgeRuleRegistry):
        # Never built lazily: a broken plugin must stop the start-up, not a request.
        raise RuntimeError("the badge rule registry is built by the application lifespan")
    return registry


RuleRegistryDep = Annotated[BadgeRuleRegistry, Depends(get_rule_registry)]


def _badge_out(badge: service.BadgeView) -> BadgeOut:
    return BadgeOut(
        id=badge.id,
        code=badge.code,
        name_tr=badge.name_tr,
        name_en=badge.name_en,
        description_tr=badge.description_tr,
        description_en=badge.description_en,
        tier=badge.tier,
        icon_url=badge.icon_url,
        is_repeatable=badge.is_repeatable,
        sort_order=badge.sort_order,
        criterion=BadgeCriterionOut(rule_type=badge.rule_type, params=dict(badge.rule_params)),
    )


def _admin_badge_out(badge: service.BadgeView) -> AdminBadgeOut:
    return AdminBadgeOut(
        id=badge.id,
        code=badge.code,
        name_tr=badge.name_tr,
        name_en=badge.name_en,
        description_tr=badge.description_tr,
        description_en=badge.description_en,
        tier=badge.tier,
        icon_key=badge.icon_key,
        icon_url=badge.icon_url,
        rule_type=badge.rule_type,
        rule_params=dict(badge.rule_params),
        is_repeatable=badge.is_repeatable,
        is_active=badge.is_active,
        sort_order=badge.sort_order,
        created_at=badge.created_at,
        updated_at=badge.updated_at,
    )


def _contest_out(contest: ContestBrief | None) -> AwardContestOut | None:
    if contest is None:
        return None
    return AwardContestOut(
        id=contest.id,
        slug=contest.slug,
        title=contest.title,
        status=contest.status,
        finalized_at=contest.finalized_at,
    )


async def _awards_page(
    session: AsyncSession, scope: service.AwardScope, *, codec: CursorCodec, page: PageRequest
) -> CursorPage[AwardOut]:
    awards, next_cursor = await service.list_awards(
        session, scope, limit=page.limit, codec=codec, cursor=page.cursor
    )
    contests = await service.contest_briefs(session, scope, awards)
    items = [
        AwardOut(
            id=award.id,
            badge=BadgeBriefOut.model_validate(award.badge),
            awarded_at=award.awarded_at,
            contest=_contest_out(contests.get(award.contest_id) if award.contest_id else None),
        )
        for award in awards
    ]
    return CursorPage[AwardOut](items=items, next_cursor=next_cursor)


# --- Public ----------------------------------------------------------------------------------


@router.get("/badges", response_model=BadgeCatalogueOut)
async def list_catalogue(session: SessionDep) -> BadgeCatalogueOut:
    """Every active badge with how it is earned."""
    return BadgeCatalogueOut(
        items=[_badge_out(badge) for badge in await service.list_catalogue(session)]
    )


@router.get("/badges/mine", response_model=CursorPage[AwardOut])
async def my_badges(
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    page: PageRequestDep,
    registry: RuleRegistryDep,
) -> CursorPage[AwardOut]:
    """The caller's badges, newest first."""
    scope = await service.award_scope(
        session, viewer_id=principal.user_id, owner_id=principal.user_id, registry=registry
    )
    return await _awards_page(session, scope, codec=codec, page=page)


@router.get("/users/{user_id}/badges", response_model=CursorPage[AwardOut])
async def user_badges(
    user_id: uuid.UUID,
    principal: OptionalPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    page: PageRequestDep,
    registry: RuleRegistryDep,
) -> CursorPage[AwardOut]:
    """Another user's badges as far as the caller may see them; else 404 ``user_not_found``."""
    viewer_id = principal.user_id if principal is not None else None
    scope = await service.award_scope(
        session, viewer_id=viewer_id, owner_id=user_id, registry=registry
    )
    return await _awards_page(session, scope, codec=codec, page=page)


# --- Moderators ------------------------------------------------------------------------------


@admin_router.get("/badges", response_model=AdminBadgeList)
async def admin_list_badges(_: BadgeManagerDep, session: SessionDep) -> AdminBadgeList:
    """Every badge, active or not."""
    return AdminBadgeList(
        items=[_admin_badge_out(badge) for badge in await service.list_badges(session)]
    )


@admin_router.post("/badges", response_model=AdminBadgeOut, status_code=status.HTTP_201_CREATED)
async def create_badge(
    body: BadgeCreateIn, _: BadgeManagerDep, session: SessionDep, registry: RuleRegistryDep
) -> AdminBadgeOut:
    """Add a badge to the catalogue."""
    badge = await service.create_badge(session, body, registry=registry)
    await session.commit()
    return _admin_badge_out(badge)


@admin_router.patch("/badges/{badge_id}", response_model=AdminBadgeOut)
async def update_badge(
    badge_id: uuid.UUID,
    body: BadgeUpdateIn,
    _: BadgeManagerDep,
    session: SessionDep,
    registry: RuleRegistryDep,
) -> AdminBadgeOut:
    """Change a badge (only the fields sent)."""
    badge = await service.update_badge(session, badge_id, body, registry=registry)
    await session.commit()
    return _admin_badge_out(badge)


@admin_router.delete(
    "/users/{user_id}/badges/{user_badge_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def revoke_award(
    user_id: uuid.UUID, user_badge_id: uuid.UUID, moderator: BadgeManagerDep, session: SessionDep
) -> Response:
    """Revoke one of the user's awards (kept as revoked; never granted again)."""
    await service.revoke_award(
        session, user_id=user_id, user_badge_id=user_badge_id, revoked_by_id=moderator.user_id
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
