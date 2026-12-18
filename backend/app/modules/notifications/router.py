"""Notifications API (``/api/v1/notifications``); every route needs authentication
and touches only the caller's own rows.

* ``GET /notifications`` - newest first (``created_at DESC, id DESC``),
  ``unread_only`` filter, keyset cursor (scope ``notifications``). Each item
  renders its ``actor`` now (``null`` for an actor that is no longer
  active) and ``refs``: the species, badge, contest and announcement its
  payload names, one batched query per kind of reference and page (each
  ``null`` when gone or not visible); notifications whose actor is
  block-related to the caller (either direction) are left out.
* ``GET /notifications/unread-count`` - ``{"count": n}`` (the same filter).
* ``POST /notifications/{id}/read`` - 204; idempotent (a read notification
  keeps its first ``read_at``). Another user's notification is the same 404
  ``notification_not_found`` as an unknown id.
* ``POST /notifications/read-all`` - 204; marks every unread one read.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db_session
from app.core.pagination import CursorCodecDep, CursorPage, PageRequestDep
from app.core.viewer import ViewerRelations
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.auth.schemas import public_user_out
from app.modules.badges import service as badges_service
from app.modules.badges.schemas import BadgeBriefOut
from app.modules.contests import community
from app.modules.contests import service as contests_service
from app.modules.notifications import service
from app.modules.notifications.schemas import (
    AnnouncementRefOut,
    ContestRefOut,
    NotificationOut,
    NotificationRefsOut,
    UnreadCountOut,
)
from app.modules.observations.schemas import ObservationSpeciesOut
from app.modules.social import service as social_service
from app.modules.species import service as species_service

router = APIRouter(prefix="/notifications", tags=["notifications"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]

# Payload keys naming the items ``refs`` renders.
SPECIES_REF_KEY = "species_id"
BADGE_REF_KEY = "badge_id"
CONTEST_REF_KEY = "contest_id"
ANNOUNCEMENT_REF_KEY = "announcement_id"


def _payload_id(payload: Mapping[str, Any], key: str) -> uuid.UUID | None:
    """The id ``payload[key]`` names (``None`` when absent or not a UUID)."""
    value = payload.get(key)
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _ids(rows: Sequence[service.NotificationRow], key: str) -> set[uuid.UUID]:
    return {found for row in rows if (found := _payload_id(row.payload, key)) is not None}


def _species_ref(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
    if brief is None or not brief.is_active:
        return None
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


async def render_refs(
    session: AsyncSession, rows: Sequence[service.NotificationRow], *, now: datetime
) -> list[NotificationRefsOut]:
    """The ``refs`` of every row: one query per kind of reference that occurs on the page."""
    species = await species_service.get_species_briefs(session, _ids(rows, SPECIES_REF_KEY))
    badges = await badges_service.get_badge_briefs(session, _ids(rows, BADGE_REF_KEY))
    contests = await contests_service.get_contest_briefs(session, _ids(rows, CONTEST_REF_KEY))
    announcements = await community.live_announcement_refs(
        session, _ids(rows, ANNOUNCEMENT_REF_KEY), now=now
    )
    rendered: list[NotificationRefsOut] = []
    for row in rows:
        species_id = _payload_id(row.payload, SPECIES_REF_KEY)
        badge_id = _payload_id(row.payload, BADGE_REF_KEY)
        contest_id = _payload_id(row.payload, CONTEST_REF_KEY)
        announcement_id = _payload_id(row.payload, ANNOUNCEMENT_REF_KEY)
        badge = badges.get(badge_id) if badge_id is not None else None
        contest = contests.get(contest_id) if contest_id is not None else None
        announcement = announcements.get(announcement_id) if announcement_id is not None else None
        rendered.append(
            NotificationRefsOut(
                species=_species_ref(species.get(species_id) if species_id is not None else None),
                badge=BadgeBriefOut.model_validate(badge) if badge is not None else None,
                contest=(
                    ContestRefOut(slug=contest.slug, title=contest.title)
                    if contest is not None
                    else None
                ),
                announcement=(
                    AnnouncementRefOut(id=announcement.id, title=announcement.title)
                    if announcement is not None
                    else None
                ),
            )
        )
    return rendered


@router.get("", response_model=CursorPage[NotificationOut])
async def list_notifications(
    principal: CurrentPrincipal,
    session: SessionDep,
    codec: CursorCodecDep,
    page: PageRequestDep,
    unread_only: Annotated[bool, Query(description="Only unread notifications")] = False,
) -> CursorPage[NotificationOut]:
    """The caller's notifications, newest first."""
    hidden = await social_service.block_relations(session, principal.user_id)
    rows, next_cursor = await service.list_notifications(
        session,
        principal.user_id,
        unread_only=unread_only,
        limit=page.limit,
        codec=codec,
        cursor=page.cursor,
        hidden_actor_ids=hidden,
    )
    actors = await auth_service.get_user_briefs(
        session, {row.actor_id for row in rows if row.actor_id is not None}
    )
    viewer = ViewerRelations(user_id=principal.user_id, blocked_ids=frozenset(hidden))
    refs = await render_refs(session, rows, now=datetime.now(UTC))
    items = [
        NotificationOut(
            id=row.id,
            kind=row.kind,
            payload=row.payload,
            actor=(
                public_user_out(actors.get(row.actor_id), viewer)
                if row.actor_id is not None
                else None
            ),
            refs=row_refs,
            created_at=row.created_at,
            read_at=row.read_at,
        )
        for row, row_refs in zip(rows, refs, strict=True)
    ]
    return CursorPage[NotificationOut](items=items, next_cursor=next_cursor)


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_count(principal: CurrentPrincipal, session: SessionDep) -> UnreadCountOut:
    """How many of the caller's notifications are unread."""
    hidden = await social_service.block_relations(session, principal.user_id)
    count = await service.unread_count(session, principal.user_id, hidden_actor_ids=hidden)
    return UnreadCountOut(count=count)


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
