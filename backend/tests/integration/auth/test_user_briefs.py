"""``auth.service.get_user_briefs`` and ``is_active_user`` (other modules' view of users)."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.storage import object_storage
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import UserProfile
from app.modules.auth.service import UserBrief, get_user_briefs, is_active_user
from tests.factories.auth import create_user


async def _set_avatar(session: AsyncSession, user_id: uuid.UUID, key: str) -> None:
    await session.execute(
        sa.update(UserProfile).where(UserProfile.user_id == user_id).values(avatar_key=key)
    )
    await session.commit()


async def test_briefs_of_active_users(session: AsyncSession, settings: Settings) -> None:
    user = await create_user(
        session, settings=settings.security, username="ayse_doga", display_name="Ayşe"
    )

    briefs = await get_user_briefs(session, [user.id, uuid.uuid4()])

    assert briefs == {
        user.id: UserBrief(
            id=user.id,
            username="ayse_doga",
            display_name="Ayşe",
            avatar_url=None,
            is_active=True,
        )
    }
    assert await get_user_briefs(session, []) == {}


@pytest.mark.parametrize("status", [UserStatus.FROZEN, UserStatus.BANNED, UserStatus.DELETED])
async def test_non_active_users_carry_no_profile_data(
    session: AsyncSession, settings: Settings, status: UserStatus
) -> None:
    user = await create_user(session, settings=settings.security, status=status)

    brief = (await get_user_briefs(session, [user.id]))[user.id]

    assert brief == UserBrief(
        id=user.id, username=None, display_name=None, avatar_url=None, is_active=False
    )
    assert await is_active_user(session, user.id) is False


async def test_avatar_urls_are_public_urls_of_servable_keys(
    session: AsyncSession, worker_resources: Settings
) -> None:
    public = await create_user(session, settings=worker_resources.security)
    upload = await create_user(session, settings=worker_resources.security)
    original = await create_user(session, settings=worker_resources.security)
    await _set_avatar(session, public.id, f"derived/avatar/{public.id}.webp")
    await _set_avatar(session, upload.id, f"uploads/avatar/2026/12/{upload.id}.jpg")
    await _set_avatar(session, original.id, f"ingested/avatar/2026/12/{original.id}.jpg")

    briefs = await get_user_briefs(session, [public.id, upload.id, original.id])

    assert briefs[public.id].avatar_url == object_storage.public_url(
        f"derived/avatar/{public.id}.webp"
    )
    assert briefs[upload.id].avatar_url is None
    assert briefs[original.id].avatar_url is None


async def test_is_active_user(session: AsyncSession, settings: Settings) -> None:
    user = await create_user(session, settings=settings.security)

    assert await is_active_user(session, user.id) is True
    assert await is_active_user(session, uuid.uuid4()) is False
