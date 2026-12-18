"""The ``agenda`` event consumer: keeps the discovery journal in step with observations.

Subscribed events (task ``circuif.default.agenda``, :mod:`app.workers.projections`):

* ``observation.verified``: one transaction reads the observation's
  projection facts with
  :func:`~app.modules.observations.service.lock_projection_facts`
  (``FOR SHARE``). If the observation is gone, deleted or no longer
  verified, the event is claimed and nothing else happens (the deletion
  committed first). Otherwise the journal entry is inserted and the first
  sighting re-elected (:func:`app.modules.agenda.service.record_verified`).
  A deletion locks the row ``FOR UPDATE``, so it either commits before this
  transaction (and is seen here) or after it (and its event removes the
  entry).
  An owner whose account was deleted gets no entry (the erasure removes
  the journal of deleted accounts).
* ``observation.deleted`` / ``observation.verification_revoked``: the entry
  is removed, whatever ``was_verified`` says, and the first sighting
  re-elected (:func:`app.modules.agenda.service.remove_observation`); a
  missing entry is fine.
* ``observation.visibility_changed``: one transaction reads the committed
  state with ``lock_projection_facts``; a deleted owner or an observation
  that is not journal-worthy is claimed only, else the entry's visibility
  becomes the observation's current content visibility
  (:func:`app.modules.agenda.service.sync_entry_visibility`; a missing entry
  is fine: the verified handler inserts it with the visibility current
  then). Deliveries in any order converge to the committed state.

Every handler claims the event (``processed_events``, consumer
:data:`AGENDA_CONSUMER`) in the same transaction as its journal writes, so
a redelivered event changes nothing; a delivery that finds the event already
claimed returns at once. Transient infrastructure errors are re-raised as
:func:`~app.events.consumer.retry_request` (the task retries); envelopes of
events this consumer does not handle are a
:class:`~app.events.consumer.PermanentEventError` (dead-lettered).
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
    DomainEvent,
    ObservationDeleted,
    ObservationVerificationRevoked,
    ObservationVerified,
    ObservationVisibilityChanged,
)
from app.modules.agenda import service
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.observations import service as observations_service

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
AGENDA_CONSUMER: Final = "agenda"


class HandlingOutcome(StrEnum):
    """What one delivery did."""

    # The event was claimed and the journal changed.
    APPLIED = "applied"
    # The event was claimed without a journal change (nothing to add or remove).
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class AgendaDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings


def build_deps(settings: Settings) -> AgendaDeps:
    """The process-wide database with ``settings`` (worker runtime, inline delivery)."""
    return AgendaDeps(session_factory=db.sessionmaker, settings=settings)


def default_deps() -> AgendaDeps:
    """The process-wide database and settings (worker runtime)."""
    return build_deps(get_settings())


async def _finish(session: AsyncSession, event_id: uuid.UUID, *, changed: bool) -> HandlingOutcome:
    """Claim the event and commit, or roll back when a concurrent delivery claimed it."""
    if not await claim_event(session, AGENDA_CONSUMER, event_id):
        await session.rollback()
        return HandlingOutcome.DUPLICATE
    await session.commit()
    return HandlingOutcome.APPLIED if changed else HandlingOutcome.SKIPPED


async def _journal_worthy(
    session: AsyncSession, facts: observations_service.ProjectionFacts | None
) -> bool:
    """Whether the observation belongs in its owner's journal: journal-worthy and
    the owner's account not deleted."""
    if facts is None or not service.is_journal_worthy(facts):
        return False
    return await auth_service.account_status(session, facts.user_id) is not UserStatus.DELETED


async def _on_verified(
    deps: AgendaDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    assert isinstance(event, ObservationVerified)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, AGENDA_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        changed = False
        if await _journal_worthy(session, facts) and facts is not None:
            changed = await service.record_verified(session, facts)
        outcome = await _finish(session, event_id, changed=changed)
    logger.info(
        "journal_entry_recorded",
        observation_id=str(event.observation_id),
        outcome=outcome.value,
    )
    return outcome


async def _on_removed(deps: AgendaDeps, event_id: uuid.UUID, event: DomainEvent) -> HandlingOutcome:
    assert isinstance(event, ObservationDeleted | ObservationVerificationRevoked)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, AGENDA_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        removed = await service.remove_observation(session, event.observation_id)
        outcome = await _finish(session, event_id, changed=removed is not None)
    logger.info(
        "journal_entry_removed",
        observation_id=str(event.observation_id),
        event_type=event.event_type,
        outcome=outcome.value,
    )
    return outcome


async def _on_visibility_changed(
    deps: AgendaDeps, event_id: uuid.UUID, event: DomainEvent
) -> HandlingOutcome:
    assert isinstance(event, ObservationVisibilityChanged)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, AGENDA_CONSUMER, event_id):
            return HandlingOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        changed = False
        if await _journal_worthy(session, facts) and facts is not None:
            changed = await service.sync_entry_visibility(session, facts)
        outcome = await _finish(session, event_id, changed=changed)
    logger.info(
        "journal_entry_visibility_synced",
        observation_id=str(event.observation_id),
        outcome=outcome.value,
    )
    return outcome


Handler = Callable[[AgendaDeps, uuid.UUID, DomainEvent], Awaitable[HandlingOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ObservationDeleted.event_type: _on_removed,
    ObservationVerificationRevoked.event_type: _on_removed,
    ObservationVisibilityChanged.event_type: _on_visibility_changed,
}


async def handle(envelope: Mapping[str, Any], *, deps: AgendaDeps | None = None) -> HandlingOutcome:
    """Apply one delivered event to the journal (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {AGENDA_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "journal_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
