"""Request and response bodies of the contests, announcements and events API.

Response models inherit :class:`~app.core.schemas.PublicSchema`; observation
photos, species and locations reuse the observation response models
(:class:`~app.modules.observations.schemas.ObservationMediaOut`,
:class:`~app.modules.observations.schemas.ObservationSpeciesOut`,
:class:`~app.modules.observations.schemas.ObservationLocationOut`). Every
public user object is :class:`~app.modules.auth.schemas.PublicUserOut`
(``{id, username, display_name, avatar_url}``), or ``null`` for users who are
not active, hide from leaderboards or are blocked either way by the viewer.

Announcement bodies are plain text (no markup; line breaks are ``\n``):
clients never render them as HTML or Markdown.

Request bodies are :class:`~app.core.schemas.RequestSchema` models (unknown
fields are a 422). Update bodies change only the fields sent; ``null``
clears an optional field, and fields that cannot be empty reject ``null``.
"""

from __future__ import annotations

import math
import uuid
from typing import Annotated, Any, Final, Self

from pydantic import AwareDatetime, Field, field_validator, model_validator

from app.core.pagination import CursorPage
from app.core.schemas import PublicSchema, RequestSchema
from app.modules.auth.schemas import PublicUserOut
from app.modules.badges.enums import BadgeTier
from app.modules.contests.enums import (
    AnnouncementKind,
    ContestScoring,
    ContestStatus,
    EntryStatus,
    EventKind,
    EventStatus,
)
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)

# Slugs: lowercase words of letters and digits joined by single hyphens.
SLUG_PATTERN: Final = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
SLUG_MIN_LENGTH: Final = 3
SLUG_MAX_LENGTH: Final = 120
TITLE_MAX_LENGTH: Final = 200
TEXT_MAX_LENGTH: Final = 20_000
REGION_NAME_MAX_LENGTH: Final = 120
LOCATION_NAME_MAX_LENGTH: Final = 200
CAPTION_MAX_LENGTH: Final = 300
CATEGORY_CODE_PATTERN: Final = r"^[a-z][a-z0-9_]{0,31}$"
MAX_CATEGORIES: Final = 20
MAX_ENTRIES_LIMIT: Final = 100_000
MAX_POSITION: Final = 32_767

Slug = Annotated[
    str, Field(min_length=SLUG_MIN_LENGTH, max_length=SLUG_MAX_LENGTH, pattern=SLUG_PATTERN)
]
Title = Annotated[str, Field(min_length=1, max_length=TITLE_MAX_LENGTH)]
LongText = Annotated[str, Field(min_length=1, max_length=TEXT_MAX_LENGTH)]
CategoryCode = Annotated[str, Field(pattern=CATEGORY_CODE_PATTERN)]
EntriesLimit = Annotated[int, Field(ge=1, le=MAX_ENTRIES_LIMIT)]


def _reject_nulls(model: RequestSchema, names: frozenset[str]) -> None:
    """Fields among ``names`` that were sent must not be ``null``."""
    for name in names & model.model_fields_set:
        if getattr(model, name) is None:
            msg = f"{name} cannot be null"
            raise ValueError(msg)


# Announcement bodies: plain text, shown as it is.
ANNOUNCEMENT_BODY_DESCRIPTION: Final = (
    "Plain text without markup; line breaks are \\n. Clients never render it as HTML or Markdown."
)


# --- Shared response parts ---------------------------------------------------------------------


class PrizeBadgeOut(PublicSchema):
    """The badge a contest's winners receive."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    tier: BadgeTier
    icon_url: str | None
    is_active: bool


class ContestBriefOut(PublicSchema):
    """A contest referenced by an announcement or an event."""

    id: uuid.UUID
    slug: str
    title: str
    status: ContestStatus


class EventBriefOut(PublicSchema):
    """A community event referenced by an announcement."""

    id: uuid.UUID
    slug: str
    title: str


# --- Contests ----------------------------------------------------------------------------------


class ContestOut(PublicSchema):
    """A contest in listings; ``cover_url`` is a public-bucket URL or ``null``."""

    id: uuid.UUID
    slug: str
    title: str
    status: ContestStatus
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    scoring_rule: ContestScoring
    categories: list[str]
    region_name: str | None
    endemic_only: bool
    cover_url: str | None
    prize_badge: PrizeBadgeOut | None
    participant_count: int


class ContestPageOut(CursorPage[ContestOut]):
    """A page of contests and the server's clock (``server_time``, read once per
    request): countdowns are ``ends_at - server_time`` plus the client's own
    monotonic clock."""

    server_time: AwareDatetime


class ContestMeOut(PublicSchema):
    """The caller's own standing (``rank``: final once finalised, else live)."""

    joined: bool
    score: float
    entry_count: int
    rank: int | None
    is_winner: bool


class ContestDetailOut(ContestOut):
    """A contest's page; ``me`` is ``null`` for anonymous callers."""

    description: str | None
    rules_text: str | None
    max_entries_per_user: int | None
    server_time: AwareDatetime
    seconds_remaining: int | None
    finalized_at: AwareDatetime | None
    me: ContestMeOut | None


class LeaderboardItemOut(PublicSchema):
    rank: int
    user: PublicUserOut | None
    score: float
    entry_count: int
    is_winner: bool


class LeaderboardOut(PublicSchema):
    """The top participants (live until finalised) and the caller's standing."""

    items: list[LeaderboardItemOut]
    me: ContestMeOut | None
    finalized: bool


class EntryObservationOut(PublicSchema):
    """The observation of an entry (public representation of its location)."""

    id: uuid.UUID
    species: ObservationSpeciesOut | None
    category_code: str | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    location: ObservationLocationOut


class ContestEntryOut(PublicSchema):
    """One of the caller's entries; ``observation`` is ``null`` once it is gone."""

    observation_id: uuid.UUID
    status: EntryStatus
    points: float
    created_at: AwareDatetime
    observation: EntryObservationOut | None


# --- Announcements -----------------------------------------------------------------------------


class AnnouncementOut(PublicSchema):
    """A published announcement (``body`` is plain text)."""

    id: uuid.UUID
    title: str
    body: str = Field(description=ANNOUNCEMENT_BODY_DESCRIPTION)
    kind: AnnouncementKind
    is_pinned: bool
    published_at: AwareDatetime
    expires_at: AwareDatetime | None
    contest: ContestBriefOut | None
    event: EventBriefOut | None


# --- Community events --------------------------------------------------------------------------


class MeetingPointOut(PublicSchema):
    """The organiser's public meeting point (never observation data)."""

    latitude: float
    longitude: float


class EventOut(PublicSchema):
    id: uuid.UUID
    slug: str
    title: str
    kind: EventKind
    status: EventStatus
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    location_name: str | None
    meeting_point: MeetingPointOut | None
    cover_url: str | None
    contest: ContestBriefOut | None


class GalleryItemOut(PublicSchema):
    """A photo of an event's archive gallery (public-bucket URLs).

    ``observation_id`` names the verified, public observation the photo
    belongs to and ``observer`` its observer (``null`` when the observer is not
    active, is block-related to the caller or keeps a profile the caller may
    not view).
    """

    media: ObservationMediaOut
    caption: str | None
    position: int
    observation_id: uuid.UUID | None
    observer: PublicUserOut | None


class EventWinnerOut(PublicSchema):
    """A winner of the event's contest; ``user`` is ``null`` when the winner may
    not be named to this viewer."""

    rank: int
    score: float
    user: PublicUserOut | None


class EventWinnersOut(PublicSchema):
    contest_id: uuid.UUID
    finalized_at: AwareDatetime
    winners: list[EventWinnerOut]


class EventDetailOut(EventOut):
    description: str | None
    gallery: list[GalleryItemOut]
    winners_summary: EventWinnersOut | None


# --- Administration: contests ------------------------------------------------------------------


class ContestCreateIn(RequestSchema):
    """A new (draft) contest. ``region`` is a GeoJSON Polygon or MultiPolygon;
    ``cover_observation_id`` names a verified public observation whose photo
    becomes the cover."""

    slug: Slug
    title: Title
    description: LongText | None = None
    rules_text: LongText | None = None
    scoring_rule: ContestScoring
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    categories: list[CategoryCode] = Field(default_factory=list, max_length=MAX_CATEGORIES)
    region_name: Annotated[str, Field(min_length=1, max_length=REGION_NAME_MAX_LENGTH)] | None = (
        None
    )
    region: dict[str, Any] | None = None
    endemic_only: bool = False
    max_entries_per_user: EntriesLimit | None = None
    prize_badge_id: uuid.UUID | None = None
    cover_observation_id: uuid.UUID | None = None


_CONTEST_REQUIRED: Final = frozenset(
    {"title", "scoring_rule", "starts_at", "ends_at", "categories", "endemic_only"}
)


class ContestUpdateIn(RequestSchema):
    """Changes to a draft or scheduled contest (only the fields sent)."""

    title: Title | None = None
    description: LongText | None = None
    rules_text: LongText | None = None
    scoring_rule: ContestScoring | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    categories: list[CategoryCode] | None = Field(default=None, max_length=MAX_CATEGORIES)
    region_name: Annotated[str, Field(min_length=1, max_length=REGION_NAME_MAX_LENGTH)] | None = (
        None
    )
    region: dict[str, Any] | None = None
    endemic_only: bool | None = None
    max_entries_per_user: EntriesLimit | None = None
    prize_badge_id: uuid.UUID | None = None
    cover_observation_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _required_fields_are_not_null(self) -> Self:
        _reject_nulls(self, _CONTEST_REQUIRED)
        return self


class AdminContestOut(PublicSchema):
    """A contest as moderators see it (any status, the region as GeoJSON)."""

    id: uuid.UUID
    slug: str
    title: str
    description: str | None
    rules_text: str | None
    status: ContestStatus
    scoring_rule: ContestScoring
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    categories: list[str]
    region_name: str | None
    region: dict[str, Any] | None
    endemic_only: bool
    max_entries_per_user: int | None
    prize_badge_id: uuid.UUID | None
    cover_media_id: uuid.UUID | None
    cover_url: str | None
    finalized_at: AwareDatetime | None
    participant_count: int
    created_at: AwareDatetime
    updated_at: AwareDatetime


# --- Administration: announcements -------------------------------------------------------------


class AnnouncementCreateIn(RequestSchema):
    """A new (unpublished) announcement."""

    title: Title
    body: LongText = Field(description=ANNOUNCEMENT_BODY_DESCRIPTION)
    kind: AnnouncementKind
    is_pinned: bool = False
    contest_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    expires_at: AwareDatetime | None = None


_ANNOUNCEMENT_REQUIRED: Final = frozenset({"title", "body", "kind", "is_pinned"})


class AnnouncementUpdateIn(RequestSchema):
    """Changes to an announcement (only the fields sent)."""

    title: Title | None = None
    body: LongText | None = Field(default=None, description=ANNOUNCEMENT_BODY_DESCRIPTION)
    kind: AnnouncementKind | None = None
    is_pinned: bool | None = None
    contest_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _required_fields_are_not_null(self) -> Self:
        _reject_nulls(self, _ANNOUNCEMENT_REQUIRED)
        return self


class AnnouncementPublishIn(RequestSchema):
    """``published_at`` defaults to now (a future time schedules the announcement).

    ``notify`` sends every active user an ``announcement`` notification (once
    per announcement, whatever the number of publications); it needs an
    announcement that is visible now (422 ``invalid_schedule`` for a future
    ``published_at``).
    """

    published_at: AwareDatetime | None = None
    notify: bool = False


class AdminAnnouncementOut(PublicSchema):
    id: uuid.UUID
    title: str
    body: str = Field(description=ANNOUNCEMENT_BODY_DESCRIPTION)
    kind: AnnouncementKind
    is_pinned: bool
    contest_id: uuid.UUID | None
    event_id: uuid.UUID | None
    published_at: AwareDatetime | None
    expires_at: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime


# --- Administration: community events ----------------------------------------------------------


class MeetingPointIn(RequestSchema):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    @field_validator("latitude", "longitude")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not math.isfinite(value):
            msg = "must be a finite number"
            raise ValueError(msg)
        return value


class EventCreateIn(RequestSchema):
    """A new (draft) community event."""

    slug: Slug
    title: Title
    description: LongText | None = None
    kind: EventKind
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    location_name: (
        Annotated[str, Field(min_length=1, max_length=LOCATION_NAME_MAX_LENGTH)] | None
    ) = None
    meeting_point: MeetingPointIn | None = None
    contest_id: uuid.UUID | None = None
    cover_observation_id: uuid.UUID | None = None


_EVENT_REQUIRED: Final = frozenset({"title", "kind", "starts_at", "ends_at"})


class EventUpdateIn(RequestSchema):
    """Changes to a community event (only the fields sent)."""

    title: Title | None = None
    description: LongText | None = None
    kind: EventKind | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    location_name: (
        Annotated[str, Field(min_length=1, max_length=LOCATION_NAME_MAX_LENGTH)] | None
    ) = None
    meeting_point: MeetingPointIn | None = None
    contest_id: uuid.UUID | None = None
    cover_observation_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _required_fields_are_not_null(self) -> Self:
        _reject_nulls(self, _EVENT_REQUIRED)
        return self


class GalleryAddIn(RequestSchema):
    """Attach the photo of a verified, public, non-deleted observation."""

    observation_id: uuid.UUID
    caption: Annotated[str, Field(min_length=1, max_length=CAPTION_MAX_LENGTH)] | None = None
    position: int = Field(default=0, ge=0, le=MAX_POSITION)


class AdminGalleryItemOut(PublicSchema):
    """A gallery photo; ``media`` is ``null`` while it may not be shown publicly."""

    media_id: uuid.UUID
    caption: str | None
    position: int
    media: ObservationMediaOut | None


class AdminEventOut(PublicSchema):
    id: uuid.UUID
    slug: str
    title: str
    description: str | None
    kind: EventKind
    status: EventStatus
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    location_name: str | None
    meeting_point: MeetingPointOut | None
    contest_id: uuid.UUID | None
    cover_media_id: uuid.UUID | None
    cover_url: str | None
    winners_summary: dict[str, Any]
    gallery: list[AdminGalleryItemOut]
    created_at: AwareDatetime
    updated_at: AwareDatetime
