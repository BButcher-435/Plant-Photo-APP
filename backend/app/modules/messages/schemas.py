"""Request bodies, response bodies and WebSocket frames of the messages API.

Responses (and server frames) inherit :class:`~app.core.schemas.PublicSchema`;
requests (and client frames) :class:`~app.core.schemas.RequestSchema`
(unknown fields are rejected). Messages carry ``is_mine``, never a sender id;
a counterpart is the public user object (``null`` when the counterpart is not
active, anonymised or block-related to the viewer). Observation cards carry
only the observation's public representation; image URLs are presigned for
the response and expire at ``expires_at``.

Text is normalised in the validators (:func:`app.core.text.normalize_optional_text`):
a control character, a bidirectional override or an over-long text is a 422
validation error. Which combinations of ``kind``, ``body``, ``media_id`` and
``observation_id`` are valid is checked by the router (422 ``invalid_message``).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, Field, TypeAdapter, field_validator

from app.core.pagination import MAX_CURSOR_LENGTH
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text
from app.modules.auth.schemas import PublicUserOut
from app.modules.messages.enums import MessageKind
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)

# Width of direct_messages.body; settings.messages.body_max_chars may only tighten it.
BODY_MAX_CHARS: Final = 4000
# A JWT of this service is a few hundred bytes; longer values are not tokens.
MAX_TOKEN_LENGTH: Final = 4096

# --- Responses ------------------------------------------------------------------------------


class MessageImageOut(PublicSchema):
    """EXIF-free derivatives of a message photo, presigned for this response."""

    thumb_url: str | None
    display_url: str | None
    width: int | None
    height: int | None
    expires_at: AwareDatetime | None


class MessageObservationOut(PublicSchema):
    """A shared observation as the viewer may see it now (public location only).

    ``observer`` is ``null`` unless the viewer may view the observer's profile.
    """

    id: uuid.UUID
    species: ObservationSpeciesOut | None
    category_code: str | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    location: ObservationLocationOut
    observer: PublicUserOut | None


class MessageAttachmentOut(PublicSchema):
    """The photo or observation card of a message.

    ``unavailable``: the photo was removed, or the observation is no longer
    visible to the viewer (deleted, made private, from a blocked or frozen
    observer, verification revoked); nothing else is revealed.
    """

    status: Literal["ready", "unavailable"]
    image: MessageImageOut | None
    observation: MessageObservationOut | None


class MessageOut(PublicSchema):
    """One message as the viewer sees it.

    ``client_message_id`` is shown only to its sender; a deleted message has
    no body and no attachment.
    """

    id: uuid.UUID
    conversation_id: uuid.UUID
    seq: int
    kind: MessageKind
    is_mine: bool
    client_message_id: uuid.UUID | None
    body: str | None
    attachment: MessageAttachmentOut | None
    deleted: bool
    created_at: AwareDatetime


class ConversationOut(PublicSchema):
    """A conversation from the viewer's side (read marker, unread count, mute, archive)."""

    id: uuid.UUID
    counterpart: PublicUserOut | None
    can_send: bool
    is_muted: bool
    is_archived: bool
    unread_count: int
    last_read_seq: int
    counterpart_last_read_seq: int | None
    cleared_through_seq: int
    last_seq: int
    last_message: MessageOut | None
    last_message_at: AwareDatetime | None
    created_at: AwareDatetime


class ConversationPage(PublicSchema):
    """One page of the inbox plus a sync cursor taken before the page was read."""

    items: list[ConversationOut]
    next_cursor: str | None = None
    sync_cursor: str


class ReadStateOut(PublicSchema):
    """The caller's read marker after ``POST .../read``."""

    last_read_seq: int
    unread_count: int


class UnreadTotalsOut(PublicSchema):
    """Unread conversations and messages over the caller's conversations that are not muted."""

    conversations: int
    messages: int


class SyncMessageItemOut(PublicSchema):
    """A message was sent, deleted or removed: its current state."""

    type: Literal["message"] = "message"
    conversation_id: uuid.UUID
    message: MessageOut


class SyncReadItemOut(PublicSchema):
    """A read marker of the conversation moved (the viewer's or the counterpart's)."""

    type: Literal["read"] = "read"
    conversation_id: uuid.UUID
    last_read_seq: int
    unread_count: int
    counterpart_last_read_seq: int | None


class SyncConversationItemOut(PublicSchema):
    """The conversation changed (mute, archive, clear, acceptance, erasure); ``null`` when gone."""

    type: Literal["conversation"] = "conversation"
    conversation_id: uuid.UUID
    conversation: ConversationOut | None


SyncEventOut = Annotated[
    SyncMessageItemOut | SyncReadItemOut | SyncConversationItemOut,
    Field(discriminator="type"),
]


class SyncPage(PublicSchema):
    """Items after the request cursor (rendered now) and the cursor that follows them."""

    items: list[SyncEventOut]
    cursor: str
    has_more: bool


# --- Requests -------------------------------------------------------------------------------


class OpenConversationRequest(RequestSchema):
    """``POST /messages/conversations``: the user to talk to."""

    user_id: uuid.UUID


class UpdateConversationRequest(RequestSchema):
    """``PATCH /messages/conversations/{id}``: at least one field (else 422 ``empty_update``)."""

    is_muted: bool | None = None
    is_archived: bool | None = None


class SendMessageRequest(RequestSchema):
    """``POST /messages/conversations/{id}/messages``.

    ``text``: a body, no media, no observation. ``image``: ``media_id`` (a
    ``message`` upload) and an optional caption. ``observation_card``:
    ``observation_id`` and an optional comment. ``client_message_id`` makes the
    send idempotent: a retry with the same id answers the stored message.
    """

    client_message_id: uuid.UUID
    kind: MessageKind
    body: str | None = Field(default=None, max_length=BODY_MAX_CHARS)
    media_id: uuid.UUID | None = None
    observation_id: uuid.UUID | None = None

    @field_validator("body", mode="before")
    @classmethod
    def _body(cls, value: object) -> object:
        return normalised(value, _body_text, max_length=BODY_MAX_CHARS)


def _body_text(value: str) -> str | None:
    return normalize_optional_text(value, max_length=BODY_MAX_CHARS)


class ReadRequest(RequestSchema):
    """``POST /messages/conversations/{id}/read``: read everything up to this sequence."""

    up_to_seq: int = Field(ge=0)


# --- WebSocket frames -----------------------------------------------------------------------


class HelloFrame(RequestSchema):
    """The first client frame: the access token and the sync cursor to resume from."""

    type: Literal["hello"]
    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)
    cursor: str | None = Field(default=None, min_length=1, max_length=MAX_CURSOR_LENGTH)


class AckFrame(RequestSchema):
    """The client stored the items up to ``cursor`` (a cursor this connection was sent)."""

    type: Literal["ack"]
    cursor: str = Field(min_length=1, max_length=MAX_CURSOR_LENGTH)


class ClientPingFrame(RequestSchema):
    """A client liveness probe; the server answers ``pong``."""

    type: Literal["ping"]
    ts: float | None = None


class ClientPongFrame(RequestSchema):
    """The client's answer to a server ``ping``."""

    type: Literal["pong"]
    ts: float | None = None


class ReauthFrame(RequestSchema):
    """A fresh access token of the same user before the current one expires."""

    type: Literal["reauth"]
    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)


ClientFrame = Annotated[
    HelloFrame | AckFrame | ClientPingFrame | ClientPongFrame | ReauthFrame,
    Field(discriminator="type"),
]
CLIENT_FRAME_ADAPTER: Final[TypeAdapter[ClientFrame]] = TypeAdapter(ClientFrame)


class ReadyFrame(PublicSchema):
    """Sent once after a successful ``hello``."""

    type: Literal["ready"] = "ready"
    cursor: str
    heartbeat_seconds: float
    max_unacked: int
    token_expires_at: AwareDatetime
    unread: UnreadTotalsOut


class EventsFrame(PublicSchema):
    """One batch of sync items; acknowledge ``cursor`` once they are stored."""

    type: Literal["events"] = "events"
    items: list[SyncEventOut]
    cursor: str


class ServerPingFrame(PublicSchema):
    """Heartbeat; answer with ``pong``."""

    type: Literal["ping"] = "ping"
    ts: float


class ServerPongFrame(PublicSchema):
    """The answer to a client ``ping``."""

    type: Literal["pong"] = "pong"


class ReauthedFrame(PublicSchema):
    """The connection now runs on the token of the last ``reauth``."""

    type: Literal["reauthed"] = "reauthed"
    token_expires_at: AwareDatetime
