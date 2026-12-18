"""``GET /auth/me`` and the auth module's service interface."""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import UserRole
from app.modules.auth import service
from app.modules.auth.enums import RefreshTokenRevokeReason, UserStatus
from app.modules.auth.models import ExpertSpecialty
from tests.factories.auth import auth_headers
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import AUTH, login, problem, tokens_of, user_row


async def test_me_returns_the_callers_account(
    client: httpx.AsyncClient, make_user: MakeUser, api_settings: Settings
) -> None:
    user = await make_user(
        role=UserRole.EXPERT,
        username="Spil.Uzmani",
        display_name="Spil Dağ\u0131 Uzman\u0131",
        specialties=["tree", "flower"],
    )

    response = await client.get(f"{AUTH}/me", headers=auth_headers(api_settings, user))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "id": str(user.id),
        "email": user.email,
        "role": "expert",
        "status": "active",
        "username": "Spil.Uzmani",
        "display_name": "Spil Dağ\u0131 Uzman\u0131",
        "avatar_url": None,
        "specialties": ["flower", "tree"],
    }


async def test_me_requires_authentication(client: httpx.AsyncClient) -> None:
    assert problem(await client.get(f"{AUTH}/me")) == (401, "authentication_required")


async def test_public_profiles_only_hold_public_fields(
    session: AsyncSession, make_user: MakeUser
) -> None:
    first = await make_user(username="birinci", display_name="Birinci")
    second = await make_user(username="ikinci")
    tombstone = await make_user(status=UserStatus.DELETED)

    profiles = await service.get_public_profiles(
        session, [first.id, second.id, tombstone.id, uuid.uuid4(), first.id]
    )

    assert profiles == {
        first.id: service.PublicProfile(first.id, "birinci", "Birinci"),
        second.id: service.PublicProfile(second.id, "ikinci", None),
    }
    assert await service.get_public_profiles(session, []) == {}


async def test_expert_specialties(session: AsyncSession, make_user: MakeUser) -> None:
    expert = await make_user(role=UserRole.EXPERT, specialties=["insect", "flower"])
    plain = await make_user()

    assert await service.get_expert_specialties(session, expert.id) == {"insect", "flower"}
    assert await service.get_expert_specialties(session, plain.id) == frozenset()


async def test_role_changes_end_the_users_sessions(
    client: httpx.AsyncClient, session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user()
    user_id = user.id
    assert user.email is not None
    tokens = (await login(client, user.email)).json()["tokens"]

    assert await service.set_role(session, user_id, UserRole.EXPERT) is True
    await session.commit()
    assert await service.set_role(session, user_id, UserRole.EXPERT) is False
    await session.commit()

    row = await user_row(session, user_id)
    assert (row.role, row.token_version) == (UserRole.EXPERT, 1)
    assert [token.revoked_reason for token in await tokens_of(session, user_id)] == [
        RefreshTokenRevokeReason.ADMIN
    ]
    await service.invalidate_auth_state(user_id)
    assert problem(
        await client.get(
            f"{AUTH}/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
        )
    ) == (401, "token_revoked")


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (UserStatus.FROZEN, RefreshTokenRevokeReason.ACCOUNT_FROZEN),
        (UserStatus.BANNED, RefreshTokenRevokeReason.ADMIN),
    ],
)
async def test_status_changes_bump_the_version_and_revoke_sessions(
    client: httpx.AsyncClient,
    session: AsyncSession,
    make_user: MakeUser,
    status: UserStatus,
    reason: RefreshTokenRevokeReason,
) -> None:
    user = await make_user()
    user_id = user.id
    assert user.email is not None
    await login(client, user.email)

    assert await service.set_account_status(session, user_id, status) is True
    await session.commit()
    assert await service.set_account_status(session, user_id, status) is False
    await session.commit()

    row = await user_row(session, user_id)
    assert (row.status, row.token_version) == (status, 1)
    assert (row.frozen_at is not None) is (status is UserStatus.FROZEN)
    assert [token.revoked_reason for token in await tokens_of(session, user_id)] == [reason]

    # Reactivation bumps the version again; there is nothing left to revoke.
    assert await service.set_account_status(session, user_id, UserStatus.ACTIVE) is True
    await session.commit()
    row = await user_row(session, user_id)
    assert (row.status, row.token_version, row.frozen_at) == (UserStatus.ACTIVE, 2, None)
    assert (await login(client, user.email)).status_code == 200


async def test_deletion_is_not_a_status_change(session: AsyncSession, make_user: MakeUser) -> None:
    user = await make_user()

    with pytest.raises(ValueError, match="anonymisation"):
        await service.set_account_status(session, user.id, UserStatus.DELETED)


async def test_anonymised_accounts_keep_their_role_and_status(
    session: AsyncSession, make_user: MakeUser
) -> None:
    tombstone = await make_user(status=UserStatus.DELETED)
    tombstone_id = tombstone.id

    assert await service.set_role(session, tombstone_id, UserRole.MODERATOR) is False
    assert await service.set_account_status(session, tombstone_id, UserStatus.ACTIVE) is False
    await session.commit()
    row = await user_row(session, tombstone_id)
    assert (row.role, row.status, row.token_version) == (UserRole.USER, UserStatus.DELETED, 0)


async def test_specialties_are_granted_and_revoked_idempotently(
    session: AsyncSession, make_user: MakeUser
) -> None:
    expert = await make_user(role=UserRole.EXPERT)
    expert_id = expert.id

    assert await service.grant_specialty(session, expert_id, "flower") is True
    assert await service.grant_specialty(session, expert_id, "flower") is False
    with pytest.raises(service.UnknownCategoryError):
        await service.grant_specialty(session, expert_id, "dragon")
    # The savepoint kept the transaction usable.
    assert await service.grant_specialty(session, expert_id, "tree") is True
    await session.commit()
    assert await service.get_expert_specialties(session, expert_id) == {"flower", "tree"}

    assert await service.revoke_specialty(session, expert_id, "flower") is True
    assert await service.revoke_specialty(session, expert_id, "flower") is False
    await session.commit()
    remaining = await session.scalars(
        sa.select(ExpertSpecialty.category_code).where(ExpertSpecialty.user_id == expert_id)
    )
    assert list(remaining) == ["tree"]


async def test_users_are_found_by_their_normalised_address(
    session: AsyncSession, make_user: MakeUser
) -> None:
    user = await make_user(role=UserRole.MODERATOR)
    assert user.email is not None

    found = await service.find_user_by_email(session, f"  {user.email.upper()} ")

    assert found == service.UserSummary(user.id, UserRole.MODERATOR, UserStatus.ACTIVE)
    assert await service.find_user_by_email(session, "nobody@example.org") is None
    assert await service.find_user_by_email(session, "not an address") is None
