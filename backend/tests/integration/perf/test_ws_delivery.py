"""WebSocket delivery under load (design contract section 12.5).

Two API processes (P1 and P2, ``uvicorn app.main:app --ws-max-size 65536``,
:func:`tests.servers.uvicorn_server`) on the test database, Redis and object
storage. 50 pairs of members chat in 50 conversations; every member holds one
socket (100 connections), each on the process it posts to. For 30 s every
pair's sender posts one text per second (50 messages per second in all) and
the recipient's socket receives it:

* same process: the sender posts to the process that holds the recipient's
  socket (pairs 0-12 on P1, 25-37 on P2);
* across processes: the recipient's socket is on the other process (pairs
  13-24 and 38-49), so the wake-up travels through the Redis delivery hub.

The time from the send's commit until the recipient's socket received the
message frame is measured. The commit is clocked in the database: for this
test only, a deferred constraint trigger on ``direct_messages`` (it fires at
COMMIT, just before the transaction commits) notes PostgreSQL's clock per
message in a side table (:func:`commit_clock`; PostgreSQL, the servers and
this process share the host's clock). The message's ``created_at`` would
not do: it is the moment the server began handling the send request, before
the pre-checks, the moderation and the send transaction. The send requests'
own latency is reported too (``ws_send_request_*``), with the cores each
process and the machine kept busy (:mod:`tests.integration.perf.cpu`).

Every send must answer 201 and every message must arrive. Targets: p95 <= 1 s
within a process, <= 2 s across processes, asserted hard; only when the CPU
sample shows the single-worker API processes or the machine saturated does a
miss end as an explicit xfail naming the measured numbers and the bottleneck
(contract 12.5). p50/p95/max are printed and recorded as JUnit test-suite
properties (``ws_<group>_<stat>``). The sockets answer every ``ping`` and
acknowledge every ``events`` frame like the app does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.modules.settings.enums import MessagePermission
from tests.factories.messages import create_conversation
from tests.factories.settings import set_user_settings
from tests.integration.perf import cpu
from tests.integration.perf.latency import LatencyLog, report
from tests.integration.perf.seed import create_users
from tests.integration.perf.social_world import PERF_LIMIT, bearer
from tests.servers import Server, uvicorn_server

pytestmark = pytest.mark.slow

API: Final = "/api/v1/messages"
PAIRS: Final = 50
SECONDS: Final = 30
SAME_PROCESS_P95_MS: Final = 1000.0
ACROSS_PROCESSES_P95_MS: Final = 2000.0
# Frames still in flight when the last send answered.
DRAIN_SECONDS: Final = 10.0
POLL_SECONDS: Final = 0.05
# A single-worker API process runs one event loop: at 80 % of its one core the queue of
# ready tasks dominates every latency. The machine at 90 % of its cores has no room left.
SATURATED_CORES: Final = 0.8
MACHINE_SATURATED_CORES: Final = 0.9 * (os.cpu_count() or 1)
SERVER_ENVIRONMENT: Final = {
    # One client sends 50 messages per second from one address: the limits are not
    # under test here (``test_social_latency.py`` keeps the default dm-send limit).
    "CIRCUIF_MESSAGES__SEND_LIMIT__LIMIT": str(PERF_LIMIT),
    "CIRCUIF_MESSAGES__DAILY_SEND_LIMIT__LIMIT": str(PERF_LIMIT),
    "CIRCUIF_MESSAGES__WS_IP_CONNECT_LIMIT__LIMIT": str(PERF_LIMIT),
    "CIRCUIF_OUTBOX__KICK_ON_COMMIT": "false",
}
COMMIT_CLOCK: Final = (
    "CREATE UNLOGGED TABLE perf_message_commits "
    "(message_id uuid PRIMARY KEY, committed_at timestamptz NOT NULL)",
    "CREATE FUNCTION perf_note_message_commit() RETURNS trigger LANGUAGE plpgsql AS $$ "
    "BEGIN INSERT INTO perf_message_commits VALUES (NEW.id, clock_timestamp()); "
    "RETURN NULL; END $$",
    "CREATE CONSTRAINT TRIGGER perf_message_commit AFTER INSERT ON direct_messages "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION perf_note_message_commit()",
)
COMMIT_CLOCK_REMOVAL: Final = (
    "DROP TRIGGER IF EXISTS perf_message_commit ON direct_messages",
    "DROP FUNCTION IF EXISTS perf_note_message_commit()",
    "DROP TABLE IF EXISTS perf_message_commits",
)


def recipient_on_p1(pair: int) -> bool:
    return pair < PAIRS // 2


def same_process(pair: int) -> bool:
    half = PAIRS // 2
    return pair % half < (half + 1) // 2


@dataclass(slots=True)
class Listener:
    """A socket that pongs, acknowledges and records when each message arrived."""

    socket: ClientConnection
    # message id -> when the frame arrived (``time.time()``)
    arrivals: dict[str, float] = field(default_factory=dict)
    closed_code: int | None = None

    async def run(self) -> None:
        try:
            async for raw in self.socket:
                frame = json.loads(raw)
                received = time.time()
                if frame["type"] == "ping":
                    await self.socket.send(json.dumps({"type": "pong", "ts": frame["ts"]}))
                elif frame["type"] == "events":
                    for item in frame["items"]:
                        if item["type"] == "message":
                            self.arrivals.setdefault(item["message"]["id"], received)
                    await self.socket.send(json.dumps({"type": "ack", "cursor": frame["cursor"]}))
        except ConnectionClosed:
            pass
        self.closed_code = self.socket.close_code


async def open_listener(server: Server, token: str) -> tuple[Listener, asyncio.Task[None]]:
    url = server.base_url.replace("http://", "ws://", 1) + f"{API}/ws"
    socket = await connect(url, proxy=None, open_timeout=20)
    await socket.send(json.dumps({"type": "hello", "token": token, "cursor": None}))
    ready = json.loads(await asyncio.wait_for(socket.recv(), 20))
    assert ready["type"] == "ready", ready
    listener = Listener(socket)
    return listener, asyncio.create_task(listener.run())


@dataclass(frozen=True, slots=True)
class Pair:
    index: int
    conversation: str
    sender_token: str
    recipient_token: str


@contextlib.asynccontextmanager
async def commit_clock(session: AsyncSession) -> AsyncIterator[None]:
    """Note the commit moment of every message while the block runs (see the module
    docstring); the trigger, its function and the side table are removed afterwards."""
    for statement in COMMIT_CLOCK:
        await session.execute(sa.text(statement))
    await session.commit()
    try:
        yield
    finally:
        await session.rollback()
        for statement in COMMIT_CLOCK_REMOVAL:
            await session.execute(sa.text(statement))
        await session.commit()


async def commit_times(session: AsyncSession) -> dict[str, float]:
    """Message id -> when its send transaction committed (``time.time()`` scale)."""
    rows = await session.execute(
        sa.text("SELECT message_id, committed_at FROM perf_message_commits")
    )
    return {str(row.message_id): row.committed_at.timestamp() for row in rows}


@contextlib.asynccontextmanager
async def two_servers(settings: Settings, log_dir: Path) -> AsyncIterator[tuple[Server, Server]]:
    with (
        uvicorn_server(
            settings,
            log_dir / "p1.log",
            extra_args=["--ws-max-size", "65536"],
            environment=SERVER_ENVIRONMENT,
        ) as p1,
        uvicorn_server(
            settings,
            log_dir / "p2.log",
            extra_args=["--ws-max-size", "65536"],
            environment=SERVER_ENVIRONMENT,
        ) as p2,
    ):
        yield p1, p2


async def seed_pairs(session: AsyncSession, settings: Settings) -> list[Pair]:
    members = await create_users(session, 2 * PAIRS, prefix="ws")
    for member in members:
        await set_user_settings(
            session, member, messages_from=MessagePermission.EVERYONE, commit=False
        )
    pairs = []
    for index in range(PAIRS):
        sender, recipient = members[2 * index], members[2 * index + 1]
        conversation = await create_conversation(session, sender, recipient, commit=False)
        pairs.append(
            Pair(index, str(conversation.id), bearer(settings, sender), bearer(settings, recipient))
        )
    await session.commit()
    return pairs


class DeliveryRun:
    """The sockets, the senders and what they measured (see the module docstring)."""

    def __init__(self, pairs: list[Pair], p1: Server, p2: Server) -> None:
        self.pairs = pairs
        self.p1, self.p2 = p1, p2
        self.recipients: dict[int, Listener] = {}
        self.sockets: list[Listener] = []
        self.readers: list[asyncio.Task[None]] = []
        self.targets: dict[int, Server] = {}
        # message id -> (pair, seconds the send request took)
        self.sent: dict[str, tuple[int, float]] = {}
        self.failures: list[tuple[int, int, str]] = []

    async def connect(self) -> None:
        """Every member's socket, on the process it posts to (the recipients' on their home)."""
        for pair in self.pairs:
            home, other = (self.p1, self.p2) if recipient_on_p1(pair.index) else (self.p2, self.p1)
            self.targets[pair.index] = home if same_process(pair.index) else other
            for server, token in (
                (home, pair.recipient_token),
                (self.targets[pair.index], pair.sender_token),
            ):
                listener, reader = await open_listener(server, token)
                self.sockets.append(listener)
                self.readers.append(reader)
            self.recipients[pair.index] = self.sockets[-2]

    async def _chat(self, pair: Pair, http: httpx.AsyncClient) -> None:
        # Spread the pairs over the first second so the sends do not all start at once.
        await asyncio.sleep(pair.index / PAIRS)
        path = f"{API}/conversations/{pair.conversation}/messages"
        start = time.perf_counter()
        for tick in range(SECONDS):
            await asyncio.sleep(max(0.0, start + tick - time.perf_counter()))
            began = time.perf_counter()
            response = await http.post(
                path,
                headers={"Authorization": f"Bearer {pair.sender_token}"},
                json={
                    "client_message_id": str(uuid.uuid4()),
                    "kind": "text",
                    "body": f"Mesaj {tick}",
                },
            )
            if response.status_code != 201:
                self.failures.append((pair.index, response.status_code, response.text[:200]))
                continue
            self.sent[response.json()["id"]] = (pair.index, time.perf_counter() - began)

    async def chat(self) -> None:
        """One text per second per pair for :data:`SECONDS` seconds."""
        async with (
            httpx.AsyncClient(base_url=self.p1.base_url, trust_env=False, timeout=30) as http1,
            httpx.AsyncClient(base_url=self.p2.base_url, trust_env=False, timeout=30) as http2,
        ):
            await asyncio.gather(
                *(
                    self._chat(pair, http1 if self.targets[pair.index] is self.p1 else http2)
                    for pair in self.pairs
                )
            )

    def _delivered(self) -> bool:
        return all(
            message in self.recipients[index].arrivals for message, (index, _) in self.sent.items()
        )

    async def close(self) -> None:
        """Wait for the frames in flight (at most :data:`DRAIN_SECONDS`), then close."""
        for _ in range(int(DRAIN_SECONDS / POLL_SECONDS)):
            if self._delivered():
                break
            await asyncio.sleep(POLL_SECONDS)
        await asyncio.gather(*(listener.socket.close() for listener in self.sockets))
        await asyncio.wait_for(asyncio.gather(*self.readers, return_exceptions=True), DRAIN_SECONDS)

    def log(self, committed: dict[str, float]) -> tuple[LatencyLog, int]:
        """The measured delivery (from ``committed``, the commit clock) and send times,
        and the number of undelivered messages."""
        log = LatencyLog()
        missing = 0
        for message, (index, send_seconds) in self.sent.items():
            arrival = self.recipients[index].arrivals.get(message)
            log.add("send_request", send_seconds, 200)
            if arrival is None:
                missing += 1
                continue
            log.add(
                "same_process" if same_process(index) else "across_processes",
                arrival - committed[message],
                200,
            )
        return log, missing


def saturation(cores: dict[str, float]) -> str | None:
    """Why the machine could not keep up, if the CPU sample shows it (else ``None``)."""
    busy = [name for name in ("p1", "p2") if cores.get(name, 0.0) >= SATURATED_CORES]
    if busy or cores.get("machine", 0.0) >= MACHINE_SATURATED_CORES:
        return (
            f"CPU-bound: the single-worker API processes used {cores.get('p1')} and "
            f"{cores.get('p2')} cores of their one core each, the machine "
            f"{cores.get('machine')} of {os.cpu_count()} cores (PostgreSQL "
            f"{cores.get('postgresql')}, the load generator {cores.get('load_generator')}); "
            "every message costs a send transaction of 27 SQL "
            "statements and two socket deliveries (sync-log read and render), so 25 messages "
            "per second and process queue behind each other"
        )
    return None


async def sample_cpu(p1: Server, p2: Server, seconds: float) -> dict[str, float]:
    """Cores used by each API process, the services, this process and the machine."""
    if not cpu.AVAILABLE:
        return {}
    start = {name: cpu.sample(server.process_group) for name, server in (("p1", p1), ("p2", p2))}
    await asyncio.sleep(seconds)
    end = {name: cpu.sample(server.process_group) for name, server in (("p1", p1), ("p2", p2))}
    first = cpu.cores_used(start["p1"], end["p1"])
    second = cpu.cores_used(start["p2"], end["p2"])
    return {**first, "p1": first["server"], "p2": second["server"]}


@pytest.mark.usefixtures("flush_redis")
async def test_messages_reach_the_recipients_socket_within_the_targets(
    session: AsyncSession,
    api_settings: Settings,
    tmp_path: Path,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    pairs = await seed_pairs(session, api_settings)
    async with commit_clock(session):
        async with two_servers(api_settings, tmp_path) as (p1, p2):
            run = DeliveryRun(pairs, p1, p2)
            await run.connect()
            cores, _ = await asyncio.gather(sample_cpu(p1, p2, SECONDS * 0.9), run.chat())
            await run.close()
        committed = await commit_times(session)

    assert not run.failures, run.failures[:5]
    assert len(run.sent) == PAIRS * SECONDS
    # Every stored message was clocked at its commit.
    assert set(run.sent) <= set(committed)
    log, missing = run.log(committed)
    summaries = {summary.kind: summary for summary in log.summaries()}
    print(
        "\n"
        + report(
            summaries.values(),
            record_testsuite_property,
            prefix="ws",
            extra={
                "connections": 2 * PAIRS,
                "messages": len(run.sent),
                "missing": missing,
                **{f"cpu_cores_{name}": value for name, value in cores.items()},
            },
        )
    )
    assert missing == 0
    missed = [
        f"{kind}: p95 {summaries[kind].p95_ms} ms > {target} ms"
        for kind, target in (
            ("same_process", SAME_PROCESS_P95_MS),
            ("across_processes", ACROSS_PROCESSES_P95_MS),
        )
        if summaries[kind].p95_ms > target
    ]
    reason = saturation(cores)
    if missed and reason is not None:
        pytest.xfail(f"contract 12.5 WebSocket targets missed: {'; '.join(missed)}. {reason}")
    assert not missed, f"{missed} (CPU cores busy: {cores})"
