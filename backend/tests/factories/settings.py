"""User settings and support tickets for tests.

``set_user_settings`` inserts or updates the user's ``user_settings`` row
(registration creates none; a missing row means the model defaults);
``create_ticket`` inserts a support ticket in any state.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import uuid7
from app.modules.settings.enums import SupportCategory, TicketStatus
from app.modules.settings.models import SupportTicket, UserSettings


async def set_user_settings(
    session: AsyncSession, user_id: uuid.UUID, *, commit: bool = True, **values: Any
) -> None:
    """Upsert ``user_settings`` of ``user_id`` with ``values`` (column name -> value)."""
    statement = pg_insert(UserSettings).values(user_id=user_id, **values)
    if values:
        statement = statement.on_conflict_do_update(
            index_elements=[UserSettings.user_id], set_=values
        )
    else:
        statement = statement.on_conflict_do_nothing(index_elements=[UserSettings.user_id])
    await session.execute(statement)
    await session.flush()
    if commit:
        await session.commit()


async def create_ticket(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    category: SupportCategory = SupportCategory.OTHER,
    subject: str = "Yardım isteği",  # noqa: RUF001 - Turkish dotless i
    body: str = "Gözlemim hakkında bir sorum var.",  # noqa: RUF001 - Turkish dotless i
    status: TicketStatus = TicketStatus.OPEN,
    response: str | None = None,
    handled_by_id: uuid.UUID | None = None,
    commit: bool = True,
) -> SupportTicket:
    """Insert a support ticket (``response`` also sets ``responded_at``)."""
    now = datetime.now(UTC)
    ticket = SupportTicket(
        id=uuid7(),
        user_id=user_id,
        category=category,
        subject=subject,
        body=body,
        status=status,
        response=response,
        responded_at=now if response is not None else None,
        handled_by_id=handled_by_id,
        resolved_at=now if status in {TicketStatus.RESOLVED, TicketStatus.CLOSED} else None,
    )
    session.add(ticket)
    await session.flush()
    if commit:
        await session.commit()
    return ticket
