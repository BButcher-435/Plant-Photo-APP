"""Accounts for tests: users with profiles and specialties, and bearer headers.

``create_user`` inserts rows directly (no API call, no rate limit) and commits
by default, so the API under test sees them. Password hashes are computed
once per (password, Argon2 parameters) and reused: Argon2id is deliberately
slow. ``auth_headers`` signs an access token for a user without calling the
API.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from functools import cache
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SecuritySettings, Settings, get_settings
from app.core.enums import UserRole
from app.core.orm import uuid7
from app.core.security import AccessTokenCodec, PasswordHasher
from app.modules.auth.enums import UserStatus
from app.modules.auth.models import ExpertSpecialty, User, UserProfile

# Satisfies the password policy (length, not common, not sequential).
DEFAULT_PASSWORD: Final = "Kizilcam-Orman-2026"


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}@example.org"


def unique_username(prefix: str = "u") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@cache
def _password_hash(password: str, time_cost: int, memory_cost_kib: int, parallelism: int) -> str:
    settings = SecuritySettings(
        argon2_time_cost=time_cost,
        argon2_memory_cost_kib=memory_cost_kib,
        argon2_parallelism=parallelism,
    )
    return PasswordHasher(settings).hash(password)


def password_hash(password: str, settings: SecuritySettings | None = None) -> str:
    """Argon2id hash of ``password`` with the parameters of ``settings`` (cached)."""
    security = settings or get_settings().security
    return _password_hash(
        password,
        security.argon2_time_cost,
        security.argon2_memory_cost_kib,
        security.argon2_parallelism,
    )


async def create_user(
    session: AsyncSession,
    *,
    role: UserRole = UserRole.USER,
    email: str | None = None,
    password: str = DEFAULT_PASSWORD,
    username: str | None = None,
    display_name: str | None = None,
    bio: str | None = None,
    location_label: str | None = None,
    status: UserStatus = UserStatus.ACTIVE,
    token_version: int = 0,
    specialties: Iterable[str] = (),
    settings: SecuritySettings | None = None,
    commit: bool = True,
) -> User:
    """Insert a user with a profile (and ``specialties``) and return it.

    ``email`` must be in normalised form (a lowercase domain) to be found by
    login. ``status=DELETED`` builds an anonymised tombstone: no e-mail, no
    password hash, no profile. ``commit=False`` only flushes.
    """
    deleted = status is UserStatus.DELETED
    user = User(
        id=uuid7(),
        email=None if deleted else (email or unique_email()),
        password_hash=None if deleted else password_hash(password, settings),
        role=role,
        status=status,
        token_version=token_version,
    )
    session.add(user)
    if not deleted:
        session.add(
            UserProfile(
                user_id=user.id,
                username=username or unique_username(),
                display_name=display_name,
                bio=bio,
                location_label=location_label,
            )
        )
    await session.flush()
    session.add_all(
        ExpertSpecialty(user_id=user.id, category_code=code) for code in dict.fromkeys(specialties)
    )
    await session.flush()
    if commit:
        await session.commit()
    return user


def auth_headers(settings: Settings | SecuritySettings, user: User) -> dict[str, str]:
    """A valid ``Authorization: Bearer`` header for ``user`` (role and
    ``token_version`` as stored on the object)."""
    security = settings.security if isinstance(settings, Settings) else settings
    issued = AccessTokenCodec(security).issue(
        user_id=user.id, role=user.role, token_version=user.token_version
    )
    return {"Authorization": f"Bearer {issued.token}"}
