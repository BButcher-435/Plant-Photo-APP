"""Request and response bodies of the authentication API (``/api/v1/auth``).

Request bodies reject unknown fields (:class:`~app.core.schemas.RequestSchema`)
and only bound their sizes here; e-mail syntax and the password policy are
checked by the service so that they answer with stable domain error codes
(``invalid_email``, ``weak_password``). Response bodies inherit
:class:`~app.core.schemas.PublicSchema`.

Token responses follow RFC 6749 section 5.1 (``token_type`` ``bearer``,
lifetimes in seconds) and are sent with ``Cache-Control: no-store``.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final, Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.core.enums import UserRole
from app.core.schemas import PublicSchema, RequestSchema
from app.modules.auth.enums import UserStatus

# Same rule as the ``ck_user_profiles_username_format`` CHECK constraint.
USERNAME_PATTERN: Final = re.compile(r"[A-Za-z0-9_.]{3,30}")
DISPLAY_NAME_MAX_LENGTH: Final = 80
# Upper bounds of raw input sizes, so oversized bodies cost no work. The
# password policy itself rejects passwords over 256 characters (too_long).
EMAIL_INPUT_MAX_LENGTH: Final = 320
PASSWORD_INPUT_MAX_LENGTH: Final = 1024
REFRESH_TOKEN_INPUT_MAX_LENGTH: Final = 256
# Bidirectional embedding/override/isolate controls: they let a name render
# as a different text (spoofing) and have no place in a display name.
_BIDI_CONTROLS: Final = frozenset(
    chr(code) for code in (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))
)


def normalize_username(value: str) -> str:
    """``value`` without surrounding whitespace; must match :data:`USERNAME_PATTERN`."""
    candidate = value.strip()
    if USERNAME_PATTERN.fullmatch(candidate) is None:
        msg = "username must be 3-30 characters: letters A-Z, digits, '_' or '.'"
        raise ValueError(msg)
    return candidate


def normalize_display_name(value: str | None) -> str | None:
    """NFKC normalised and stripped; empty becomes ``None``.

    Control characters (line breaks included) and bidirectional controls are
    rejected: display names are shown to other users.
    """
    if value is None:
        return None
    candidate = unicodedata.normalize("NFKC", value).strip()
    if not candidate:
        return None
    if len(candidate) > DISPLAY_NAME_MAX_LENGTH:
        msg = f"display_name must be at most {DISPLAY_NAME_MAX_LENGTH} characters"
        raise ValueError(msg)
    if any(unicodedata.category(char) == "Cc" or char in _BIDI_CONTROLS for char in candidate):
        msg = "display_name must not contain control characters"
        raise ValueError(msg)
    return candidate


class RegisterRequest(RequestSchema):
    email: str = Field(max_length=EMAIL_INPUT_MAX_LENGTH)
    password: str = Field(max_length=PASSWORD_INPUT_MAX_LENGTH)
    username: str = Field(max_length=64, description="3-30 characters: A-Z, a-z, 0-9, '_', '.'")
    display_name: str | None = Field(default=None, max_length=4 * DISPLAY_NAME_MAX_LENGTH)

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return normalize_username(value)

    @field_validator("display_name")
    @classmethod
    def _display_name(cls, value: str | None) -> str | None:
        return normalize_display_name(value)


class LoginRequest(RequestSchema):
    email: str = Field(min_length=1, max_length=EMAIL_INPUT_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_INPUT_MAX_LENGTH)


class RefreshRequest(RequestSchema):
    refresh_token: str = Field(min_length=1, max_length=REFRESH_TOKEN_INPUT_MAX_LENGTH)


class LogoutRequest(RequestSchema):
    refresh_token: str = Field(min_length=1, max_length=REFRESH_TOKEN_INPUT_MAX_LENGTH)


class TokenPair(PublicSchema):
    """An access token and the refresh token that renews it."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth token type, not a secret
    # Seconds until the access token expires.
    expires_in: int
    refresh_token: str
    # Seconds until the refresh token expires (each refresh issues a new one).
    refresh_expires_in: int


class UserMe(PublicSchema):
    """The caller's own account."""

    id: UUID
    email: str
    role: UserRole
    status: UserStatus
    username: str
    display_name: str | None
    # Taxon category codes the caller may review as an expert, sorted.
    specialties: list[str]


class AuthResponse(PublicSchema):
    """Answer of register and login: the account and a new session."""

    user: UserMe
    tokens: TokenPair


class RefreshResponse(PublicSchema):
    tokens: TokenPair
