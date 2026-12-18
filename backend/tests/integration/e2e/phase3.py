"""Support of the Phase 3 end-to-end flow (``test_phase3_flow.py``).

* Accounts with community roles: :func:`make_moderator` and
  :func:`make_flower_expert` grant the role (and specialty) through the
  administrator CLI and log in again, like an operator would.
* :func:`create_active_contest` creates a contest through the moderator API,
  publishes it and runs the contest lifecycle once, where the beat would.
* :class:`ResponseLog` performs and keeps every Phase 3 API response of a
  scenario, so that all of them can be swept for the raw location at the
  end (:meth:`ResponseLog.assert_private`).
* :class:`InProcessWorkers` plays every worker on demand (the revocation
  flow): the real outbox relay publishes to the test vhost, and the tasks
  the broker delivers on the ``verification``, ``default``, ``fanout`` and
  ``badges`` queues are handed, exactly as delivered, to the verification
  consumer and to the six Phase 3 consumers (agenda, notifications, map,
  badges, feed, contests).
* Readers of committed state: which consumers claimed an event, the outbox
  events of an aggregate, the heatmap rows of a species.
"""

# Turkish place names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001, RUF002, RUF003

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, NamedTuple

import h3
import httpx
import pytest
import sqlalchemy as sa
from kombu import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import EXIT_OK, change_specialty, grant_role
from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.core.redis import redis_manager
from app.events.models import OutboxEvent, ProcessedEvent
from app.events.publisher import CeleryDispatcher, relay_once
from app.modules.agenda import consumers as agenda_consumers
from app.modules.badges import consumers as badge_consumers
from app.modules.badges.rules import default_rule_registry
from app.modules.contests import consumers as contest_consumers
from app.modules.contests.lifecycle import run_lifecycle
from app.modules.feed import consumers as feed_consumers
from app.modules.feed.timeline import TimelineStore
from app.modules.map import consumers as map_consumers
from app.modules.map.models import HeatmapCell
from app.modules.notifications import consumers as notification_consumers
from app.modules.observations.verification.pipeline import (
    HandlingResult,
    VerificationDeps,
    handle_observation_submitted,
)
from app.modules.social.enums import PostKind
from app.modules.social.models import Post
from app.workers.celery_app import (
    AGENDA_TASK_NAME,
    BADGES_TASK_NAME,
    CONTESTS_TASK_NAME,
    FEED_TASK_NAME,
    MAP_TASK_NAME,
    NOTIFICATIONS_TASK_NAME,
    VERIFY_TASK_NAME,
)
from tests.integration.e2e.helpers import API, MobileUser, Platform, RawPoint
from tests.integration.events.helpers import purged_queue, take_messages

# --- The scenario data ----------------------------------------------------------------------

# The contest region: Spil Dağı and the Manisa plain (lon 27.20..27.80, lat 38.45..38.80),
# about 2,000 km². The Anemone's public location (its res-6 cell centre) lies inside.
MANISA_BOX: Final = (27.20, 38.45, 27.80, 38.80)
CONTEST_REGION: Final[dict[str, Any]] = {
    "type": "Polygon",
    "coordinates": [
        [
            [MANISA_BOX[0], MANISA_BOX[1]],
            [MANISA_BOX[2], MANISA_BOX[1]],
            [MANISA_BOX[2], MANISA_BOX[3]],
            [MANISA_BOX[0], MANISA_BOX[3]],
            [MANISA_BOX[0], MANISA_BOX[1]],
        ]
    ],
}
# The contest window opens before the scenario's photo was taken (12 April 2026).
CONTEST_STARTS_AT: Final = datetime(2026, 4, 1, tzinfo=UTC)
SENSITIVE_RESOLUTION: Final = 6
HEATMAP_RESOLUTIONS: Final = (4, 5, 6)

# Who consumes what (app.events.subscriptions).
VERIFIED_CONSUMERS: Final = frozenset(
    {"agenda", "notifications", "map", "badges", "feed", "contests"}
)
DELETED_CONSUMERS: Final = frozenset({"agenda", "map", "feed", "contests"})
REVOKED_CONSUMERS: Final = frozenset({"agenda", "notifications", "map", "feed", "contests"})

# How long a broker queue must stay empty to count as drained (publishes are
# confirmed before relay_once returns, so this only covers delivery).
QUIET_PERIOD_SECONDS: Final = 0.3
POLL_INTERVAL_SECONDS: Final = 0.05


def bbox_around(cell: str, *, half_size: float = 0.05) -> str:
    """A small viewport centred on ``cell`` (the cell under the centre is always queried)."""
    latitude, longitude = h3.cell_to_latlng(cell)
    return (
        f"{longitude - half_size},{latitude - half_size},"
        f"{longitude + half_size},{latitude + half_size}"
    )


def public_cell(point: RawPoint) -> str:
    """The stored (res-6) cell of a sensitive observation at ``point``."""
    return str(h3.latlng_to_cell(point.latitude, point.longitude, SENSITIVE_RESOLUTION))


# --- Accounts -------------------------------------------------------------------------------


async def make_moderator(platform: Platform, user: MobileUser) -> None:
    """An administrator makes ``user`` a moderator (CLI); the user logs in again."""
    assert await grant_role(platform.settings, email=user.email, role=UserRole.MODERATOR) == EXIT_OK
    await user.login()
    account = (await user.me()).json()
    assert account["role"] == "moderator"


async def make_flower_expert(platform: Platform, user: MobileUser) -> None:
    """An administrator makes ``user`` an expert for flowers (CLI); the user logs in again."""
    settings = platform.settings
    assert await grant_role(settings, email=user.email, role=UserRole.EXPERT) == EXIT_OK
    granted = await change_specialty(settings, email=user.email, category="flower", grant=True)
    assert granted == EXIT_OK
    await user.login()
    account = (await user.me()).json()
    assert account["role"] == "expert"
    assert account["specialties"] == ["flower"]


# --- Responses ------------------------------------------------------------------------------


@dataclass(slots=True)
class ResponseLog:
    """Performs API calls and keeps every response body for the privacy sweep."""

    http: httpx.AsyncClient
    bodies: list[tuple[str, Any]] = field(default_factory=list)

    async def call(
        self,
        method: str,
        path: str,
        *,
        viewer: MobileUser | None,
        expected: int = 200,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        """``method path`` as ``viewer`` (``None``: anonymously); asserts the status."""
        response = await self.http.request(
            method,
            f"{API}{path}",
            headers=viewer.headers if viewer is not None else None,
            params=dict(params) if params else None,
            json=json,
        )
        assert response.status_code == expected, (method, path, response.status_code, response.text)
        body = response.json() if response.content else None
        self.bodies.append((f"{method} {path}", body))
        return body

    async def get(
        self,
        path: str,
        *,
        viewer: MobileUser | None,
        expected: int = 200,
        **params: Any,
    ) -> Any:
        return await self.call("GET", path, viewer=viewer, expected=expected, params=params)

    async def post(
        self, path: str, *, viewer: MobileUser | None, expected: int = 200, json: Any = None
    ) -> Any:
        return await self.call("POST", path, viewer=viewer, expected=expected, json=json)

    def assert_private(self, point: RawPoint) -> None:
        """No kept response reveals ``point``, its altitude, EXIF or an original upload."""
        assert self.bodies
        for label, body in self.bodies:
            try:
                point.assert_not_in(body)
            except AssertionError as exc:
                msg = f"{label}: {exc}"
                raise AssertionError(msg) from None


# --- Contests -------------------------------------------------------------------------------


async def create_active_contest(
    platform: Platform,
    responses: ResponseLog,
    moderator: MobileUser,
    *,
    slug: str,
    ends_at: datetime,
    prize_badge_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Create (moderator API), publish and activate (the lifecycle run the beat would
    do) the "Manisa Endemik Flora Haftası": endemic flowers in the Manisa region,
    scored by endemic species. Returns the admin view after publishing."""
    created = await responses.post(
        "/admin/contests",
        viewer=moderator,
        expected=201,
        json={
            "slug": slug,
            "title": "Manisa Endemik Flora Haftası",
            "description": "Spil Dağı'nın endemik çiçeklerini fotoğraflayın.",
            "rules_text": "Yalnızca doğrulanmış, herkese açık gözlemler sayılır.",
            "scoring_rule": "endemic_count",
            "starts_at": CONTEST_STARTS_AT.isoformat(),
            "ends_at": ends_at.isoformat(),
            "categories": ["flower"],
            "region_name": "Manisa (Spil Dağı)",
            "region": CONTEST_REGION,
            "endemic_only": True,
            "prize_badge_id": str(prize_badge_id) if prize_badge_id is not None else None,
        },
    )
    assert created["status"] == "draft"
    published = await responses.post(f"/admin/contests/{created['id']}/publish", viewer=moderator)
    assert published["status"] == "scheduled"
    # The beat's lifecycle tick: the start has passed, so the contest becomes active.
    report = await run_lifecycle(db.sessionmaker, settings=platform.settings)
    assert (report.activated, report.finished, report.finalized) == (1, 0, 0)
    detail = await responses.get(f"/contests/{slug}", viewer=None)
    assert detail["status"] == "active"
    assert detail["me"] is None
    published_view: dict[str, Any] = published
    return published_view


# --- Committed state ------------------------------------------------------------------------


async def claimed_by(session: AsyncSession, event_id: uuid.UUID) -> set[str]:
    """The consumers that claimed ``event_id`` (``processed_events``)."""
    await session.commit()
    consumers = set(
        await session.scalars(
            sa.select(ProcessedEvent.consumer).where(ProcessedEvent.event_id == event_id)
        )
    )
    await session.commit()
    return consumers


async def outbox_event_ids(
    session: AsyncSession, *, aggregate_id: uuid.UUID, event_type: str
) -> list[uuid.UUID]:
    """The ids of ``event_type`` events of the aggregate, in recording order."""
    await session.commit()
    ids = list(
        await session.scalars(
            sa.select(OutboxEvent.id)
            .where(
                OutboxEvent.aggregate_id == str(aggregate_id),
                OutboxEvent.event_type == event_type,
            )
            .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
        )
    )
    await session.commit()
    return ids


async def all_claimed(
    session: AsyncSession, event_ids: Sequence[uuid.UUID], consumers: frozenset[str]
) -> bool:
    """Whether every event of ``event_ids`` was claimed by every consumer of ``consumers``."""
    for event_id in event_ids:
        if not consumers <= await claimed_by(session, event_id):
            return False
    return True


class HeatmapRow(NamedTuple):
    resolution: int
    h3: str
    month: int
    observations: int
    is_sensitive: bool


async def heatmap_rows(session: AsyncSession, species_id: uuid.UUID) -> list[HeatmapRow]:
    """The ``heatmap_cells`` rows of a species, coarsest first."""
    await session.commit()
    rows = (
        await session.execute(
            sa.select(
                HeatmapCell.resolution,
                HeatmapCell.h3_index,
                HeatmapCell.month,
                HeatmapCell.observation_count,
                HeatmapCell.is_sensitive,
            )
            .where(HeatmapCell.species_id == species_id)
            .order_by(HeatmapCell.resolution, HeatmapCell.h3_index)
        )
    ).all()
    await session.commit()
    return [
        HeatmapRow(row.resolution, h3.int_to_str(row.h3_index), row.month, row[3], row.is_sensitive)
        for row in rows
    ]


async def share_post(session: AsyncSession, observation_id: uuid.UUID) -> Post | None:
    """The observation's latest share post (live or deleted), as stored now."""
    await session.commit()
    post = await session.scalar(
        sa.select(Post)
        .where(Post.observation_id == observation_id, Post.kind == PostKind.OBSERVATION)
        .order_by(Post.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    await session.commit()
    return post


def timeline_store(settings: Settings, redis: Any) -> TimelineStore:
    """The feed's key layout over ``redis`` (for reading timelines in assertions)."""
    return TimelineStore(redis, key_prefix=settings.redis.key_prefix, settings=settings.feed)


async def wait_until(
    condition: Callable[[], Awaitable[bool]],
    *,
    within: float,
    what: str,
    diagnostics: Callable[[], str] = lambda: "",
) -> float:
    """Poll ``condition`` until it holds; returns the seconds it took. Fails after ``within``."""
    started = time.perf_counter()
    while not await condition():
        if time.perf_counter() - started > within:
            pytest.fail(f"{what} did not happen within {within} s\n{diagnostics()}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
    return time.perf_counter() - started


# --- Every worker, in process (the revocation flow) -----------------------------------------

CONSUMER_QUEUES: Final = ("default", "fanout", "badges")
VERIFICATION_QUEUE: Final = "verification"


@dataclass(frozen=True, slots=True)
class Delivered:
    """A Phase 3 consumer task the broker delivered and its handler's outcome."""

    task_name: str
    event_type: str
    aggregate_id: str
    outcome: str


Handler = Callable[[dict[str, Any]], Awaitable[object]]


def consumer_handlers(settings: Settings) -> dict[str, Handler]:
    """The six Phase 3 consumers by task name, with the process-wide database and
    Redis (initialised by the app's lifespan) and ``settings``."""
    session_factory = db.sessionmaker
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )
    agenda = agenda_consumers.AgendaDeps(session_factory=session_factory, settings=settings)
    notifications = notification_consumers.NotificationDeps(
        session_factory=session_factory, settings=settings
    )
    heatmap = map_consumers.MapDeps(session_factory=session_factory, settings=settings)
    badges = badge_consumers.BadgeDeps(
        session_factory=session_factory, settings=settings, rules=default_rule_registry()
    )
    feed = feed_consumers.FeedDeps(session_factory=session_factory, settings=settings, store=store)
    contests = contest_consumers.ContestDeps(session_factory=session_factory, settings=settings)

    async def run_agenda(envelope: dict[str, Any]) -> object:
        return await agenda_consumers.handle(envelope, deps=agenda)

    async def run_notifications(envelope: dict[str, Any]) -> object:
        return await notification_consumers.handle(envelope, deps=notifications)

    async def run_map(envelope: dict[str, Any]) -> object:
        return await map_consumers.handle(envelope, deps=heatmap)

    async def run_badges(envelope: dict[str, Any]) -> object:
        return await badge_consumers.handle(envelope, deps=badges)

    async def run_feed(envelope: dict[str, Any]) -> object:
        return await feed_consumers.handle(envelope, deps=feed)

    async def run_contests(envelope: dict[str, Any]) -> object:
        return await contest_consumers.handle(envelope, deps=contests)

    return {
        AGENDA_TASK_NAME: run_agenda,
        NOTIFICATIONS_TASK_NAME: run_notifications,
        MAP_TASK_NAME: run_map,
        BADGES_TASK_NAME: run_badges,
        FEED_TASK_NAME: run_feed,
        CONTESTS_TASK_NAME: run_contests,
    }


@contextmanager
def purged_queues(broker_url: str, names: Sequence[str]) -> Iterator[Connection]:
    """One connection to the test vhost with the task queues ``names`` emptied around the block.

    Earlier tests of the vhost relay events nobody consumed there; they must
    not reach this test's consumers.
    """
    with ExitStack() as stack:
        connections = [stack.enter_context(purged_queue(broker_url, name)) for name in names]
        yield connections[0]


class InProcessWorkers:
    """The relay, the verification consumer and the Phase 3 consumers, run on demand."""

    def __init__(self, settings: Settings, connection: Connection, deps: VerificationDeps) -> None:
        self._settings = settings
        self._connection = connection
        self._deps = deps
        self._handlers = consumer_handlers(settings)

    async def relay(self) -> int:
        """One real relay run; returns the number of outbox rows published."""
        return await relay_once(
            db.sessionmaker,
            CeleryDispatcher(),
            batch_size=self._settings.outbox.relay_batch_size,
            settings=self._settings.outbox,
        )

    async def _take(self, queue: str) -> list[Any]:
        return await asyncio.to_thread(
            take_messages, self._connection, queue, 10_000, QUIET_PERIOD_SECONDS
        )

    async def verify_tasks(self) -> dict[uuid.UUID, dict[str, Any]]:
        """The verify tasks waiting in the ``verification`` queue, by observation id."""
        envelopes: dict[uuid.UUID, dict[str, Any]] = {}
        for message in await self._take(VERIFICATION_QUEUE):
            assert message.headers["task"] == VERIFY_TASK_NAME
            _args, kwargs, _embed = message.decode()
            envelope = kwargs["envelope"]
            envelopes[uuid.UUID(envelope["payload"]["observation_id"])] = envelope
        return envelopes

    async def verify(self, envelope: dict[str, Any]) -> HandlingResult:
        """Run the verification consumer on a delivered envelope (one attempt)."""
        return await handle_observation_submitted(envelope, deps=self._deps)

    async def deliver(self) -> list[Delivered]:
        """Hand every task waiting in the consumer queues to its consumer."""
        delivered: list[Delivered] = []
        for queue in CONSUMER_QUEUES:
            for message in await self._take(queue):
                task_name = message.headers["task"]
                _args, kwargs, _embed = message.decode()
                envelope = kwargs["envelope"]
                outcome = await self._handlers[task_name](envelope)
                delivered.append(
                    Delivered(
                        task_name=task_name,
                        event_type=envelope["event_type"],
                        aggregate_id=envelope["aggregate_id"],
                        outcome=str(outcome),
                    )
                )
        return delivered

    async def settle(self) -> list[Delivered]:
        """Relay and deliver until nothing is left (consumers may record new events,
        e.g. ``badge.awarded``); returns everything delivered."""
        delivered: list[Delivered] = []
        while True:
            published = await self.relay()
            batch = await self.deliver()
            delivered.extend(batch)
            if not published and not batch:
                return delivered
