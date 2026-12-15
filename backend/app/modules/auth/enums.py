"""Enumerations of the auth (identity & access) module."""

from __future__ import annotations

from enum import StrEnum


class UserStatus(StrEnum):
    """Lifecycle of an account.

    ``deleted`` accounts are anonymised tombstones (KVKK): personal data is
    wiped, the row is kept so that verified observations stay attributable to
    "deleted user" without breaking referential integrity.
    """

    ACTIVE = "active"
    FROZEN = "frozen"
    BANNED = "banned"
    DELETED = "deleted"


class RefreshTokenRevokeReason(StrEnum):
    ROTATED = "rotated"
    LOGOUT = "logout"
    REUSE_DETECTED = "reuse_detected"
    PASSWORD_CHANGED = "password_changed"  # noqa: S105 - enum value, not a secret
    ACCOUNT_FROZEN = "account_frozen"
    ACCOUNT_DELETED = "account_deleted"
    ADMIN = "admin"
