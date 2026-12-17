"""Notifications use cases: creation by event consumers, the inbox, retention.

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the consumer or the router owns the transaction (the purge owns its
own short transactions).

Creation
--------
Notifications are created only by the ``notifications`` event consumer
(:mod:`app.modules.notifications.consumers`). Each row carries
``dedupe_key = f"{event_id}:{kind}"`` and is inserted with
``ON CONFLICT (user_id, dedupe_key) DO NOTHING``
(:func:`add_notifications`), so a redelivered event never notifies twice.
``actor_id`` stays NULL: Phase 3 notifications are about the recipient's own
content. A recipient who is not active, or whose
``notification_preferences`` turn the kind off for the in-app channel, gets
nothing (:func:`is_deliverable`). Payloads hold the recipient's own data
only: never coordinates, cells, names, other users' ids or observation ids,
or free text (:func:`app.modules.notifications.consumers.notification_for`
builds them).

Inbox
-----
A user reads only their own rows: :func:`list_notifications` (keyset,
cursor scope :data:`NOTIFICATIONS_CURSOR_SCOPE`, key ``created_at DESC, id
DESC``), :func:`unread_count`, :func:`mark_read` (another user's id is the
same 404 as an unknown one) and :func:`mark_all_read`.

Retention
---------
:func:`purge_read_notifications` deletes read notifications created more than
``notifications.retention_days`` ago, in batches of
:data:`PURGE_BATCH_SIZE` (task ``circuif.maintenance.notifications_purge``,
daily). Unread notifications are kept whatever their age.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import NotFoundError
from app.core.orm import uuid7
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.modules.auth import service as auth_service
from app.modules.notifications.enums import NotificationKind
from app.modules.notifications.models import Notification
from app.modules.settings import service as settings_service

# Cursor scope of ``GET /notifications`` (sort key: created_at, id; both descending).
NOTIFICATIONS_CURSOR_SCOPE: Final = "notifications"
# Rows deleted per purge transaction, and the bound of one purge run.
PURGE_BATCH_SIZE: Final = 1000
PURGE_MAX_BATCHES: Final = 1000
# Length of notifications.dedupe_key.
DEDUPE_KEY_MAX_LENGTH: Final = 128


class NotificationNotFoundError(NotFoundError):
    """No such notification of the caller (another user's is indistinguishable)."""

    default_code = "notification_not_found"
    default_detail = "The notification was not found."


@dataclass(frozen=True, slots=True)
class NotificationDraft:
    """A notification to create (``payload``: JSON-safe, the recipient's own data)."""

    user_id: uuid.UUID
    kind: NotificationKind
    payload: Mapping[str, Any]
    dedupe_key: str


@dataclass(frozen=True, slots=True)
class NotificationRow:
    """A stored notification as its recipient sees it."""

    id: uuid.UUID
    kind: NotificationKind
    payload: dict[str, Any]
    created_at: datetime
    read_at: datetime | None


def dedupe_key(event_id: uuid.UUID, kind: NotificationKind) -> str:
    """The dedupe key of the notification ``kind`` caused by ``event_id``."""
    key = f"{event_id}:{kind.value}"
    if len(key) > DEDUPE_KEY_MAX_LENGTH:
        msg = "the dedupe key exceeds the column length"
        raise ValueError(msg)
    return key


async def is_deliverable(session: AsyncSession, user_id: uuid.UUID, kind: NotificationKind) -> bool:
    """Whether ``user_id`` is active and accepts in-app notifications of ``kind``."""
    if not await auth_service.is_active_user(session, user_id):
        return False
    return await settings_service.notification_enabled(
        session, user_id, kind.value, settings_service.IN_APP_CHANNEL
    )


async def add_notifications(session: AsyncSession, drafts: Sequence[NotificationDraft]) -> int:
    """Insert ``drafts`` in one statement, skipping (user, dedupe key) pairs that
    exist; returns the number of rows inserted. The caller checked
    :func:`is_deliverable` for every recipient."""
    if not drafts:
        return 0
    statement = (
        pg_insert(Notification)
        .values(
            [
                {
                    "id": uuid7(),
                    "user_id": draft.user_id,
                    "kind": draft.kind,
                    "actor_id": None,
                    "payload": dict(draft.payload),
                    "dedupe_key": draft.dedupe_key,
                }
                for draft in drafts
            ]
        )
        .on_conflict_do_nothing(index_elements=[Notification.user_id, Notification.dedupe_key])
        .returning(Notification.id)
    )
    return len((await session.execute(statement)).all())


def _row(row: Any) -> NotificationRow:
    return NotificationRow(
        id=row.id,
        kind=NotificationKind(row.kind),
        payload=dict(row.payload or {}),
        created_at=row.created_at,
        read_at=row.read_at,
    )


async def list_notifications(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    unread_only: bool,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[NotificationRow], str | None]:
    """The user's notifications, newest first (``created_at DESC, id DESC``).

    ``unread_only`` keeps rows without ``read_at``. A tampered or foreign
    cursor is 422 ``invalid_cursor``.
    """
    after = codec.decode_optional(
        cursor, scope=NOTIFICATIONS_CURSOR_SCOPE, types=(datetime, uuid.UUID)
    )
    query = sa.select(
        Notification.id,
        Notification.kind,
        Notification.payload,
        Notification.created_at,
        Notification.read_at,
    ).where(Notification.user_id == user_id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if after is not None:
        query = query.where(
            keyset_condition(
                (Notification.created_at.expression, Notification.id.expression),
                after,
                descending=True,
            )
        )
    query = query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1)
    rows = [_row(row) for row in await session.execute(query)]
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=NOTIFICATIONS_CURSOR_SCOPE,
        key=lambda notification: (notification.created_at, notification.id),
    )


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Number of the user's unread notifications (``ix_notifications_unread``)."""
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )
    return int(count or 0)


async def mark_read(
    session: AsyncSession, user_id: uuid.UUID, notification_id: uuid.UUID, *, now: datetime
) -> None:
    """Mark the user's notification read (idempotent: a read one keeps its ``read_at``).

    Raises :class:`NotificationNotFoundError` for an unknown id or another
    user's notification.
    """
    updated = await session.scalar(
        sa.update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=now)
        .returning(Notification.id)
        .execution_options(synchronize_session=False)
    )
    if updated is not None:
        return
    exists = await session.scalar(
        sa.select(sa.literal(True)).where(
            Notification.id == notification_id, Notification.user_id == user_id
        )
    )
    if not exists:
        raise NotificationNotFoundError


async def mark_all_read(session: AsyncSession, user_id: uuid.UUID, *, now: datetime) -> int:
    """Mark every unread notification of the user read; returns how many changed."""
    rows = await session.execute(
        sa.update(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        .values(read_at=now)
        .returning(Notification.id)
        .execution_options(synchronize_session=False)
    )
    return len(rows.all())


async def purge_read_notifications(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    older_than: timedelta,
    batch_size: int = PURGE_BATCH_SIZE,
    max_batches: int = PURGE_MAX_BATCHES,
) -> int:
    """Delete read notifications created more than ``older_than`` ago.

    Bounded batches, each its own short transaction (``SKIP LOCKED``: rows
    being marked read right now are left for the next run). Returns the
    number of rows deleted.
    """
    if batch_size < 1 or max_batches < 1:
        msg = "batch_size and max_batches must be >= 1"
        raise ValueError(msg)
    victims = (
        sa.select(Notification.id)
        .where(
            Notification.read_at.is_not(None),
            Notification.created_at < sa.func.now() - older_than,
        )
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    statement = (
        sa.delete(Notification)
        .where(Notification.id.in_(victims.scalar_subquery()))
        .returning(Notification.id)
        .execution_options(synchronize_session=False)
    )
    deleted = 0
    for _ in range(max_batches):
        async with session_factory() as session, session.begin():
            count = len((await session.execute(statement)).all())
        deleted += count
        if count < batch_size:
            break
    return deleted
