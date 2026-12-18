"""Helpers of the social integration tests: API calls, uploaded photos, outbox reads.

Texts avoid URLs, coordinate-like numbers and listed terms, so the built-in
moderation rules (wired by default from Phase 4 W3) never change a result.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.events.models import OutboxEvent
from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose
from app.modules.social.enums import ReportSource
from app.modules.social.models import ModerationReport
from app.workers.inline import consumer_handlers, drain_outbox
from tests.factories.auth import auth_headers
from tests.factories.media import create_uploaded_media, image_bytes

API: Final = "/api/v1"
NOTE_TEXT: Final = "Sabah yürüyüşünde çiçekli bademler gördük."


def headers(settings: Settings, user: User | None) -> dict[str, str]:
    """The bearer header of ``user`` (none for an anonymous caller)."""
    return auth_headers(settings, user) if user is not None else {}


async def create_note(
    client: httpx.AsyncClient,
    settings: Settings,
    author: User,
    *,
    body: str = NOTE_TEXT,
    visibility: str = "public",
    expect: int = 201,
) -> dict[str, Any]:
    """``POST /posts`` of a note; the response body."""
    response = await client.post(
        f"{API}/posts",
        json={"kind": "note", "body": body, "visibility": visibility},
        headers=headers(settings, author),
    )
    assert response.status_code == expect, response.text
    body_json: dict[str, Any] = response.json()
    return body_json


async def upload_photo(session: AsyncSession, owner_id: uuid.UUID, *, seed: int = 0) -> uuid.UUID:
    """An uploaded (not yet confirmed or processed) post photo of ``owner_id``."""
    return await create_uploaded_media(
        session, owner_id=owner_id, purpose=MediaPurpose.POST, data=image_bytes(seed)
    )


async def create_photo_post(
    client: httpx.AsyncClient,
    settings: Settings,
    author: User,
    media_ids: list[uuid.UUID],
    *,
    body: str | None = None,
    visibility: str = "public",
    expect: int = 201,
) -> httpx.Response:
    """``POST /posts`` of a photo post; the response."""
    payload: dict[str, Any] = {
        "kind": "photo",
        "media_ids": [str(media_id) for media_id in media_ids],
        "visibility": visibility,
    }
    if body is not None:
        payload["body"] = body
    response = await client.post(f"{API}/posts", json=payload, headers=headers(settings, author))
    assert response.status_code == expect, response.text
    return response


async def create_comment(
    client: httpx.AsyncClient,
    settings: Settings,
    author: User,
    post_id: str | uuid.UUID,
    *,
    body: str = "Ne güzel bir manzara.",
    parent_id: str | uuid.UUID | None = None,
    expect: int = 201,
) -> dict[str, Any]:
    """``POST /posts/{post_id}/comments``; the response body."""
    payload: dict[str, Any] = {"body": body}
    if parent_id is not None:
        payload["parent_id"] = str(parent_id)
    response = await client.post(
        f"{API}/posts/{post_id}/comments", json=payload, headers=headers(settings, author)
    )
    assert response.status_code == expect, response.text
    result: dict[str, Any] = response.json()
    return result


async def events_of(session: AsyncSession, event_type: str) -> list[dict[str, Any]]:
    """The payloads of the outbox rows of ``event_type``, oldest first."""
    await session.commit()
    rows = await session.scalars(
        sa.select(OutboxEvent).where(OutboxEvent.event_type == event_type).order_by(OutboxEvent.id)
    )
    return [dict(row.payload) for row in rows]


async def system_reports(
    session: AsyncSession, target_id: uuid.UUID | str
) -> list[ModerationReport]:
    """The system reports filed for ``target_id``."""
    await session.commit()
    rows = await session.scalars(
        sa.select(ModerationReport)
        .where(
            ModerationReport.target_id == uuid.UUID(str(target_id)),
            ModerationReport.source == ReportSource.SYSTEM,
        )
        .execution_options(populate_existing=True)
    )
    return list(rows)


async def drain(settings: Settings) -> None:
    """Deliver every recorded event to the real consumers in process."""
    await drain_outbox(db.sessionmaker, settings=settings, handlers=consumer_handlers(settings))


async def recount_profiles(session: AsyncSession) -> None:
    """Set every profile's counters from the source rows (arranging data with factories
    that insert posts or follows directly)."""
    await session.execute(
        sa.text(
            """
            UPDATE user_profiles AS profile SET
              follower_count = (SELECT count(*) FROM follows
                WHERE follows.followee_id = profile.user_id AND follows.status = 'accepted'),
              following_count = (SELECT count(*) FROM follows
                WHERE follows.follower_id = profile.user_id AND follows.status = 'accepted'),
              post_count = (SELECT count(*) FROM posts
                WHERE posts.author_id = profile.user_id
                  AND posts.deleted_at IS NULL AND posts.status = 'published')
            """
        )
    )
    await session.commit()
