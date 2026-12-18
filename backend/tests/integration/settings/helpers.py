"""Helpers of the settings, account and erasure integration tests.

API calls, inline event delivery (the real relay and consumers in process),
outbox and bucket reads. Texts avoid URLs, coordinate-like numbers, listed
terms and reserved names, so the built-in moderation rules never change a
result.
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any, Final

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.storage import Bucket, object_storage
from app.events.models import OutboxEvent
from app.modules.auth.models import User
from app.modules.media.enums import MediaPurpose
from app.workers.inline import DrainReport, consumer_handlers, drain_outbox
from tests.factories.auth import DEFAULT_PASSWORD, auth_headers
from tests.factories.media import create_uploaded_media, image_bytes

API: Final = "/api/v1"
# Spil Dagi: the GPS position written into test photos' EXIF.
EXIF_GPS: Final = (38.6101, 27.4512, 1043.7)


def headers(settings: Settings, user: User | None) -> dict[str, str]:
    """The bearer header of ``user`` (none for an anonymous caller)."""
    return auth_headers(settings, user) if user is not None else {}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def drain(settings: Settings) -> DrainReport:
    """Deliver every pending outbox event to its consumers in process."""
    return await drain_outbox(
        db.sessionmaker, settings=settings, handlers=consumer_handlers(settings)
    )


async def outbox_types(session: AsyncSession) -> Counter[str]:
    """How many outbox rows of each event type exist (any status)."""
    rows = await session.scalars(sa.select(OutboxEvent.event_type))
    return Counter(rows)


async def outbox_payloads(session: AsyncSession, event_type: str) -> list[dict[str, Any]]:
    """The payloads of the outbox rows of ``event_type``, oldest first."""
    rows = await session.scalars(
        sa.select(OutboxEvent.payload)
        .where(OutboxEvent.event_type == event_type)
        .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
    )
    return [dict(row) for row in rows]


async def login(
    client: httpx.AsyncClient, email: str, password: str = DEFAULT_PASSWORD
) -> httpx.Response:
    return await client.post(f"{API}/auth/login", json={"email": email, "password": password})


async def tokens_of(client: httpx.AsyncClient, user: User) -> dict[str, Any]:
    """A real session of ``user`` (``POST /auth/login``): the token pair."""
    assert user.email is not None
    response = await login(client, user.email)
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()["tokens"]
    return tokens


async def upload_avatar(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    seed: int = 0,
    gps: tuple[float, float, float] | None = EXIF_GPS,
) -> uuid.UUID:
    """An uploaded (not yet confirmed) avatar photo; its EXIF carries ``gps``."""
    return await create_uploaded_media(
        session, owner_id=owner_id, purpose=MediaPurpose.AVATAR, data=image_bytes(seed, gps=gps)
    )


async def bucket_keys(bucket: Bucket, prefix: str = "") -> set[str]:
    """Every object key of ``bucket`` (the session's buckets) under ``prefix``."""
    keys: set[str] = set()
    pages = object_storage.client.get_paginator("list_objects_v2").paginate(
        Bucket=object_storage.bucket_name(bucket), Prefix=prefix
    )
    async for page in pages:
        keys.update(item["Key"] for item in page.get("Contents", []))
    return keys


async def media_keys(media_id: uuid.UUID) -> set[tuple[Bucket, str]]:
    """Every stored object of a media asset (original and derivatives, both buckets)."""
    found: set[tuple[Bucket, str]] = set()
    for bucket in Bucket:
        for key in await bucket_keys(bucket):
            if str(media_id) in key:
                found.add((bucket, key))
    return found
