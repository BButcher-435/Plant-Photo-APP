"""Enumerations of the settings module."""

from __future__ import annotations

from enum import StrEnum


class ProfileVisibility(StrEnum):
    """Who can see a user's profile content.

    New follows of a ``private`` profile become follow requests.
    """

    PUBLIC = "public"
    FOLLOWERS = "followers"
    PRIVATE = "private"


class MessagePermission(StrEnum):
    """Who may start a direct-message conversation with the user."""

    EVERYONE = "everyone"
    FOLLOWERS = "followers"
    NOBODY = "nobody"


class ThemePreference(StrEnum):
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class SupportCategory(StrEnum):
    ACCOUNT = "account"
    VERIFICATION = "verification"
    BUG = "bug"
    ABUSE = "abuse"
    OTHER = "other"


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"
