"""The ``notifications`` event consumer: in-app notifications about the recipient's own content.

Subscribed events (task ``circuif.default.notifications``,
:mod:`app.workers.projections`) and what each creates:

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

The recipient is the event's ``user_id`` (every participant for
``contest.finalized``). Payloads never carry coordinates, cells, names,
other users' ids or observation ids (no ``original_observation_id``) or free
text; a rejection reason outside the known codes is sent as ``"other"``.
Recipients who are not active or turned the kind off
(:func:`app.modules.notifications.service.is_deliverable`) are skipped.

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
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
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
    BadgeAwarded,
    ContestFinalized,
    DomainEvent,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationVerificationRevoked,
    ObservationVerified,
)
from app.modules.contests import service as contests_service
from app.modules.notifications import service
from app.modules.notifications.enums import NotificationKind
from app.modules.observations.enums import RejectionReason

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


def default_deps() -> NotificationDeps:
    """The process-wide database and settings (worker runtime)."""
    return NotificationDeps(session_factory=db.sessionmaker, settings=get_settings())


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
