"""``settings.service.get_location_precision``: the stored preference or the default."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import LocationVisibility
from app.modules.settings.models import UserSettings
from app.modules.settings.service import DEFAULT_LOCATION_PRECISION, get_location_precision
from tests.factories.auth import create_user


async def test_a_user_without_settings_gets_the_default(
    session: AsyncSession, settings: Settings
) -> None:
    user = await create_user(session, settings=settings.security)

    assert await get_location_precision(session, user.id) is LocationVisibility.EXACT
    assert DEFAULT_LOCATION_PRECISION is LocationVisibility.EXACT


@pytest.mark.parametrize("preference", list(LocationVisibility))
async def test_the_stored_preference_is_returned(
    session: AsyncSession, settings: Settings, preference: LocationVisibility
) -> None:
    user = await create_user(session, settings=settings.security)
    other = await create_user(session, settings=settings.security)
    session.add(UserSettings(user_id=user.id, location_precision=preference))
    session.add(UserSettings(user_id=other.id, location_precision=LocationVisibility.HIDDEN))
    await session.commit()

    assert await get_location_precision(session, user.id) is preference


async def test_a_row_created_without_a_value_has_the_default(
    session: AsyncSession, settings: Settings
) -> None:
    user = await create_user(session, settings=settings.security)
    session.add(UserSettings(user_id=user.id))
    await session.commit()

    assert await get_location_precision(session, user.id) is DEFAULT_LOCATION_PRECISION
