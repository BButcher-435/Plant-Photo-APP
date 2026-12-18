"""The ``contests`` event consumer: keeps contest entries and scores in step with observations.

Subscribed events (task ``circuif.default.contests``, :mod:`app.workers.contests`):

* ``observation.verified``: one transaction reads the observation's
  projection facts with
  :func:`~app.modules.observations.service.lock_projection_facts`
  (``FOR SHARE``). Unless it is verified, not deleted, content public and
  of a known species, the event is claimed and nothing else happens (a
  deletion locks the row ``FOR UPDATE``, so it either committed first and
  is seen here, or its own event removes the entries afterwards).
  Otherwise the observation enters every open contest of its owner it
  qualifies for (:func:`app.modules.contests.service.record_verified_observation`:
  contests locked ``FOR SHARE`` in id order and skipped once finalised,
  participant locked ``FOR UPDATE``, participant rescored whole). An owner
  whose account was deleted enters nothing (the erasure removes the
  participations of deleted accounts).
* ``observation.deleted`` / ``observation.verification_revoked``: the
  observation's entries in the owner's non-finalised contests are removed
  and those participants rescored
  (:func:`app.modules.contests.service.remove_observation_entries`),
  whatever ``was_verified`` says; nothing to remove is fine. Entries of
  finalised contests are never touched.
* ``observation.visibility_changed``: one transaction reads the committed
  state with ``lock_projection_facts`` (an owner whose account was deleted:
  claim only) and makes the observation's entries in the owner's open
  contests match it (:func:`app.modules.contests.service.resync_observation`:
  entries of an observation that no longer qualifies, e.g. private or with a
  hidden location in a region contest, are removed and the score
  recomputed; a qualifying observation is entered). Finalised contests never
  change; deliveries in any order converge to the committed state.

Every handler claims the event (``processed_events``, consumer
:data:`CONTESTS_CONSUMER`) in the same transaction as its writes, so a
redelivered event changes nothing; a delivery that finds the event already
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
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.contests import service
from app.modules.observations import service as observations_service

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
CONTESTS_CONSUMER: Final = "contests"


class ContestOutcome(StrEnum):
    """What one delivery did."""

    # The event was claimed and at least one contest standing changed.
    APPLIED = "applied"
    # The event was claimed without a change (no qualifying contest, nothing to remove).
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class ContestDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings


def build_deps(settings: Settings) -> ContestDeps:
    """The process-wide database with ``settings`` (worker runtime, inline delivery)."""
    return ContestDeps(session_factory=db.sessionmaker, settings=settings)


def default_deps() -> ContestDeps:
    """The process-wide database and settings (worker runtime)."""
    return build_deps(get_settings())


async def _finish(
    session: AsyncSession, event_id: uuid.UUID, changed: list[uuid.UUID]
) -> ContestOutcome:
    """Claim the event and commit, or roll back when a concurrent delivery claimed it."""
    if not await claim_event(session, CONTESTS_CONSUMER, event_id):
        await session.rollback()
        return ContestOutcome.DUPLICATE
    await session.commit()
    return ContestOutcome.APPLIED if changed else ContestOutcome.SKIPPED


async def _owner_deleted(session: AsyncSession, user_id: uuid.UUID) -> bool:
    return await auth_service.account_status(session, user_id) is UserStatus.DELETED


async def _on_verified(
    deps: ContestDeps, event_id: uuid.UUID, event: DomainEvent
) -> ContestOutcome:
    if not isinstance(event, ObservationVerified):
        msg = f"the {CONTESTS_CONSUMER} verified handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, CONTESTS_CONSUMER, event_id):
            return ContestOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        changed: list[uuid.UUID] = []
        if (
            facts is not None
            and service.is_contest_worthy(facts)
            and not await _owner_deleted(session, facts.user_id)
        ):
            changed = await service.record_verified_observation(session, facts)
        outcome = await _finish(session, event_id, changed)
    logger.info(
        "contest_entries_recorded",
        observation_id=str(event.observation_id),
        contests=[str(contest_id) for contest_id in changed],
        outcome=outcome.value,
    )
    return outcome


async def _on_removed(deps: ContestDeps, event_id: uuid.UUID, event: DomainEvent) -> ContestOutcome:
    if not isinstance(event, ObservationDeleted | ObservationVerificationRevoked):
        msg = f"the {CONTESTS_CONSUMER} removal handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, CONTESTS_CONSUMER, event_id):
            return ContestOutcome.DUPLICATE
        changed = await service.remove_observation_entries(
            session, event.observation_id, event.user_id
        )
        outcome = await _finish(session, event_id, changed)
    logger.info(
        "contest_entries_removed",
        observation_id=str(event.observation_id),
        event_type=event.event_type,
        contests=[str(contest_id) for contest_id in changed],
        outcome=outcome.value,
    )
    return outcome


async def _on_visibility_changed(
    deps: ContestDeps, event_id: uuid.UUID, event: DomainEvent
) -> ContestOutcome:
    if not isinstance(event, ObservationVisibilityChanged):
        msg = f"the {CONTESTS_CONSUMER} visibility handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, CONTESTS_CONSUMER, event_id):
            return ContestOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        changed: list[uuid.UUID] = []
        if not await _owner_deleted(session, event.user_id):
            changed = await service.resync_observation(
                session, observation_id=event.observation_id, user_id=event.user_id, facts=facts
            )
        outcome = await _finish(session, event_id, changed)
    logger.info(
        "contest_entries_resynced",
        observation_id=str(event.observation_id),
        contests=[str(contest_id) for contest_id in changed],
        outcome=outcome.value,
    )
    return outcome


Handler = Callable[[ContestDeps, uuid.UUID, DomainEvent], Awaitable[ContestOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ObservationDeleted.event_type: _on_removed,
    ObservationVerificationRevoked.event_type: _on_removed,
    ObservationVisibilityChanged.event_type: _on_visibility_changed,
}


async def handle(envelope: Mapping[str, Any], *, deps: ContestDeps | None = None) -> ContestOutcome:
    """Apply one delivered event to contest entries (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {CONTESTS_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "contest_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
