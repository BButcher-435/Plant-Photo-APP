"""Per-viewer rendering of messages, conversations and sync items.

REST, polling and the WebSocket share this renderer, so every channel shows
the same thing. Everything that depends on another user's state is decided
now, for this viewer, at every render (nothing is copied into the messaging
tables):

* messages carry ``is_mine``, never the sender id; ``client_message_id`` only
  for the sender; deleted messages render without body and attachment;
* photos are ``ready`` with presigned URLs (and their expiry) while the media
  is processed and not discarded, else ``unavailable``;
* observation cards are ``ready`` only while
  ``observations.cards_visible_to`` grants the viewer the observation, with
  its public location only; ``observer`` is the public user object only for
  observers in ``social.viewable_authors`` (decision D65), else ``null``.
  Deletion, privacy changes, revocation, blocks and freezes therefore take
  effect everywhere (decision D38);
* ``counterpart`` is ``auth.public_user_out`` (``null`` for a non-active,
  anonymised or block-related counterpart, and then no read receipt);
  ``can_send`` is the send rule over batched facts.

A page costs a fixed number of queries whatever its size. Sync batches
coalesce several entries about one entity into one item placed at the last
occurrence and skip entities that are gone or hidden from the viewer (a
purged message, one before the viewer's cleared point).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import object_storage
from app.core.viewer import ViewerRelations
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import PublicUserOut, public_user_out
from app.modules.media import service as media_service
from app.modules.media.enums import MediaPurpose
from app.modules.messages import service
from app.modules.messages.enums import MessageKind, SyncEventKind
from app.modules.messages.policy import SendFacts, may_send
from app.modules.messages.schemas import (
    ConversationOut,
    MessageAttachmentOut,
    MessageImageOut,
    MessageObservationOut,
    MessageOut,
    SyncConversationItemOut,
    SyncEventOut,
    SyncMessageItemOut,
    SyncReadItemOut,
)
from app.modules.observations import service as observations_service
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

__all__ = ["Renderer", "coalesce_sync_events", "render_sync_events", "sync_entity"]

_UNAVAILABLE = MessageAttachmentOut(status="unavailable", image=None, observation=None)


def _species_out(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
    if brief is None:
        return None
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


def _location_out(location: observations_service.PublicLocation) -> ObservationLocationOut:
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ObservationLocationOut(
        visibility=location.visibility,
        latitude=location.latitude,
        longitude=location.longitude,
        public_altitude_m=location.public_altitude_m,
        cell=cell,
    )


def sync_entity(event: service.SyncEventRow) -> tuple[SyncEventKind, uuid.UUID]:
    """What a sync entry is about: a message (by id), or a conversation's read marker or
    state (by conversation id)."""
    if event.kind is SyncEventKind.MESSAGE and event.message_id is not None:
        return event.kind, event.message_id
    return event.kind, event.conversation_id


def coalesce_sync_events(events: Iterable[service.SyncEventRow]) -> list[service.SyncEventRow]:
    """One entry per entity, at the position of its last occurrence (pure).

    Rendering shows current state, so earlier entries about the same entity
    add nothing; the batch's cursor still moves past every scanned entry.
    """
    ordered = list(events)
    last: dict[tuple[SyncEventKind, uuid.UUID], int] = {}
    for index, event in enumerate(ordered):
        last[sync_entity(event)] = index
    return [ordered[index] for index in sorted(last.values())]


class Renderer:
    """Batched rendering for one viewer (one instance per request or sync batch).

    The viewer's follows and block relations are read once, when a render
    first needs them: a page of text messages needs none.
    """

    def __init__(
        self,
        session: AsyncSession,
        viewer_id: uuid.UUID,
        *,
        now: datetime,
        viewer: ViewerRelations | None = None,
    ) -> None:
        if viewer is not None and viewer.user_id != viewer_id:
            msg = "the viewer relations belong to another user"
            raise ValueError(msg)
        self._session = session
        self._viewer_id = viewer_id
        self._viewer = viewer
        self._now = now

    @classmethod
    def for_user(cls, session: AsyncSession, user_id: uuid.UUID, *, now: datetime) -> Renderer:
        """A renderer for ``user_id`` (their current follows and block relations, read lazily)."""
        return cls(session, user_id, now=now)

    async def relations(self) -> ViewerRelations:
        """The viewer's follows and block relations (read on first use, then kept)."""
        if self._viewer is None:
            self._viewer = await social_service.load_viewer(self._session, self._viewer_id)
        return self._viewer

    # --- Messages -------------------------------------------------------------------------

    async def _image_out(self, brief: media_service.MediaBrief | None) -> MessageAttachmentOut:
        if brief is None or brief.purpose is not MediaPurpose.MESSAGE or not brief.variants:
            return _UNAVAILABLE
        thumb = await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT)
        display = await media_service.variant_url(brief, media_service.DISPLAY_VARIANT)
        if thumb is None and display is None:
            return _UNAVAILABLE
        ttl = object_storage.settings.presign_ttl_seconds
        return MessageAttachmentOut(
            status="ready",
            image=MessageImageOut(
                thumb_url=thumb,
                display_url=display,
                width=brief.width,
                height=brief.height,
                expires_at=self._now + timedelta(seconds=ttl),
            ),
            observation=None,
        )

    async def _media_out(self, brief: media_service.MediaBrief | None) -> ObservationMediaOut:
        if brief is None:
            return ObservationMediaOut(thumb_url=None, display_url=None)
        return ObservationMediaOut(
            thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
            display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
        )

    async def messages(self, rows: Sequence[service.MessageRow]) -> list[MessageOut]:
        """Render messages (attachments decided for this viewer now)."""
        live = [row for row in rows if not row.deleted]
        image_ids = {
            row.media_id
            for row in live
            if row.kind is MessageKind.IMAGE and row.media_id is not None
        }
        observation_ids = {
            row.observation_id
            for row in live
            if row.kind is MessageKind.OBSERVATION_CARD and row.observation_id is not None
        }
        viewer = await self.relations() if observation_ids else None
        cards = (
            await observations_service.cards_visible_to(self._session, viewer, observation_ids)
            if viewer is not None
            else {}
        )
        species = await species_service.get_species_briefs(
            self._session, {card.species_id for card in cards.values() if card.species_id}
        )
        media = await media_service.get_media_briefs(
            self._session, image_ids | {card.media_id for card in cards.values()}
        )
        observers = (
            await social_service.viewable_authors(
                self._session, viewer, {card.user_id for card in cards.values()}
            )
            if viewer is not None and cards
            else {}
        )
        rendered: list[MessageOut] = []
        for row in rows:
            attachment: MessageAttachmentOut | None = None
            if not row.deleted and row.kind is MessageKind.IMAGE:
                attachment = (
                    await self._image_out(media.get(row.media_id))
                    if row.media_id is not None
                    else _UNAVAILABLE
                )
            elif not row.deleted and row.kind is MessageKind.OBSERVATION_CARD:
                card = cards.get(row.observation_id) if row.observation_id is not None else None
                attachment = (
                    MessageAttachmentOut(
                        status="ready",
                        image=None,
                        observation=MessageObservationOut(
                            id=card.observation_id,
                            species=_species_out(
                                species.get(card.species_id) if card.species_id else None
                            ),
                            category_code=card.category_code,
                            observed_at=card.observed_at,
                            verified_at=card.verified_at,
                            media=await self._media_out(media.get(card.media_id)),
                            location=_location_out(card.location),
                            observer=(
                                public_user_out(observers.get(card.user_id), viewer)
                                if viewer is not None
                                else None
                            ),
                        ),
                    )
                    if card is not None
                    else _UNAVAILABLE
                )
            mine = row.sender_id == self._viewer_id
            rendered.append(
                MessageOut(
                    id=row.id,
                    conversation_id=row.conversation_id,
                    seq=row.seq,
                    kind=row.kind,
                    is_mine=mine,
                    client_message_id=row.client_message_id if mine else None,
                    body=None if row.deleted else row.body,
                    attachment=attachment,
                    deleted=row.deleted,
                    created_at=row.created_at,
                )
            )
        return rendered

    async def message(self, row: service.MessageRow) -> MessageOut:
        return (await self.messages([row]))[0]

    # --- Conversations --------------------------------------------------------------------

    @staticmethod
    def _can_send(
        state: service.ConversationState,
        brief: auth_service.UserBrief | None,
        preferences: Mapping[uuid.UUID, settings_service.PrivacyPreferences],
        viewer: ViewerRelations,
    ) -> bool:
        counterpart = state.counterpart
        recipient_id = state.counterpart_id
        return may_send(
            SendFacts(
                recipient_present=counterpart is not None,
                recipient_active=brief is not None and brief.is_active,
                blocked_either_way=viewer.blocks(recipient_id),
                recipient_accepted=counterpart is not None and counterpart.accepted_at is not None,
                recipient_permission=preferences.get(
                    recipient_id, settings_service.DEFAULT_PRIVACY
                ).messages_from,
                sender_follows_recipient=viewer.follows(recipient_id),
            )
        )

    @staticmethod
    def _counterpart_read_seq(
        state: service.ConversationState, counterpart: PublicUserOut | None
    ) -> int | None:
        """The counterpart's read marker, shown only with a visible counterpart."""
        if counterpart is None or state.counterpart is None:
            return None
        return state.counterpart.last_read_seq

    async def conversations(
        self, states: Sequence[service.ConversationState]
    ) -> list[ConversationOut]:
        """Render conversations from the viewer's side (fixed number of queries)."""
        if not states:
            return []
        briefs = await auth_service.get_user_briefs(
            self._session, {state.counterpart_id for state in states}
        )
        return await self._conversations(states, briefs)

    async def _conversations(
        self,
        states: Sequence[service.ConversationState],
        briefs: Mapping[uuid.UUID, auth_service.UserBrief],
    ) -> list[ConversationOut]:
        if not states:
            return []
        viewer = await self.relations()
        preferences = await settings_service.privacy_preferences(
            self._session, {state.counterpart_id for state in states}
        )
        lasts = await service.last_messages(self._session, states)
        last_rows = list(lasts.values())
        rendered_lasts = {
            row.conversation_id: out
            for row, out in zip(last_rows, await self.messages(last_rows), strict=True)
        }
        rendered: list[ConversationOut] = []
        for state in states:
            brief = briefs.get(state.counterpart_id)
            counterpart = public_user_out(brief, viewer)
            rendered.append(
                ConversationOut(
                    id=state.id,
                    counterpart=counterpart,
                    can_send=self._can_send(state, brief, preferences, viewer),
                    is_muted=state.viewer.is_muted,
                    is_archived=state.viewer.is_archived,
                    unread_count=state.viewer.unread_count,
                    last_read_seq=state.viewer.last_read_seq,
                    counterpart_last_read_seq=self._counterpart_read_seq(state, counterpart),
                    cleared_through_seq=state.viewer.cleared_through_seq,
                    last_seq=state.last_seq,
                    last_message=rendered_lasts.get(state.id),
                    last_message_at=state.viewer.last_message_at,
                    created_at=state.created_at,
                )
            )
        return rendered

    async def conversation(self, state: service.ConversationState) -> ConversationOut:
        return (await self.conversations([state]))[0]

    # --- Sync items -----------------------------------------------------------------------

    async def sync_items(self, events: Iterable[service.SyncEventRow]) -> list[SyncEventOut]:
        """Render a batch of the viewer's sync entries (coalesced, current state).

        ``read`` items show the read markers and the unread count only, so
        they need the counterpart's account state but not the whole
        conversation (its last message, the send rule): only ``conversation``
        items render a :class:`ConversationOut`.
        """
        ordered = coalesce_sync_events(events)
        if not ordered:
            return []
        states = await service.conversation_states(
            self._session, self._viewer_id, {event.conversation_id for event in ordered}
        )
        message_ids = {
            event.message_id
            for event in ordered
            if event.kind is SyncEventKind.MESSAGE and event.message_id is not None
        }
        rows = {
            message_id: row
            for message_id, row in (await service.message_rows(self._session, message_ids)).items()
            if row.conversation_id in states
            and row.seq > states[row.conversation_id].viewer.cleared_through_seq
        }
        row_list = list(rows.values())
        messages = {
            row.id: out for row, out in zip(row_list, await self.messages(row_list), strict=True)
        }
        read_ids = {
            event.conversation_id
            for event in ordered
            if event.kind is SyncEventKind.READ and event.conversation_id in states
        }
        conversation_ids = {
            event.conversation_id
            for event in ordered
            if event.kind is SyncEventKind.CONVERSATION and event.conversation_id in states
        }
        counterpart_ids = {states[cid].counterpart_id for cid in read_ids | conversation_ids}
        briefs = (
            await auth_service.get_user_briefs(self._session, counterpart_ids)
            if counterpart_ids
            else {}
        )
        conversations = {
            out.id: out
            for out in await self._conversations(
                [states[conversation_id] for conversation_id in conversation_ids], briefs
            )
        }
        viewer = await self.relations() if read_ids else None
        items: list[SyncEventOut] = []
        for event in ordered:
            kind, entity = sync_entity(event)
            if kind is SyncEventKind.MESSAGE:
                message = messages.get(entity)
                if message is not None:
                    items.append(
                        SyncMessageItemOut(conversation_id=event.conversation_id, message=message)
                    )
            elif kind is SyncEventKind.READ:
                if entity in read_ids and viewer is not None:
                    state = states[entity]
                    counterpart = public_user_out(briefs.get(state.counterpart_id), viewer)
                    items.append(
                        SyncReadItemOut(
                            conversation_id=entity,
                            last_read_seq=state.viewer.last_read_seq,
                            unread_count=state.viewer.unread_count,
                            counterpart_last_read_seq=self._counterpart_read_seq(
                                state, counterpart
                            ),
                        )
                    )
            else:
                items.append(
                    SyncConversationItemOut(
                        conversation_id=entity, conversation=conversations.get(entity)
                    )
                )
        return items


async def render_sync_events(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    events: Sequence[service.SyncEventRow],
    now: datetime,
) -> list[SyncEventOut]:
    """:meth:`Renderer.sync_items` for ``user_id`` (shared by polling and the WebSocket)."""
    if not events:
        return []
    return await Renderer.for_user(session, user_id, now=now).sync_items(events)
