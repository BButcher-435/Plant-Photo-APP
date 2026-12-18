"""The ``notifications`` event consumer: in-app notifications.

Subscribed events (task ``circuif.default.notifications``,
:mod:`app.workers.projections`) and what each creates. About the recipient's
own content (no actor):

* ``observation.verified`` -> ``observation_verified``:
  ``{observation_id, species_id}``;
* ``observation.rejected`` -> ``observation_rejected``:
  ``{observation_id, rejection_reason}``;
* ``observation.review_requested`` -> ``observation_in_review``:
  ``{observation_id}``;
* ``observation.verification_revoked`` -> ``observation_rejected``:
  ``{observation_id, rejection_reason: "duplicate", revoked: true}``;
* ``badge.awarded`` -> ``badge_awarded``:
  ``{user_badge_id, badge_id, badge_code, contest_id}``;
* ``contest.finalized`` -> ``contest_result`` for every participant:
  ``{contest_id, slug, rank, score, is_winner}`` (their own standing).

* ``support.ticket_answered`` -> ``support_ticket_answered``:
  ``{ticket_id, status}``.
* ``announcement.published`` (published with ``notify``) -> ``announcement``
  for every active user who accepts the kind in-app: ``{announcement_id}``,
  dedupe ``announcement:<announcement_id>`` (re-publishing never notifies
  twice). The users are walked in id order
  (:func:`app.modules.auth.service.active_user_ids_after`) in batches of
  ``notifications.broadcast_batch_size``, one transaction per batch, the
  event claimed with the last one; an announcement that is no longer
  published (or expired) at handling time notifies nobody.

The recipient is the event's ``user_id`` (every participant for
``contest.finalized``). Social notifications carry the user who caused them
as ``actor_id`` (rendered at read time, never in the payload):

* ``follow.created`` -> the followee: ``new_follower`` (accepted) or
  ``follow_request`` (pending), ``{}``, dedupe ``<kind>:<follower_id>``;
* ``follow.accepted`` -> the follower: ``follow_accepted``, ``{}``, dedupe
  ``follow_accepted:<followee_id>``;
* ``post.liked`` -> the post author: ``post_liked``, ``{post_id}``, dedupe
  ``post_liked:<post_id>:<liker_id>``;
* ``comment.published`` -> the post author: ``post_commented``
  ``{post_id, comment_id}`` (unless they also wrote the parent), and for a
  reply the parent author: ``comment_replied``
  ``{post_id, comment_id, parent_id}``; each only when the recipient may see
  the comment now (``social.visible_comments``: a removed follower, a block
  either way, a held, removed or deleted post or parent skip it);
* ``message.sent`` -> the recipient: ``message_received``,
  ``{conversation_id}`` (the recipient's participant row is read
  ``FOR SHARE`` with the message, in the inserting transaction).

Actor-keyed dedupe keys make like/unlike/like and follow/unfollow/follow
notify once. A recipient is skipped when it is the actor, is not deliverable,
the actor is not active, the two are block-related (either direction), or
the content is gone at handling time (post deleted or not published, comment
deleted or not published, ``messages.notification_target`` false). Payloads
never carry coordinates, cells, names, user ids, observation ids of others
(no ``original_observation_id``) or free text; a rejection reason outside
the known codes is sent as ``"other"``. Recipients who are not active or
turned the kind off (:func:`app.modules.notifications.service.is_deliverable`)
are skipped.

Idempotency: rows are inserted ``ON CONFLICT (user_id, dedupe_key) DO
NOTHING`` with ``dedupe_key = f"{event_id}:{kind}"`` and the event is claimed
(``processed_events``, consumer :data:`NOTIFICATIONS_CONSUMER`) in the same
transaction. ``contest.finalized`` walks the participants in user id order
(:func:`app.modules.contests.service.participants_of`) in batches of
``notifications.contest_batch_size``, one transaction per batch, and claims
the event with the last batch; a retried delivery repeats the batches
already committed without creating a second row (dedupe key). Transient
infrastructure errors are re-raised as
:func:`~app.events.consumer.retry_request`; events this consumer does not
handle are a :class:`~app.events.consumer.PermanentEventError`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.db import db
from app.events.consumer import (
    PermanentEventError,
    claim_event,
    is_event_claimed,
    is_transient,
    parse_envelope,
    retry_request,
)
from app.events.events import (
    AnnouncementPublished,
    BadgeAwarded,
    CommentPublished,
    ContestFinalized,
    DomainEvent,
    FollowAccepted,
    FollowCreated,
    MessageSent,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationVerificationRevoked,
    ObservationVerified,
    PostLiked,
    SupportTicketAnswered,
)
from app.modules.auth import service as auth_service
from app.modules.contests import community
from app.modules.contests import service as contests_service
from app.modules.messages import service as messages_service
from app.modules.notifications import service
from app.modules.notifications.enums import NotificationKind
from app.modules.observations.enums import RejectionReason
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.social.enums import ContentStatus

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
NOTIFICATIONS_CONSUMER: Final = "notifications"
_KNOWN_REJECTION_REASONS: Final = frozenset(reason.value for reason in RejectionReason)


class HandlingOutcome(StrEnum):
    """What one delivery did."""

    # The event was claimed and at least one notification was created.
    APPLIED = "applied"
    # The event was claimed without a new notification (recipient skipped or
    # already notified).
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class NotificationDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings


def build_deps(settings: Settings) -> NotificationDeps:
    """The process-wide database with ``settings`` (worker runtime, inline delivery)."""
    return NotificationDeps(session_factory=db.sessionmaker, settings=settings)


def default_deps() -> NotificationDeps:
    """The process-wide database and settings (worker runtime)."""
    return build_deps(get_settings())


def _rejection_reason(value: str) -> str:
    return value if value in _KNOWN_REJECTION_REASONS else RejectionReason.OTHER.value


def notification_for(event_id: uuid.UUID, event: DomainEvent) -> service.NotificationDraft:
    """The notification a single-recipient event creates (see the module table).

    Raises :class:`ValueError` for ``contest.finalized`` (one per
    participant, see :func:`contest_result_draft`) and other event types.
    """
    payload: dict[str, Any]
    user_id: uuid.UUID
    match event:
        case ObservationVerified():
            user_id = event.user_id
            kind = NotificationKind.OBSERVATION_VERIFIED
            payload = {
                "observation_id": str(event.observation_id),
                "species_id": str(event.species_id),
            }
        case ObservationRejected():
            user_id = event.user_id
            kind = NotificationKind.OBSERVATION_REJECTED
            payload = {
                "observation_id": str(event.observation_id),
                "rejection_reason": _rejection_reason(event.rejection_reason),
            }
        case ObservationReviewRequested():
            user_id = event.user_id
            kind = NotificationKind.OBSERVATION_IN_REVIEW
            payload = {"observation_id": str(event.observation_id)}
        case ObservationVerificationRevoked():
            user_id = event.user_id
            kind = NotificationKind.OBSERVATION_REJECTED
            payload = {
                "observation_id": str(event.observation_id),
                "rejection_reason": RejectionReason.DUPLICATE.value,
                "revoked": True,
            }
        case BadgeAwarded():
            user_id = event.user_id
            kind = NotificationKind.BADGE_AWARDED
            payload = {
                "user_badge_id": str(event.user_badge_id),
                "badge_id": str(event.badge_id),
                "badge_code": event.badge_code,
                "contest_id": str(event.contest_id) if event.contest_id is not None else None,
            }
        case SupportTicketAnswered():
            user_id = event.user_id
            kind = NotificationKind.SUPPORT_TICKET_ANSWERED
            payload = {"ticket_id": str(event.ticket_id), "status": event.status}
        case _:
            msg = f"{event.event_type!r} has no single-recipient notification"
            raise ValueError(msg)
    return service.NotificationDraft(
        user_id=user_id, kind=kind, payload=payload, dedupe_key=service.dedupe_key(event_id, kind)
    )


def contest_result_draft(
    event_id: uuid.UUID, event: ContestFinalized, participant: contests_service.ParticipantRow
) -> service.NotificationDraft:
    """The ``contest_result`` notification of one participant (their own standing)."""
    kind = NotificationKind.CONTEST_RESULT
    return service.NotificationDraft(
        user_id=participant.user_id,
        kind=kind,
        payload={
            "contest_id": str(event.contest_id),
            "slug": event.slug,
            "rank": participant.final_rank,
            "score": participant.score,
            "is_winner": participant.is_winner,
        },
        dedupe_key=service.dedupe_key(event_id, kind),
    )


async def _finish(session: AsyncSession, event_id: uuid.UUID, *, created: int) -> HandlingOutcome:
    """Claim the event and commit, or roll back when a concurrent delivery claimed it."""
    if not await claim_event(session, NOTIFICATIONS_CONSUMER, event_id):
        await session.rollback()
        return HandlingOutcome.DUPLICATE
    await session.commit()
    return HandlingOutcome.APPLIED if created else HandlingOutcome.SKIPPED


async def _on_single(
    deps: NotificationDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    draft = notification_for(event_id, event)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, NOTIFICATIONS_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        created = 0
        if await service.is_deliverable(session, draft.user_id, draft.kind):
            created = await service.add_notifications(session, [draft])
        outcome = await _finish(session, event_id, created=created)
    logger.info(
        "notification_handled",
        event_id=str(event_id),
        event_type=event.event_type,
        kind=draft.kind.value,
        outcome=outcome.value,
    )
    return outcome


async def _on_contest_finalized(
    deps: NotificationDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    assert isinstance(event, ContestFinalized)
    batch_size = deps.settings.notifications.contest_batch_size
    async with deps.session_factory() as session:
        claimed = await is_event_claimed(session, NOTIFICATIONS_CONSUMER, event_id)
        await session.rollback()
    if claimed:
        return HandlingOutcome.DUPLICATE
    after: uuid.UUID | None = None
    created = batches = 0
    while True:
        async with deps.session_factory() as session:
            participants = await contests_service.participants_of(
                session, event.contest_id, after=after, limit=batch_size
            )
            drafts = [
                contest_result_draft(event_id, event, participant)
                for participant in participants
                if await service.is_deliverable(
                    session, participant.user_id, NotificationKind.CONTEST_RESULT
                )
            ]
            created += await service.add_notifications(session, drafts)
            batches += 1
            if len(participants) < batch_size:
                outcome = await _finish(session, event_id, created=created)
                break
            await session.commit()
            after = participants[-1].user_id
    logger.info(
        "contest_result_notifications_handled",
        event_id=str(event_id),
        contest_id=str(event.contest_id),
        batches=batches,
        created=created,
        outcome=outcome.value,
    )
    return outcome


# --- Announcement broadcasts ------------------------------------------------------------


def announcement_drafts(
    announcement_id: uuid.UUID, user_ids: Sequence[uuid.UUID]
) -> list[service.NotificationDraft]:
    """The ``announcement`` notification of each user (one per user and announcement)."""
    kind = NotificationKind.ANNOUNCEMENT
    key = service.actor_dedupe_key(kind, announcement_id)
    payload = {"announcement_id": str(announcement_id)}
    return [
        service.NotificationDraft(user_id=user_id, kind=kind, payload=payload, dedupe_key=key)
        for user_id in user_ids
    ]


async def _on_announcement(
    deps: NotificationDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    assert isinstance(event, AnnouncementPublished)
    batch_size = deps.settings.notifications.broadcast_batch_size
    kind = NotificationKind.ANNOUNCEMENT
    async with deps.session_factory() as session:
        if await is_event_claimed(session, NOTIFICATIONS_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        live = await community.is_live_announcement(
            session, event.announcement_id, now=datetime.now(UTC)
        )
        if not live:
            outcome = await _finish(session, event_id, created=0)
            logger.info(
                "announcement_notifications_handled",
                event_id=str(event_id),
                batches=0,
                created=0,
                outcome=outcome.value,
            )
            return outcome
        await session.rollback()
    after: uuid.UUID | None = None
    created = batches = 0
    while True:
        async with deps.session_factory() as session:
            users = await auth_service.active_user_ids_after(session, after=after, limit=batch_size)
            accepting = await settings_service.users_accepting(session, users, kind.value)
            created += await service.add_notifications(
                session,
                announcement_drafts(
                    event.announcement_id, [user for user in users if user in accepting]
                ),
            )
            batches += 1
            if len(users) < batch_size:
                outcome = await _finish(session, event_id, created=created)
                break
            await session.commit()
            after = users[-1]
    logger.info(
        "announcement_notifications_handled",
        event_id=str(event_id),
        batches=batches,
        created=created,
        outcome=outcome.value,
    )
    return outcome


# --- Social notifications (follows, likes, comments, messages) ------------------------


def _draft(
    *,
    user_id: uuid.UUID,
    kind: NotificationKind,
    actor_id: uuid.UUID,
    payload: Mapping[str, Any],
    dedupe_key: str,
) -> service.NotificationDraft:
    return service.NotificationDraft(
        user_id=user_id, kind=kind, payload=payload, dedupe_key=dedupe_key, actor_id=actor_id
    )


def _follow_drafts(event: FollowCreated | FollowAccepted) -> list[service.NotificationDraft]:
    if isinstance(event, FollowAccepted):
        kind = NotificationKind.FOLLOW_ACCEPTED
        return [
            _draft(
                user_id=event.follower_id,
                kind=kind,
                actor_id=event.followee_id,
                payload={},
                dedupe_key=service.actor_dedupe_key(kind, event.followee_id),
            )
        ]
    kind = (
        NotificationKind.NEW_FOLLOWER
        if event.status == "accepted"
        else NotificationKind.FOLLOW_REQUEST
    )
    return [
        _draft(
            user_id=event.followee_id,
            kind=kind,
            actor_id=event.follower_id,
            payload={},
            dedupe_key=service.actor_dedupe_key(kind, event.follower_id),
        )
    ]


async def _published_post(session: AsyncSession, post_id: uuid.UUID) -> bool:
    post = (await social_service.get_posts(session, [post_id])).get(post_id)
    return post is not None and not post.is_deleted and post.status is ContentStatus.PUBLISHED


async def _like_drafts(session: AsyncSession, event: PostLiked) -> list[service.NotificationDraft]:
    if not await _published_post(session, event.post_id):
        return []
    kind = NotificationKind.POST_LIKED
    return [
        _draft(
            user_id=event.author_id,
            kind=kind,
            actor_id=event.user_id,
            payload={"post_id": str(event.post_id)},
            dedupe_key=service.actor_dedupe_key(kind, event.post_id, event.user_id),
        )
    ]


async def _comment_visible_to(
    session: AsyncSession, recipient_id: uuid.UUID, comment_id: uuid.UUID
) -> bool:
    """Whether the recipient may see the comment now (contract 15.6): covers a
    removed follower, blocks either way and held, removed or deleted posts and
    parents."""
    viewer = await social_service.load_viewer(session, recipient_id)
    return comment_id in await social_service.visible_comments(session, viewer, [comment_id])


async def _comment_drafts(
    session: AsyncSession, event_id: uuid.UUID, event: CommentPublished
) -> list[service.NotificationDraft]:
    comment = (await social_service.get_comments(session, [event.comment_id])).get(event.comment_id)
    if (
        comment is None
        or comment.is_deleted
        or comment.status is not ContentStatus.PUBLISHED
        or not await _published_post(session, event.post_id)
    ):
        return []
    drafts = [
        draft
        for draft in _comment_candidates(event_id, event)
        if await _comment_visible_to(session, draft.user_id, event.comment_id)
    ]
    return drafts


def _comment_candidates(
    event_id: uuid.UUID, event: CommentPublished
) -> list[service.NotificationDraft]:
    """The ``comment_replied`` and ``post_commented`` drafts of a published comment."""
    drafts: list[service.NotificationDraft] = []
    if event.parent_id is not None and event.parent_author_id is not None:
        kind = NotificationKind.COMMENT_REPLIED
        drafts.append(
            _draft(
                user_id=event.parent_author_id,
                kind=kind,
                actor_id=event.author_id,
                payload={
                    "post_id": str(event.post_id),
                    "comment_id": str(event.comment_id),
                    "parent_id": str(event.parent_id),
                },
                dedupe_key=service.dedupe_key(event_id, kind),
            )
        )
    if event.post_author_id != event.parent_author_id:
        kind = NotificationKind.POST_COMMENTED
        drafts.append(
            _draft(
                user_id=event.post_author_id,
                kind=kind,
                actor_id=event.author_id,
                payload={"post_id": str(event.post_id), "comment_id": str(event.comment_id)},
                dedupe_key=service.dedupe_key(event_id, kind),
            )
        )
    return drafts


async def _message_drafts(
    session: AsyncSession, event_id: uuid.UUID, event: MessageSent
) -> list[service.NotificationDraft]:
    if not await messages_service.notification_target(
        session, message_id=event.message_id, recipient_id=event.recipient_id
    ):
        return []
    kind = NotificationKind.MESSAGE_RECEIVED
    return [
        _draft(
            user_id=event.recipient_id,
            kind=kind,
            actor_id=event.sender_id,
            payload={"conversation_id": str(event.conversation_id)},
            dedupe_key=service.dedupe_key(event_id, kind),
        )
    ]


async def _social_drafts(
    session: AsyncSession, event_id: uuid.UUID, event: DomainEvent
) -> list[service.NotificationDraft]:
    """The candidate notifications of a social event (content checked at handling time)."""
    match event:
        case FollowCreated() | FollowAccepted():
            return _follow_drafts(event)
        case PostLiked():
            return await _like_drafts(session, event)
        case CommentPublished():
            return await _comment_drafts(session, event_id, event)
        case MessageSent():
            return await _message_drafts(session, event_id, event)
        case _:
            msg = f"{event.event_type!r} is not a social notification event"
            raise ValueError(msg)


async def _may_notify(session: AsyncSession, draft: service.NotificationDraft) -> bool:
    """The recipient skip rules: self-actions, undeliverable, inactive actor, blocks."""
    actor_id = draft.actor_id
    if actor_id is not None and actor_id == draft.user_id:
        return False
    if not await service.is_deliverable(session, draft.user_id, draft.kind):
        return False
    if actor_id is None:
        return True
    if not await auth_service.is_active_user(session, actor_id):
        return False
    return not await social_service.is_blocked_between(session, draft.user_id, actor_id)


async def _on_social(
    deps: NotificationDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    async with deps.session_factory() as session:
        if await is_event_claimed(session, NOTIFICATIONS_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        candidates = await _social_drafts(session, event_id, event)
        drafts = [draft for draft in candidates if await _may_notify(session, draft)]
        created = await service.add_notifications(session, drafts)
        outcome = await _finish(session, event_id, created=created)
    logger.info(
        "notification_handled",
        event_id=str(event_id),
        event_type=event.event_type,
        kinds=sorted(draft.kind.value for draft in drafts),
        outcome=outcome.value,
    )
    return outcome


Handler = Callable[[NotificationDeps, uuid.UUID, DomainEvent], Awaitable[HandlingOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_single,
    ObservationRejected.event_type: _on_single,
    ObservationReviewRequested.event_type: _on_single,
    ObservationVerificationRevoked.event_type: _on_single,
    BadgeAwarded.event_type: _on_single,
    ContestFinalized.event_type: _on_contest_finalized,
    SupportTicketAnswered.event_type: _on_single,
    AnnouncementPublished.event_type: _on_announcement,
    FollowCreated.event_type: _on_social,
    FollowAccepted.event_type: _on_social,
    PostLiked.event_type: _on_social,
    CommentPublished.event_type: _on_social,
    MessageSent.event_type: _on_social,
}


async def handle(
    envelope: Mapping[str, Any], *, deps: NotificationDeps | None = None
) -> HandlingOutcome:
    """Create the notifications of one delivered event (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {NOTIFICATIONS_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "notification_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
