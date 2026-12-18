"""The ``observation_privacy`` event consumer: applies a location preference to past observations.

Subscribed event (task ``circuif.default.observation_privacy``,
:mod:`app.workers.account`): ``user.location_preference_applied``, recorded
by ``POST /settings/location-precision/apply`` (decision D50).

One delivery:

1. A delivery that finds the event already claimed stops at once.
2. The owner's account status is read: an unknown or deleted account is
   claimed and skipped (the erasure deletes or anonymises its observations).
   Active, frozen and banned owners are applied (contract 15.9).
3. The CURRENT preference is read (``user_settings.location_precision``),
   never a value from the payload: requests issued in any order converge to
   the preference the user has now.
4. Batches of ``account.privacy_batch_size`` live observations, one
   transaction each
   (:func:`app.modules.observations.service.apply_location_preference`):
   rows locked ``FOR UPDATE`` in id order, those whose requested location
   visibility differs re-generalised, one ``observation.visibility_changed``
   recorded per changed observation; after each commit that recorded events
   the relay is kicked (:func:`app.events.publisher.request_relay_sync`).
5. Out of the run's time budget: :class:`~app.workers.runtime.RetryRequested`
   (countdown 1 s); the rerun starts again and finds the updated rows done.
6. The event is claimed (``processed_events``, consumer
   :data:`OBSERVATION_PRIVACY_CONSUMER`).

Transient infrastructure errors are re-raised as
:func:`~app.events.consumer.retry_request`; other event types are a
:class:`~app.events.consumer.PermanentEventError` (dead-lettered).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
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
from app.events.events import DomainEvent, UserLocationPreferenceApplied
from app.events.publisher import request_relay_sync
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.observations import service
from app.modules.settings import service as settings_service
from app.workers.runtime import SOFT_LIMIT_MARGIN_SECONDS, RetryRequested

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
OBSERVATION_PRIVACY_CONSUMER: Final = "observation_privacy"
# Countdown of the retry that continues a run cut by its time budget.
CONTINUE_COUNTDOWN_SECONDS: Final = 1.0


class PrivacyOutcome(StrEnum):
    """What one delivery did."""

    # The preference was applied (``changed`` observations re-generalised, maybe none).
    APPLIED = "applied"
    # The owner is unknown or deleted: claimed without a change.
    SKIPPED = "skipped"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class ObservationPrivacyDeps:
    """What the handler runs against (tests pass their own).

    ``budget_seconds`` bounds one run (``None``: unbounded); past it the
    handler asks for a retry that continues the work.
    """

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    budget_seconds: float | None


def run_budget_seconds(settings: Settings) -> float:
    """The time budget of one task run under the configured soft limit.

    The value :func:`app.workers.runtime.coroutine_budget` gives a task with
    the application's limits: the soft limit minus the cleanup margin (half
    of a soft limit of at most twice the margin).
    """
    soft = float(settings.broker.task_soft_time_limit_seconds)
    if soft > 2 * SOFT_LIMIT_MARGIN_SECONDS:
        return soft - SOFT_LIMIT_MARGIN_SECONDS
    return soft / 2


def build_deps(settings: Settings) -> ObservationPrivacyDeps:
    """The process-wide database with ``settings`` (worker runtime, inline delivery)."""
    return ObservationPrivacyDeps(
        session_factory=db.sessionmaker,
        settings=settings,
        budget_seconds=run_budget_seconds(settings),
    )


def default_deps() -> ObservationPrivacyDeps:
    """The process-wide database and settings (worker runtime)."""
    return build_deps(get_settings())


async def _claim(deps: ObservationPrivacyDeps, event_id: uuid.UUID) -> bool:
    async with deps.session_factory() as session:
        if not await claim_event(session, OBSERVATION_PRIVACY_CONSUMER, event_id):
            await session.rollback()
            return False
        await session.commit()
    return True


async def _on_applied(
    deps: ObservationPrivacyDeps, event_id: uuid.UUID, event: DomainEvent
) -> PrivacyOutcome:
    if not isinstance(event, UserLocationPreferenceApplied):
        msg = f"the {OBSERVATION_PRIVACY_CONSUMER} handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    deadline = None if deps.budget_seconds is None else time.monotonic() + deps.budget_seconds
    async with deps.session_factory() as session:
        if await is_event_claimed(session, OBSERVATION_PRIVACY_CONSUMER, event_id):
            return PrivacyOutcome.DUPLICATE
        status = await auth_service.account_status(session, event.user_id)
        preference = await settings_service.get_location_precision(session, event.user_id)
        await session.rollback()
    if status is None or status is UserStatus.DELETED:
        claimed = await _claim(deps, event_id)
        return PrivacyOutcome.SKIPPED if claimed else PrivacyOutcome.DUPLICATE
    changed = 0
    after: uuid.UUID | None = None
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            logger.info(
                "location_preference_apply_continues",
                user_id=str(event.user_id),
                changed=changed,
            )
            raise RetryRequested(
                countdown=CONTINUE_COUNTDOWN_SECONDS,
                reason="location preference: time budget used, continuing",
            )
        async with deps.session_factory() as session:
            batch = await service.apply_location_preference(
                session,
                event.user_id,
                preference,
                after=after,
                limit=deps.settings.account.privacy_batch_size,
                geo=deps.settings.geo,
                now=datetime.now(UTC),
            )
            await session.commit()
        if batch.changed:
            request_relay_sync(deps.settings)
        changed += batch.changed
        if batch.last_id is None:
            break
        after = batch.last_id
    claimed = await _claim(deps, event_id)
    logger.info(
        "location_preference_applied",
        user_id=str(event.user_id),
        preference=preference.value,
        changed=changed,
    )
    return PrivacyOutcome.APPLIED if claimed else PrivacyOutcome.DUPLICATE


Handler = Callable[[ObservationPrivacyDeps, uuid.UUID, DomainEvent], Awaitable[PrivacyOutcome]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    UserLocationPreferenceApplied.event_type: _on_applied,
}


async def handle(
    envelope: Mapping[str, Any], *, deps: ObservationPrivacyDeps | None = None
) -> PrivacyOutcome:
    """Apply one delivered event (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors and for a run that used its time budget.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {OBSERVATION_PRIVACY_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    try:
        return await handler(deps, parsed.event_id, event)
    except RetryRequested:
        raise
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "location_preference_event_retry",
            event_id=str(parsed.event_id),
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
