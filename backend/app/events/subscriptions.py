"""Which consumer tasks receive which domain events.

The outbox relay sends one Celery task per subscription of an event
(:class:`app.events.publisher.CeleryDispatcher`). The queue follows from the
task name (``circuif.<queue>.<task>``, see ``app.workers.celery_app``), and
the task id is derived from the event id and the consumer name, so a
re-published event produces the same task id per consumer. Events without
subscribers are simply marked published.

``consumer`` is also the ``processed_events.consumer`` value the task claims
the event under (:func:`app.events.consumer.claim_event`), so it must stay
stable once events were processed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from app.events.events import EVENT_TYPES

_TASK_NAME = re.compile(r"circuif\.(?P<queue>[a-z][a-z0-9_]*)\.[a-z][a-z0-9_]*")
_CONSUMER_NAME = re.compile(r"[a-z][a-z0-9_.-]{0,127}")


@dataclass(frozen=True, slots=True)
class Subscription:
    """``task_name`` is sent ``kwargs={"envelope": ...}`` for every event of the type."""

    consumer: str
    task_name: str

    def __post_init__(self) -> None:
        if not _CONSUMER_NAME.fullmatch(self.consumer):
            msg = f"invalid consumer name {self.consumer!r}"
            raise ValueError(msg)
        if not _TASK_NAME.fullmatch(self.task_name):
            msg = f"task name {self.task_name!r} must look like circuif.<queue>.<task>"
            raise ValueError(msg)

    @property
    def queue(self) -> str:
        """The queue the task is routed to (by name)."""
        match = _TASK_NAME.fullmatch(self.task_name)
        assert match is not None  # checked in __post_init__
        return match["queue"]


def validate_subscriptions(
    subscriptions: Mapping[str, tuple[Subscription, ...]],
) -> None:
    """Raise if an event type is unknown or a consumer subscribes twice to one event."""
    for event_type, entries in subscriptions.items():
        if event_type not in EVENT_TYPES:
            msg = f"subscription to unknown event type {event_type!r}"
            raise ValueError(msg)
        consumers = [entry.consumer for entry in entries]
        if len(consumers) != len(set(consumers)):
            msg = f"a consumer subscribes twice to {event_type!r}"
            raise ValueError(msg)


SUBSCRIPTIONS: Final[dict[str, tuple[Subscription, ...]]] = {
    "observation.submitted": (
        Subscription("verification", "circuif.verification.verify_observation"),
    ),
    "observation.verified": (
        Subscription("agenda", "circuif.default.agenda"),
        Subscription("notifications", "circuif.default.notifications"),
        Subscription("map", "circuif.default.map"),
        Subscription("badges", "circuif.badges.award"),
        Subscription("feed", "circuif.fanout.feed"),
        Subscription("contests", "circuif.default.contests"),
    ),
    "observation.rejected": (Subscription("notifications", "circuif.default.notifications"),),
    "observation.review_requested": (
        Subscription("notifications", "circuif.default.notifications"),
    ),
    "observation.deleted": (
        Subscription("agenda", "circuif.default.agenda"),
        Subscription("map", "circuif.default.map"),
        Subscription("feed", "circuif.fanout.feed"),
        Subscription("contests", "circuif.default.contests"),
    ),
    "observation.verification_revoked": (
        Subscription("agenda", "circuif.default.agenda"),
        Subscription("notifications", "circuif.default.notifications"),
        Subscription("map", "circuif.default.map"),
        Subscription("feed", "circuif.fanout.feed"),
        Subscription("contests", "circuif.default.contests"),
    ),
    "badge.awarded": (Subscription("notifications", "circuif.default.notifications"),),
    "contest.finalized": (
        Subscription("notifications", "circuif.default.notifications"),
        Subscription("badges", "circuif.badges.award"),
    ),
    # Phase 4 notifications (social, messages, support and announcements).
    "post.liked": (Subscription("notifications", "circuif.default.notifications"),),
    "comment.published": (Subscription("notifications", "circuif.default.notifications"),),
    "follow.created": (
        Subscription("notifications", "circuif.default.notifications"),
        Subscription("feed", "circuif.fanout.feed"),
    ),
    "follow.accepted": (
        Subscription("notifications", "circuif.default.notifications"),
        Subscription("feed", "circuif.fanout.feed"),
    ),
    "message.sent": (Subscription("notifications", "circuif.default.notifications"),),
    "support.ticket_answered": (Subscription("notifications", "circuif.default.notifications"),),
    "announcement.published": (Subscription("notifications", "circuif.default.notifications"),),
    # Phase 4 feed (revision-guarded post states, observation visibility).
    "post.state_changed": (Subscription("feed", "circuif.fanout.feed"),),
    # Phase 4 visibility projections and account management (settings).
    "observation.visibility_changed": (
        Subscription("feed", "circuif.fanout.feed"),
        Subscription("agenda", "circuif.default.agenda"),
        Subscription("map", "circuif.default.map"),
        Subscription("contests", "circuif.default.contests"),
    ),
    "user.location_preference_applied": (
        Subscription("observation_privacy", "circuif.default.observation_privacy"),
    ),
    "user.deleted": (Subscription("account", "circuif.default.account_erasure"),),
}
validate_subscriptions(SUBSCRIPTIONS)


def subscriptions_for(event_type: str) -> tuple[Subscription, ...]:
    """The subscriptions of ``event_type`` (empty when nobody listens)."""
    return SUBSCRIPTIONS.get(event_type, ())
