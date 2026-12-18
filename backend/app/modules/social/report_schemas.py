"""Request and response bodies of the report and moderation API (contract 7.10).

Every response model inherits :class:`~app.core.schemas.PublicSchema`.
Moderators see accounts as :class:`AdminUserOut` ``{id, username, role,
status}`` (never an e-mail address) and reported content only through the
detail of an existing report: a post, comment, profile, observation card (its
PUBLIC location representation only) or the one reported direct message.
Images are EXIF-free derivatives; private ones are presigned URLs valid until
``expires_at``. Reporters see only their own reports, never a resolution note.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import AwareDatetime, Field, field_validator

from app.core.enums import ContentVisibility, UserRole
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text
from app.modules.auth.enums import UserStatus
from app.modules.messages.enums import MessageKind
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.social.enums import (
    ContentStatus,
    ModerationAction,
    PostKind,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)

# Column widths of the report details and the resolution note.
DETAILS_MAX_CHARS = 2000
NOTE_MAX_CHARS = 2000

ModerationNote = Annotated[
    str | None,
    Field(
        default=None,
        max_length=NOTE_MAX_CHARS,
        description="Internal note of the moderator (at most 2000 characters)",
    ),
]


def _note_text(value: str) -> str | None:
    return normalize_optional_text(value, max_length=NOTE_MAX_CHARS)


def _details_text(value: str) -> str | None:
    return normalize_optional_text(value, max_length=DETAILS_MAX_CHARS)


def _normalised_note(value: object) -> object:
    return normalised(value, _note_text, max_length=NOTE_MAX_CHARS)


# --- Requests -------------------------------------------------------------------------------


class ReportCreate(RequestSchema):
    """``POST /reports``: report an account, a post, a comment, an observation or a message."""

    target_type: ReportTargetType
    target_id: uuid.UUID
    reason: ReportReason
    details: str | None = Field(
        default=None,
        max_length=DETAILS_MAX_CHARS,
        description="What is wrong (at most 2000 characters; moderators only)",
    )

    @field_validator("details", mode="before")
    @classmethod
    def _normalise_details(cls, value: object) -> object:
        return normalised(value, _details_text, max_length=DETAILS_MAX_CHARS)


class ResolveRequest(RequestSchema):
    """``POST /admin/reports/{report_id}/resolve``."""

    action: ModerationAction
    note: ModerationNote = None

    @field_validator("note", mode="before")
    @classmethod
    def _normalise_note(cls, value: object) -> object:
        return _normalised_note(value)


class ModerationNoteIn(RequestSchema):
    """Body of the direct remove and restore endpoints (optional)."""

    note: ModerationNote = None

    @field_validator("note", mode="before")
    @classmethod
    def _normalise_note(cls, value: object) -> object:
        return _normalised_note(value)


# --- Reporter views -------------------------------------------------------------------------


class ReportReceiptOut(PublicSchema):
    """The report that was filed (or the open one a repeated report returns)."""

    id: uuid.UUID
    status: ReportStatus
    created_at: AwareDatetime


class MyReportOut(PublicSchema):
    """One of the caller's own reports (never the resolution note or the action)."""

    id: uuid.UUID
    target_type: ReportTargetType
    target_id: uuid.UUID
    reason: ReportReason
    status: ReportStatus
    created_at: AwareDatetime
    handled_at: AwareDatetime | None


# --- Moderator views ------------------------------------------------------------------------


class AdminUserOut(PublicSchema):
    """An account as moderators see it (never the e-mail address)."""

    id: uuid.UUID
    username: str | None
    role: UserRole
    status: UserStatus


class AdminReportOut(PublicSchema):
    """A report in the moderation queue."""

    id: uuid.UUID
    source: ReportSource
    target_type: ReportTargetType
    target_id: uuid.UUID
    reason: ReportReason
    priority: int
    details: str | None
    rule_name: str | None
    status: ReportStatus
    action: ModerationAction | None
    created_at: AwareDatetime
    handled_at: AwareDatetime | None
    resolution_note: str | None
    reporter: AdminUserOut | None
    target_owner: AdminUserOut | None
    handled_by: AdminUserOut | None
    open_reports_on_target: int


class ReportImageOut(PublicSchema):
    """An EXIF-free derivative of a reported image; ``expires_at`` for presigned URLs."""

    thumb_url: str | None
    display_url: str | None
    width: int | None
    height: int | None
    expires_at: AwareDatetime | None


class ReportPostPreviewOut(PublicSchema):
    id: uuid.UUID
    kind: PostKind
    body: str | None
    status: ContentStatus
    visibility: ContentVisibility
    deleted: bool
    observation_id: uuid.UUID | None
    created_at: AwareDatetime
    media: list[ReportImageOut]


class ReportCommentPreviewOut(PublicSchema):
    id: uuid.UUID
    post_id: uuid.UUID
    parent_id: uuid.UUID | None
    body: str
    status: ContentStatus
    deleted: bool
    created_at: AwareDatetime


class ReportUserPreviewOut(PublicSchema):
    id: uuid.UUID
    username: str
    display_name: str | None
    bio: str | None
    avatar_url: str | None
    status: UserStatus
    created_at: AwareDatetime


class ReportObservationPreviewOut(PublicSchema):
    """The observation card: its public location representation only."""

    id: uuid.UUID
    status: ObservationStatus
    visibility: ContentVisibility
    deleted: bool
    species: ObservationSpeciesOut | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    location: ObservationLocationOut


class ReportMessagePreviewOut(PublicSchema):
    """Only the reported message (never the rest of the conversation)."""

    id: uuid.UUID
    kind: MessageKind
    body: str | None
    deleted: bool
    created_at: AwareDatetime
    sender: AdminUserOut | None
    image: ReportImageOut | None
    observation_id: uuid.UUID | None


class ReportTargetPreviewOut(PublicSchema):
    """The reported target; ``available`` is false when it no longer exists."""

    available: bool
    post: ReportPostPreviewOut | None = None
    comment: ReportCommentPreviewOut | None = None
    user: ReportUserPreviewOut | None = None
    observation: ReportObservationPreviewOut | None = None
    message: ReportMessagePreviewOut | None = None


UNAVAILABLE_TARGET = ReportTargetPreviewOut(available=False)


class AdminReportDetailOut(PublicSchema):
    report: AdminReportOut
    target: ReportTargetPreviewOut


class ResolutionOut(PublicSchema):
    """What a resolution did: the action and how many open reports of the target it closed."""

    action: ModerationAction
    target_type: ReportTargetType
    target_id: uuid.UUID
    resolved_reports: int
