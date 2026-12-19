"""Phase 4 auth service functions: moderator bans, account locks, profile
cards and counters, admin briefs, avatars and profile clearing."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import db
from app.core.orm import uuid7
from app.core.security import UserRole
from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations
from app.modules.auth import service
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import RefreshToken, User, UserProfile
from app.modules.auth.schemas import PublicUserOut, public_user_out
from app.modules.auth.service import (
    AdminUserBrief,
    CannotTargetSelfError,
    CannotTargetStaffError,
    ClearedProfile,
    NotBannedError,
    ProfileCounterDelta,
    UserNotFoundError,
    UserSummary,
)
from app.modules.media.enums import MediaPurpose
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.integration.auth.helpers import live_tokens, user_row
from tests.locks import backend_pid, wait_until_blocked

pytestmark = pytest.mark.usefixtures("worker_resources")


async def _profile(session: AsyncSession, user_id: uuid.UUID) -> UserProfile:
    await session.commit()
    profile = await session.scalar(
        sa.select(UserProfile)
        .where(UserProfile.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    assert profile is not None
    await session.commit()
    return profile


async def _issue_refresh_token(session: AsyncSession, user: User) -> None:
    session.add(
        RefreshToken(
            id=uuid7(),
            user_id=user.id,
            family_id=uuid7(),
            token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    await session.commit()


# --- Bans -----------------------------------------------------------------------------


async def test_a_moderator_bans_and_unbans_an_account(session: AsyncSession) -> None:
    moderator = await create_user(session, role=UserRole.MODERATOR)
    target = await create_user(session)
    target_id, moderator_id = target.id, moderator.id
    await _issue_refresh_token(session, target)

    assert await service.ban_account(session, actor_id=moderator_id, user_id=target_id) is True
    assert await service.ban_account(session, actor_id=moderator_id, user_id=target_id) is False
    await session.commit()

    banned = await user_row(session, target_id)
    assert banned.status is UserStatus.BANNED
    assert banned.token_version == 1
    assert await live_tokens(session, target_id) == []

    await service.unban_account(session, actor_id=moderator_id, user_id=target_id)
    await session.commit()
    active = await user_row(session, target_id)
    assert active.status is UserStatus.ACTIVE
    assert active.token_version == 2

    with pytest.raises(NotBannedError):
        await service.unban_account(session, actor_id=moderator_id, user_id=target_id)
    await session.rollback()


async def test_bans_refuse_self_staff_unknown_and_deleted_targets(session: AsyncSession) -> None:
    moderator = await create_user(session, role=UserRole.MODERATOR)
    colleague = await create_user(session, role=UserRole.MODERATOR)
    deleted = await create_user(session, status=UserStatus.DELETED)
    actor_id = moderator.id
    cases: list[tuple[uuid.UUID, type[Exception]]] = [
        (actor_id, CannotTargetSelfError),
        (colleague.id, CannotTargetStaffError),
        (deleted.id, UserNotFoundError),
        (uuid.uuid4(), UserNotFoundError),
    ]

    for user_id, error in cases:
        for action in (service.ban_account, service.unban_account):
            with pytest.raises(error):
                await action(session, actor_id=actor_id, user_id=user_id)
            await session.rollback()


async def test_the_self_check_precedes_the_role_check(session: AsyncSession) -> None:
    user = await create_user(session)
    user_id = user.id

    with pytest.raises(CannotTargetSelfError):
        await service.ban_account(session, actor_id=user_id, user_id=user_id)
    await session.rollback()
    assert (await user_row(session, user_id)).status is UserStatus.ACTIVE


# --- Status, locks and token revocation -----------------------------------------------


async def test_account_status_and_lock_account(session: AsyncSession) -> None:
    frozen = await create_user(session, status=UserStatus.FROZEN)
    frozen_id = frozen.id

    assert await service.account_status(session, frozen_id) is UserStatus.FROZEN
    assert await service.account_status(session, uuid.uuid4()) is None
    assert await service.lock_account(session, frozen_id) is UserStatus.FROZEN
    assert await service.lock_account(session, uuid.uuid4()) is None

    # The lock blocks a concurrent status change until the holder ends.
    holder_pid = await backend_pid(session)
    async with db.sessionmaker() as other, db.sessionmaker() as observer:

        async def freeze() -> bool:
            changed = await service.set_account_status(other, frozen_id, UserStatus.ACTIVE)
            await other.commit()
            return changed

        task = asyncio.create_task(freeze())
        await wait_until_blocked(observer, task, holder_pid=holder_pid)
        await session.commit()
        assert await task is True
    assert await service.account_status(session, frozen_id) is UserStatus.ACTIVE
    await session.commit()


async def test_revoke_access_tokens_bumps_the_version_of_live_accounts(
    session: AsyncSession,
) -> None:
    user = await create_user(session, token_version=4)
    deleted = await create_user(session, status=UserStatus.DELETED)
    user_id, deleted_id = user.id, deleted.id

    assert await service.revoke_access_tokens(session, user_id) is True
    assert await service.revoke_access_tokens(session, deleted_id) is False
    assert await service.revoke_access_tokens(session, uuid.uuid4()) is False
    await session.commit()

    assert (await user_row(session, user_id)).token_version == 5
    assert (await user_row(session, deleted_id)).token_version == 0


# --- Profiles, counters and briefs ----------------------------------------------------


async def test_profile_cards_of_active_accounts_only(session: AsyncSession) -> None:
    active = await create_user(
        session,
        username="dag_gezgini",
        display_name="Dağ Gezgini",
        bio="Orkide meraklısı.",  # noqa: RUF001 - Turkish dotless i
        location_label="Bozdağ",
    )
    frozen = await create_user(session, status=UserStatus.FROZEN)
    deleted = await create_user(session, status=UserStatus.DELETED)
    active_id = active.id

    cards = await service.get_profile_cards(session, [active_id, frozen.id, deleted.id])

    assert set(cards) == {active_id}
    card = cards[active_id]
    assert (card.username, card.display_name, card.bio, card.location_label) == (
        "dag_gezgini",
        "Dağ Gezgini",
        "Orkide meraklısı.",  # noqa: RUF001 - Turkish dotless i
        "Bozdağ",
    )
    assert (card.follower_count, card.following_count, card.post_count) == (0, 0, 0)
    assert card.avatar_url is None
    assert await service.get_profile_cards(session, []) == {}
    assert await service.find_user_id_by_username(session, " DAG_gezgini ") == active_id
    assert await service.find_user_id_by_username(session, "nobody_here") is None


async def test_profile_counters_never_drop_below_zero(session: AsyncSession) -> None:
    first = await create_user(session)
    second = await create_user(session)
    deleted = await create_user(session, status=UserStatus.DELETED)
    first_id, second_id = first.id, second.id

    await service.adjust_profile_counters(
        session,
        {
            second_id: ProfileCounterDelta(followers=2, following=1, posts=3),
            first_id: ProfileCounterDelta(followers=-1, following=5),
            deleted.id: ProfileCounterDelta(posts=1),
        },
    )
    await service.adjust_profile_counters(
        session, {second_id: ProfileCounterDelta(posts=-1), first_id: ProfileCounterDelta()}
    )
    await session.commit()

    one = await _profile(session, first_id)
    two = await _profile(session, second_id)
    assert (one.follower_count, one.following_count, one.post_count) == (0, 5, 0)
    assert (two.follower_count, two.following_count, two.post_count) == (2, 1, 2)
    assert ProfileCounterDelta().is_zero


async def test_summaries_and_admin_briefs_include_every_status(session: AsyncSession) -> None:
    moderator = await create_user(session, role=UserRole.MODERATOR, username="moderator_1")
    banned = await create_user(session, status=UserStatus.BANNED, username="kural_disi")
    deleted = await create_user(session, status=UserStatus.DELETED)
    unknown = uuid.uuid4()
    ids = [moderator.id, banned.id, deleted.id, unknown]

    summaries = await service.get_user_summaries(session, ids)
    briefs = await service.get_admin_user_briefs(session, ids)

    assert summaries == {
        moderator.id: UserSummary(moderator.id, UserRole.MODERATOR, UserStatus.ACTIVE),
        banned.id: UserSummary(banned.id, UserRole.USER, UserStatus.BANNED),
        deleted.id: UserSummary(deleted.id, UserRole.USER, UserStatus.DELETED),
    }
    assert briefs == {
        moderator.id: AdminUserBrief(
            moderator.id, "moderator_1", UserRole.MODERATOR, UserStatus.ACTIVE
        ),
        banned.id: AdminUserBrief(banned.id, "kural_disi", UserRole.USER, UserStatus.BANNED),
        deleted.id: AdminUserBrief(deleted.id, None, UserRole.USER, UserStatus.DELETED),
    }
    assert await service.get_user_summaries(session, []) == {}
    assert await service.get_admin_user_briefs(session, []) == {}


async def test_public_user_objects_follow_status_and_blocks(session: AsyncSession) -> None:
    shown = await create_user(session, username="gorunen", display_name="Görünen")
    frozen = await create_user(session, status=UserStatus.FROZEN)
    briefs = await service.get_user_briefs(session, [shown.id, frozen.id])
    viewer_id = uuid.uuid4()

    assert public_user_out(briefs[shown.id], ANONYMOUS_VIEWER) == PublicUserOut(
        id=shown.id, username="gorunen", display_name="Görünen", avatar_url=None
    )
    assert public_user_out(briefs[frozen.id], ANONYMOUS_VIEWER) is None
    blocked = ViewerRelations(
        user_id=viewer_id, followee_ids=frozenset(), blocked_ids=frozenset({shown.id})
    )
    assert public_user_out(briefs[shown.id], blocked) is None
    assert public_user_out(None, ANONYMOUS_VIEWER) is None


# --- Avatars and profile clearing -----------------------------------------------------


async def test_replace_avatar_returns_the_previous_media(session: AsyncSession) -> None:
    user = await create_user(session)
    deleted = await create_user(session, status=UserStatus.DELETED)
    user_id = user.id
    first = await insert_media_asset(session, purpose=MediaPurpose.AVATAR, owner_id=user_id)
    second = await insert_media_asset(session, purpose=MediaPurpose.AVATAR, owner_id=user_id)

    assert (
        await service.replace_avatar(session, user_id, media_id=first, avatar_key="derived/a.webp")
        is None
    )
    assert (
        await service.replace_avatar(session, user_id, media_id=second, avatar_key="derived/b.webp")
        == first
    )
    await session.commit()
    profile = await _profile(session, user_id)
    assert (profile.avatar_media_id, profile.avatar_key) == (second, "derived/b.webp")

    assert await service.replace_avatar(session, user_id, media_id=None, avatar_key=None) == second
    assert await service.replace_avatar(session, deleted.id, media_id=first, avatar_key="x") is None
    await session.commit()
    profile = await _profile(session, user_id)
    assert (profile.avatar_media_id, profile.avatar_key) == (None, None)


async def test_clear_profile_content_removes_user_written_fields(session: AsyncSession) -> None:
    user = await create_user(
        session, display_name="Ayşe", bio="Merhaba", location_label="İzmir", username="ayse_k"
    )
    empty = await create_user(session)
    deleted = await create_user(session, status=UserStatus.DELETED)
    user_id = user.id
    avatar = await insert_media_asset(session, purpose=MediaPurpose.AVATAR, owner_id=user_id)
    await service.replace_avatar(session, user_id, media_id=avatar, avatar_key="derived/c.webp")
    await session.commit()

    cleared = await service.clear_profile_content(session, user_id)
    await session.commit()

    assert cleared == ClearedProfile(changed=True, avatar_media_id=avatar)
    profile = await _profile(session, user_id)
    assert profile.username == "ayse_k"
    assert (
        profile.display_name,
        profile.bio,
        profile.location_label,
        profile.avatar_media_id,
        profile.avatar_key,
    ) == (None, None, None, None, None)
    assert await service.clear_profile_content(session, user_id) == ClearedProfile(False, None)
    assert await service.clear_profile_content(session, empty.id) == ClearedProfile(False, None)
    assert await service.clear_profile_content(session, deleted.id) == ClearedProfile(False, None)
    await session.commit()
