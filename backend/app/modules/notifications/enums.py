"""Enumerations of the notifications module."""

from __future__ import annotations

from enum import StrEnum


class NotificationKind(StrEnum):
    """What a notification is about (selects the client template)."""

    OBSERVATION_VERIFIED = "observation_verified"
    OBSERVATION_REJECTED = "observation_rejected"
    OBSERVATION_IN_REVIEW = "observation_in_review"
    NEW_FOLLOWER = "new_follower"
    FOLLOW_REQUEST = "follow_request"
    FOLLOW_ACCEPTED = "follow_accepted"
    POST_LIKED = "post_liked"
    POST_COMMENTED = "post_commented"
    COMMENT_REPLIED = "comment_replied"
    BADGE_AWARDED = "badge_awarded"
    CONTEST_RESULT = "contest_result"
    MESSAGE_RECEIVED = "message_received"
    ANNOUNCEMENT = "announcement"
    SUPPORT_TICKET_ANSWERED = "support_ticket_answered"
