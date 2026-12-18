"""Domain event catalog and the envelope events travel in.

A domain event is an immutable fact a module publishes through the
transactional outbox (:func:`app.events.outbox.record_event`); other modules
react to it in Celery tasks (:mod:`app.events.consumer`). Events are
identified by ``event_type`` (``<aggregate>.<past-tense verb>``) and
``event_version``; a breaking payload change is a new version, so consumers
never receive a payload shape they do not know.

Payload rule (FOG-6, KVKK): ids and small non-personal facts only. Never
coordinates, H3 cells of hidden locations, e-mail addresses, names, EXIF or
free text. :func:`build_event_registry` rejects payload fields named like
location or personal data, so a new event cannot add one by accident.

``EVENT_TYPES`` is the registry consumers parse against; adding an event
means defining its class here and listing it in the registry call at the
bottom of this module (a duplicate ``event_type`` fails at import).
"""

from __future__ import annotations

import inspect
import re
from abc import abstractmethod
from collections.abc import Mapping
from typing import Any, ClassVar, Final, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.core.orm import SENSITIVE_COLUMN_NAMES

# Lengths of outbox_events.event_type / aggregate_type / aggregate_id.
EVENT_TYPE_MAX_LENGTH: Final = 128
AGGREGATE_TYPE_MAX_LENGTH: Final = 64
AGGREGATE_ID_MAX_LENGTH: Final = 64

_EVENT_TYPE_PATTERN = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_AGGREGATE_TYPE_PATTERN = re.compile(r"[a-z][a-z0-9_]*")

# Payload field names that would carry location-revealing or personal data.
FORBIDDEN_PAYLOAD_FIELDS: Final = SENSITIVE_COLUMN_NAMES | frozenset(
    {
        "latitude",
        "longitude",
        "lat",
        "lon",
        "lng",
        "location",
        "public_location",
        "generalized_grid_id",
        "grid_id",
        "email",
        "password",
        "username",
        "display_name",
        "note",
        "comment",
        "ip_address",
        "user_agent",
        # Free text of posts, comments, messages, profiles, reports and tickets,
        # and credentials (Phase 4).
        "body",
        "bio",
        "caption",
        "details",
        "subject",
        "text",
        "response",
        "token",
        "password_hash",
    }
)


class DomainEvent(BaseModel):
    """Base class of every domain event (frozen, unknown fields rejected).

    Abstract: a concrete event defines ``event_type`` and ``aggregate_type``
    and implements :meth:`aggregate_id` (pydantic models are ``ABCMeta``
    classes, so an event without it cannot be instantiated).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[str]
    event_version: ClassVar[int] = 1
    aggregate_type: ClassVar[str]

    @abstractmethod
    def aggregate_id(self) -> str:
        """Id of the aggregate instance the event belongs to (``outbox_events.aggregate_id``)."""


class _ObservationEvent(DomainEvent):
    aggregate_type: ClassVar[str] = "observation"

    observation_id: UUID
    user_id: UUID

    def aggregate_id(self) -> str:
        return str(self.observation_id)


class ObservationSubmitted(_ObservationEvent):
    """An observation was stored as ``pending`` and waits for verification."""

    event_type: ClassVar[str] = "observation.submitted"

    media_id: UUID


class ObservationVerified(_ObservationEvent):
    """An observation was verified (automatically or by an expert)."""

    event_type: ClassVar[str] = "observation.verified"

    species_id: UUID
    category_code: str | None
    verification_method: str
    confidence_score: float | None = Field(ge=0, le=1)
    is_location_sensitive: bool
    observed_at: AwareDatetime
    verified_at: AwareDatetime


class ObservationRejected(_ObservationEvent):
    """An observation was rejected; ``rejection_reason`` is a ``RejectionReason`` value."""

    event_type: ClassVar[str] = "observation.rejected"

    rejection_reason: str
    verification_method: str


class ObservationReviewRequested(_ObservationEvent):
    """The automatic verification was inconclusive; the observation waits for experts.

    ``reasons`` are machine codes (``low_confidence``, ``conflict``, ...).
    """

    event_type: ClassVar[str] = "observation.review_requested"

    category_code: str | None
    reasons: list[str]


class ObservationDeleted(_ObservationEvent):
    """The owner deleted an observation (soft delete)."""

    event_type: ClassVar[str] = "observation.deleted"

    was_verified: bool


class ObservationVerificationRevoked(_ObservationEvent):
    """A verified observation was revoked: it turned out to be a later copy of
    ``original_observation_id``, which an expert approved (status now
    ``rejected`` with ``rejection_reason = duplicate``).

    Projection consumers remove what they hold for the observation, exactly
    as for ``observation.deleted``.
    """

    event_type: ClassVar[str] = "observation.verification_revoked"

    species_id: UUID
    reason: Literal["duplicate"]
    original_observation_id: UUID
    revoked_at: AwareDatetime


class ObservationVisibilityChanged(_ObservationEvent):
    """Content visibility and/or location visibility of an observation changed.

    Consumers re-read the committed observation (``lock_projection_facts``);
    the payload carries no visibility value on purpose.
    """

    event_type: ClassVar[str] = "observation.visibility_changed"

    changed_at: AwareDatetime


class _PostEvent(DomainEvent):
    aggregate_type: ClassVar[str] = "post"

    post_id: UUID
    author_id: UUID

    def aggregate_id(self) -> str:
        return str(self.post_id)


class PostStateChanged(_PostEvent):
    """A post became published, held, removed, restored or deleted, or its visibility changed."""

    event_type: ClassVar[str] = "post.state_changed"

    change: Literal["published", "held", "removed", "restored", "deleted", "visibility_changed"]


class PostLiked(_PostEvent):
    """``user_id`` liked the post of ``author_id`` (recorded only for a new like)."""

    event_type: ClassVar[str] = "post.liked"

    user_id: UUID


class CommentPublished(DomainEvent):
    """A comment was published on a post (held comments record nothing).

    ``parent_id`` and ``parent_author_id`` are set for a reply.
    """

    event_type: ClassVar[str] = "comment.published"
    aggregate_type: ClassVar[str] = "comment"

    comment_id: UUID
    post_id: UUID
    post_author_id: UUID
    author_id: UUID
    parent_id: UUID | None
    parent_author_id: UUID | None

    def aggregate_id(self) -> str:
        return str(self.comment_id)


class FollowCreated(DomainEvent):
    """A follow edge was created: ``accepted`` at once or a ``pending`` request."""

    event_type: ClassVar[str] = "follow.created"
    aggregate_type: ClassVar[str] = "user"

    follower_id: UUID
    followee_id: UUID
    status: Literal["accepted", "pending"]

    def aggregate_id(self) -> str:
        return str(self.followee_id)


class FollowAccepted(DomainEvent):
    """The followee accepted a pending follow request."""

    event_type: ClassVar[str] = "follow.accepted"
    aggregate_type: ClassVar[str] = "user"

    follower_id: UUID
    followee_id: UUID

    def aggregate_id(self) -> str:
        return str(self.followee_id)


class MessageSent(DomainEvent):
    """A direct message was sent; recorded only when the recipient is to be notified."""

    event_type: ClassVar[str] = "message.sent"
    aggregate_type: ClassVar[str] = "conversation"

    message_id: UUID
    conversation_id: UUID
    sender_id: UUID
    recipient_id: UUID
    sent_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.conversation_id)


class UserLocationPreferenceApplied(DomainEvent):
    """The user asked to apply the current location preference to existing observations."""

    event_type: ClassVar[str] = "user.location_preference_applied"
    aggregate_type: ClassVar[str] = "user"

    user_id: UUID
    requested_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.user_id)


class UserDeleted(DomainEvent):
    """The account was deleted (tombstoned); the erasure consumer removes its data."""

    event_type: ClassVar[str] = "user.deleted"
    aggregate_type: ClassVar[str] = "user"

    user_id: UUID
    deleted_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.user_id)


class SupportTicketAnswered(DomainEvent):
    """A moderator answered a support ticket (``status`` is the ticket's status after it)."""

    event_type: ClassVar[str] = "support.ticket_answered"
    aggregate_type: ClassVar[str] = "support_ticket"

    ticket_id: UUID
    user_id: UUID
    status: Literal["open", "in_progress", "resolved", "closed"]
    answered_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.ticket_id)


class AnnouncementPublished(DomainEvent):
    """An announcement was published with ``notify``: every active user is told (in-app).

    Recorded by the publish endpoint only when the moderator asked for the
    broadcast; the notifications consumer re-reads the announcement.
    """

    event_type: ClassVar[str] = "announcement.published"
    aggregate_type: ClassVar[str] = "announcement"

    announcement_id: UUID

    def aggregate_id(self) -> str:
        return str(self.announcement_id)


class ContestWinner(BaseModel):
    """One ranked winner of a finalised contest (``rank`` 1 is first place)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: UUID
    rank: int = Field(ge=1)
    score: float = Field(ge=0, allow_inf_nan=False)


class ContestFinalized(DomainEvent):
    """A contest's final ranking was written (``finalized_at`` set).

    ``winners`` are in rank order, at most ``contests.winners_count`` of
    them; every participant's rank is in ``contest_participants``.
    """

    event_type: ClassVar[str] = "contest.finalized"
    aggregate_type: ClassVar[str] = "contest"

    contest_id: UUID
    slug: str = Field(min_length=1, max_length=120)
    prize_badge_id: UUID | None
    winners: list[ContestWinner]
    participant_count: int = Field(ge=0)
    finalized_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.contest_id)


class BadgeAwarded(DomainEvent):
    """A badge was awarded to a user (a new ``user_badges`` row).

    ``context_key`` is ``''`` for one-off badges and the discriminator of a
    repeatable one (e.g. the contest id); ``contest_id`` is set for awards
    earned in a contest.
    """

    event_type: ClassVar[str] = "badge.awarded"
    aggregate_type: ClassVar[str] = "user"

    user_badge_id: UUID
    user_id: UUID
    badge_id: UUID
    badge_code: str = Field(min_length=1, max_length=64)
    context_key: str = Field(max_length=128)
    contest_id: UUID | None
    awarded_at: AwareDatetime

    def aggregate_id(self) -> str:
        return str(self.user_id)


class EventEnvelope(BaseModel):
    """What a consumer task receives (``kwargs={"envelope": ...}``), JSON-safe.

    Built from an ``outbox_events`` row by :func:`app.events.publisher.build_envelope`
    and parsed by :func:`app.events.consumer.parse_envelope`. ``headers``
    carries tracing metadata (``correlation_id``, ``causation_id``).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: UUID
    event_type: str = Field(min_length=1, max_length=EVENT_TYPE_MAX_LENGTH)
    event_version: int = Field(ge=1)
    aggregate_type: str = Field(min_length=1, max_length=AGGREGATE_TYPE_MAX_LENGTH)
    aggregate_id: str = Field(min_length=1, max_length=AGGREGATE_ID_MAX_LENGTH)
    payload: dict[str, Any]
    headers: dict[str, Any]
    occurred_at: AwareDatetime


def _check_event_class(event_class: type[DomainEvent]) -> None:
    name = event_class.__qualname__
    event_type = getattr(event_class, "event_type", None)
    aggregate_type = getattr(event_class, "aggregate_type", None)
    if (
        not isinstance(event_type, str)
        or len(event_type) > EVENT_TYPE_MAX_LENGTH
        or not _EVENT_TYPE_PATTERN.fullmatch(event_type)
    ):
        msg = f"{name}.event_type must look like 'aggregate.happened' (got {event_type!r})"
        raise TypeError(msg)
    if (
        not isinstance(aggregate_type, str)
        or len(aggregate_type) > AGGREGATE_TYPE_MAX_LENGTH
        or not _AGGREGATE_TYPE_PATTERN.fullmatch(aggregate_type)
    ):
        msg = f"{name}.aggregate_type must be a lower-case identifier (got {aggregate_type!r})"
        raise TypeError(msg)
    if not isinstance(event_class.event_version, int) or event_class.event_version < 1:
        msg = f"{name}.event_version must be a positive integer"
        raise TypeError(msg)
    if inspect.isabstract(event_class):
        msg = f"{name} must implement aggregate_id()"
        raise TypeError(msg)
    forbidden = sorted(set(event_class.model_fields) & FORBIDDEN_PAYLOAD_FIELDS)
    if forbidden:
        msg = f"{name} payload must not carry location or personal data: {forbidden}"
        raise TypeError(msg)


def build_event_registry(*event_classes: type[DomainEvent]) -> dict[str, type[DomainEvent]]:
    """``{event_type: class}`` for ``event_classes``; raises on duplicates or bad classes."""
    registry: dict[str, type[DomainEvent]] = {}
    for event_class in event_classes:
        _check_event_class(event_class)
        if event_class.event_type in registry:
            msg = f"duplicate event type {event_class.event_type!r}"
            raise ValueError(msg)
        registry[event_class.event_type] = event_class
    return registry


EVENT_TYPES: Final[Mapping[str, type[DomainEvent]]] = build_event_registry(
    ObservationSubmitted,
    ObservationVerified,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationDeleted,
    ObservationVerificationRevoked,
    ContestFinalized,
    BadgeAwarded,
    ObservationVisibilityChanged,
    PostStateChanged,
    PostLiked,
    CommentPublished,
    FollowCreated,
    FollowAccepted,
    MessageSent,
    UserLocationPreferenceApplied,
    UserDeleted,
    SupportTicketAnswered,
    AnnouncementPublished,
)
