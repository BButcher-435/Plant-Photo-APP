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
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text
from app.core.viewer import ViewerRelations
from app.modules.auth.enums import UserStatus
from app.modules.auth.service import UserBrief

# Same rule as the ``ck_user_profiles_username_format`` CHECK constraint.
USERNAME_PATTERN: Final = re.compile(r"[A-Za-z0-9_.]{3,30}")
# The same rule as request schema constraints (what openapi.json shows; contract 16.2).
USERNAME_MIN_LENGTH: Final = 3
USERNAME_MAX_LENGTH: Final = 30
USERNAME_CHARACTERS: Final = r"^[A-Za-z0-9_.]+$"
USERNAME_DESCRIPTION: Final = "3-30 characters: A-Z, a-z, 0-9, '_', '.'"
DISPLAY_NAME_MAX_LENGTH: Final = 80
# Upper bounds of raw input sizes, so oversized bodies cost no work. The
# password policy itself rejects passwords over 256 characters (too_long).
EMAIL_INPUT_MAX_LENGTH: Final = 320
PASSWORD_INPUT_MAX_LENGTH: Final = 1024
REFRESH_TOKEN_INPUT_MAX_LENGTH: Final = 256


def normalize_username(value: str) -> str:
    """``value`` without surrounding whitespace; must match :data:`USERNAME_PATTERN`."""
    candidate = value.strip()
    if USERNAME_PATTERN.fullmatch(candidate) is None:
        msg = "username must be 3-30 characters: letters A-Z, digits, '_' or '.'"
        raise ValueError(msg)
    return candidate


def stripped(value: object) -> object:
    """A text without surrounding whitespace (other values unchanged): usernames are
    checked against their constraints after it."""
    return value.strip() if isinstance(value, str) else value


def normalize_display_name(value: str | None) -> str | None:
    """NFKC normalised, then :func:`app.core.text.normalize_optional_text` as a
    single line of at most :data:`DISPLAY_NAME_MAX_LENGTH` characters; blank
    becomes ``None``.

    Display names are shown to other users, so they follow the rule of every
    such text: control characters and line breaks (the line and paragraph
    separators U+2028 and U+2029 included), bidirectional controls, invisible
    operators (U+2060..U+2064), the byte order mark and the interlinear
    annotation characters are rejected.
    """
    if value is None:
        return None
    return normalize_optional_text(
        unicodedata.normalize("NFKC", value), max_length=DISPLAY_NAME_MAX_LENGTH, multiline=False
    )


class RegisterRequest(RequestSchema):
    """``POST /auth/register``. ``username`` and ``display_name`` are checked after
    surrounding whitespace is removed (and NFKC for the display name)."""

    email: str = Field(max_length=EMAIL_INPUT_MAX_LENGTH)
    password: str = Field(max_length=PASSWORD_INPUT_MAX_LENGTH)
    username: str = Field(
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=USERNAME_CHARACTERS,
        description=USERNAME_DESCRIPTION,
    )
    display_name: str | None = Field(default=None, max_length=DISPLAY_NAME_MAX_LENGTH)

    @field_validator("username", mode="before")
    @classmethod
    def _username(cls, value: object) -> object:
        return stripped(value)

    @field_validator("display_name", mode="before")
    @classmethod
    def _display_name(cls, value: object) -> object:
        return normalised(value, normalize_display_name, max_length=DISPLAY_NAME_MAX_LENGTH)


class LoginRequest(RequestSchema):
    email: str = Field(min_length=1, max_length=EMAIL_INPUT_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_INPUT_MAX_LENGTH)


class ReactivateRequest(RequestSchema):
    """Body of ``POST /auth/reactivate``: the credentials of a frozen account."""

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
    # The public URL of the avatar (the one other users see), null without one.
    avatar_url: str | None
    # Taxon category codes the caller may review as an expert, sorted.
    specialties: list[str]


class AuthResponse(PublicSchema):
    """Answer of register and login: the account and a new session."""

    user: UserMe
    tokens: TokenPair


class RefreshResponse(PublicSchema):
    tokens: TokenPair


class PublicUserOut(PublicSchema):
    """Another user as every Phase 4 response renders them (never an e-mail)."""

    id: UUID
    username: str
    display_name: str | None
    avatar_url: str | None


def public_user_out(brief: UserBrief | None, viewer: ViewerRelations) -> PublicUserOut | None:
    """The public user object, or ``None``.

    ``None`` for a missing brief, a non-active or anonymised account (its
    brief carries no profile data) and a user block-related to the viewer
    (either direction). The viewer's own brief is always rendered when active.
    """
    if brief is None or not brief.is_active or brief.username is None:
        return None
    if viewer.blocks(brief.id):
        return None
    return PublicUserOut(
        id=brief.id,
        username=brief.username,
        display_name=brief.display_name,
        avatar_url=brief.avatar_url,
    )
