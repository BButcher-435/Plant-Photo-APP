"""Notifications for tests: stored rows in any state and reading them back.

``create_notification`` inserts a row directly (the consumer is the only
production writer) and can backdate it (``created_at``) or mark it read
(``read_at``). ``notifications_of`` reads a user's rows as committed now.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import uuid7
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.models import Notification


async def create_notification(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: NotificationKind = NotificationKind.OBSERVATION_VERIFIED,
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
    read_at: datetime | None = None,
    dedupe_key: str | None = None,
    actor_id: uuid.UUID | None = None,
    commit: bool = True,
) -> Notification:
    """Insert a notification of ``user_id`` (``actor_id``: who caused it)."""
    values: dict[str, Any] = {}
    if created_at is not None:
        values["created_at"] = created_at
    notification = Notification(
        id=uuid7(),
        user_id=user_id,
        kind=kind,
        payload=payload if payload is not None else {"observation_id": str(uuid7())},
        dedupe_key=dedupe_key or f"test:{uuid.uuid4()}",
        actor_id=actor_id,
        read_at=read_at,
        **values,
    )
    session.add(notification)
    await session.flush()
    if commit:
        await session.commit()
    return notification


async def notifications_of(session: AsyncSession, user_id: uuid.UUID) -> list[Notification]:
    """The user's notifications as committed now, oldest first."""
    await session.commit()
    rows = list(
        await session.scalars(
            sa.select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.created_at, Notification.id)
            .execution_options(populate_existing=True)
        )
    )
    await session.commit()
    return rows
