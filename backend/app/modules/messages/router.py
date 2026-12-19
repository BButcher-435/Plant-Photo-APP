"""Direct messages API (prefix ``/messages``, tags ``messages``; mounted by ``app.api.router``).

Routes (every one needs authentication; responses carry ``Cache-Control:
private, no-store``):

* ``POST /messages/conversations`` - open (201) or return (200) the
  conversation with a user; limiters ``dm-open-attempt`` (every call) and
  ``dm-open`` (creations only).
* ``GET /messages/conversations`` - the inbox (``archived`` filter), newest
  activity first, with a ``sync_cursor`` read before the page.
* ``GET|PATCH|DELETE /messages/conversations/{conversation_id}`` - one
  conversation; mute/archive; clear for me (204).
* ``GET|POST /messages/conversations/{conversation_id}/messages`` - history
  (newest first by ``seq``) and sending (201, 200 for a replay of the same
  ``client_message_id``); limiters ``dm-send`` and ``dm-send-daily``.
* ``GET|DELETE /messages/conversations/{conversation_id}/messages/{message_id}``
  - one message with fresh photo URLs; unsend (204).
* ``POST /messages/conversations/{conversation_id}/read`` - move the read marker.
* ``GET /messages/unread-count``; ``GET /messages/sync`` (polling, limiter
  ``dm-sync``).
* WebSocket ``/messages/ws`` (delivery only; first frame ``hello``; see
  :mod:`app.modules.messages.ws`).

State changes (read, mute/archive, clear, unsend) share the limiter
``dm-state``. Sending checks membership, the send rule, the observation and
the photo's reuse BEFORE any image work; a photo is confirmed, processed into
the private bucket without EXIF or embedding and moderated before the
message is stored; its original is purged after the commit. After every
commit the router announces the use case's sync notices to the other API
processes (:func:`app.modules.messages.realtime.announce`).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Final

import structlog
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Query,
    Request,
    Response,
    WebSocket,
    status,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db, get_db_session, get_read_db_session, violated_constraint
from app.core.enums import ContentVisibility
from app.core.errors import ContentRejectedError
from app.core.limits import enforce_user_limit, enforce_user_limits
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    ModerationUnavailableError,
    ModerationVerdict,
    TextSubject,
    get_moderation_pipeline,
    require_allowed_image,
)
from app.core.no_store import NoStoreRoute
from app.core.pagination import MAX_CURSOR_LENGTH, CursorCodecDep, CursorPage
from app.events.publisher import schedule_relay
from app.modules.auth.dependencies import CurrentPrincipal
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.media.processing import ImageRejected, image_subject, process_media
from app.modules.messages import realtime, service
from app.modules.messages.enums import MessageKind
from app.modules.messages.rendering import Renderer, render_sync_events
from app.modules.messages.schemas import (
    ConversationOut,
    ConversationPage,
    MessageOut,
    OpenConversationRequest,
    ReadRequest,
    ReadStateOut,
    SendMessageRequest,
    SyncPage,
    UnreadTotalsOut,
    UpdateConversationRequest,
)
from app.modules.messages.sync import decode_sync_cursor, encode_sync_cursor
from app.modules.messages.ws import serve_websocket
from app.modules.observations.service import ObservationNotFoundError

logger = structlog.get_logger(__name__)

NO_STORE: Final = "private, no-store"

OPEN_ATTEMPT_LIMITER: Final = "dm-open-attempt"
OPEN_LIMITER: Final = "dm-open"
SEND_LIMITER: Final = "dm-send"
DAILY_SEND_LIMITER: Final = "dm-send-daily"
STATE_LIMITER: Final = "dm-state"
SYNC_LIMITER: Final = "dm-sync"

INBOX_PAGE_DEFAULT: Final = 20
INBOX_PAGE_MAX: Final = 50
HISTORY_PAGE_DEFAULT: Final = 30
HISTORY_PAGE_MAX: Final = 100
SYNC_PAGE_DEFAULT: Final = 100
SYNC_PAGE_MAX: Final = 100

_MEDIA_CONSTRAINT: Final = "uq_direct_messages_media_id"
_CLIENT_ID_CONSTRAINT: Final = "uq_direct_messages_sender_id_client_message_id"


class _NoStoreRoute(NoStoreRoute):
    """Adds ``Cache-Control: private, no-store`` to every answer of the route (contract
    8.1): the problem documents of :class:`AppError` and of request validation included."""

    cache_control = NO_STORE


router = APIRouter(prefix="/messages", tags=["messages"], route_class=_NoStoreRoute)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
# Read-only routes: autocommit, each statement its own READ COMMITTED snapshot as it would
# be inside one transaction, without the BEGIN and ROLLBACK round trips.
ReadSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]
PipelineDep = Annotated[ContentModerationPipeline, Depends(get_moderation_pipeline)]
CursorQuery = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=MAX_CURSOR_LENGTH,
        description="Opaque cursor from the previous page",
    ),
]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _now() -> datetime:
    return datetime.now(UTC)


# --- Conversations --------------------------------------------------------------------------


@router.post(
    "/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": ConversationOut, "description": "The existing conversation"}},
)
async def open_conversation(
    body: OpenConversationRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
    response: Response,
) -> ConversationOut:
    """Open the conversation with a user (201), or return the existing one (200).

    Opening is consent to receive messages from that user in this conversation.
    """
    settings = _settings(request)
    policy = settings.messages
    await enforce_user_limit(OPEN_ATTEMPT_LIMITER, policy.open_attempt_limit, principal.user_id)

    async def admit_creation() -> None:
        await enforce_user_limit(OPEN_LIMITER, policy.new_conversation_limit, principal.user_id)

    now = _now()
    opened = await service.open_conversation(
        session,
        user_id=principal.user_id,
        other_id=body.user_id,
        now=now,
        admit_creation=admit_creation,
        messages_settings=policy,
    )
    await session.commit()
    await realtime.announce(opened.notices)
    renderer = Renderer.for_user(session, principal.user_id, now=now)
    rendered = await renderer.conversation(opened.conversation)
    response.status_code = status.HTTP_201_CREATED if opened.created else status.HTTP_200_OK
    return rendered


@router.get("/conversations", response_model=ConversationPage)
async def list_conversations(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    codec: CursorCodecDep,
    *,
    archived: Annotated[bool, Query(description="The archive instead of the inbox")] = False,
    cursor: CursorQuery = None,
    limit: Annotated[int, Query(ge=1, le=INBOX_PAGE_MAX)] = INBOX_PAGE_DEFAULT,
) -> ConversationPage:
    """The caller's conversations, newest activity first (cleared ones until a new message)."""
    sync_seq = await service.current_sync_seq(session, principal.user_id)
    states, next_cursor = await service.list_conversations(
        session,
        user_id=principal.user_id,
        archived=archived,
        limit=limit,
        codec=codec,
        cursor=cursor,
    )
    renderer = Renderer.for_user(session, principal.user_id, now=_now())
    return ConversationPage(
        items=await renderer.conversations(states),
        next_cursor=next_cursor,
        sync_cursor=encode_sync_cursor(codec, principal.user_id, sync_seq),
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: uuid.UUID, principal: CurrentPrincipal, session: ReadSessionDep
) -> ConversationOut:
    """One of the caller's conversations; 404 ``conversation_not_found`` otherwise."""
    state = await service.conversation_for_member(session, conversation_id, principal.user_id)
    renderer = Renderer.for_user(session, principal.user_id, now=_now())
    return await renderer.conversation(state)


@router.patch("/conversations/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    conversation_id: uuid.UUID,
    body: UpdateConversationRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
) -> ConversationOut:
    """Mute/unmute and/or archive/unarchive the conversation for the caller."""
    policy = _settings(request).messages
    await enforce_user_limit(STATE_LIMITER, policy.state_limit, principal.user_id)
    now = _now()
    state, notices = await service.update_conversation(
        session,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        is_muted=body.is_muted,
        is_archived=body.is_archived,
        now=now,
        messages_settings=policy,
    )
    await session.commit()
    await realtime.announce(notices)
    renderer = Renderer.for_user(session, principal.user_id, now=now)
    return await renderer.conversation(state)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def clear_conversation(
    conversation_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, request: Request
) -> Response:
    """Clear the conversation for the caller (the counterpart keeps its history)."""
    policy = _settings(request).messages
    await enforce_user_limit(STATE_LIMITER, policy.state_limit, principal.user_id)
    notices = await service.clear_conversation(
        session,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        now=_now(),
        messages_settings=policy,
    )
    await session.commit()
    await realtime.announce(notices)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Messages -------------------------------------------------------------------------------


@router.get("/conversations/{conversation_id}/messages", response_model=CursorPage[MessageOut])
async def list_messages(
    conversation_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    *,
    codec: CursorCodecDep,
    cursor: CursorQuery = None,
    limit: Annotated[int, Query(ge=1, le=HISTORY_PAGE_MAX)] = HISTORY_PAGE_DEFAULT,
) -> CursorPage[MessageOut]:
    """History, newest first, without what the caller cleared."""
    rows, next_cursor = await service.list_messages(
        session,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        limit=limit,
        codec=codec,
        cursor=cursor,
    )
    renderer = Renderer.for_user(session, principal.user_id, now=_now())
    return CursorPage[MessageOut](items=await renderer.messages(rows), next_cursor=next_cursor)


def _draft(body: SendMessageRequest, settings: Settings) -> service.MessageDraft:
    """The validated combination of the request (422 ``invalid_message`` otherwise)."""
    text = body.body
    if text is not None and len(text) > settings.messages.body_max_chars:
        raise service.InvalidMessageError
    valid = {
        MessageKind.TEXT: text is not None
        and body.media_id is None
        and body.observation_id is None,
        MessageKind.IMAGE: body.media_id is not None and body.observation_id is None,
        MessageKind.OBSERVATION_CARD: body.observation_id is not None and body.media_id is None,
    }[body.kind]
    if not valid:
        raise service.InvalidMessageError
    return service.MessageDraft(
        client_message_id=body.client_message_id,
        kind=body.kind,
        body=text,
        media_id=body.media_id,
        observation_id=body.observation_id,
    )


async def _discard_unattached(media_id: uuid.UUID | None) -> None:
    """Discard a request's photo unless something references it (best effort, own transaction)."""
    if media_id is None:
        return
    try:
        async with db.session() as session:
            await media_service.discard_unattached_media(session, [media_id])
            await session.commit()
    except Exception as exc:
        logger.warning("dm_media_discard_failed", error_type=type(exc).__name__)


async def _purge_original(media_id: uuid.UUID) -> None:
    """Delete the original of a sent photo (best effort; the media GC is the fallback)."""
    try:
        await media_service.purge_original(db.sessionmaker, media_id)
    except Exception as exc:
        logger.warning("dm_media_purge_original_failed", error_type=type(exc).__name__)


async def _prepare_image(
    session: AsyncSession,
    *,
    media_id: uuid.UUID,
    sender_id: uuid.UUID,
    settings: Settings,
    pipeline: ContentModerationPipeline,
) -> None:
    """Confirm, process (private, no EXIF, no embedding) and moderate the photo."""
    await media_service.confirm_upload(
        session, media_id=media_id, owner_id=sender_id, purpose=MediaPurpose.MESSAGE
    )
    try:
        processed = await process_media(
            session,
            media_id,
            visibility=ContentVisibility.PRIVATE,
            settings=settings,
            store_exif=False,
            store_embedding=False,
        )
        await session.commit()
    except ImageRejected:
        await session.rollback()
        await _discard_unattached(media_id)
        raise service.InvalidImageError from None
    subject = image_subject(processed, surface=ContentSurface.MESSAGE, author_id=sender_id)
    try:
        await require_allowed_image(pipeline, subject)
    except ContentRejectedError:
        await _discard_unattached(media_id)
        raise


async def _moderate_text(
    pipeline: ContentModerationPipeline, *, text: str, sender_id: uuid.UUID
) -> None:
    """Text moderation of a message: REJECT is 422; an unreachable rule fails open."""
    try:
        decision = await pipeline.moderate_text(
            TextSubject(surface=ContentSurface.MESSAGE, author_id=sender_id, text=text)
        )
    except ModerationUnavailableError as exc:
        logger.warning("dm_text_moderation_unavailable", error_type=type(exc).__name__)
        return
    primary = decision.primary
    if decision.verdict is ModerationVerdict.REJECT and primary is not None:
        raise ContentRejectedError(rule=primary.rule, finding_code=primary.code)


async def _precheck_photo(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    sender_id: uuid.UUID,
    media_id: uuid.UUID,
) -> None:
    """Membership, the send rule and the photo's reuse, read only and before the image
    work (no lock is taken), so a refused photo is never processed.

    A text or a card has no such work: the locked checks of the send (section 8.5
    steps 1-4) are its only ones.
    """
    state = await service.conversation_for_member(session, conversation_id, sender_id)
    if not await service.messaging_gate(session, sender_id=sender_id, conversation=state):
        raise service.MessagingNotAllowedError
    if await service.media_in_use(session, media_id):
        raise service.MediaAlreadyUsedError


async def _replayed(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    sender_id: uuid.UUID,
    draft: service.MessageDraft,
) -> service.MessageRow | None:
    """The message already stored for the draft's ``client_message_id`` (409 when it belongs
    to another conversation)."""
    existing = await service.find_sent_message(
        session, sender_id=sender_id, client_message_id=draft.client_message_id
    )
    if existing is not None and existing.conversation_id != conversation_id:
        raise service.ClientMessageIdConflictError
    return existing


_REFUSALS: Final = (
    service.ConversationNotFoundError,
    service.MessagingNotAllowedError,
    service.ClientMessageIdConflictError,
    ObservationNotFoundError,
    media_service.MediaNotFoundError,
)


async def _render_message(
    session: AsyncSession,
    *,
    sender_id: uuid.UUID,
    row: service.MessageRow,
    now: datetime,
    response: Response,
    created: bool,
) -> MessageOut:
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    renderer = Renderer.for_user(session, sender_id, now=now)
    return await renderer.message(row)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": MessageOut, "description": "A replay of a stored message"}},
)
async def send_message(
    conversation_id: uuid.UUID,
    body: SendMessageRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    pipeline: PipelineDep,
) -> MessageOut:
    """Send a text, a photo or an observation card (idempotent by ``client_message_id``)."""
    settings = _settings(request)
    policy = settings.messages
    sender_id = principal.user_id
    await enforce_user_limits(
        [(SEND_LIMITER, policy.send_limit), (DAILY_SEND_LIMITER, policy.daily_send_limit)],
        sender_id,
    )
    draft = _draft(body, settings)
    now = _now()
    replay = await _replayed(
        session, conversation_id=conversation_id, sender_id=sender_id, draft=draft
    )
    if replay is not None:
        return await _render_message(
            session, sender_id=sender_id, row=replay, now=now, response=response, created=False
        )
    if draft.media_id is not None:
        await _precheck_photo(
            session, conversation_id=conversation_id, sender_id=sender_id, media_id=draft.media_id
        )
        # The read transaction ends before the image work (no connection is held meanwhile).
        await session.commit()
        await _prepare_image(
            session,
            media_id=draft.media_id,
            sender_id=sender_id,
            settings=settings,
            pipeline=pipeline,
        )
    if draft.body is not None:
        try:
            await _moderate_text(pipeline, text=draft.body, sender_id=sender_id)
        except ContentRejectedError:
            await _discard_unattached(draft.media_id)
            raise
    try:
        result = await service.send_message(
            session,
            sender_id=sender_id,
            conversation_id=conversation_id,
            draft=draft,
            now=now,
            messages_settings=policy,
        )
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        constraint = violated_constraint(error)
        if constraint == _CLIENT_ID_CONSTRAINT:
            try:
                replay = await _replayed(
                    session, conversation_id=conversation_id, sender_id=sender_id, draft=draft
                )
            except service.ClientMessageIdConflictError:
                await _discard_unattached(draft.media_id)
                raise
            if replay is not None:
                return await _render_message(
                    session,
                    sender_id=sender_id,
                    row=replay,
                    now=now,
                    response=response,
                    created=False,
                )
        await _discard_unattached(draft.media_id)
        if constraint == _MEDIA_CONSTRAINT:
            raise service.MediaAlreadyUsedError from None
        raise
    except _REFUSALS:
        await session.rollback()
        await _discard_unattached(draft.media_id)
        raise
    await realtime.announce(result.notices)
    if result.event_recorded:
        schedule_relay(background_tasks, settings)
    if result.created and draft.media_id is not None:
        await _purge_original(draft.media_id)
    return await _render_message(
        session,
        sender_id=sender_id,
        row=result.message,
        now=now,
        response=response,
        created=result.created,
    )


@router.get("/conversations/{conversation_id}/messages/{message_id}", response_model=MessageOut)
async def get_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: ReadSessionDep,
) -> MessageOut:
    """One message with fresh photo URLs; 404 ``message_not_found`` otherwise."""
    row = await service.get_message(
        session, user_id=principal.user_id, conversation_id=conversation_id, message_id=message_id
    )
    renderer = Renderer.for_user(session, principal.user_id, now=_now())
    return await renderer.message(row)


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
) -> Response:
    """Unsend one of the caller's messages, for everyone (idempotent)."""
    policy = _settings(request).messages
    await enforce_user_limit(STATE_LIMITER, policy.state_limit, principal.user_id)
    notices = await service.delete_message(
        session,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        now=_now(),
        messages_settings=policy,
    )
    await session.commit()
    await realtime.announce(notices)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/conversations/{conversation_id}/read", response_model=ReadStateOut)
async def mark_read(
    conversation_id: uuid.UUID,
    body: ReadRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    request: Request,
) -> ReadStateOut:
    """Read the conversation up to ``up_to_seq`` (clamped; never backwards)."""
    policy = _settings(request).messages
    await enforce_user_limit(STATE_LIMITER, policy.state_limit, principal.user_id)
    participant, notices = await service.mark_read(
        session,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        up_to_seq=body.up_to_seq,
        now=_now(),
        messages_settings=policy,
    )
    await session.commit()
    await realtime.announce(notices)
    return ReadStateOut(
        last_read_seq=participant.last_read_seq, unread_count=participant.unread_count
    )


# --- Totals and sync ------------------------------------------------------------------------


@router.get("/unread-count", response_model=UnreadTotalsOut)
async def unread_count(principal: CurrentPrincipal, session: ReadSessionDep) -> UnreadTotalsOut:
    """Unread conversations and messages (muted conversations are not counted)."""
    totals = await service.unread_totals(session, principal.user_id)
    return UnreadTotalsOut(conversations=totals.conversations, messages=totals.messages)


@router.get("/sync", response_model=SyncPage)
async def sync(
    principal: CurrentPrincipal,
    session: ReadSessionDep,
    codec: CursorCodecDep,
    *,
    request: Request,
    cursor: CursorQuery = None,
    limit: Annotated[int, Query(ge=1, le=SYNC_PAGE_MAX)] = SYNC_PAGE_DEFAULT,
) -> SyncPage:
    """Changes after ``cursor`` (polling fallback of the WebSocket).

    Without a cursor: no items and the current cursor (bootstrap). 410
    ``sync_cursor_expired`` when the cursor is older than the retained log.
    """
    policy = _settings(request).messages
    await enforce_user_limit(SYNC_LIMITER, policy.sync_limit, principal.user_id)
    user_id = principal.user_id
    if cursor is None:
        current = await service.current_sync_seq(session, user_id)
        return SyncPage(
            items=[], cursor=encode_sync_cursor(codec, user_id, current), has_more=False
        )
    after = decode_sync_cursor(codec, cursor, user_id=user_id)
    batch = await service.read_sync_events(session, user_id=user_id, after_seq=after, limit=limit)
    items = await render_sync_events(session, user_id=user_id, events=batch.events, now=_now())
    return SyncPage(
        items=items,
        cursor=encode_sync_cursor(codec, user_id, batch.cursor_seq),
        has_more=batch.has_more,
    )


@router.websocket("/ws")
async def websocket(websocket: WebSocket) -> None:
    """Delivery-only WebSocket (first frame ``hello``)."""
    await serve_websocket(websocket)
