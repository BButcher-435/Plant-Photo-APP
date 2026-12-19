"""Messages module public interface: conversations, messages, read markers and the sync log.

Other modules use only this module's functions, never its models. Services
receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never commit;
the caller (a router, a consumer, the erasure runner) owns the transaction
and announces the returned *notices* (user id -> last sync sequence written)
after its commit with :func:`app.modules.messages.realtime.announce`.

Use cases (section 8.5 of the Phase 4 contract): :func:`open_conversation`,
:func:`send_message`, :func:`delete_message` (unsend, for everyone),
:func:`mark_read`, :func:`clear_conversation` (clear for me),
:func:`update_conversation` (mute, archive); reads :func:`list_conversations`,
:func:`list_messages`, :func:`get_message`, :func:`unread_totals`,
:func:`current_sync_seq`, :func:`read_sync_events`. Writes that change
nothing write nothing: no row, no sync entry, no wake-up (decision D80).

Interface for other modules:

* :func:`notification_target`: whether the ``message_received`` notification
  of a message should still be created when the notifications consumer
  handles ``message.sent``. It reads the recipient's ``dm_participants`` row
  ``FOR SHARE`` together with the message, so the consumer's insert in the
  same transaction serialises with a concurrent :func:`mark_read` (which locks
  that row ``FOR UPDATE``): either the read committed first and the check
  skips, or the read waits and then marks the new notification read.
* Reports (the ``message`` report target): :func:`report_target`,
  :func:`moderation_preview` (only the reported message), :func:`lock_message`,
  :func:`remove_by_moderator`, :func:`release_reported_message`.
* Account erasure (step E2): :func:`erase_user_messages` (one conversation per
  call and transaction).

Lock order of every write (L1..L4): the ``dm_conversations`` row
``FOR NO KEY UPDATE``; its ``dm_participants`` rows ``FOR UPDATE ORDER BY
user_id``; ``dm_sync_states`` rows in ascending user id (through
:func:`app.modules.messages.sync.append_sync_events`); everything else
(messages, sync entries, notification rows, media discards). One
transaction writes one conversation; a transaction that has taken an L3 lock
takes no further L1 lock. No storage I/O and no Redis call happens while L1
is held: image processing happens before the writing transaction, wake-ups
after its commit.

Visibility is never stored: who may message whom (:mod:`.policy`), the
counterpart's account state, blocks, profile privacy and observation
visibility are read at every decision and every render (``rendering``).
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MessagesSettings, get_settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationError
from app.core.orm import uuid7, uuid_array_param, uuid_in
from app.core.pagination import CursorCodec, InvalidCursorError, paginate
from app.events.events import MessageSent
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.auth.service import UserNotFoundError
from app.modules.media import service as media_service
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.messages.models import (
    DirectMessage,
    DmConversation,
    DmParticipant,
    DmSyncEvent,
    DmSyncState,
)
from app.modules.messages.policy import SendFacts, may_send
from app.modules.messages.sync import (
    SYNC_CURSOR_SCOPE,
    SyncBatch,
    SyncCursorExpiredError,
    SyncDraft,
    SyncEventRow,
    append_sync_events,
    read_sync_events,
    sync_state,
)
from app.modules.notifications import service as notifications_service
from app.modules.observations import service as observations_service
from app.modules.observations.service import ObservationNotFoundError
from app.modules.settings import service as settings_service
from app.modules.settings.enums import MessagePermission
from app.modules.social import service as social_service
from app.modules.social.enums import ReportTargetType

__all__ = [
    "HISTORY_CURSOR_SCOPE",
    "INBOX_CURSOR_SCOPE",
    "SYNC_CURSOR_SCOPE",
    "CannotMessageSelfError",
    "ClientMessageIdConflictError",
    "ConversationNotFoundError",
    "ConversationState",
    "EmptyUpdateError",
    "InvalidImageError",
    "InvalidMessageError",
    "MediaAlreadyUsedError",
    "MessageDraft",
    "MessageNotFoundError",
    "MessagePreview",
    "MessageRow",
    "MessagesErasure",
    "MessagingNotAllowedError",
    "NotMessageSenderError",
    "OpenedConversation",
    "ParticipantState",
    "SendResult",
    "SyncBatch",
    "SyncCursorExpiredError",
    "SyncDraft",
    "SyncEventRow",
    "UnreadTotals",
    "clear_conversation",
    "conversation_for_member",
    "conversation_states",
    "current_sync_seq",
    "delete_message",
    "erase_user_messages",
    "find_sent_message",
    "get_message",
    "last_messages",
    "list_conversations",
    "list_messages",
    "lock_conversation",
    "lock_message",
    "mark_read",
    "media_in_use",
    "message_rows",
    "messaging_gate",
    "moderation_preview",
    "notification_target",
    "open_conversation",
    "read_sync_events",
    "release_reported_message",
    "remove_by_moderator",
    "report_target",
    "send_message",
    "unread_totals",
    "update_conversation",
]

INBOX_CURSOR_SCOPE: Final = "messages.inbox"
HISTORY_CURSOR_SCOPE: Final = "messages.history"


# --- Errors ---------------------------------------------------------------------------------


class ConversationNotFoundError(NotFoundError):
    """Unknown conversation, or one the caller does not take part in."""

    default_code = "conversation_not_found"
    default_detail = "The conversation was not found."


class MessageNotFoundError(NotFoundError):
    """Unknown message, one of another conversation, or one the caller cleared."""

    default_code = "message_not_found"
    default_detail = "The message was not found."


class CannotMessageSelfError(ValidationError):
    default_code = "cannot_message_self"
    default_detail = "You cannot open a conversation with yourself."


class MessagingNotAllowedError(PermissionDeniedError):
    """The send rule refused (whatever the reason: a block, an account state or a policy)."""

    default_code = "messaging_not_allowed"
    default_detail = "You cannot send messages to this user."


class NotMessageSenderError(PermissionDeniedError):
    default_code = "not_message_sender"
    default_detail = "Only the sender can delete a message."


class ClientMessageIdConflictError(ConflictError):
    default_code = "client_message_id_conflict"
    default_detail = (
        "This client_message_id was already used for a message in another conversation."
    )


class MediaAlreadyUsedError(ConflictError):
    default_code = "media_already_used"
    default_detail = "This photo was already sent in a message."


class InvalidMessageError(ValidationError):
    """The combination of kind, body, photo and observation is not valid."""

    default_code = "invalid_message"
    default_detail = (
        "A text message needs a body; an image message needs media_id (caption optional); "
        "an observation card needs observation_id (comment optional)."
    )


class InvalidImageError(ValidationError):
    """The uploaded file can never be processed as a photo."""

    default_code = "invalid_image"
    default_detail = "The uploaded file is not a usable photo."


class EmptyUpdateError(ValidationError):
    default_code = "empty_update"
    default_detail = "The update must change at least one field."


# --- Values ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ParticipantState:
    """One user's side of a conversation."""

    user_id: uuid.UUID
    last_read_seq: int
    cleared_through_seq: int
    unread_count: int
    is_muted: bool
    is_archived: bool
    accepted_at: datetime | None
    last_message_at: datetime | None
    last_read_at: datetime | None


@dataclass(frozen=True, slots=True)
class ConversationState:
    """A conversation from one participant's (the viewer's) side.

    ``counterpart`` is ``None`` when the counterpart's participant row is gone
    (the counterpart's account was erased).
    """

    id: uuid.UUID
    last_seq: int
    created_at: datetime
    viewer: ParticipantState
    counterpart_id: uuid.UUID
    counterpart: ParticipantState | None


@dataclass(frozen=True, slots=True)
class OpenedConversation:
    """The result of :func:`open_conversation`."""

    conversation: ConversationState
    created: bool
    notices: dict[uuid.UUID, int]


@dataclass(frozen=True, slots=True)
class MessageDraft:
    """What a client asked to send (validated combination, normalised body)."""

    client_message_id: uuid.UUID
    kind: MessageKind
    body: str | None = field(repr=False)
    media_id: uuid.UUID | None
    observation_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class MessageRow:
    """A stored message (its body never appears in a repr or a log)."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    sender_id: uuid.UUID
    seq: int
    client_message_id: uuid.UUID
    kind: MessageKind
    body: str | None = field(repr=False)
    media_id: uuid.UUID | None
    observation_id: uuid.UUID | None
    created_at: datetime
    deleted: bool

    @property
    def wiped(self) -> bool:
        """Deleted and without content (body, photo and observation removed)."""
        return (
            self.deleted
            and self.body is None
            and self.media_id is None
            and self.observation_id is None
        )


@dataclass(frozen=True, slots=True)
class SendResult:
    """The stored message, whether it was created now, the notices and the outbox flag."""

    message: MessageRow
    created: bool
    notices: dict[uuid.UUID, int]
    event_recorded: bool


@dataclass(frozen=True, slots=True)
class UnreadTotals:
    """Unread conversations and messages over the user's conversations that are not muted."""

    conversations: int
    messages: int


@dataclass(frozen=True, slots=True)
class MessagePreview:
    """The one reported message as a moderator sees it."""

    message_id: uuid.UUID
    conversation_id: uuid.UUID
    sender_id: uuid.UUID
    kind: MessageKind
    body: str | None = field(repr=False)
    media_id: uuid.UUID | None
    observation_id: uuid.UUID | None
    created_at: datetime
    deleted: bool


@dataclass(frozen=True, slots=True)
class MessagesErasure:
    """One call of :func:`erase_user_messages`: work done (0: nothing left) and notices."""

    processed: int
    notices: dict[uuid.UUID, int]


# --- Rows -----------------------------------------------------------------------------------

_PARTICIPANT_COLUMNS: Final = (
    DmParticipant.conversation_id,
    DmParticipant.user_id,
    DmParticipant.last_read_seq,
    DmParticipant.cleared_through_seq,
    DmParticipant.unread_count,
    DmParticipant.is_muted,
    DmParticipant.is_archived,
    DmParticipant.accepted_at,
    DmParticipant.last_message_at,
    DmParticipant.last_read_at,
)
_MESSAGE_COLUMNS: Final = (
    DirectMessage.id,
    DirectMessage.conversation_id,
    DirectMessage.sender_id,
    DirectMessage.seq,
    DirectMessage.client_message_id,
    DirectMessage.kind,
    DirectMessage.body,
    DirectMessage.media_id,
    DirectMessage.observation_id,
    DirectMessage.created_at,
    DirectMessage.deleted_at,
)
_MESSAGE_ROWS: Final = sa.select(*_MESSAGE_COLUMNS).where(
    DirectMessage.id == sa.any_(uuid_array_param("message_ids"))
)
_LAST_MESSAGES: Final = (
    sa.select(*_MESSAGE_COLUMNS)
    .join(
        DmConversation,
        sa.and_(
            DmConversation.id == DirectMessage.conversation_id,
            DmConversation.last_seq == DirectMessage.seq,
        ),
    )
    .where(DmConversation.id == sa.any_(uuid_array_param("conversation_ids")))
)
_SENT_MESSAGE: Final = sa.select(*_MESSAGE_COLUMNS).where(
    DirectMessage.sender_id == sa.bindparam("sender_id"),
    DirectMessage.client_message_id == sa.bindparam("client_message_id"),
)


def _participant(row: Any) -> ParticipantState:
    return ParticipantState(
        user_id=row.user_id,
        last_read_seq=row.last_read_seq,
        cleared_through_seq=row.cleared_through_seq,
        unread_count=row.unread_count,
        is_muted=row.is_muted,
        is_archived=row.is_archived,
        accepted_at=row.accepted_at,
        last_message_at=row.last_message_at,
        last_read_at=row.last_read_at,
    )


def _message(row: Any) -> MessageRow:
    return MessageRow(
        id=row.id,
        conversation_id=row.conversation_id,
        sender_id=row.sender_id,
        seq=row.seq,
        client_message_id=row.client_message_id,
        kind=MessageKind(row.kind),
        body=row.body,
        media_id=row.media_id,
        observation_id=row.observation_id,
        created_at=row.created_at,
        deleted=row.deleted_at is not None,
    )


def _counterpart_of(conversation: Any, user_id: uuid.UUID) -> uuid.UUID:
    low: uuid.UUID = conversation.user_low_id
    high: uuid.UUID = conversation.user_high_id
    return high if low == user_id else low


def _state(
    conversation: Any,
    viewer_id: uuid.UUID,
    participants: Iterable[ParticipantState],
) -> ConversationState | None:
    by_user = {participant.user_id: participant for participant in participants}
    viewer = by_user.get(viewer_id)
    if viewer is None:
        return None
    counterpart_id = _counterpart_of(conversation, viewer_id)
    return ConversationState(
        id=conversation.id,
        last_seq=conversation.last_seq,
        created_at=conversation.created_at,
        viewer=viewer,
        counterpart_id=counterpart_id,
        counterpart=by_user.get(counterpart_id),
    )


def _settings(messages_settings: MessagesSettings | None) -> MessagesSettings:
    return messages_settings or get_settings().messages


async def _append(
    session: AsyncSession,
    drafts: Sequence[SyncDraft],
    *,
    now: datetime,
    messages_settings: MessagesSettings | None,
) -> dict[uuid.UUID, int]:
    if not drafts:
        return {}
    policy = _settings(messages_settings)
    return await append_sync_events(
        session,
        drafts,
        now=now,
        retention_days=policy.sync_retention_days,
        purge_batch_size=policy.sync_purge_batch_size,
    )


# --- Loading and locking --------------------------------------------------------------------

_CONVERSATION_COLUMNS: Final = (
    DmConversation.id,
    DmConversation.user_low_id,
    DmConversation.user_high_id,
    DmConversation.last_seq,
    DmConversation.created_at,
)

# The statements below run in every send, read and page of the messaging hot
# paths; built once here with named parameters they skip the construction and
# the cache key generation a statement built per call pays on each execution.
_CONVERSATION_STATES: Final = (
    sa.select(*_CONVERSATION_COLUMNS, *_PARTICIPANT_COLUMNS[1:])
    .join(DmParticipant, DmParticipant.conversation_id == DmConversation.id)
    .where(DmConversation.id == sa.any_(uuid_array_param("conversation_ids")))
)
_LOCKED_CONVERSATION: Final = (
    sa.select(*_CONVERSATION_COLUMNS)
    .where(DmConversation.id == sa.bindparam("conversation_id"))
    .with_for_update(key_share=True)
    .cte("locked_conversation")
)
_LOCK_ROWS: Final = (
    sa.select(_LOCKED_CONVERSATION, *_PARTICIPANT_COLUMNS[1:])
    .join(DmParticipant, DmParticipant.conversation_id == _LOCKED_CONVERSATION.c.id)
    .order_by(DmParticipant.user_id)
    .with_for_update(of=DmParticipant)
)


async def conversation_states(
    session: AsyncSession, viewer_id: uuid.UUID, conversation_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ConversationState]:
    """The viewer's :class:`ConversationState` of each conversation the viewer takes part in.

    One query whatever the number of ids (the conversations joined to their
    participant rows); conversations without the viewer's participant row
    are absent.
    """
    wanted = set(conversation_ids)
    if not wanted:
        return {}
    conversations: dict[uuid.UUID, Any] = {}
    participants: dict[uuid.UUID, list[ParticipantState]] = {}
    for row in await session.execute(_CONVERSATION_STATES, {"conversation_ids": list(wanted)}):
        conversations[row.id] = row
        participants.setdefault(row.id, []).append(_participant(row))
    states: dict[uuid.UUID, ConversationState] = {}
    for conversation_id, conversation in conversations.items():
        state = _state(conversation, viewer_id, participants[conversation_id])
        if state is not None:
            states[conversation_id] = state
    return states


async def conversation_for_member(
    session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> ConversationState:
    """The user's view of the conversation (no lock); 404 ``conversation_not_found`` otherwise."""
    state = (await conversation_states(session, user_id, [conversation_id])).get(conversation_id)
    if state is None:
        raise ConversationNotFoundError
    return state


async def _lock_rows(
    session: AsyncSession, conversation_id: uuid.UUID
) -> tuple[Any, list[ParticipantState]]:
    """Take L1 and L2 of the conversation in one statement.

    The conversation row is locked ``FOR NO KEY UPDATE`` by a materialised
    CTE that drives the join, so it is locked first; then the outer locking
    clause takes the participant rows ``FOR UPDATE`` in ``user_id`` order
    (the rows are sorted before they are locked): the order of section 8.3,
    in one round trip. Returns the conversation row (``None`` when the
    conversation is unknown or has no participant row left) and the
    participants. Re-entrant within a transaction.
    """
    rows = (await session.execute(_LOCK_ROWS, {"conversation_id": conversation_id})).all()
    if not rows:
        return None, []
    return rows[0], [_participant(row) for row in rows]


async def lock_conversation(
    session: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> ConversationState:
    """Take L1 and L2 of the conversation and return the user's view of it.

    404 ``conversation_not_found`` when the conversation is unknown or the
    user has no participant row in it. Re-entrant within a transaction.
    """
    conversation, participants = await _lock_rows(session, conversation_id)
    state = None if conversation is None else _state(conversation, user_id, participants)
    if state is None:
        raise ConversationNotFoundError
    return state


async def message_rows(
    session: AsyncSession, message_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, MessageRow]:
    """The stored messages among ``message_ids`` (purged ones are absent)."""
    wanted = set(message_ids)
    if not wanted:
        return {}
    rows = await session.execute(_MESSAGE_ROWS, {"message_ids": list(wanted)})
    return {row.id: _message(row) for row in rows}


async def last_messages(
    session: AsyncSession, states: Iterable[ConversationState]
) -> dict[uuid.UUID, MessageRow]:
    """The newest message of each conversation that its viewer has not cleared (one query)."""
    visible = {state.id for state in states if state.last_seq > state.viewer.cleared_through_seq}
    if not visible:
        return {}
    rows = await session.execute(_LAST_MESSAGES, {"conversation_ids": list(visible)})
    return {row.conversation_id: _message(row) for row in rows}


async def _locked_message(session: AsyncSession, message_id: uuid.UUID) -> MessageRow | None:
    row = (
        await session.execute(
            sa.select(*_MESSAGE_COLUMNS).where(DirectMessage.id == message_id).with_for_update()
        )
    ).one_or_none()
    return None if row is None else _message(row)


# The number of messages after ``through_seq`` the user did not send and that are not
# deleted (a participant's unread count past its read and cleared points).
_UNREAD_AFTER: Final = (
    sa.select(sa.func.count())
    .select_from(DirectMessage)
    .where(
        DirectMessage.conversation_id == sa.bindparam("unread_conversation_id"),
        DirectMessage.seq > sa.bindparam("unread_through_seq"),
        DirectMessage.sender_id != sa.bindparam("unread_user_id"),
        DirectMessage.deleted_at.is_(None),
    )
    .scalar_subquery()
)
_UNREAD_COUNT: Final = sa.select(_UNREAD_AFTER)


def _unread_params(
    conversation_id: uuid.UUID, user_id: uuid.UUID, *, through_seq: int
) -> dict[str, Any]:
    """The parameters of :data:`_UNREAD_AFTER`."""
    return {
        "unread_conversation_id": conversation_id,
        "unread_user_id": user_id,
        "unread_through_seq": through_seq,
    }


async def _recount_unread(
    session: AsyncSession, conversation_id: uuid.UUID, participant: ParticipantState
) -> int:
    """Recompute and store the participant's unread count (messages after its read and
    cleared points, sent by the other user, not deleted)."""
    count = await session.scalar(
        _UNREAD_COUNT,
        _unread_params(
            conversation_id,
            participant.user_id,
            through_seq=max(participant.last_read_seq, participant.cleared_through_seq),
        ),
    )
    unread = int(count or 0)
    if unread != participant.unread_count:
        await session.execute(
            sa.update(DmParticipant)
            .where(
                DmParticipant.conversation_id == conversation_id,
                DmParticipant.user_id == participant.user_id,
            )
            .values(unread_count=unread)
            .execution_options(synchronize_session=False)
        )
    return unread


# --- The send rule --------------------------------------------------------------------------


async def messaging_gate(
    session: AsyncSession, *, sender_id: uuid.UUID, conversation: ConversationState
) -> bool:
    """Whether ``sender_id`` may send in ``conversation`` now (:func:`policy.may_send`).

    ``conversation`` is the sender's view. Reads the facts (no lock): a block
    committed between this check and the send's commit lets that one message
    through (accepted race). Facts the rule cannot reach are not read: a
    conversation the recipient accepted is open whatever the recipient's
    ``messages_from`` says, and only ``followers`` asks whether the sender
    follows the recipient.
    """
    recipient = conversation.counterpart
    if recipient is None:
        return False
    recipient_id = conversation.counterpart_id
    if not await auth_service.is_active_user(session, recipient_id):
        return False
    if await social_service.is_blocked_between(session, sender_id, recipient_id):
        return False
    accepted = recipient.accepted_at is not None
    permission = (
        MessagePermission.NOBODY
        if accepted
        else (await settings_service.privacy_preferences(session, [recipient_id]))[
            recipient_id
        ].messages_from
    )
    follows = permission is MessagePermission.FOLLOWERS and (
        await social_service.is_accepted_follower(session, sender_id, recipient_id)
    )
    return may_send(
        SendFacts(
            recipient_present=True,
            recipient_active=True,
            blocked_either_way=False,
            recipient_accepted=accepted,
            # Not read for an accepted conversation: the rule never consults it then.
            recipient_permission=permission,
            sender_follows_recipient=follows,
        )
    )


# --- Open -----------------------------------------------------------------------------------


async def _conversation_id_of_pair(
    session: AsyncSession, low: uuid.UUID, high: uuid.UUID
) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.select(DmConversation.id).where(
            DmConversation.user_low_id == low, DmConversation.user_high_id == high
        )
    )
    return found


async def open_conversation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    other_id: uuid.UUID,
    now: datetime,
    admit_creation: Callable[[], Awaitable[None]] | None = None,
    messages_settings: MessagesSettings | None = None,
) -> OpenedConversation:
    """Open (or return) the conversation of ``user_id`` with ``other_id``.

    422 ``cannot_message_self``; 404 ``user_not_found`` for an unknown,
    non-active, anonymised or block-related target. A conversation that does
    not exist yet is created only when the send rule allows ``user_id`` to
    write to ``other_id`` (else 403 ``messaging_not_allowed``, nothing
    inserted); ``admit_creation`` (the ``dm-open`` limiter) runs right before
    the insert, while no row is locked. An existing conversation is returned
    even when the caller may not send in it.

    Opening is consent (decision D75): the opener's ``accepted_at`` is set
    when it was not. When that changed it and the counterpart can see a
    message of the conversation, a ``conversation`` entry is written to the
    counterpart's log. Empty conversations write nothing and appear in no
    inbox.
    """
    if user_id == other_id:
        raise CannotMessageSelfError
    brief = (await auth_service.get_user_briefs(session, [other_id])).get(other_id)
    if brief is None or not brief.is_active:
        raise UserNotFoundError
    if await social_service.is_blocked_between(session, user_id, other_id):
        raise UserNotFoundError
    low, high = sorted((user_id, other_id))
    conversation_id = await _conversation_id_of_pair(session, low, high)
    created = False
    if conversation_id is None:
        preferences = (await settings_service.privacy_preferences(session, [other_id]))[other_id]
        follows = await social_service.is_accepted_follower(session, user_id, other_id)
        allowed = may_send(
            SendFacts(
                recipient_present=True,
                recipient_active=True,
                blocked_either_way=False,
                recipient_accepted=False,
                recipient_permission=preferences.messages_from,
                sender_follows_recipient=follows,
            )
        )
        if not allowed:
            raise MessagingNotAllowedError
        if admit_creation is not None:
            await admit_creation()
        inserted: uuid.UUID | None = await session.scalar(
            pg_insert(DmConversation)
            .values(id=uuid7(), user_low_id=low, user_high_id=high, created_at=now)
            .on_conflict_do_nothing(index_elements=["user_low_id", "user_high_id"])
            .returning(DmConversation.id)
        )
        if inserted is not None:
            created = True
            conversation_id = inserted
            await session.execute(
                pg_insert(DmParticipant)
                .values(
                    [
                        {
                            "conversation_id": inserted,
                            "user_id": participant,
                            "accepted_at": now if participant == user_id else None,
                        }
                        for participant in (low, high)
                    ]
                )
                .on_conflict_do_nothing()
            )
        else:
            conversation_id = await _conversation_id_of_pair(session, low, high)
            if conversation_id is None:  # the concurrent creation rolled back
                raise ConversationNotFoundError
    state = await conversation_for_member(session, conversation_id, user_id)
    notices: dict[uuid.UUID, int] = {}
    if state.viewer.accepted_at is None:
        state = await lock_conversation(session, conversation_id, user_id)
        if state.viewer.accepted_at is None:
            await session.execute(
                sa.update(DmParticipant)
                .where(
                    DmParticipant.conversation_id == conversation_id,
                    DmParticipant.user_id == user_id,
                )
                .values(accepted_at=now)
                .execution_options(synchronize_session=False)
            )
            counterpart = state.counterpart
            if counterpart is not None and counterpart.cleared_through_seq < state.last_seq:
                notices = await _append(
                    session,
                    [SyncDraft(counterpart.user_id, SyncEventKind.CONVERSATION, conversation_id)],
                    now=now,
                    messages_settings=messages_settings,
                )
            state = dataclasses.replace(
                state, viewer=dataclasses.replace(state.viewer, accepted_at=now)
            )
    return OpenedConversation(conversation=state, created=created, notices=notices)


# --- Send -----------------------------------------------------------------------------------


async def find_sent_message(
    session: AsyncSession, *, sender_id: uuid.UUID, client_message_id: uuid.UUID
) -> MessageRow | None:
    """The message ``sender_id`` sent with ``client_message_id`` (any conversation)."""
    row = (
        await session.execute(
            _SENT_MESSAGE, {"sender_id": sender_id, "client_message_id": client_message_id}
        )
    ).one_or_none()
    return None if row is None else _message(row)


async def media_in_use(session: AsyncSession, media_id: uuid.UUID) -> bool:
    """Whether any message (deleted ones included) references ``media_id``."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(DirectMessage.media_id == media_id).limit(1)
    )
    return bool(found)


def _build_store_message() -> sa.Select[int]:
    """The statement of :func:`_store_message` (built once, executed with named values)."""
    conversation_id = sa.bindparam("store_conversation_id", type_=DmConversation.id.type)
    sender_id = sa.bindparam("store_sender_id", type_=DirectMessage.sender_id.type)
    now = sa.bindparam("store_now", type_=DirectMessage.created_at.type)
    bumped = (
        sa.update(DmConversation)
        .where(DmConversation.id == conversation_id)
        .values(last_seq=DmConversation.last_seq + 1, last_message_at=now)
        .returning(DmConversation.last_seq.label("seq"))
        .cte("bumped")
    )
    inserted = (
        sa.insert(DirectMessage)
        .from_select(
            [
                "id",
                "conversation_id",
                "sender_id",
                "seq",
                "client_message_id",
                "kind",
                "body",
                "media_id",
                "observation_id",
                "created_at",
            ],
            sa.select(
                sa.bindparam("store_message_id", type_=DirectMessage.id.type),
                conversation_id,
                sender_id,
                bumped.c.seq,
                sa.bindparam("store_client_message_id", type_=DirectMessage.client_message_id.type),
                sa.bindparam("store_kind", type_=DirectMessage.kind.type),
                sa.bindparam("store_body", type_=DirectMessage.body.type),
                sa.bindparam("store_media_id", type_=DirectMessage.media_id.type),
                sa.bindparam("store_observation_id", type_=DirectMessage.observation_id.type),
                now,
            ),
        )
        .returning(DirectMessage.seq)
        .cte("inserted")
    )
    is_sender = DmParticipant.user_id == sender_id
    participants = (
        sa.update(DmParticipant)
        .where(
            DmParticipant.conversation_id == conversation_id,
            DmParticipant.user_id.in_(
                [sender_id, sa.bindparam("store_recipient_id", type_=DmParticipant.user_id.type)]
            ),
        )
        .values(
            accepted_at=sa.case(
                (is_sender, sa.func.coalesce(DmParticipant.accepted_at, now)),
                else_=DmParticipant.accepted_at,
            ),
            # The sender's marker passes every earlier message: nothing is left unread.
            last_read_seq=sa.case(
                (is_sender, sa.select(bumped.c.seq).scalar_subquery()),
                else_=DmParticipant.last_read_seq,
            ),
            unread_count=sa.case((is_sender, 0), else_=DmParticipant.unread_count + 1),
            last_message_at=now,
            is_archived=False,
        )
        .returning(DmParticipant.user_id)
        .cte("participants")
    )
    return sa.select(inserted.c.seq).add_cte(participants)


_STORE_MESSAGE: Final = _build_store_message()


async def _store_message(
    session: AsyncSession,
    *,
    message_id: uuid.UUID,
    conversation_id: uuid.UUID,
    sender_id: uuid.UUID,
    recipient_id: uuid.UUID,
    draft: MessageDraft,
    now: datetime,
) -> int:
    """Steps 5-7 of a send in one statement (the caller holds L1 and L2); returns ``seq``.

    ``dm_conversations.last_seq`` is raised by one; the message is inserted
    with that sequence; the sender's row gets ``accepted_at`` (if unset), the
    read marker at the new message, ``unread_count`` 0, ``last_message_at``
    and ``is_archived = false``; the recipient's row ``unread_count + 1``,
    ``last_message_at`` and ``is_archived = false``. Data-modifying CTEs all
    run, once, on rows the transaction already locked; a duplicate photo or
    ``client_message_id`` raises the ``IntegrityError`` of its unique
    constraint like a plain insert.
    """
    seq = await session.scalar(
        _STORE_MESSAGE,
        {
            "store_message_id": message_id,
            "store_conversation_id": conversation_id,
            "store_sender_id": sender_id,
            "store_recipient_id": recipient_id,
            "store_client_message_id": draft.client_message_id,
            "store_kind": draft.kind,
            "store_body": draft.body,
            "store_media_id": draft.media_id,
            "store_observation_id": draft.observation_id,
            "store_now": now,
        },
    )
    assert seq is not None
    return int(seq)


async def send_message(
    session: AsyncSession,
    *,
    sender_id: uuid.UUID,
    conversation_id: uuid.UUID,
    draft: MessageDraft,
    now: datetime,
    messages_settings: MessagesSettings | None = None,
) -> SendResult:
    """Store a message (section 8.5 steps 1-9; the caller commits and announces).

    The caller has processed and moderated a photo before (no storage I/O
    here). 404 ``conversation_not_found`` for a non-participant; an existing
    message of ``(sender_id, client_message_id)`` in this conversation is
    returned (``created=False``: no entry, no counter), in another one 409
    ``client_message_id_conflict``; 403 ``messaging_not_allowed`` when the
    send rule refuses; 404 ``observation_not_found`` for a card the sender
    may not see; 404 ``media_not_found`` when the photo was discarded
    meanwhile. A duplicate photo surfaces as the ``IntegrityError`` of
    ``uq_direct_messages_media_id`` (the router answers 409).

    ``message.sent`` is recorded only when the recipient had no unread message
    before and has not muted the conversation: one notification per unread
    burst (decision D40).

    The sender's read marker moves to the new message, so a reply also reads
    what the counterpart sent: the sender's unread count becomes 0 and, when
    it was not, ``read`` entries are written for both and the sender's
    ``message_received`` notifications of the conversation are marked read
    (as :func:`mark_read` does).
    """
    state = await lock_conversation(session, conversation_id, sender_id)
    existing = await find_sent_message(
        session, sender_id=sender_id, client_message_id=draft.client_message_id
    )
    if existing is not None:
        if existing.conversation_id != conversation_id:
            raise ClientMessageIdConflictError
        return SendResult(message=existing, created=False, notices={}, event_recorded=False)
    if not await messaging_gate(session, sender_id=sender_id, conversation=state):
        raise MessagingNotAllowedError
    recipient = state.counterpart
    assert recipient is not None  # the gate refuses a conversation without the recipient
    if draft.kind is MessageKind.OBSERVATION_CARD:
        assert draft.observation_id is not None
        viewer = await social_service.load_viewer(session, sender_id)
        visible = await observations_service.cards_visible_to(
            session, viewer, [draft.observation_id]
        )
        if draft.observation_id not in visible:
            raise ObservationNotFoundError
    message_id = uuid7()
    seq = await _store_message(
        session,
        message_id=message_id,
        conversation_id=conversation_id,
        sender_id=sender_id,
        recipient_id=recipient.user_id,
        draft=draft,
        now=now,
    )
    if draft.media_id is not None:
        await media_service.mark_attached(session, [draft.media_id])
    drafts = [
        SyncDraft(sender_id, SyncEventKind.MESSAGE, conversation_id, message_id),
        SyncDraft(recipient.user_id, SyncEventKind.MESSAGE, conversation_id, message_id),
    ]
    if state.viewer.accepted_at is None:
        drafts.append(SyncDraft(recipient.user_id, SyncEventKind.CONVERSATION, conversation_id))
    replied_unread = state.viewer.unread_count > 0
    if replied_unread:
        # Replying reads what the counterpart sent (like mark_read; the gate above
        # proved the recipient active and not block-related).
        drafts.extend(
            SyncDraft(user, SyncEventKind.READ, conversation_id)
            for user in (sender_id, recipient.user_id)
        )
    notices = await _append(session, drafts, now=now, messages_settings=messages_settings)
    if replied_unread:
        await notifications_service.mark_message_notifications_read(
            session, sender_id, conversation_id, now=now
        )
    event_recorded = recipient.unread_count == 0 and not recipient.is_muted
    if event_recorded:
        record_event(
            session,
            MessageSent(
                message_id=message_id,
                conversation_id=conversation_id,
                sender_id=sender_id,
                recipient_id=recipient.user_id,
                sent_at=now,
            ),
        )
    message = MessageRow(
        id=message_id,
        conversation_id=conversation_id,
        sender_id=sender_id,
        seq=seq,
        client_message_id=draft.client_message_id,
        kind=draft.kind,
        body=draft.body,
        media_id=draft.media_id,
        observation_id=draft.observation_id,
        created_at=now,
        deleted=False,
    )
    return SendResult(message=message, created=True, notices=notices, event_recorded=event_recorded)


# --- Unsend and moderator removal -----------------------------------------------------------


async def _remove_content(session: AsyncSession, message: MessageRow) -> None:
    """Remove the body, photo and card of a message (the photo is discarded: its objects
    go with the media GC)."""
    await session.execute(
        sa.update(DirectMessage)
        .where(DirectMessage.id == message.id)
        .values(body=None, media_id=None, observation_id=None)
        .execution_options(synchronize_session=False)
    )
    if message.media_id is not None:
        await media_service.discard_media(session, [message.media_id])


async def _wipe(
    session: AsyncSession, message: MessageRow, *, now: datetime, keep_content: bool
) -> None:
    """Mark the message deleted (keeping an earlier deletion time); unless
    ``keep_content``, remove its content too."""
    await session.execute(
        sa.update(DirectMessage)
        .where(DirectMessage.id == message.id)
        .values(deleted_at=sa.func.coalesce(DirectMessage.deleted_at, now))
        .execution_options(synchronize_session=False)
    )
    if not keep_content:
        await _remove_content(session, message)


async def _after_removal(
    session: AsyncSession,
    state: ConversationState,
    message: MessageRow,
    *,
    now: datetime,
    messages_settings: MessagesSettings | None,
) -> dict[uuid.UUID, int]:
    """Unread recount of the recipient and ``message`` entries for both participants."""
    participants = [state.viewer] + ([state.counterpart] if state.counterpart else [])
    for participant in participants:
        if participant.user_id != message.sender_id and not message.deleted:
            await _recount_unread(session, state.id, participant)
    return await _append(
        session,
        [
            SyncDraft(participant.user_id, SyncEventKind.MESSAGE, state.id, message.id)
            for participant in participants
        ],
        now=now,
        messages_settings=messages_settings,
    )


async def delete_message(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    now: datetime,
    messages_settings: MessagesSettings | None = None,
) -> dict[uuid.UUID, int]:
    """Unsend: the sender deletes a message for everyone, at any time.

    L1, L2, then the message row ``FOR UPDATE`` before the report check (so it
    serialises with a concurrent report). 404 ``message_not_found`` unless
    the message is in the conversation and after the caller's cleared point;
    403 ``not_message_sender`` for another sender's message; an already
    deleted message writes nothing. The content is wiped at once unless the
    message has an open report: then it stays, hidden from both participants,
    until :func:`release_reported_message` (decision D36).
    """
    state = await lock_conversation(session, conversation_id, user_id)
    message = await _locked_message(session, message_id)
    if (
        message is None
        or message.conversation_id != conversation_id
        or message.seq <= state.viewer.cleared_through_seq
    ):
        raise MessageNotFoundError
    if message.sender_id != user_id:
        raise NotMessageSenderError
    if message.deleted:
        return {}
    reported = await social_service.has_open_report(session, ReportTargetType.MESSAGE, message_id)
    await _wipe(session, message, now=now, keep_content=reported)
    return await _after_removal(
        session, state, message, now=now, messages_settings=messages_settings
    )


async def lock_message(session: AsyncSession, message_id: uuid.UUID) -> None:
    """L1 and L2 of the message's conversation, then the message row ``FOR UPDATE``.

    For report resolution (it keeps the 8.3 lock order); a missing message is
    a no-op. Re-entrant within a transaction.
    """
    await _lock_message_with_conversation(session, message_id)


async def _lock_message_with_conversation(
    session: AsyncSession, message_id: uuid.UUID
) -> tuple[ConversationState, MessageRow] | None:
    owner = (
        await session.execute(
            sa.select(DirectMessage.conversation_id, DirectMessage.sender_id).where(
                DirectMessage.id == message_id
            )
        )
    ).one_or_none()
    if owner is None:
        return None
    try:
        state = await _lock_conversation_as_any(
            session, owner.conversation_id, prefer=owner.sender_id
        )
    except ConversationNotFoundError:
        return None
    message = await _locked_message(session, message_id)
    if message is None:
        return None
    return state, message


async def _lock_conversation_as_any(
    session: AsyncSession, conversation_id: uuid.UUID, *, prefer: uuid.UUID
) -> ConversationState:
    """:func:`lock_conversation` from ``prefer``'s side, or from the other participant's
    when ``prefer`` has no participant row (an erased sender)."""
    conversation, participants = await _lock_rows(session, conversation_id)
    if conversation is None:
        raise ConversationNotFoundError
    for candidate in (prefer, _counterpart_of(conversation, prefer)):
        state = _state(conversation, candidate, participants)
        if state is not None:
            return state
    raise ConversationNotFoundError


async def remove_by_moderator(
    session: AsyncSession,
    message_id: uuid.UUID,
    *,
    now: datetime,
    messages_settings: MessagesSettings | None = None,
) -> dict[uuid.UUID, int]:
    """Wipe a reported message for everyone, like an unsend by its sender (with the content).

    Takes :func:`lock_message`'s locks (re-entrant). Returns the notices; an
    unknown or already wiped message writes nothing.
    """
    locked = await _lock_message_with_conversation(session, message_id)
    if locked is None:
        return {}
    state, message = locked
    if message.wiped:
        return {}
    await _wipe(session, message, now=now, keep_content=False)
    return await _after_removal(
        session, state, message, now=now, messages_settings=messages_settings
    )


def _purge_bound(state: ConversationState) -> int:
    """The highest sequence both participants cleared (the remaining one's when alone)."""
    cleared = [state.viewer.cleared_through_seq]
    if state.counterpart is not None:
        cleared.append(state.counterpart.cleared_through_seq)
    return min(cleared)


async def release_reported_message(
    session: AsyncSession, message_id: uuid.UUID
) -> dict[uuid.UUID, int]:
    """Called once the last open report of the message is resolved.

    A message its sender deleted while it was reported is wiped now (body,
    photo and card removed, the photo discarded); a message both participants
    have cleared since is deleted (it was kept only as evidence). A live
    message is left as it is. The participants' rendering does not change
    (a deleted message already showed as deleted), so nothing is written to
    their logs and the notices are empty. A message that still has an open
    report is left alone.
    """
    locked = await _lock_message_with_conversation(session, message_id)
    if locked is None:
        return {}
    state, message = locked
    if await social_service.has_open_report(session, ReportTargetType.MESSAGE, message_id):
        return {}
    if message.seq <= _purge_bound(state):
        await session.execute(
            sa.delete(DirectMessage)
            .where(DirectMessage.id == message_id)
            .execution_options(synchronize_session=False)
        )
        if message.media_id is not None:
            await media_service.discard_media(session, [message.media_id])
        return {}
    if message.deleted and not message.wiped:
        await _remove_content(session, message)
    return {}


# --- Read markers, clear, mute and archive --------------------------------------------------


# Moves a participant's read marker and stores the recomputed unread count.
_MOVE_READ_MARKER: Final = (
    sa.update(DmParticipant)
    .where(
        DmParticipant.conversation_id == sa.bindparam("unread_conversation_id"),
        DmParticipant.user_id == sa.bindparam("unread_user_id"),
    )
    .values(
        last_read_seq=sa.bindparam("read_target"),
        last_read_at=sa.bindparam("read_at"),
        unread_count=_UNREAD_AFTER,
    )
    .returning(DmParticipant.unread_count)
    .execution_options(synchronize_session=False)
)


async def mark_read(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    up_to_seq: int,
    now: datetime,
    messages_settings: MessagesSettings | None = None,
) -> tuple[ParticipantState, dict[uuid.UUID, int]]:
    """Move the user's read marker to ``min(up_to_seq, last_seq)`` (never backwards).

    A marker that would not move writes nothing. Otherwise: ``last_read_seq``,
    ``last_read_at`` and the recomputed ``unread_count`` are stored, a
    ``read`` entry is written for the user and (unless the two are
    block-related or the counterpart is not active) for the counterpart, and
    the user's ``message_received`` notifications of the conversation are
    marked read in the same transaction.
    """
    state = await lock_conversation(session, conversation_id, user_id)
    target = min(up_to_seq, state.last_seq)
    if target <= state.viewer.last_read_seq:
        return state.viewer, {}
    # The marker and the recomputed unread count in one UPDATE (the row is locked by L2).
    unread = await session.scalar(
        _MOVE_READ_MARKER,
        {
            "read_target": target,
            "read_at": now,
            **_unread_params(
                conversation_id, user_id, through_seq=max(target, state.viewer.cleared_through_seq)
            ),
        },
    )
    moved = dataclasses.replace(
        state.viewer, last_read_seq=target, last_read_at=now, unread_count=int(unread or 0)
    )
    drafts = [SyncDraft(user_id, SyncEventKind.READ, conversation_id)]
    counterpart = state.counterpart
    if (
        counterpart is not None
        and await auth_service.is_active_user(session, counterpart.user_id)
        and not await social_service.is_blocked_between(session, user_id, counterpart.user_id)
    ):
        drafts.append(SyncDraft(counterpart.user_id, SyncEventKind.READ, conversation_id))
    notices = await _append(session, drafts, now=now, messages_settings=messages_settings)
    await notifications_service.mark_message_notifications_read(
        session, user_id, conversation_id, now=now
    )
    return moved, notices


async def _purge_cleared_messages(
    session: AsyncSession, conversation_id: uuid.UUID, *, through_seq: int
) -> None:
    """Delete the messages both participants cleared, except reported ones (their photos
    are discarded)."""
    if through_seq <= 0:
        return
    rows = (
        await session.execute(
            sa.select(DirectMessage.id, DirectMessage.media_id).where(
                DirectMessage.conversation_id == conversation_id,
                DirectMessage.seq <= through_seq,
            )
        )
    ).all()
    if not rows:
        return
    reported = await social_service.open_report_target_ids(
        session, ReportTargetType.MESSAGE, {row.id for row in rows}
    )
    victims = [row for row in rows if row.id not in reported]
    if not victims:
        return
    await session.execute(
        sa.delete(DirectMessage)
        .where(uuid_in(DirectMessage.id, {row.id for row in victims}))
        .execution_options(synchronize_session=False)
    )
    media_ids = {row.media_id for row in victims if row.media_id is not None}
    if media_ids:
        await media_service.discard_media(session, media_ids)


async def clear_conversation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    now: datetime,
    messages_settings: MessagesSettings | None = None,
) -> dict[uuid.UUID, int]:
    """Clear the conversation for the user (the other side keeps its history).

    Hides every current message for the user, resets the unread count and
    ``accepted_at`` (the user's ``messages_from`` applies again), removes the
    conversation from the user's inbox until a new message arrives and
    un-archives it. Messages both participants have cleared are deleted,
    except reported ones. A ``conversation`` entry is written for the user.
    Idempotent: an already cleared conversation writes nothing.
    """
    state = await lock_conversation(session, conversation_id, user_id)
    viewer = state.viewer
    if (
        viewer.cleared_through_seq == state.last_seq
        and viewer.accepted_at is None
        and viewer.last_message_at is None
        and viewer.unread_count == 0
        and not viewer.is_archived
    ):
        return {}
    await session.execute(
        sa.update(DmParticipant)
        .where(DmParticipant.conversation_id == conversation_id, DmParticipant.user_id == user_id)
        .values(
            cleared_through_seq=state.last_seq,
            last_read_seq=sa.func.greatest(DmParticipant.last_read_seq, state.last_seq),
            unread_count=0,
            accepted_at=None,
            last_message_at=None,
            is_archived=False,
        )
        .execution_options(synchronize_session=False)
    )
    cleared = dataclasses.replace(
        state, viewer=dataclasses.replace(viewer, cleared_through_seq=state.last_seq)
    )
    await _purge_cleared_messages(session, conversation_id, through_seq=_purge_bound(cleared))
    return await _append(
        session,
        [SyncDraft(user_id, SyncEventKind.CONVERSATION, conversation_id)],
        now=now,
        messages_settings=messages_settings,
    )


async def update_conversation(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    is_muted: bool | None,
    is_archived: bool | None,
    now: datetime | None = None,
    messages_settings: MessagesSettings | None = None,
) -> tuple[ConversationState, dict[uuid.UUID, int]]:
    """Mute/unmute and/or archive/unarchive the conversation for the user.

    422 ``empty_update`` when neither is given; values equal to the stored
    ones write nothing; otherwise a ``conversation`` entry for the user.
    """
    if is_muted is None and is_archived is None:
        raise EmptyUpdateError
    state = await lock_conversation(session, conversation_id, user_id)
    muted = state.viewer.is_muted if is_muted is None else is_muted
    archived = state.viewer.is_archived if is_archived is None else is_archived
    changes: dict[str, bool] = {}
    if muted != state.viewer.is_muted:
        changes["is_muted"] = muted
    if archived != state.viewer.is_archived:
        changes["is_archived"] = archived
    if not changes:
        return state, {}
    await session.execute(
        sa.update(DmParticipant)
        .where(DmParticipant.conversation_id == conversation_id, DmParticipant.user_id == user_id)
        .values(**changes)
        .execution_options(synchronize_session=False)
    )
    updated = dataclasses.replace(
        state,
        viewer=dataclasses.replace(state.viewer, is_muted=muted, is_archived=archived),
    )
    notices = await _append(
        session,
        [SyncDraft(user_id, SyncEventKind.CONVERSATION, conversation_id)],
        now=now or datetime.now(UTC),
        messages_settings=messages_settings,
    )
    return updated, notices


# --- Reads ----------------------------------------------------------------------------------


# The pages of the inbox and of a history, built once (first page and keyset variants).
_INBOX_PAGE: Final = (
    sa.select(DmParticipant.conversation_id, DmParticipant.last_message_at)
    .where(
        DmParticipant.user_id == sa.bindparam("inbox_user_id"),
        DmParticipant.is_archived == sa.bindparam("archived"),
        DmParticipant.last_message_at.is_not(None),
    )
    .order_by(DmParticipant.last_message_at.desc(), DmParticipant.conversation_id.desc())
    .limit(sa.bindparam("limit", type_=sa.Integer))
)
_INBOX_NEXT_PAGE: Final = _INBOX_PAGE.where(
    sa.tuple_(DmParticipant.last_message_at, DmParticipant.conversation_id)
    < sa.tuple_(
        sa.bindparam("after_at", type_=DmParticipant.last_message_at.type),
        sa.bindparam("after_id", type_=DmParticipant.conversation_id.type),
    )
)
_HISTORY_PAGE: Final = (
    sa.select(*_MESSAGE_COLUMNS)
    .where(
        DirectMessage.conversation_id == sa.bindparam("history_conversation_id"),
        DirectMessage.seq > sa.bindparam("cleared_through_seq"),
    )
    .order_by(DirectMessage.seq.desc())
    .limit(sa.bindparam("limit", type_=sa.Integer))
)
_HISTORY_NEXT_PAGE: Final = _HISTORY_PAGE.where(DirectMessage.seq < sa.bindparam("before_seq"))
_UNREAD_TOTALS: Final = sa.select(
    sa.func.count().filter(DmParticipant.unread_count > 0),
    sa.func.coalesce(sa.func.sum(DmParticipant.unread_count), 0),
).where(DmParticipant.user_id == sa.bindparam("unread_user_id"), DmParticipant.is_muted.is_(False))


async def list_conversations(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    archived: bool,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[ConversationState], str | None]:
    """The user's inbox (or archive), newest activity first.

    Conversations without anything to show since the user's last clear are
    left out; keyset ``(last_message_at DESC, conversation_id DESC)`` on
    ``ix_dm_participants_inbox``, cursor scope ``messages.inbox``.
    """
    after = codec.decode_optional(cursor, scope=INBOX_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    params: dict[str, Any] = {"inbox_user_id": user_id, "archived": archived, "limit": limit + 1}
    if after is None:
        rows = (await session.execute(_INBOX_PAGE, params)).all()
    else:
        after_at, after_id = after
        params |= {"after_at": after_at, "after_id": after_id}
        rows = (await session.execute(_INBOX_NEXT_PAGE, params)).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=INBOX_CURSOR_SCOPE,
        key=lambda row: (row.last_message_at, row.conversation_id),
    )
    states = await conversation_states(session, user_id, {row.conversation_id for row in page})
    return [states[row.conversation_id] for row in page if row.conversation_id in states], (
        next_cursor
    )


async def list_messages(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[MessageRow], str | None]:
    """History, newest first by ``seq``, without what the user cleared.

    404 ``conversation_not_found`` for a non-participant; a cursor of another
    conversation is 422 ``invalid_cursor`` (scope ``messages.history``).
    """
    state = await conversation_for_member(session, conversation_id, user_id)
    after = codec.decode_optional(cursor, scope=HISTORY_CURSOR_SCOPE, types=(uuid.UUID, int))
    params: dict[str, Any] = {
        "history_conversation_id": conversation_id,
        "cleared_through_seq": state.viewer.cleared_through_seq,
        "limit": limit + 1,
    }
    if after is None:
        rows = (await session.execute(_HISTORY_PAGE, params)).all()
    else:
        cursor_conversation, before_seq = after
        if cursor_conversation != conversation_id:
            raise InvalidCursorError
        rows = (
            await session.execute(_HISTORY_NEXT_PAGE, params | {"before_seq": before_seq})
        ).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=HISTORY_CURSOR_SCOPE,
        key=lambda row: (conversation_id, row.seq),
    )
    return [_message(row) for row in page], next_cursor


async def get_message(
    session: AsyncSession, *, user_id: uuid.UUID, conversation_id: uuid.UUID, message_id: uuid.UUID
) -> MessageRow:
    """One message of the conversation as the user may see it.

    404 ``conversation_not_found`` for a non-participant, ``message_not_found``
    for a message of another conversation or one the user cleared.
    """
    state = await conversation_for_member(session, conversation_id, user_id)
    message = (await message_rows(session, [message_id])).get(message_id)
    if (
        message is None
        or message.conversation_id != conversation_id
        or message.seq <= state.viewer.cleared_through_seq
    ):
        raise MessageNotFoundError
    return message


async def unread_totals(session: AsyncSession, user_id: uuid.UUID) -> UnreadTotals:
    """Unread conversations and messages over the user's rows that are not muted."""
    row = (await session.execute(_UNREAD_TOTALS, {"unread_user_id": user_id})).one()
    return UnreadTotals(conversations=int(row[0]), messages=int(row[1]))


async def current_sync_seq(session: AsyncSession, user_id: uuid.UUID) -> int:
    """The last sequence written to the user's sync log (0 without entries)."""
    return (await sync_state(session, user_id)).last_seq


# --- Notifications and reports --------------------------------------------------------------


async def notification_target(
    session: AsyncSession, *, message_id: uuid.UUID, recipient_id: uuid.UUID
) -> bool:
    """Whether ``recipient_id`` should still be notified about ``message_id``.

    True when the message exists and is not deleted, the recipient's
    participant row exists and is not muted, and the message lies after the
    recipient's cleared and read points (``seq > cleared_through_seq`` and
    ``seq > last_read_seq``). Takes ``FOR SHARE`` on the participant row
    (the only lock the notifications consumer takes in the messaging tables).
    """
    row = (
        await session.execute(
            sa.select(
                DirectMessage.seq,
                DirectMessage.deleted_at,
                DmParticipant.is_muted,
                DmParticipant.cleared_through_seq,
                DmParticipant.last_read_seq,
            )
            .join(
                DmParticipant,
                sa.and_(
                    DmParticipant.conversation_id == DirectMessage.conversation_id,
                    DmParticipant.user_id == recipient_id,
                ),
            )
            .where(DirectMessage.id == message_id)
            .with_for_update(read=True, of=DmParticipant)
        )
    ).one_or_none()
    if row is None or row.deleted_at is not None or row.is_muted:
        return False
    return bool(row.seq > row.cleared_through_seq and row.seq > row.last_read_seq)


async def report_target(
    session: AsyncSession, *, reporter_id: uuid.UUID, message_id: uuid.UUID
) -> uuid.UUID | None:
    """The sender of a message ``reporter_id`` may report, else ``None``.

    The reporter takes part in the conversation, is not the sender, the
    message is not deleted and lies after the reporter's cleared point.
    Blocks do not matter (reporting stays possible both ways).
    """
    row = (
        await session.execute(
            sa.select(DirectMessage.sender_id, DirectMessage.seq, DirectMessage.deleted_at)
            .add_columns(DmParticipant.cleared_through_seq)
            .join(
                DmParticipant,
                sa.and_(
                    DmParticipant.conversation_id == DirectMessage.conversation_id,
                    DmParticipant.user_id == reporter_id,
                ),
            )
            .where(DirectMessage.id == message_id)
        )
    ).one_or_none()
    if (
        row is None
        or row.sender_id == reporter_id
        or row.deleted_at is not None
        or row.seq <= row.cleared_through_seq
    ):
        return None
    sender: uuid.UUID = row.sender_id
    return sender


async def moderation_preview(session: AsyncSession, message_id: uuid.UUID) -> MessagePreview | None:
    """The one reported message (never the rest of the conversation); ``None`` if gone."""
    message = (await message_rows(session, [message_id])).get(message_id)
    if message is None:
        return None
    return MessagePreview(
        message_id=message.id,
        conversation_id=message.conversation_id,
        sender_id=message.sender_id,
        kind=message.kind,
        body=message.body,
        media_id=message.media_id,
        observation_id=message.observation_id,
        created_at=message.created_at,
        deleted=message.deleted,
    )


# --- Account erasure ------------------------------------------------------------------------


def _has_content() -> sa.ColumnElement[bool]:
    return sa.or_(
        DirectMessage.deleted_at.is_(None),
        DirectMessage.body.is_not(None),
        DirectMessage.media_id.is_not(None),
        DirectMessage.observation_id.is_not(None),
    )


async def _erase_sync_log(session: AsyncSession, user_id: uuid.UUID, *, limit: int) -> int:
    batch = (
        sa.select(DmSyncEvent.seq)
        .where(DmSyncEvent.user_id == user_id)
        .order_by(DmSyncEvent.seq)
        .limit(limit)
        .scalar_subquery()
    )
    deleted = len(
        (
            await session.execute(
                sa.delete(DmSyncEvent)
                .where(DmSyncEvent.user_id == user_id, DmSyncEvent.seq.in_(batch))
                .returning(DmSyncEvent.seq)
                .execution_options(synchronize_session=False)
            )
        ).all()
    )
    if deleted >= limit:
        return deleted
    states = len(
        (
            await session.execute(
                sa.delete(DmSyncState)
                .where(DmSyncState.user_id == user_id)
                .returning(DmSyncState.user_id)
                .execution_options(synchronize_session=False)
            )
        ).all()
    )
    return deleted + states


async def erase_user_messages(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    now: datetime,
    limit: int,
    messages_settings: MessagesSettings | None = None,
) -> MessagesErasure:
    """One step of the account erasure of ``user_id`` (step E2; idempotent).

    Works on the user's remaining conversation with the lowest id only (one
    conversation per call and transaction): L1, L2, then at most ``limit`` of
    the user's messages that still have content are wiped (body, photo and
    card removed, ``deleted_at`` set, photos discarded), the counterpart's
    unread count is recomputed and a ``message`` entry per wiped message it
    can see is written to its log. The call that leaves no message of the
    user with content deletes the user's participant row and writes one
    ``conversation`` entry for the counterpart (or, when the counterpart was
    erased before, deletes the conversation). When no conversation is left,
    the user's sync log is deleted (``limit`` entries per call, then the
    state row). ``processed`` is 0 once nothing is left. KVKK erasure wins
    over evidence: open reports do not keep content.
    """
    conversation_id: uuid.UUID | None = await session.scalar(
        sa.select(DmParticipant.conversation_id)
        .where(DmParticipant.user_id == user_id)
        .order_by(DmParticipant.conversation_id)
        .limit(1)
    )
    if conversation_id is None:
        return MessagesErasure(
            processed=await _erase_sync_log(session, user_id, limit=limit), notices={}
        )
    state = await lock_conversation(session, conversation_id, user_id)
    victims = [
        _message(row)
        for row in await session.execute(
            sa.select(*_MESSAGE_COLUMNS)
            .where(
                DirectMessage.conversation_id == conversation_id,
                DirectMessage.sender_id == user_id,
                _has_content(),
            )
            .order_by(DirectMessage.seq)
            .limit(limit + 1)
            .with_for_update()
        )
    ]
    remaining = len(victims) > limit
    victims = victims[:limit]
    if victims:
        await session.execute(
            sa.update(DirectMessage)
            .where(uuid_in(DirectMessage.id, {message.id for message in victims}))
            .values(
                body=None,
                media_id=None,
                observation_id=None,
                deleted_at=sa.func.coalesce(DirectMessage.deleted_at, now),
            )
            .execution_options(synchronize_session=False)
        )
        media_ids = {message.media_id for message in victims if message.media_id is not None}
        if media_ids:
            await media_service.discard_media(session, media_ids)
    drafts: list[SyncDraft] = []
    counterpart = state.counterpart
    if counterpart is not None:
        await _recount_unread(session, conversation_id, counterpart)
        drafts.extend(
            SyncDraft(counterpart.user_id, SyncEventKind.MESSAGE, conversation_id, message.id)
            for message in victims
            if message.seq > counterpart.cleared_through_seq
        )
    processed = len(victims)
    if not remaining:
        await session.execute(
            sa.delete(DmParticipant)
            .where(
                DmParticipant.conversation_id == conversation_id,
                DmParticipant.user_id == user_id,
            )
            .execution_options(synchronize_session=False)
        )
        processed += 1
        if counterpart is not None:
            drafts.append(
                SyncDraft(counterpart.user_id, SyncEventKind.CONVERSATION, conversation_id)
            )
        else:
            # Both sides are erased: the conversation (wiped messages only) goes too.
            await session.execute(
                sa.delete(DmConversation)
                .where(DmConversation.id == conversation_id)
                .execution_options(synchronize_session=False)
            )
    notices = await _append(session, drafts, now=now, messages_settings=messages_settings)
    return MessagesErasure(processed=processed, notices=notices)
