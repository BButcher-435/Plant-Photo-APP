"""Enumerations of the social module."""

from __future__ import annotations

from enum import StrEnum


class FollowStatus(StrEnum):
    """``pending`` while the followee (private profile) has not approved the request."""

    ACCEPTED = "accepted"
    PENDING = "pending"


class ContentStatus(StrEnum):
    """Moderation state of a post or comment.

    ``published`` content is visible (subject to the visibility rules);
    ``held`` waits for a moderator after an automatic ``REVIEW`` or a
    moderation outage; ``removed`` was taken down by a moderator. A post's
    ``is_feed_eligible`` is true exactly when it is ``published`` (CHECK).
    """

    PUBLISHED = "published"
    HELD = "held"
    REMOVED = "removed"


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


class ReportSource(StrEnum):
    """``user`` reports come from a reporter; ``system`` reports from the moderation pipeline."""

    USER = "user"
    SYSTEM = "system"


class ModerationAction(StrEnum):
    """How a moderator resolved the reports of a target."""

    DISMISS = "dismiss"
    REMOVE_CONTENT = "remove_content"
    BAN_USER = "ban_user"
