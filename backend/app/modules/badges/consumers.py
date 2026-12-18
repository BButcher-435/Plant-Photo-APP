"""The ``badges`` event consumer: the badge engine awards what users have earned.

Subscribed events (task ``circuif.badges.award``, :mod:`app.workers.badge`):

* ``observation.verified``: if the observation counts as a discovery
  (verified, not deleted and content public when the event is handled), the
  observer's discovery statistics
  (:func:`~app.modules.badges.service.discovery_stats`: distinct verified
  species overall, per category and endemic, verified observations, all of
  content-public observations) and contest wins are loaded and every active
  badge whose rule this event triggers is evaluated
  (:meth:`~app.modules.badges.rules.BadgeRuleRegistry.evaluate`). Awards are
  public, so private and followers-only observations neither count nor
  trigger an evaluation: an award would reveal what they show and when they
  were verified. The statistics count what is verified, public and not
  deleted when the event is handled; the verification that recorded the
  event is committed by then, so the last of several concurrent
  verifications sees them all and no threshold crossing is missed.
* ``contest.finalized``: every winner in the event gets the contest's
  ``prize_badge_id`` (active or not: the contest names it explicitly;
  context key = the contest id for a repeatable badge, ``''`` for a one-off
  one; ``contest_id`` set either way), and the badges whose rule this event
  triggers (``contest_winner``, ``contest_wins_count``, plugins) are
  evaluated with the winner's rank and contest wins
  (``contests.service.count_wins``).

Awards go to active accounts only (frozen, banned and anonymised users get
none). One transaction claims the event (``processed_events``, consumer
:data:`BADGES_CONSUMER`, the first statement: a concurrent duplicate waits
for it and then finds the event claimed), inserts the awards with
``ON CONFLICT (user_id, badge_id, context_key) DO NOTHING`` and records one
``badge.awarded`` per new row (:func:`~app.modules.badges.service.grant_awards`),
so a redelivered event awards nothing twice and a revoked award is never
re-awarded. Right after that commit, if it recorded events, the handler
asks for an immediate outbox relay run (``request_relay_sync``, off the
event loop), like the verification pipeline; the beat tick is the safety
net.

Awards are never revoked automatically when a later deletion or revocation
lowers a count: achievements persist (moderators can revoke an award).

Transient infrastructure errors are re-raised as
:func:`~app.events.consumer.retry_request` (the task retries); envelopes of
events this consumer does not handle are a
:class:`~app.events.consumer.PermanentEventError` (dead-lettered).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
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
from app.events.events import ContestFinalized, DomainEvent, ObservationVerified
from app.events.outbox import CORRELATION_ID_HEADER
from app.events.publisher import request_relay_sync
from app.modules.badges import service
from app.modules.badges.rules import (
    CONTEST_FINALIZED,
    OBSERVATION_VERIFIED,
    BadgeFacts,
    BadgeRuleRegistry,
    CandidateBadge,
    ContestResult,
    EarnedBadge,
    build_rule_registry,
    default_rule_registry,
)
from app.modules.contests import service as contests_service

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (stable once events were processed).
BADGES_CONSUMER: Final = "badges"


class BadgeOutcome(StrEnum):
    """What one delivery did."""

    # The event was claimed and at least one badge was awarded.
    AWARDED = "awarded"
    # The event was claimed without a new award.
    NOTHING_NEW = "nothing_new"
    # Another delivery had already claimed the event.
    DUPLICATE = "duplicate"


RelayKick = Callable[[Settings], object]


@dataclass(frozen=True, slots=True)
class BadgeDeps:
    """What the handler runs against (tests pass their own)."""

    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    rules: BadgeRuleRegistry
    # Blocking relay kick, called in a thread after a commit that recorded events.
    kick_relay: RelayKick = field(default=request_relay_sync)


def build_deps(settings: Settings) -> BadgeDeps:
    """The process-wide database with ``settings`` and the rule registry they configure."""
    return BadgeDeps(
        session_factory=db.sessionmaker, settings=settings, rules=build_rule_registry(settings)
    )


def default_deps() -> BadgeDeps:
    """The process-wide database, settings and rule registry (worker runtime)."""
    return BadgeDeps(
        session_factory=db.sessionmaker, settings=get_settings(), rules=default_rule_registry()
    )


@dataclass(frozen=True, slots=True)
class Delivery:
    """The delivered event's id (claim, causation of awards) and correlation id."""

    event_id: uuid.UUID
    correlation_id: str | None


def _correlation_id(headers: Mapping[str, Any]) -> str | None:
    value = headers.get(CORRELATION_ID_HEADER)
    return value if isinstance(value, str) else None


async def _claim(session: AsyncSession, event_id: uuid.UUID) -> bool:
    """Claim the event before any other write; False (rolled back) if already claimed."""
    if await is_event_claimed(session, BADGES_CONSUMER, event_id):
        return False
    if not await claim_event(session, BADGES_CONSUMER, event_id):
        await session.rollback()
        return False
    return True


async def _commit_awards(
    session: AsyncSession, delivery: Delivery, pending: list[service.PendingAward]
) -> list[service.NewAward]:
    """Insert the awards, record their events and commit (with the claim)."""
    awards = await service.grant_awards(
        session,
        pending,
        source_event_id=delivery.event_id,
        correlation_id=delivery.correlation_id,
    )
    await session.commit()
    return awards


async def _kick_relay(deps: BadgeDeps) -> None:
    """Ask for an immediate relay run (blocking publish, off the event loop); never raises."""
    try:
        await asyncio.to_thread(deps.kick_relay, deps.settings)
    except Exception as exc:
        logger.warning("badge_relay_kick_failed", error_type=type(exc).__name__)


async def _on_verified(
    deps: BadgeDeps, delivery: Delivery, event: DomainEvent
) -> list[service.NewAward] | None:
    if not isinstance(event, ObservationVerified):
        msg = f"the {BADGES_CONSUMER} verified handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if not await _claim(session, delivery.event_id):
            return None
        pending: list[service.PendingAward] = []
        if await service.is_eligible_recipient(
            session, event.user_id
        ) and await service.counts_as_discovery(session, event.observation_id):
            badges = deps.rules.triggered(
                await service.active_candidates(session), OBSERVATION_VERIFIED
            )
            if badges:
                facts = BadgeFacts(
                    user_id=event.user_id,
                    stats=await service.discovery_stats(session, event.user_id),
                    contest=None,
                    contest_wins=await contests_service.count_wins(session, event.user_id),
                )
                pending = [
                    service.PendingAward.of(event.user_id, earned)
                    for earned in deps.rules.evaluate(
                        badges, facts, event_type=OBSERVATION_VERIFIED
                    )
                ]
        return await _commit_awards(session, delivery, pending)


def _prize(prize: CandidateBadge | None, contest_id: uuid.UUID) -> list[EarnedBadge]:
    if prize is None:
        return []
    return [
        EarnedBadge(
            badge_id=prize.id,
            badge_code=prize.code,
            context_key=str(contest_id) if prize.is_repeatable else "",
            contest_id=contest_id,
        )
    ]


async def _on_contest_finalized(
    deps: BadgeDeps, delivery: Delivery, event: DomainEvent
) -> list[service.NewAward] | None:
    if not isinstance(event, ContestFinalized):
        msg = f"the {BADGES_CONSUMER} contest handler got {event.event_type!r}"
        raise PermanentEventError(msg)
    async with deps.session_factory() as session:
        if not await _claim(session, delivery.event_id):
            return None
        prize = None
        if event.prize_badge_id is not None:
            prize = await service.get_candidate(session, event.prize_badge_id)
            if prize is None:
                logger.warning(
                    "contest_prize_badge_missing",
                    contest_id=str(event.contest_id),
                    badge_id=str(event.prize_badge_id),
                )
        badges = deps.rules.triggered(await service.active_candidates(session), CONTEST_FINALIZED)
        pending: list[service.PendingAward] = []
        for winner in event.winners:
            if not await service.is_eligible_recipient(session, winner.user_id):
                continue
            earned = _prize(prize, event.contest_id)
            if badges:
                facts = BadgeFacts(
                    user_id=winner.user_id,
                    stats=None,
                    contest=ContestResult(
                        contest_id=event.contest_id, rank=winner.rank, is_winner=True
                    ),
                    contest_wins=await contests_service.count_wins(session, winner.user_id),
                )
                earned.extend(deps.rules.evaluate(badges, facts, event_type=CONTEST_FINALIZED))
            pending.extend(service.PendingAward.of(winner.user_id, item) for item in earned)
        return await _commit_awards(session, delivery, pending)


Handler = Callable[[BadgeDeps, Delivery, DomainEvent], Awaitable[list[service.NewAward] | None]]

# Event type -> handler. The subscriptions of this consumer
# (app.events.subscriptions) list exactly these event types.
HANDLERS: Final[Mapping[str, Handler]] = {
    ObservationVerified.event_type: _on_verified,
    ContestFinalized.event_type: _on_contest_finalized,
}


async def handle(envelope: Mapping[str, Any], *, deps: BadgeDeps | None = None) -> BadgeOutcome:
    """Award the badges one delivered event earns (see the module docstring).

    Raises :class:`~app.events.consumer.PermanentEventError` for a malformed
    envelope or an event type this consumer does not handle, and
    :class:`~app.workers.runtime.RetryRequested` for transient
    infrastructure errors.
    """
    parsed, event = parse_envelope(envelope)
    handler = HANDLERS.get(parsed.event_type)
    if handler is None:
        msg = f"the {BADGES_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    delivery = Delivery(event_id=parsed.event_id, correlation_id=_correlation_id(parsed.headers))
    try:
        awards = await handler(deps, delivery, event)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning(
            "badge_event_retry",
            event_id=str(parsed.event_id),
            event_type=parsed.event_type,
            error_type=type(exc).__name__,
        )
        raise retry_request(exc, settings=deps.settings.outbox) from None
    if awards is None:
        return BadgeOutcome.DUPLICATE
    if awards:
        await _kick_relay(deps)
    logger.info(
        "badges_evaluated",
        event_id=str(parsed.event_id),
        event_type=parsed.event_type,
        awarded=[award.badge_code for award in awards],
    )
    return BadgeOutcome.AWARDED if awards else BadgeOutcome.NOTHING_NEW
