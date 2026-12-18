"""The ``map`` event consumer: keeps the heatmap ledger and counts in step with observations.

Subscribed events (task ``circuif.default.map``, :mod:`app.workers.heatmap`):

* ``observation.verified``: one transaction claims the event, reads the
  observation's projection facts with
  :func:`~app.modules.observations.service.lock_projection_facts`
  (``FOR SHARE``) and, when the observation may feed the heatmap
  (:func:`app.modules.map.service.contribution_for`: verified, not deleted,
  content public, location not hidden, species known), records its
  contribution and recomputes the affected ``heatmap_cells`` rows under the
  group's advisory lock (:func:`app.modules.map.service.add_contribution`).
  A deletion or revocation locks the observation ``FOR UPDATE``, so it
  either commits before this transaction (and is seen here: nothing is
  recorded) or after it (and its own event removes the contribution).
* ``observation.deleted`` / ``observation.verification_revoked``: the
  contribution is removed, whatever ``was_verified`` says, and its rows
  recomputed (:func:`app.modules.map.service.remove_contribution`); a
  missing contribution is fine (order tolerance).
* ``observation.visibility_changed`` (content or location visibility of the
  observation changed): the committed state is read with
  ``lock_projection_facts`` and the ledger made to match it
  (:func:`app.modules.map.service.resync_contribution`: the stored and the
  new group locked in ascending key order, the stored contribution removed,
  the current one, if any, recorded). Deliveries in any order converge to
  the committed state. Map tile caches stay stale for at most their TTL
  (decision D51).

The verified handler also records the contribution of an owner whose account
was deleted meanwhile: the contribution holds no personal data, and the
observation, if verified, public and live, is retained by the erasure with
its heatmap contribution (decision D49); the erasure removes the
contributions of the observations it deletes.

The claim (``processed_events``, consumer :data:`MAP_CONSUMER`) is the first
statement of the transaction and is committed together with the ledger and
count changes: a redelivered event changes nothing, and a concurrent
duplicate waits for the first delivery and then finds the event claimed.
Counts are recomputed from the ledger (never incremented), so they stay
exact under redelivery, concurrency and any arrival order. There are no Redis
side effects: map caches expire on their own TTL.

Transient infrastructure errors are re-raised as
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
from app.modules.map import service
from app.modules.observations import service as observations_service

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
MAP_CONSUMER: Final = "map"


class MapOutcome(StrEnum):
    """What one delivery did."""

    # A contribution was recorded (or was already there) and its rows recomputed.
    COUNTED = "counted"
    # A contribution was removed and its rows recomputed.
    REMOVED = "removed"
    # The ledger was made to match a visibility change (rows recomputed).
    RESYNCED = "resynced"
    # The event was claimed without a ledger change (not eligible, nothing to remove).
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class MapDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings


def build_deps(settings: Settings) -> MapDeps:
    """The process-wide database with ``settings`` (worker runtime, inline delivery)."""
    return MapDeps(session_factory=db.sessionmaker, settings=settings)


def default_deps() -> MapDeps:
    """The process-wide database and settings (worker runtime)."""
    return build_deps(get_settings())


def _resolutions(deps: MapDeps) -> tuple[int, ...]:
    return deps.settings.geo.heatmap_h3_resolutions


async def _on_verified(deps: MapDeps, event_id: uuid.UUID, event: DomainEvent) -> MapOutcome:
    if not isinstance(event, ObservationVerified):
        msg = f"the {MAP_CONSUMER} verified handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, MAP_CONSUMER, event_id):
            return MapOutcome.DUPLICATE
        if not await claim_event(session, MAP_CONSUMER, event_id):
            await session.rollback()
            return MapOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        contribution = service.contribution_for(facts) if facts is not None else None
        if contribution is not None:
            await service.add_contribution(session, contribution, resolutions=_resolutions(deps))
        await session.commit()
    outcome = MapOutcome.COUNTED if contribution is not None else MapOutcome.SKIPPED
    logger.info(
        "heatmap_contribution_recorded",
        observation_id=str(event.observation_id),
        outcome=outcome.value,
    )
    return outcome


async def _on_removed(deps: MapDeps, event_id: uuid.UUID, event: DomainEvent) -> MapOutcome:
    if not isinstance(event, ObservationDeleted | ObservationVerificationRevoked):
        msg = f"the {MAP_CONSUMER} removal handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, MAP_CONSUMER, event_id):
            return MapOutcome.DUPLICATE
        if not await claim_event(session, MAP_CONSUMER, event_id):
            await session.rollback()
            return MapOutcome.DUPLICATE
        removed = await service.remove_contribution(
            session, event.observation_id, resolutions=_resolutions(deps)
        )
        await session.commit()
    outcome = MapOutcome.REMOVED if removed else MapOutcome.SKIPPED
    logger.info(
        "heatmap_contribution_removed",
        observation_id=str(event.observation_id),
        event_type=event.event_type,
        outcome=outcome.value,
    )
    return outcome


async def _on_visibility_changed(
    deps: MapDeps, event_id: uuid.UUID, event: DomainEvent
) -> MapOutcome:
    if not isinstance(event, ObservationVisibilityChanged):
        msg = f"the {MAP_CONSUMER} visibility handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if await is_event_claimed(session, MAP_CONSUMER, event_id):
            return MapOutcome.DUPLICATE
        if not await claim_event(session, MAP_CONSUMER, event_id):
            await session.rollback()
            return MapOutcome.DUPLICATE
        facts = await observations_service.lock_projection_facts(session, event.observation_id)
        contribution = service.contribution_for(facts) if facts is not None else None
        changed = await service.resync_contribution(
            session, event.observation_id, contribution, resolutions=_resolutions(deps)
        )
        await session.commit()
    outcome = MapOutcome.RESYNCED if changed else MapOutcome.SKIPPED
    logger.info(
        "heatmap_contribution_resynced",
        observation_id=str(event.observation_id),
        counted=contribution is not None,
        outcome=outcome.value,
    )
    return outcome


Handler = Callable[[MapDeps, uuid.UUID, DomainEvent], Awaitable[MapOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ObservationDeleted.event_type: _on_removed,
    ObservationVerificationRevoked.event_type: _on_removed,
    ObservationVisibilityChanged.event_type: _on_visibility_changed,
}


async def handle(envelope: Mapping[str, Any], *, deps: MapDeps | None = None) -> MapOutcome:
    """Apply one delivered event to the heatmap (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {MAP_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "heatmap_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
