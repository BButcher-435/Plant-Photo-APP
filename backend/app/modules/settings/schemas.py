"""Request and response bodies of the settings and account API.

Request bodies reject unknown fields (:class:`~app.core.schemas.RequestSchema`).
PATCH bodies accept only the fields they name; a field sent as ``null`` is
rejected unless the endpoint documents ``null`` as "clear" (profile texts).
A body without any field is answered 422 ``empty_update`` by the router.
User texts are normalised in the validators (``normalize_user_text``: NFC,
no control or bidirectional characters, length); the router then applies the
configured limits, which may only be tighter than the column widths checked
here. Response bodies inherit :class:`~app.core.schemas.PublicSchema`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final, Literal

from pydantic import Field, field_validator

from app.core.enums import LocationVisibility, UserRole
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text
from app.modules.auth.enums import UserStatus
from app.modules.auth.schemas import (
    DISPLAY_NAME_MAX_LENGTH,
    PASSWORD_INPUT_MAX_LENGTH,
    USERNAME_CHARACTERS,
    USERNAME_DESCRIPTION,
    USERNAME_MAX_LENGTH,
    USERNAME_MIN_LENGTH,
    TokenPair,
    normalize_display_name,
    stripped,
)
from app.modules.settings.enums import MessagePermission, ProfileVisibility, ThemePreference

# Column widths of user_profiles.bio and location_label (the settings may only tighten them).
BIO_MAX_LENGTH: Final = 500
LOCATION_LABEL_MAX_LENGTH: Final = 120
NOTIFICATION_KIND_MAX_LENGTH: Final = 64
# More items than notification kinds can never be valid; a fixed bound keeps
# the request schema independent of the notifications module.
NOTIFICATION_ITEMS_MAX: Final = 64

Language = Literal["tr", "en"]


def _not_null(value: object) -> object:
    if value is None:
        msg = "the value may not be null"
        raise ValueError(msg)
    return value


def _bio_text(value: str) -> str | None:
    return normalize_optional_text(value, max_length=BIO_MAX_LENGTH)


def _location_label_text(value: str) -> str | None:
    return normalize_optional_text(value, max_length=LOCATION_LABEL_MAX_LENGTH, multiline=False)


# --- Settings ---------------------------------------------------------------------------------


class SettingsOut(PublicSchema):
    """The caller's preferences (``GET /settings``; defaults until the first change)."""

    profile_visibility: ProfileVisibility
    location_precision: LocationVisibility = Field(
        description="Default location visibility of NEW observations"
    )
    messages_from: MessagePermission
    show_in_leaderboards: bool
    show_journal_publicly: bool
    language: Language
    theme: ThemePreference


class SettingsUpdate(RequestSchema):
    """``PATCH /settings``: every field optional, none nullable, at least one."""

    profile_visibility: ProfileVisibility | None = None
    location_precision: LocationVisibility | None = Field(
        default=None,
        description=(
            "Default for new observations; POST /settings/location-precision/apply "
            "applies it to existing ones"
        ),
    )
    messages_from: MessagePermission | None = None
    show_in_leaderboards: bool | None = None
    show_journal_publicly: bool | None = None
    language: Language | None = None
    theme: ThemePreference | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _no_null(cls, value: object) -> object:
        return _not_null(value)


class LocationApplyOut(PublicSchema):
    """``POST /settings/location-precision/apply``: the work is scheduled."""

    status: Literal["scheduled"]


class NotificationPreferenceOut(PublicSchema):
    kind: str
    in_app: bool


class NotificationPreferencesOut(PublicSchema):
    """Every notification kind with its switch (opt-out: enabled unless turned off)."""

    channels: list[str]
    items: list[NotificationPreferenceOut]


class NotificationPreferenceIn(RequestSchema):
    kind: str = Field(min_length=1, max_length=NOTIFICATION_KIND_MAX_LENGTH)
    in_app: bool


class NotificationPreferencesUpdate(RequestSchema):
    """``PATCH /settings/notifications``: one or more kinds, each at most once."""

    items: list[NotificationPreferenceIn] = Field(min_length=1, max_length=NOTIFICATION_ITEMS_MAX)

    @field_validator("items")
    @classmethod
    def _unique_kinds(cls, items: list[NotificationPreferenceIn]) -> list[NotificationPreferenceIn]:
        kinds = [item.kind for item in items]
        if len(kinds) != len(set(kinds)):
            msg = "each notification kind may appear only once"
            raise ValueError(msg)
        return items


# --- Account ----------------------------------------------------------------------------------


class AccountOut(PublicSchema):
    """The caller's own account with its full profile (``GET /account``)."""

    id: uuid.UUID
    email: str
    role: UserRole
    status: UserStatus
    username: str
    display_name: str | None
    bio: str | None
    location_label: str | None
    avatar_url: str | None
    # Taxon category codes the caller may review as an expert, sorted.
    specialties: list[str]
    created_at: datetime


class ProfileUpdate(RequestSchema):
    """``PATCH /account/profile``: at least one field.

    ``display_name``, ``bio`` and ``location_label`` accept ``null`` (or a
    blank text) to clear them; ``username`` may not be ``null``.
    """

    username: str | None = Field(
        default=None,
        min_length=USERNAME_MIN_LENGTH,
        max_length=USERNAME_MAX_LENGTH,
        pattern=USERNAME_CHARACTERS,
        description=USERNAME_DESCRIPTION,
    )
    display_name: str | None = Field(default=None, max_length=DISPLAY_NAME_MAX_LENGTH)
    bio: str | None = Field(default=None, max_length=BIO_MAX_LENGTH)
    location_label: str | None = Field(
        default=None, max_length=LOCATION_LABEL_MAX_LENGTH, description="A single line"
    )

    @field_validator("username", mode="before")
    @classmethod
    def _username(cls, value: object) -> object:
        return stripped(_not_null(value))

    @field_validator("display_name", mode="before")
    @classmethod
    def _display_name(cls, value: object) -> object:
        return normalised(value, normalize_display_name, max_length=DISPLAY_NAME_MAX_LENGTH)

    @field_validator("bio", mode="before")
    @classmethod
    def _bio(cls, value: object) -> object:
        return normalised(value, _bio_text, max_length=BIO_MAX_LENGTH)

    @field_validator("location_label", mode="before")
    @classmethod
    def _location_label(cls, value: object) -> object:
        return normalised(value, _location_label_text, max_length=LOCATION_LABEL_MAX_LENGTH)


class AvatarUpdate(RequestSchema):
    """``PUT /account/avatar``: an uploaded photo of purpose ``avatar``."""

    media_id: uuid.UUID


class PasswordChange(RequestSchema):
    """``POST /account/password``: the current password re-authenticates the caller."""

    current_password: str = Field(min_length=1, max_length=PASSWORD_INPUT_MAX_LENGTH)
    new_password: str = Field(min_length=1, max_length=PASSWORD_INPUT_MAX_LENGTH)


class PasswordConfirmation(RequestSchema):
    """``POST /account/freeze`` and ``POST /account/delete``: the current password."""

    password: str = Field(min_length=1, max_length=PASSWORD_INPUT_MAX_LENGTH)


class PasswordChangedOut(PublicSchema):
    """The caller's new session: every other session ended with the password change."""

    tokens: TokenPair
