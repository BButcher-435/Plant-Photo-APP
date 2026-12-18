"""Helpers of the moderation integration tests: actors, social content, report API calls.

Posts and comments are created through the social service so that every
counter stays consistent with :mod:`tests.invariants`. Texts avoid URLs,
coordinate-like numbers and listed terms unless a test is about them.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, UserRole
from app.core.moderation import ModerationCategory, ModerationVerdict, RuleFinding
from app.modules.auth.models import User
from app.modules.social import service as social_service
from app.modules.social.enums import PostKind, ReportStatus, ReportTargetType
from app.modules.social.models import ModerationReport
from app.modules.social.records import CommentRow, PostRow
from tests.factories.auth import auth_headers, create_user

API: Final = "/api/v1"
FAST_ARGON2: Final[dict[str, Any]] = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}
NOTE_TEXT: Final = "Sabah yürüyüşünde çiçekli bademler gördük."
COMMENT_TEXT: Final = "Ne güzel bir gözlem, tebrikler."
# A finding that holds content for review (the system report of a hold).
HOLD: Final = RuleFinding(
    rule="test_hold",
    version="1",
    verdict=ModerationVerdict.REVIEW,
    code="test_hold_hit",
    category=ModerationCategory.SENSITIVE_LOCATION,
    details={},
)


@dataclass(frozen=True, slots=True)
class Actor:
    """A user with a bearer header."""

    user: User
    headers: dict[str, str]

    @property
    def id(self) -> uuid.UUID:
        return self.user.id


ActorFactory = Callable[..., Awaitable[Actor]]


async def make_actor(session: AsyncSession, settings: Settings, **options: Any) -> Actor:
    options.setdefault("settings", settings.security)
    user = await create_user(session, **options)
    return Actor(user=user, headers=auth_headers(settings, user))


async def moderator(session: AsyncSession, settings: Settings) -> Actor:
    return await make_actor(session, settings, role=UserRole.MODERATOR)


async def note(
    session: AsyncSession,
    author_id: uuid.UUID,
    *,
    body: str = NOTE_TEXT,
    visibility: ContentVisibility = ContentVisibility.PUBLIC,
    hold: RuleFinding | None = None,
) -> PostRow:
    """A note post through the social service (``hold``: stored held with a system report)."""
    post = await social_service.create_post(
        session,
        author_id=author_id,
        kind=PostKind.NOTE,
        body=body,
        visibility=visibility,
        hold=hold,
    )
    await session.commit()
    return post


async def comment(
    session: AsyncSession,
    post: PostRow,
    author_id: uuid.UUID,
    *,
    body: str = COMMENT_TEXT,
    parent_id: uuid.UUID | None = None,
    hold: RuleFinding | None = None,
) -> CommentRow:
    """A comment through the social service (counters updated)."""
    row = await social_service.create_comment(
        session, post=post, author_id=author_id, body=body, parent_id=parent_id, hold=hold
    )
    await session.commit()
    return row


async def report(
    client: httpx.AsyncClient,
    actor: Actor,
    target_type: ReportTargetType | str,
    target_id: uuid.UUID,
    *,
    reason: str = "spam",
    details: str | None = None,
    expect: int = 202,
) -> dict[str, Any]:
    """``POST /reports``; the response body."""
    payload: dict[str, Any] = {
        "target_type": str(target_type),
        "target_id": str(target_id),
        "reason": reason,
    }
    if details is not None:
        payload["details"] = details
    response = await client.post(f"{API}/reports", json=payload, headers=actor.headers)
    assert response.status_code == expect, response.text
    body: dict[str, Any] = response.json()
    return body


async def resolve(
    client: httpx.AsyncClient,
    actor: Actor,
    report_id: str | uuid.UUID,
    action: str,
    *,
    note: str | None = None,
    expect: int = 200,
) -> dict[str, Any]:
    """``POST /admin/reports/{report_id}/resolve``; the response body."""
    payload: dict[str, Any] = {"action": action}
    if note is not None:
        payload["note"] = note
    response = await client.post(
        f"{API}/admin/reports/{report_id}/resolve", json=payload, headers=actor.headers
    )
    assert response.status_code == expect, response.text
    body: dict[str, Any] = response.json()
    return body


async def reports_of(
    session: AsyncSession, target_type: ReportTargetType, target_id: uuid.UUID
) -> list[ModerationReport]:
    """Every report of the target, oldest first (a fresh read)."""
    await session.commit()
    rows = await session.scalars(
        sa.select(ModerationReport)
        .where(ModerationReport.target_type == target_type, ModerationReport.target_id == target_id)
        .order_by(ModerationReport.created_at, ModerationReport.id)
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def open_reports(
    session: AsyncSession, target_type: ReportTargetType, target_id: uuid.UUID
) -> list[ModerationReport]:
    return [
        row
        for row in await reports_of(session, target_type, target_id)
        if row.status in {ReportStatus.OPEN, ReportStatus.REVIEWING}
    ]


async def post_row(session: AsyncSession, post_id: uuid.UUID) -> PostRow:
    await session.commit()
    return (await social_service.get_posts(session, [post_id]))[post_id]


async def follow(session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID) -> None:
    """An accepted follow (public profiles) through the social service (counters updated)."""
    await social_service.follow_user(session, follower_id=follower_id, followee_id=followee_id)
    await session.commit()


def problem(response: httpx.Response) -> tuple[int, str]:
    """``(status, code)`` of a problem+json answer."""
    code: str = response.json().get("code", "")
    return response.status_code, code
