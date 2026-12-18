"""Request and response bodies of the support ticket API (contract 9.9).

Every response model inherits :class:`~app.core.schemas.PublicSchema`. Ticket
texts are normalised by :func:`app.core.text.normalize_user_text` (control
characters and bidirectional overrides are 422 validation errors); a subject
is a single line of 3 to 200 characters, a body 10 to 5000 characters, a
moderator's response 1 to 5000 characters. Moderators see accounts as
``{id, username, role, status}``, never an e-mail address (decision D54).
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator

from app.core.enums import UserRole
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_user_text
from app.modules.auth.enums import UserStatus
from app.modules.settings.enums import SupportCategory, TicketStatus

# Text bounds of a ticket (the subject column is 200 characters wide).
SUBJECT_MIN_CHARS = 3
SUBJECT_MAX_CHARS = 200
BODY_MIN_CHARS = 10
BODY_MAX_CHARS = 5000
RESPONSE_MAX_CHARS = 5000


def _subject_text(value: str) -> str:
    return normalize_user_text(value, max_length=SUBJECT_MAX_CHARS, multiline=False)


def _body_text(value: str) -> str:
    return normalize_user_text(value, max_length=BODY_MAX_CHARS)


def _response_text(value: str) -> str:
    return normalize_user_text(value, max_length=RESPONSE_MAX_CHARS)


# --- Support tickets ------------------------------------------------------------------------


class TicketCreate(RequestSchema):
    """``POST /support/tickets``."""

    category: SupportCategory
    subject: str = Field(
        min_length=SUBJECT_MIN_CHARS,
        max_length=SUBJECT_MAX_CHARS,
        description="Single line, 3 to 200 characters",
    )
    body: str = Field(
        min_length=BODY_MIN_CHARS, max_length=BODY_MAX_CHARS, description="10 to 5000 characters"
    )

    @field_validator("subject", mode="before")
    @classmethod
    def _normalise_subject(cls, value: object) -> object:
        return normalised(value, _subject_text, max_length=SUBJECT_MAX_CHARS)

    @field_validator("body", mode="before")
    @classmethod
    def _normalise_body(cls, value: object) -> object:
        return normalised(value, _body_text, max_length=BODY_MAX_CHARS)


class TicketUpdate(RequestSchema):
    """``PATCH /admin/support/tickets/{ticket_id}``: at least one field, none null."""

    status: Literal["in_progress", "resolved", "closed"] | None = None
    response: str | None = Field(
        default=None,
        min_length=1,
        max_length=RESPONSE_MAX_CHARS,
        description="1 to 5000 characters",
    )

    @field_validator("status", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        return _required(value)

    @field_validator("response", mode="before")
    @classmethod
    def _normalise_response(cls, value: object) -> object:
        return normalised(_required(value), _response_text, max_length=RESPONSE_MAX_CHARS)


def _required(value: object) -> object:
    if value is None:
        msg = "the field may not be null"
        raise ValueError(msg)
    return value


class SupportUserOut(PublicSchema):
    """An account as support moderators see it (never the e-mail address)."""

    id: uuid.UUID
    username: str | None
    role: UserRole
    status: UserStatus


class TicketOut(PublicSchema):
    id: uuid.UUID
    category: SupportCategory
    subject: str
    body: str
    status: TicketStatus
    response: str | None
    responded_at: AwareDatetime | None
    resolved_at: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class AdminTicketOut(TicketOut):
    """A ticket with its owner and the moderator who handled it last."""

    user: SupportUserOut | None
    handled_by: SupportUserOut | None
