"""Enumerations of the social module."""

from __future__ import annotations

from enum import StrEnum


class FollowStatus(StrEnum):
    """``pending`` while the followee (private profile) has not approved the request."""

    ACCEPTED = "accepted"
    PENDING = "pending"


class PostKind(StrEnum):
    """``observation`` shares an observation card; ``photo`` and ``note`` are free posts."""

    OBSERVATION = "observation"
    PHOTO = "photo"
    NOTE = "note"


class ReportTargetType(StrEnum):
    USER = "user"
    POST = "post"
    COMMENT = "comment"
    OBSERVATION = "observation"
    MESSAGE = "message"


class ReportReason(StrEnum):
    """Why content was reported.

    ``sensitive_location`` flags content that reveals where a protected or
    endemic species lives (FOG-6), which moderators handle with priority.
    """

    SPAM = "spam"
    HARASSMENT = "harassment"
    INAPPROPRIATE = "inappropriate"
    MISINFORMATION = "misinformation"
    SENSITIVE_LOCATION = "sensitive_location"
    COPYRIGHT = "copyright"
    OTHER = "other"


class ReportStatus(StrEnum):
    OPEN = "open"
    REVIEWING = "reviewing"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"
