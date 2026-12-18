"""Badge API schemas: the catalogue, awards and the moderator inputs.

Responses are :class:`~app.core.schemas.PublicSchema` models. Icons are
public URLs of objects in the public bucket (``object_storage.public_url``),
never keys of uploads or ingested originals. An award's ``contest`` brief is
null when the award has no contest or the contest is a draft. Awards earned
in contests are not listed at all to other viewers when their owner hides
from leaderboards (see ``badges.service.award_scope``).

Moderator inputs are :class:`~app.core.schemas.RequestSchema` models
(unknown fields are a 422). Names are NFC normalised with whitespace runs
collapsed; blank descriptions become null. ``rule_params`` is checked
against the rule type's parameter model by the service (422
``invalid_badge_rule``), not here: the rule registry is runtime
configuration.
"""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any, Final, Self

from pydantic import Field, field_validator, model_validator

from app.core.schemas import PublicSchema, RequestSchema
from app.modules.badges.enums import BadgeTier
from app.modules.contests.enums import ContestStatus

CODE_PATTERN: Final = r"^[a-z][a-z0-9_]{1,63}$"
NAME_MAX_LENGTH: Final = 120
DESCRIPTION_MAX_LENGTH: Final = 2000
ICON_KEY_MAX_LENGTH: Final = 512
RULE_TYPE_MAX_LENGTH: Final = 64
# badges.sort_order is a SMALLINT.
SORT_ORDER_MAX: Final = 32767

_Name = Annotated[str, Field(min_length=1, max_length=NAME_MAX_LENGTH)]
_Description = Annotated[str, Field(min_length=1, max_length=DESCRIPTION_MAX_LENGTH)]
_IconKey = Annotated[str, Field(min_length=1, max_length=ICON_KEY_MAX_LENGTH)]
_SortOrder = Annotated[int, Field(ge=0, le=SORT_ORDER_MAX)]


def _collapsed(value: Any) -> Any:
    """NFC text with whitespace runs collapsed to one space, stripped."""
    if not isinstance(value, str):
        return value
    return " ".join(unicodedata.normalize("NFC", value).split())


def _description(value: Any) -> Any:
    """NFC text, stripped; blank becomes ``None``."""
    if not isinstance(value, str):
        return value
    return unicodedata.normalize("NFC", value).strip() or None


# --- Responses -------------------------------------------------------------------------------


class BadgeCriterionOut(PublicSchema):
    """How the badge is earned: the rule type and its parameters."""

    rule_type: str
    params: dict[str, Any]


class BadgeOut(PublicSchema):
    """An active catalogue entry."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    description_tr: str | None
    description_en: str | None
    tier: BadgeTier
    icon_url: str | None
    is_repeatable: bool
    sort_order: int
    criterion: BadgeCriterionOut


class BadgeCatalogueOut(PublicSchema):
    """Every active badge, by ``sort_order`` then ``code``."""

    items: list[BadgeOut]


class BadgeBriefOut(PublicSchema):
    """What an award shows of its badge (``is_active`` false: retired from the catalogue)."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    tier: BadgeTier
    icon_url: str | None
    is_active: bool


class AwardContestOut(PublicSchema):
    """The contest an award was earned in."""

    id: uuid.UUID
    slug: str
    title: str
    status: ContestStatus
    finalized_at: datetime | None


class AwardOut(PublicSchema):
    """A badge awarded to a user (``id`` is the award's id)."""

    id: uuid.UUID
    badge: BadgeBriefOut
    awarded_at: datetime
    contest: AwardContestOut | None


class AdminBadgeOut(PublicSchema):
    """A catalogue entry as moderators manage it (active or not)."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    description_tr: str | None
    description_en: str | None
    tier: BadgeTier
    icon_key: str | None
    icon_url: str | None
    rule_type: str
    rule_params: dict[str, Any]
    is_repeatable: bool
    is_active: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime


class AdminBadgeList(PublicSchema):
    """Every badge, active or not, by ``sort_order`` then ``code``."""

    items: list[AdminBadgeOut]


# --- Moderator inputs ------------------------------------------------------------------------


class BadgeCreateIn(RequestSchema):
    """A new catalogue entry (``POST /admin/badges``)."""

    code: str = Field(pattern=CODE_PATTERN)
    name_tr: _Name
    name_en: _Name
    description_tr: _Description | None = None
    description_en: _Description | None = None
    tier: BadgeTier
    icon_key: _IconKey | None = None
    rule_type: str = Field(min_length=1, max_length=RULE_TYPE_MAX_LENGTH)
    rule_params: dict[str, Any] = Field(default_factory=dict)
    is_repeatable: bool = False
    is_active: bool = True
    sort_order: _SortOrder = 0

    @field_validator("name_tr", "name_en", mode="before")
    @classmethod
    def _normalise_name(cls, value: Any) -> Any:
        return _collapsed(value)

    @field_validator("description_tr", "description_en", mode="before")
    @classmethod
    def _normalise_description(cls, value: Any) -> Any:
        return _description(value)


# Fields of BadgeUpdateIn that may not be set to null.
_NOT_NULLABLE: Final = ("name_tr", "name_en", "tier", "rule_params", "is_active", "sort_order")


class BadgeUpdateIn(RequestSchema):
    """Changes to a catalogue entry (``PATCH /admin/badges/{id}``): only the fields
    sent change. ``description_*`` and ``icon_key`` may be set to null; the code,
    the rule type and ``is_repeatable`` never change (awards depend on them)."""

    name_tr: _Name | None = None
    name_en: _Name | None = None
    description_tr: _Description | None = None
    description_en: _Description | None = None
    tier: BadgeTier | None = None
    icon_key: _IconKey | None = None
    rule_params: dict[str, Any] | None = None
    is_active: bool | None = None
    sort_order: _SortOrder | None = None

    @field_validator("name_tr", "name_en", mode="before")
    @classmethod
    def _normalise_name(cls, value: Any) -> Any:
        return _collapsed(value)

    @field_validator("description_tr", "description_en", mode="before")
    @classmethod
    def _normalise_description(cls, value: Any) -> Any:
        return _description(value)

    @model_validator(mode="after")
    def _required_fields_are_not_cleared(self) -> Self:
        cleared = [
            name
            for name in _NOT_NULLABLE
            if name in self.model_fields_set and getattr(self, name) is None
        ]
        if cleared:
            msg = f"{', '.join(cleared)} cannot be null"
            raise ValueError(msg)
        return self
