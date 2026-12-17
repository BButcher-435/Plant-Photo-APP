"""User settings for tests: privacy switches and notification preferences.

``set_user_settings`` inserts or updates the user's ``user_settings`` row
(registration creates none; a missing row means the model defaults).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.settings.models import UserSettings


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
