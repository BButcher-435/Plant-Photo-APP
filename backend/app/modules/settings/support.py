"""Support tickets (contract 9.9, decision D54): public interface of the settings module next to
``service.py``.

A user opens a ticket (``open``), a moderator (``support:handle``) answers it
on the ticket, moves it to ``in_progress``, ``resolved`` or ``closed``, and the
owner may close it. An answer records ``support.ticket_answered`` (ids, the
status and the time only: never the text), which notifies the owner
(``support_ticket_answered``). A closed ticket is final. At most
``support.max_open_tickets`` tickets of a user are open or in progress at a
time (an advisory lock per user makes the cap exact under concurrent
creations).

Ticket text is shown only to its owner and to moderators and never logged.
Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.orm import uuid7
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.events.events import SupportTicketAnswered
from app.events.outbox import record_event
from app.modules.settings.enums import SupportCategory, TicketStatus
from app.modules.settings.models import SupportTicket

__all__ = [
    "ADMIN_CURSOR_SCOPE",
    "OPEN_TICKET_STATUSES",
    "OWN_CURSOR_SCOPE",
    "EmptyTicketUpdateError",
    "TicketClosedError",
    "TicketNotFoundError",
    "TicketRow",
    "TooManyOpenTicketsError",
    "close_own_ticket",
    "create_ticket",
    "get_own_ticket",
    "get_ticket",
    "list_own_tickets",
    "list_tickets",
    "update_ticket",
]

logger = structlog.get_logger(__name__)

OWN_CURSOR_SCOPE: Final = "support.own"
ADMIN_CURSOR_SCOPE: Final = "support.admin"
# Tickets that count against support.max_open_tickets.
OPEN_TICKET_STATUSES: Final = frozenset({TicketStatus.OPEN, TicketStatus.IN_PROGRESS})
# Statuses that end the work on a ticket (resolved_at is set).
_FINISHED_STATUSES: Final = frozenset({TicketStatus.RESOLVED, TicketStatus.CLOSED})
_USER_TICKETS_LOCK: Final = sa.text(
    "SELECT pg_advisory_xact_lock(hashtextextended('support:tickets:' || CAST(:u AS text), 0))"
)


class TicketNotFoundError(NotFoundError):
    default_code = "ticket_not_found"
    default_detail = "The support ticket was not found."


class TooManyOpenTicketsError(ConflictError):
    default_code = "too_many_open_tickets"
    default_detail = "You have too many open support tickets; close or wait for one first."


class TicketClosedError(ConflictError):
    default_code = "ticket_closed"
    default_detail = "The support ticket is closed."


class EmptyTicketUpdateError(ValidationError):
    default_code = "empty_update"
    default_detail = "The update must change at least one field."


@dataclass(frozen=True, slots=True)
class TicketRow:
    """A support ticket (its texts never appear in ``repr`` or logs)."""

    id: uuid.UUID
    user_id: uuid.UUID
    category: SupportCategory
    subject: str = field(repr=False)
    body: str = field(repr=False)
    status: TicketStatus
    response: str | None = field(repr=False)
    responded_at: datetime | None
    handled_by_id: uuid.UUID | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


_TICKET_COLUMNS: Final[tuple[Any, ...]] = (
    SupportTicket.id,
    SupportTicket.user_id,
    SupportTicket.category,
    SupportTicket.subject,
    SupportTicket.body,
    SupportTicket.status,
    SupportTicket.response,
    SupportTicket.responded_at,
    SupportTicket.handled_by_id,
    SupportTicket.resolved_at,
    SupportTicket.created_at,
    SupportTicket.updated_at,
)


def _row(row: Any) -> TicketRow:
    return TicketRow(
        id=row.id,
        user_id=row.user_id,
        category=SupportCategory(row.category),
        subject=row.subject,
        body=row.body,
        status=TicketStatus(row.status),
        response=row.response,
        responded_at=row.responded_at,
        handled_by_id=row.handled_by_id,
        resolved_at=row.resolved_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _lock_ticket(
    session: AsyncSession, ticket_id: uuid.UUID, *, user_id: uuid.UUID | None = None
) -> TicketRow:
    query = sa.select(*_TICKET_COLUMNS).where(SupportTicket.id == ticket_id)
    if user_id is not None:
        query = query.where(SupportTicket.user_id == user_id)
    row = (await session.execute(query.with_for_update())).first()
    if row is None:
        raise TicketNotFoundError
    return _row(row)


# --- Users ----------------------------------------------------------------------------------


async def create_ticket(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    category: SupportCategory,
    subject: str,
    body: str,
    max_open: int,
) -> TicketRow:
    """Open a ticket; 409 ``too_many_open_tickets`` at ``max_open`` open or in-progress ones."""
    await session.execute(_USER_TICKETS_LOCK, {"u": str(user_id)})
    open_count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(SupportTicket)
        .where(
            SupportTicket.user_id == user_id,
            SupportTicket.status.in_(sorted(OPEN_TICKET_STATUSES)),
        )
    )
    if int(open_count or 0) >= max_open:
        raise TooManyOpenTicketsError
    row = (
        await session.execute(
            sa.insert(SupportTicket)
            .values(
                id=uuid7(),
                user_id=user_id,
                category=category,
                subject=subject,
                body=body,
                status=TicketStatus.OPEN,
            )
            .returning(*_TICKET_COLUMNS)
        )
    ).one()
    ticket = _row(row)
    logger.info("support_ticket_created", ticket_id=str(ticket.id), category=category.value)
    return ticket


async def list_own_tickets(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    status: TicketStatus | None,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[TicketRow], str | None]:
    """The user's tickets, newest first (``ix_support_tickets_user_page``)."""
    after = codec.decode_optional(cursor, scope=OWN_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(*_TICKET_COLUMNS).where(SupportTicket.user_id == user_id)
    if status is not None:
        query = query.where(SupportTicket.status == status)
    if after is not None:
        columns: tuple[Any, ...] = (SupportTicket.created_at, SupportTicket.id)
        query = query.where(keyset_condition(columns, after, descending=True))
    rows = (
        await session.execute(
            query.order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc()).limit(
                limit + 1
            )
        )
    ).all()
    return paginate(
        [_row(row) for row in rows],
        limit=limit,
        codec=codec,
        scope=OWN_CURSOR_SCOPE,
        key=lambda ticket: (ticket.created_at, ticket.id),
    )


async def get_own_ticket(
    session: AsyncSession, user_id: uuid.UUID, ticket_id: uuid.UUID
) -> TicketRow:
    """The user's own ticket; another user's or an unknown one is 404 ``ticket_not_found``."""
    row = (
        await session.execute(
            sa.select(*_TICKET_COLUMNS).where(
                SupportTicket.id == ticket_id, SupportTicket.user_id == user_id
            )
        )
    ).first()
    if row is None:
        raise TicketNotFoundError
    return _row(row)


async def close_own_ticket(
    session: AsyncSession, user_id: uuid.UUID, ticket_id: uuid.UUID, *, now: datetime
) -> TicketRow:
    """Close the user's own ticket (idempotent: a closed ticket is returned unchanged)."""
    ticket = await _lock_ticket(session, ticket_id, user_id=user_id)
    if ticket.status is TicketStatus.CLOSED:
        return ticket
    row = (
        await session.execute(
            sa.update(SupportTicket)
            .where(SupportTicket.id == ticket.id)
            .values(
                status=TicketStatus.CLOSED,
                resolved_at=sa.func.coalesce(SupportTicket.resolved_at, now),
                updated_at=now,
            )
            .returning(*_TICKET_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    logger.info("support_ticket_closed_by_owner", ticket_id=str(ticket.id))
    return _row(row)


# --- Moderators -----------------------------------------------------------------------------


async def list_tickets(
    session: AsyncSession,
    *,
    status: TicketStatus | None,
    category: SupportCategory | None,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[TicketRow], str | None]:
    """Every user's tickets, oldest first (``created_at ASC, id ASC``)."""
    after = codec.decode_optional(cursor, scope=ADMIN_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(*_TICKET_COLUMNS)
    if status is not None:
        query = query.where(SupportTicket.status == status)
    if category is not None:
        query = query.where(SupportTicket.category == category)
    if after is not None:
        columns: tuple[Any, ...] = (SupportTicket.created_at, SupportTicket.id)
        query = query.where(keyset_condition(columns, after))
    rows = (
        await session.execute(
            query.order_by(SupportTicket.created_at, SupportTicket.id).limit(limit + 1)
        )
    ).all()
    return paginate(
        [_row(row) for row in rows],
        limit=limit,
        codec=codec,
        scope=ADMIN_CURSOR_SCOPE,
        key=lambda ticket: (ticket.created_at, ticket.id),
    )


async def get_ticket(session: AsyncSession, ticket_id: uuid.UUID) -> TicketRow:
    """Any ticket (moderators); 404 ``ticket_not_found``."""
    row = (
        await session.execute(sa.select(*_TICKET_COLUMNS).where(SupportTicket.id == ticket_id))
    ).first()
    if row is None:
        raise TicketNotFoundError
    return _row(row)


async def update_ticket(
    session: AsyncSession,
    ticket_id: uuid.UUID,
    *,
    handler_id: uuid.UUID,
    status: TicketStatus | None,
    response: str | None,
    now: datetime,
) -> TicketRow:
    """A moderator's answer and/or status change (ticket ``FOR UPDATE``).

    404 ``ticket_not_found``; 409 ``ticket_closed`` for a closed ticket; 422
    ``empty_update`` without a change. ``handled_by_id`` becomes the
    moderator; ``resolved``/``closed`` set ``resolved_at`` once; a
    ``response`` sets ``responded_at`` and records ``support.ticket_answered``
    (with the ticket's status after the update). The caller commits.
    """
    if status is None and response is None:
        raise EmptyTicketUpdateError
    ticket = await _lock_ticket(session, ticket_id)
    if ticket.status is TicketStatus.CLOSED:
        raise TicketClosedError
    new_status = status or ticket.status
    values: dict[str, Any] = {"handled_by_id": handler_id, "status": new_status, "updated_at": now}
    if new_status in _FINISHED_STATUSES:
        values["resolved_at"] = sa.func.coalesce(SupportTicket.resolved_at, now)
    if response is not None:
        values["response"] = response
        values["responded_at"] = now
    row = (
        await session.execute(
            sa.update(SupportTicket)
            .where(SupportTicket.id == ticket.id)
            .values(**values)
            .returning(*_TICKET_COLUMNS)
            .execution_options(synchronize_session=False)
        )
    ).one()
    updated = _row(row)
    if response is not None:
        record_event(
            session,
            SupportTicketAnswered(
                ticket_id=updated.id,
                user_id=updated.user_id,
                status=updated.status.value,
                answered_at=now,
            ),
        )
    logger.info(
        "support_ticket_updated",
        ticket_id=str(updated.id),
        status=updated.status.value,
        answered=response is not None,
        handler_id=str(handler_id),
    )
    return updated
