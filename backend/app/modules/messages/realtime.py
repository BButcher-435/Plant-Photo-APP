"""Multi-process delivery of direct messages: wake-up notices over Redis pub/sub.

PostgreSQL's per-user sync log is the only source of truth; Redis pub/sub only
says "user U's log reached sequence N" so that a WebSocket connection of U
(in any API process) fetches the new entries now instead of at its next
safety poll. A notice's whole payload is that one integer: no body, id, name
or token ever travels through Redis.

* :func:`announce` publishes the notices a use case returned, after its
  commit (one pipelined ``PUBLISH`` per user). Best effort: it never raises
  (a warning ``dm_announce_failed`` with the error type is logged); a lost
  notice only delays delivery until the connection's safety poll.
* :class:`DeliveryHub` (one per API process, created by the application
  lifespan and stored at ``app.state.dm_hub``) owns one dedicated pub/sub
  connection (``CLIENT SETNAME circuif-dmhub-<uuid>``) and one reader task.
  :meth:`DeliveryHub.listen` subscribes to a user's channel (reference
  counted per process) and returns only once Redis confirmed the
  subscription (at most :data:`SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS`). The
  reader reads with a 100 ms timeout and applies queued SUBSCRIBE and
  UNSUBSCRIBE commands between reads. When the connection is lost it
  reconnects with exponential backoff up to ``messages.hub_reconnect_max_seconds``,
  re-subscribes every channel in use and then wakes every local listener
  (their next fetch catches up whatever was published meanwhile).

Channels are namespaced by ``redis.key_prefix`` and carry UUIDv7 user ids, so
parallel test runs and environments sharing a Redis never wake each other.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import deque
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Final, Protocol

import anyio
import structlog
from redis.asyncio import Redis
from redis.asyncio.connection import Connection, ConnectionPool
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app.core.config import Settings
from app.core.redis import redis_manager

__all__ = [
    "SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS",
    "DeliveryHub",
    "LocalConnection",
    "Waker",
    "announce",
    "user_channel",
]

logger = structlog.get_logger(__name__)

SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS: Final = 5.0
# Longest wait of one read: queued (un)subscriptions are applied between reads.
READ_TIMEOUT_SECONDS: Final = 0.1
INITIAL_RECONNECT_DELAY_SECONDS: Final = 0.05
# How long stop() waits for local connections to close after asking them to.
STOP_GRACE_SECONDS: Final = 5.0
_GOING_AWAY_CODE: Final = 1001


def user_channel(prefix: str, user_id: uuid.UUID) -> str:
    """The pub/sub channel of ``user_id``'s sync log."""
    return f"{prefix}:dm:user:{user_id}"


async def announce(
    notices: Mapping[uuid.UUID, int],
    *,
    redis: Redis | None = None,
    key_prefix: str | None = None,
) -> None:
    """Publish ``notices`` (user id -> last sync sequence written); never raises."""
    if not notices:
        return
    try:
        client = redis if redis is not None else redis_manager.client
        prefix = key_prefix if key_prefix is not None else redis_manager.key_prefix
        async with client.pipeline(transaction=False) as pipe:
            for user_id, seq in sorted(notices.items()):
                pipe.publish(user_channel(prefix, user_id), str(seq))
            await pipe.execute()
    except Exception as exc:
        logger.warning("dm_announce_failed", error_type=type(exc).__name__)


class Waker:
    """A coalescing wake-up flag of one listener (nothing is queued).

    :meth:`wake` records that the user's log moved (to at least ``seq``);
    :meth:`nudge` only interrupts a :meth:`wait` (an acknowledgement freed a
    slot of the delivery window). :meth:`consume` reports and clears a
    recorded wake-up.
    """

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._pending = False
        self._seq = 0

    @property
    def seq(self) -> int:
        """The highest sequence announced so far (0 for a wake-up without one)."""
        return self._seq

    def wake(self, seq: int) -> None:
        self._seq = max(self._seq, seq)
        self._pending = True
        self._event.set()

    def nudge(self) -> None:
        self._event.set()

    def consume(self) -> bool:
        """Whether a wake-up was recorded since the last call (and clear it)."""
        pending, self._pending = self._pending, False
        return pending

    async def wait(self, timeout: float) -> bool:  # noqa: ASYNC109 - the contract's signature
        """Wait at most ``timeout`` seconds for a wake-up or a nudge; True if one came."""
        if not self._event.is_set():
            with anyio.move_on_after(max(timeout, 0.0)):
                await self._event.wait()
        signalled = self._event.is_set()
        self._event.clear()
        return signalled


class LocalConnection(Protocol):
    """A WebSocket connection served by this process (closed by :meth:`DeliveryHub.stop`)."""

    def request_close(self, code: int, reason: str) -> None: ...


class DeliveryHub:
    """The process-wide pub/sub reader that wakes local WebSocket connections."""

    def __init__(self, settings: Settings) -> None:
        self._url = settings.redis.url
        self._prefix = settings.redis.key_prefix
        self._socket_timeout = settings.redis.socket_timeout_seconds
        self._reconnect_max = settings.messages.hub_reconnect_max_seconds
        self._name = f"circuif-dmhub-{uuid.uuid4().hex}"
        self._listeners: dict[str, set[Waker]] = {}
        self._confirmations: dict[str, asyncio.Event] = {}
        self._commands: deque[tuple[str, str]] = deque()
        self._connection: Connection | None = None
        self._client_id: int | None = None
        self._ever_connected = False
        self._task: asyncio.Task[None] | None = None
        self._local: set[LocalConnection] = set()
        # Set while no local connection is served (stop() waits for it).
        self._drained = asyncio.Event()
        self._drained.set()
        # Bounds the database sessions the connections of this process open at once.
        self.fetch_limiter = asyncio.Semaphore(settings.messages.ws_fetch_concurrency)

    # --- Introspection --------------------------------------------------------------------

    @property
    def local_connections(self) -> int:
        """WebSocket connections currently served by this process."""
        return len(self._local)

    @property
    def redis_client_id(self) -> int | None:
        """``CLIENT ID`` of the pub/sub connection (``None`` while disconnected)."""
        return self._client_id

    @property
    def subscribed_channels(self) -> frozenset[str]:
        """Channels with at least one local listener."""
        return frozenset(self._listeners)

    # --- Lifecycle ------------------------------------------------------------------------

    async def start(self) -> None:
        """Start the reader task (it connects in the background and keeps reconnecting)."""
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="dm-delivery-hub")

    async def stop(self) -> None:
        """Close local connections with 1001, then stop the reader and its connection."""
        for connection in list(self._local):
            connection.request_close(_GOING_AWAY_CODE, "going_away")
        if self._local:
            with anyio.move_on_after(STOP_GRACE_SECONDS):
                await self._drained.wait()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._drop_connection()

    @contextlib.contextmanager
    def register(self, connection: LocalConnection) -> Iterator[None]:
        """Count ``connection`` as served by this process while the block runs."""
        self._local.add(connection)
        self._drained.clear()
        try:
            yield
        finally:
            self._local.discard(connection)
            if not self._local:
                self._drained.set()

    # --- Listening ------------------------------------------------------------------------

    def listen(self, user_id: uuid.UUID) -> AbstractAsyncContextManager[Waker]:
        """Subscribe to ``user_id``'s channel while the block runs; yields the listener's waker.

        Returns once Redis confirmed the subscription, or after
        :data:`SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS` (logged as
        ``dm_hub_subscribe_slow``; the safety poll covers the gap).
        """
        return self._listen(user_channel(self._prefix, user_id))

    @contextlib.asynccontextmanager
    async def _listen(self, channel: str) -> AsyncIterator[Waker]:
        waker = Waker()
        listeners = self._listeners.setdefault(channel, set())
        if not listeners:
            self._confirmations[channel] = asyncio.Event()
            self._commands.append(("SUBSCRIBE", channel))
        listeners.add(waker)
        confirmation = self._confirmations.get(channel)
        try:
            if confirmation is not None and not confirmation.is_set():
                with anyio.move_on_after(SUBSCRIBE_CONFIRM_TIMEOUT_SECONDS) as scope:
                    await confirmation.wait()
                if scope.cancelled_caught:
                    logger.warning("dm_hub_subscribe_slow")
            yield waker
        finally:
            listeners.discard(waker)
            if not listeners:
                self._listeners.pop(channel, None)
                self._confirmations.pop(channel, None)
                self._commands.append(("UNSUBSCRIBE", channel))

    def wake_all(self) -> None:
        """Wake every local listener (after a reconnect: notices may have been lost)."""
        for listeners in self._listeners.values():
            for waker in listeners:
                waker.wake(0)

    # --- Reader ---------------------------------------------------------------------------

    def _new_connection(self) -> Connection:
        # A connection of its own (never a pooled one): it stays in subscribed mode.
        options = ConnectionPool.from_url(self._url).connection_kwargs
        return Connection(
            **{
                **options,
                "socket_timeout": self._socket_timeout,
                "socket_connect_timeout": self._socket_timeout,
                "retry": Retry(NoBackoff(), 0),
                "health_check_interval": 0,
            }
        )

    async def _connect(self) -> None:
        connection = self._new_connection()
        try:
            await connection.connect()  # type: ignore[no-untyped-call]
            await connection.send_command("CLIENT", "SETNAME", self._name)
            await connection.read_response()
            await connection.send_command("CLIENT", "ID")
            client_id = int(await connection.read_response())
            self._commands.clear()
            channels = sorted(self._listeners)
            if channels:
                await connection.send_command("SUBSCRIBE", *channels)
        except BaseException:
            await connection.disconnect(nowait=True)
            raise
        self._connection = connection
        self._client_id = client_id
        reconnected = self._ever_connected
        self._ever_connected = True
        logger.info("dm_hub_connected", reconnected=reconnected)
        if reconnected:
            self.wake_all()

    async def _drop_connection(self) -> None:
        connection, self._connection = self._connection, None
        self._client_id = None
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.disconnect(nowait=True)

    async def _flush_commands(self, connection: Connection) -> None:
        while self._commands:
            command, channel = self._commands.popleft()
            await connection.send_command(command, channel)

    def _handle(self, response: Any) -> None:
        if not isinstance(response, list) or len(response) < 3:
            return
        kind = response[0].decode() if isinstance(response[0], bytes) else str(response[0])
        channel = response[1].decode() if isinstance(response[1], bytes) else str(response[1])
        if kind == "subscribe":
            confirmation = self._confirmations.get(channel)
            if confirmation is not None:
                confirmation.set()
        elif kind == "message":
            listeners = self._listeners.get(channel)
            if not listeners:
                return
            data = response[2]
            try:
                seq = int(data.decode() if isinstance(data, bytes) else data)
            except (TypeError, ValueError):
                seq = 0
            for waker in listeners:
                waker.wake(seq)

    async def _run(self) -> None:
        delay = INITIAL_RECONNECT_DELAY_SECONDS
        while True:
            try:
                if self._connection is None:
                    await self._connect()
                    delay = INITIAL_RECONNECT_DELAY_SECONDS
                connection = self._connection
                assert connection is not None
                await self._flush_commands(connection)
                response = await connection.read_response(
                    timeout=READ_TIMEOUT_SECONDS, disconnect_on_error=False, push_request=True
                )
                if response is not None:
                    self._handle(response)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("dm_hub_connection_lost", error_type=type(exc).__name__)
                await self._drop_connection()
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._reconnect_max)
