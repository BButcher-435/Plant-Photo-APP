"""Support of the Phase 4 end-to-end scenario (``test_phase4_flow.py``, contract 12.4, 15.13).

* :class:`Stack` is the platform as it runs in production: two API server
  processes (``uvicorn app.main:app --workers 1 --ws-max-size 65536``, P1 and
  P2, :func:`tests.servers.uvicorn_server`) and one Celery worker process
  (solo pool, every queue of ``WORKER_QUEUE_NAMES``, no beat) on the test
  database, Redis, vhost and the session's object storage, all with the
  scenario settings of :data:`SCENARIO_ENVIRONMENT` (relay kicks on, account
  erasure without a settle delay, a 1 s WebSocket heartbeat, a 5 s explore
  snapshot, cheap Argon2).
* :class:`Actor` is an account as the mobile app holds it, bound to one API
  process: its credentials and its current tokens.
* :class:`Recorder` performs every HTTP call of the scenario and keeps every
  response body (and every WebSocket frame) with the account that read it,
  so the privacy sweep of step 10 covers all of them: no raw location, no
  EXIF, no original object key, no other user's e-mail, no password or
  refresh-token hash, and after the account deletion none of the deleted
  account's former identity.
* :class:`Socket` is a WebSocket client like the app's: it sends ``hello``
  with the access token, answers every ``ping`` with ``pong``, acknowledges
  every ``events`` frame and records the sync items with their arrival time.
* :class:`Timings` collects the projection waits (polls of at most 10 s)
  and the WebSocket delivery times (send request to frame, at most 2 s).
* Readers of committed state: claimed events, row counts per user, the
  object keys of a media asset and the buckets that still hold them.
"""

# Turkish names: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF003

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

import h3
import httpx
import pytest
import sqlalchemy as sa
from celery import Celery
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.core.storage import Bucket, object_storage
from app.events.models import OutboxEvent, ProcessedEvent
from app.modules.media.models import MediaAsset
from app.workers.celery_app import WORKER_QUEUE_NAMES, celery_app
from tests.factories.auth import DEFAULT_PASSWORD
from tests.integration.e2e.helpers import RawPoint
from tests.integration.events.helpers import purged_queue
from tests.integration.workers.helpers import WorkerProcess, run_worker
from tests.privacy import assert_no_exif_data, assert_no_personal_data
from tests.servers import Server, server_environment, uvicorn_server

API: Final = "/api/v1"

# --- The scenario data ----------------------------------------------------------------------

# Where A's Kızılçam stands (the observation's photo carries this EXIF GPS): Yuntdağ, Manisa.
P_OBS: Final = RawPoint(38.48613, 27.21374, 213.6)
# Where A took the followers-only post photo and the direct-message photo (EXIF only: post and
# message photos never store EXIF and carry no location at all).
P_POST: Final = RawPoint(38.52684, 27.63917, 347.9)
# The submitted point of A's second Kızılçam, whose photo says it was taken at P_FAR, about
# 200 km to the north (the EXIF location consistency rule, contract 16.7).
P_REVIEW: Final = RawPoint(38.39516, 27.30427, 158.3)
P_FAR: Final = RawPoint(40.19583, 27.31927, 96.4)
RAW_POINTS: Final = (P_OBS, P_POST, P_REVIEW, P_FAR)
# A note with a map link (coordinate disclosure: held for review, never published).
MAP_LINK_NOTE: Final = "Flamingolar burada: https://maps.google.com/?q=38.5512,27.4013"
# Kızılçam (Pinus brutia): western and southern Anatolia (approximate box).
PINE_HABITAT_WKT: Final = (
    "MULTIPOLYGON(((26.00 36.00, 33.00 36.00, 33.00 40.50, 26.00 40.50, 26.00 36.00)))"
)
# The contest region: the Manisa plain (contains P_OBS).
MANISA_WKT: Final = (
    "MULTIPOLYGON(((27.20 38.45, 27.80 38.45, 27.80 38.80, 27.20 38.80, 27.20 38.45)))"
)
GENERALIZED_RESOLUTION: Final = 7

# --- Targets and timings ----------------------------------------------------------------------

# Spec FOG-1 / contract 12.4: every projection within 10 s, every WebSocket delivery within 2 s.
PROJECTION_TARGET_SECONDS: Final = 10.0
WS_DELIVERY_TARGET_SECONDS: Final = 2.0
SCENARIO_BUDGET_SECONDS: Final = 120.0
HEARTBEAT_SECONDS: Final = 1.0
# A socket of a frozen account closes at the next heartbeat (plus one beat of slack for the
# principal re-validation round trip).
SOCKET_CLOSE_TARGET_SECONDS: Final = 2 * HEARTBEAT_SECONDS + 1.0
# How long a socket must stay silent to count as receiving nothing.
QUIET_SECONDS: Final = 1.5
POLL_SECONDS: Final = 0.1

# The settings of both API servers and the worker (contract 15.13).
SCENARIO_ENVIRONMENT: Final[Mapping[str, str]] = {
    "CIRCUIF_ACCOUNT__ERASURE_SETTLE_SECONDS": "0",
    "CIRCUIF_MESSAGES__WS_HEARTBEAT_SECONDS": str(int(HEARTBEAT_SECONDS)),
    "CIRCUIF_MESSAGES__WS_IDLE_TIMEOUT_SECONDS": "2",
    "CIRCUIF_MESSAGES__WS_SAFETY_POLL_SECONDS": "2",
    "CIRCUIF_FEED__EXPLORE_SNAPSHOT_TTL_SECONDS": "5",
    "CIRCUIF_OUTBOX__KICK_ON_COMMIT": "true",
    # Cheap Argon2 (accounts register, log in and re-authenticate through the API).
    "CIRCUIF_SECURITY__ARGON2_TIME_COST": "1",
    "CIRCUIF_SECURITY__ARGON2_MEMORY_COST_KIB": str(8 * 1024),
    "CIRCUIF_SECURITY__ARGON2_PARALLELISM": "1",
}
# Log events of a worker or server that failed to do its job.
PROCESS_FAILURES: Final = (
    "Traceback",
    "raised unexpected",
    "task_rejected",
    "worker_runtime_init_failed",
    "outbox_relay_failed",
    "verification_task_failed",
)


def generalized_location(point: RawPoint) -> dict[str, Any]:
    """The public representation of a generalized observation at ``point``: its res-7 cell."""
    cell = h3.latlng_to_cell(point.latitude, point.longitude, GENERALIZED_RESOLUTION)
    latitude, longitude = h3.cell_to_latlng(cell)
    return {
        "visibility": "generalized",
        "latitude": pytest.approx(latitude),
        "longitude": pytest.approx(longitude),
        "public_altitude_m": None,
        "cell": {"h3": cell, "resolution": GENERALIZED_RESOLUTION},
    }


def bbox_around(point: RawPoint, *, half_size: float = 0.05) -> str:
    """A small viewport around ``point`` (map queries)."""
    return (
        f"{point.longitude - half_size},{point.latitude - half_size},"
        f"{point.longitude + half_size},{point.latitude + half_size}"
    )


# --- The processes --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stack:
    """The running platform: two API processes and one worker."""

    p1: Server
    p2: Server
    worker: WorkerProcess
    log_dir: Path

    def logs(self) -> str:
        """Every process's log (diagnostics of a failed wait)."""
        parts = [f"--- worker ---\n{self.worker.log()}"]
        for name in ("p1", "p2"):
            path = self.log_dir / f"{name}.log"
            if path.exists():
                parts.append(f"--- {name} ---\n{path.read_text(errors='replace')}")
        return "\n".join(parts)

    def assert_clean_logs(self, secrets: Iterable[str]) -> None:
        """No failure and nothing private in the processes' logs."""
        log = self.logs()
        for failure in PROCESS_FAILURES:
            assert failure not in log, log
        for secret in secrets:
            assert secret not in log, secret


def scenario_environment(settings: Settings, broker_url: str) -> dict[str, str]:
    """The test environment, the session's buckets and the scenario settings."""
    return {
        **server_environment(settings),
        "CIRCUIF_BROKER__URL": broker_url,
        **SCENARIO_ENVIRONMENT,
    }


@contextlib.contextmanager
def running_stack(settings: Settings, broker_url: str, log_dir: Path) -> Iterator[Stack]:
    """Start the worker (its queues emptied first) and both API processes; stop them after."""
    environment = scenario_environment(settings, broker_url)
    with ExitStack() as stack:
        for queue in WORKER_QUEUE_NAMES:
            stack.enter_context(purged_queue(broker_url, queue))
        worker = stack.enter_context(
            run_worker(
                cast("Celery[Any]", celery_app),
                log_dir,
                env=environment,
                queues=WORKER_QUEUE_NAMES,
                pool="solo",
            )
        )
        servers = [
            stack.enter_context(
                uvicorn_server(
                    settings,
                    log_dir / f"{name}.log",
                    extra_args=["--ws-max-size", "65536"],
                    environment=environment,
                )
            )
            for name in ("p1", "p2")
        ]
        yield Stack(p1=servers[0], p2=servers[1], worker=worker, log_dir=log_dir)


# --- Accounts -------------------------------------------------------------------------------


@dataclass(slots=True)
class Actor:
    """An account as the mobile app holds it, talking to one API process."""

    http: httpx.AsyncClient
    server: Server
    email: str
    password: str
    username: str
    display_name: str | None
    user_id: uuid.UUID
    access_token: str
    refresh_token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}

    def keep_tokens(self, body: Mapping[str, Any]) -> None:
        tokens = body["tokens"]
        self.access_token = tokens["access_token"]
        self.refresh_token = tokens["refresh_token"]


# --- Every response, kept for the privacy sweep ------------------------------------------------


@dataclass(frozen=True, slots=True)
class Recorded:
    """One response body or WebSocket frame: what was asked, by whom, and its position."""

    index: int
    label: str
    viewer_email: str | None
    body: Any


@dataclass(slots=True)
class Recorder:
    """Performs HTTP calls (as an actor or anonymously) and keeps every body and frame."""

    anonymous: httpx.AsyncClient
    records: list[Recorded] = field(default_factory=list)
    emails: set[str] = field(default_factory=set)

    def keep(self, label: str, viewer: Actor | None, body: Any) -> None:
        self.records.append(
            Recorded(len(self.records), label, viewer.email if viewer else None, body)
        )

    @property
    def position(self) -> int:
        """The index the next record gets (a mark for sweeping a part of the scenario)."""
        return len(self.records)

    async def call(
        self,
        method: str,
        path: str,
        *,
        viewer: Actor | None,
        expected: int | None = 200,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        owner: Actor | None = None,
    ) -> httpx.Response:
        """``method path`` as ``viewer`` (``None``: anonymously, on P2); asserts the status
        unless ``expected`` is None and keeps the body, attributed to ``owner`` (the account
        an unauthenticated call is about, e.g. a login) or else to ``viewer``."""
        http = viewer.http if viewer is not None else self.anonymous
        request_headers = dict(viewer.headers if viewer is not None else {})
        request_headers.update(headers or {})
        response = await http.request(
            method,
            f"{API}{path}",
            headers=request_headers or None,
            params=dict(params) if params else None,
            json=json_body,
        )
        if expected is not None:
            assert response.status_code == expected, (
                method,
                path,
                response.status_code,
                response.text,
            )
        body = response.json() if response.content else None
        self.keep(f"{method} {path} -> {response.status_code}", owner or viewer, body)
        return response

    async def get(
        self, path: str, *, viewer: Actor | None, expected: int = 200, **params: Any
    ) -> Any:
        return (
            await self.call("GET", path, viewer=viewer, expected=expected, params=params)
        ).json()

    async def post(
        self,
        path: str,
        *,
        viewer: Actor | None,
        expected: int = 200,
        json_body: Any = None,
        owner: Actor | None = None,
    ) -> Any:
        response = await self.call(
            "POST", path, viewer=viewer, expected=expected, json_body=json_body, owner=owner
        )
        return response.json() if response.content else None

    async def put(self, path: str, *, viewer: Actor | None, expected: int = 200) -> Any:
        response = await self.call("PUT", path, viewer=viewer, expected=expected)
        return response.json() if response.content else None

    async def patch(
        self, path: str, *, viewer: Actor | None, json_body: Any, expected: int = 200
    ) -> Any:
        response = await self.call(
            "PATCH", path, viewer=viewer, expected=expected, json_body=json_body
        )
        return response.json() if response.content else None

    async def delete(self, path: str, *, viewer: Actor | None, expected: int = 204) -> None:
        await self.call("DELETE", path, viewer=viewer, expected=expected)

    def assert_private(self, points: Iterable[RawPoint], *, since: int = 0) -> None:
        """No kept body or frame (from ``since`` on) reveals a raw point, its altitude, EXIF,
        an original object key, another user's e-mail, a password or refresh-token hash."""
        raw = list(points)
        assert self.records
        for record in self.records[since:]:
            others = [email for email in self.emails if email != record.viewer_email]
            try:
                for point in raw:
                    point.assert_not_in(record.body)
                assert_no_exif_data(record.body)
                assert_no_personal_data(record.body, emails=others)
            except AssertionError as exc:
                msg = f"#{record.index} {record.label}: {exc}"
                raise AssertionError(msg) from None

    def assert_absent(self, strings: Iterable[str], *, since: int) -> None:
        """No body or frame kept from ``since`` on holds one of ``strings``."""
        forbidden = [text for text in strings if text]
        for record in self.records[since:]:
            try:
                assert_no_personal_data(record.body, strings=forbidden)
            except AssertionError as exc:
                msg = f"#{record.index} {record.label}: {exc}"
                raise AssertionError(msg) from None


async def register(
    recorder: Recorder,
    http: httpx.AsyncClient,
    server: Server,
    *,
    email: str,
    username: str,
    display_name: str | None,
) -> Actor:
    """Register through the API (201) and log in (the app's first two requests)."""
    response = await http.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": DEFAULT_PASSWORD,
            "username": username,
            "display_name": display_name,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    actor = Actor(
        http=http,
        server=server,
        email=email,
        password=DEFAULT_PASSWORD,
        username=username,
        display_name=display_name,
        user_id=uuid.UUID(body["user"]["id"]),
        access_token=body["tokens"]["access_token"],
        refresh_token=body["tokens"]["refresh_token"],
    )
    recorder.emails.add(email)
    recorder.keep("POST /auth/register -> 201", actor, body)
    await login(recorder, actor)
    return actor


async def login(recorder: Recorder, actor: Actor) -> None:
    """``POST /auth/login``; keeps the new tokens."""
    response = await recorder.call(
        "POST",
        "/auth/login",
        viewer=None,
        json_body={"email": actor.email, "password": actor.password},
        expected=200,
        owner=actor,
    )
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["user"]["id"] == str(actor.user_id)
    actor.keep_tokens(body)


# --- WebSocket clients ----------------------------------------------------------------------


def ws_url(server: Server) -> str:
    return server.base_url.replace("http://", "ws://", 1) + f"{API}/messages/ws"


@dataclass(frozen=True, slots=True)
class Arrival:
    """A sync item and when its frame arrived (``time.perf_counter``)."""

    item: dict[str, Any]
    at: float


class Socket:
    """The app's socket: ``hello``, then pong every ``ping`` and ack every ``events`` frame."""

    def __init__(self, recorder: Recorder, owner: Actor, connection: ClientConnection) -> None:
        self._recorder = recorder
        self._owner = owner
        self._connection = connection
        self.arrivals: list[Arrival] = []
        self.acked: str | None = None
        self.close_code: int | None = None
        self.close_reason: str | None = None
        self.closed_at: float | None = None
        self._changed = asyncio.Event()
        self._reader: asyncio.Task[None] | None = None

    @classmethod
    async def open(
        cls, recorder: Recorder, owner: Actor, *, cursor: str | None = None
    ) -> tuple[Socket, dict[str, Any]]:
        """Connect to the owner's server, authenticate and return the socket and ``ready``."""
        connection = await connect(ws_url(owner.server), proxy=None, open_timeout=10)
        await connection.send(
            json.dumps({"type": "hello", "token": owner.access_token, "cursor": cursor})
        )
        ready = json.loads(await asyncio.wait_for(connection.recv(), 10))
        recorder.keep("WS ready", owner, ready)
        assert ready["type"] == "ready", ready
        socket = cls(recorder, owner, connection)
        socket.acked = ready["cursor"]
        socket._reader = asyncio.create_task(socket._run())
        return socket, ready

    async def _run(self) -> None:
        try:
            async for raw in self._connection:
                frame = json.loads(raw)
                received = time.perf_counter()
                self._recorder.keep(f"WS {frame['type']}", self._owner, frame)
                if frame["type"] == "ping":
                    await self._connection.send(json.dumps({"type": "pong", "ts": frame["ts"]}))
                elif frame["type"] == "events":
                    self.arrivals.extend(Arrival(item, received) for item in frame["items"])
                    await self._connection.send(
                        json.dumps({"type": "ack", "cursor": frame["cursor"]})
                    )
                    self.acked = frame["cursor"]
                self._changed.set()
        except ConnectionClosed:
            pass
        self.close_code = self._connection.close_code
        self.close_reason = self._connection.close_reason
        self.closed_at = time.perf_counter()
        self._changed.set()

    def items(self, kind: str | None = None) -> list[dict[str, Any]]:
        return [
            arrival.item
            for arrival in self.arrivals
            if kind is None or arrival.item["type"] == kind
        ]

    async def wait_for(
        self, predicate: Callable[[dict[str, Any]], bool], *, within: float, what: str
    ) -> Arrival:
        """The first arrival matching ``predicate`` (fails after ``within`` seconds)."""
        try:
            async with asyncio.timeout(within):
                while True:
                    for arrival in self.arrivals:
                        if predicate(arrival.item):
                            return arrival
                    if self.close_code is not None:
                        pytest.fail(f"the socket closed ({self.close_code}) before {what}")
                    self._changed.clear()
                    await self._changed.wait()
        except TimeoutError:
            pytest.fail(f"{what} did not arrive within {within} s: {self.items()}")

    async def wait_closed(self, *, within: float) -> float:
        """Wait until the server closes the socket; returns when it happened."""
        try:
            async with asyncio.timeout(within):
                while self.closed_at is None:
                    self._changed.clear()
                    await self._changed.wait()
        except TimeoutError:
            pytest.fail(f"the socket stayed open for {within} s")
        assert self.closed_at is not None
        return self.closed_at

    async def assert_silent(self, seconds: float = QUIET_SECONDS) -> None:
        """No sync item arrives for ``seconds``."""
        before = len(self.arrivals)
        await asyncio.sleep(seconds)
        assert self.arrivals[before:] == [], [arrival.item for arrival in self.arrivals[before:]]

    async def close(self) -> None:
        await self._connection.close()
        if self._reader is not None:
            await asyncio.wait_for(self._reader, 10)


# --- Timings --------------------------------------------------------------------------------


@dataclass(slots=True)
class Timings:
    """Projection waits and WebSocket deliveries of the scenario, in seconds."""

    stack: Stack
    projections: dict[str, float] = field(default_factory=dict)
    deliveries: dict[str, float] = field(default_factory=dict)

    async def projection(
        self,
        what: str,
        condition: Callable[[], Awaitable[bool]],
        *,
        within: float = PROJECTION_TARGET_SECONDS,
    ) -> float:
        """Poll ``condition`` until it holds (at most ``within`` seconds); records the wait."""
        started = time.perf_counter()
        while not await condition():
            if time.perf_counter() - started > within:
                pytest.fail(f"{what} did not happen within {within} s\n{self.stack.logs()}")
            assert self.stack.worker.is_running(), self.stack.logs()
            await asyncio.sleep(POLL_SECONDS)
        elapsed = time.perf_counter() - started
        self.projections[what] = round(elapsed, 3)
        return elapsed

    def delivered(self, what: str, sent_at: float, arrival: Arrival) -> None:
        self.deliveries[what] = round(arrival.at - sent_at, 3)

    @property
    def projection_seconds(self) -> float:
        return max(self.projections.values(), default=0.0)

    @property
    def ws_delivery_seconds_p95(self) -> float:
        ordered = sorted(self.deliveries.values())
        assert ordered, "no WebSocket delivery was measured"
        return ordered[max(1, math.ceil(0.95 * len(ordered))) - 1]


# --- Committed state ------------------------------------------------------------------------


async def claimed_by(session: AsyncSession, event_id: uuid.UUID) -> set[str]:
    """The consumers that claimed ``event_id``."""
    await session.commit()
    consumers = set(
        await session.scalars(
            sa.select(ProcessedEvent.consumer).where(ProcessedEvent.event_id == event_id)
        )
    )
    await session.commit()
    return consumers


async def event_ids(
    session: AsyncSession, *, aggregate_id: uuid.UUID, event_type: str
) -> list[uuid.UUID]:
    """The ids of the aggregate's ``event_type`` events in recording order."""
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


async def scalar(session: AsyncSession, statement: str, **params: Any) -> Any:
    """One value of a read-only SQL statement (committed state)."""
    await session.commit()
    value = await session.scalar(sa.text(statement), params)
    await session.commit()
    return value


# Per-user rows the account erasure removes (table, user column).
ERASED_ROWS: Final = (
    ("user_profiles", "user_id"),
    ("user_settings", "user_id"),
    ("refresh_tokens", "user_id"),
    ("journal_entries", "user_id"),
    ("notifications", "user_id"),
    ("bookmarks", "user_id"),
    ("likes", "user_id"),
    ("comments", "author_id"),
    ("posts", "author_id"),
    ("follows", "follower_id"),
    ("follows", "followee_id"),
    ("user_blocks", "blocker_id"),
    ("user_blocks", "blocked_id"),
    ("user_badges", "user_id"),
    ("contest_participants", "user_id"),
    ("dm_participants", "user_id"),
    ("dm_sync_states", "user_id"),
    ("dm_sync_events", "user_id"),
)


async def count_rows(
    session: AsyncSession, table: str, column: str, values: Iterable[uuid.UUID]
) -> int:
    """How many rows of ``table`` have ``column`` in ``values`` (committed state)."""
    await session.commit()
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(sa.table(table))
        .where(sa.column(column).in_(list(values)))
    )
    await session.commit()
    return int(count or 0)


async def remaining_rows(session: AsyncSession, user_id: uuid.UUID) -> dict[str, int]:
    """``table.column -> rows`` of :data:`ERASED_ROWS` still referencing ``user_id``."""
    counts: dict[str, int] = {}
    for table, column in ERASED_ROWS:
        count = await count_rows(session, table, column, [user_id])
        if count:
            counts[f"{table}.{column}"] = count
    return counts


@dataclass(frozen=True, slots=True)
class MediaObjects:
    """Where a media asset's objects live: its original and its derivatives."""

    media_id: uuid.UUID
    original_key: str
    derivatives: Mapping[str, tuple[Bucket, str]]


async def media_objects(session: AsyncSession, media_id: uuid.UUID) -> MediaObjects:
    """The object keys of ``media_id`` as stored now (before anything is purged)."""
    await session.commit()
    asset = await session.get(MediaAsset, media_id, populate_existing=True)
    await session.commit()
    assert asset is not None
    derivatives = {
        name: (Bucket(location["bucket"]), location["key"])
        for name, location in (asset.variants or {}).items()
    }
    assert derivatives, f"media {media_id} has no derivatives"
    return MediaObjects(media_id, asset.object_key, derivatives)


async def stored_buckets(key: str) -> set[Bucket]:
    """The buckets that hold an object under ``key`` right now."""
    return {
        bucket for bucket in Bucket if await object_storage.head_object(bucket, key) is not None
    }


@dataclass(frozen=True, slots=True)
class MediaState:
    """The lifecycle columns of a media asset (the sensitive ``exif`` only as a flag)."""

    status: str
    attached_at: Any
    original_purged_at: Any
    objects_purged_at: Any
    has_exif: bool


async def media_state(session: AsyncSession, media_id: uuid.UUID) -> MediaState:
    """The media row's lifecycle as committed now."""
    await session.commit()
    row = (
        await session.execute(
            sa.select(
                MediaAsset.status,
                MediaAsset.attached_at,
                MediaAsset.original_purged_at,
                MediaAsset.objects_purged_at,
                MediaAsset.exif,
            ).where(MediaAsset.id == media_id)
        )
    ).one()
    await session.commit()
    # A JSON null counts as no EXIF (the ORM reads it as None, like SQL NULL).
    return MediaState(str(row[0]), row[1], row[2], row[3], row[4] is not None)


async def redis_texts(redis: Redis, pattern: str) -> AsyncIterator[str]:
    """The names of the keys matching ``pattern``."""
    async for key in redis.scan_iter(match=pattern, count=500):
        yield key.decode() if isinstance(key, bytes) else str(key)
