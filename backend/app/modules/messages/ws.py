"""The receive-only WebSocket of direct messages (``/messages/ws``; decisions D28, D30, D33).

The socket only delivers: sending, reading, deleting and reporting stay REST.
Order of a connection (binding):

1. A process already serving ``messages.ws_max_connections_per_process``
   sockets accepts and closes 1013. Then the ``dm-ws-ip`` limiter
   (``client_rate_limit_key``, before authentication): over it 4429.
2. The first client frame must be ``hello {token, cursor}`` within
   ``ws_auth_timeout_seconds`` (else 4408); a malformed one closes 4400. The
   server never reads the query string, cookies, ``Authorization`` or
   ``Sec-WebSocket-Protocol`` for credentials and selects no subprotocol:
   the token is checked by ``auth.dependencies.authenticate_token`` exactly
   like a bearer header (failure 4401).
3. Admission: the ``dm-ws-user`` limiter, then the per-user connection
   registry (a Redis sorted set of connection ids scored by their expiry,
   at most ``ws_max_connections_per_user`` across processes): over either
   4429.
4. ``DeliveryHub.listen`` (confirmed subscription), then the start cursor
   (the ``hello`` cursor: expired 4410, invalid 4422; or the current end of
   the log), then ``ready``, then the backlog, then live delivery.

Delivery and back-pressure: a receiver task parses client frames (``ack``,
``ping``, ``pong``, ``reauth``) and a sender task pulls batches of at most
``ws_batch_size`` log entries after the last sent cursor, in a short database
session under the hub's fetch semaphore, renders them for the user and sends
them as one ``events`` frame, while fewer than ``ws_max_unacked_frames`` are
unacknowledged. Nothing is queued in memory: wake-ups coalesce into a flag.
A full window without an acknowledgement for ``ws_ack_timeout_seconds`` or a
send slower than ``ws_send_timeout_seconds`` closes 4408 (the client resumes
from its last acknowledged cursor). Every ``ws_heartbeat_seconds``: ``ping``;
4408 after ``ws_idle_timeout_seconds`` without a client frame; the principal
is re-validated (logout, freeze, ban, deletion or an expired token end the
socket with 4401 within one heartbeat); the registry entry is refreshed.
Every ``ws_safety_poll_seconds`` (jittered) the log's end is compared with
the last sent entry, so lost wake-ups only delay delivery. No database
connection is held while the socket idles.

Logs: ``dm_ws_opened`` / ``dm_ws_closed`` with the connection id, user id,
close code and duration only.
"""

from __future__ import annotations

import random
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

import anyio
import pydantic
import structlog
from redis.asyncio import Redis
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.core.config import Settings
from app.core.db import db
from app.core.errors import AppError, RateLimitedError
from app.core.limits import enforce_limit, user_limit_key
from app.core.pagination import CursorCodec, InvalidCursorError, cursor_codec
from app.core.redis import redis_manager
from app.core.schemas import PublicSchema
from app.modules.auth.dependencies import Principal, authenticate_token, client_rate_limit_key
from app.modules.messages import service
from app.modules.messages.realtime import DeliveryHub, Waker
from app.modules.messages.rendering import render_sync_events
from app.modules.messages.schemas import (
    CLIENT_FRAME_ADAPTER,
    AckFrame,
    ClientFrame,
    ClientPingFrame,
    ClientPongFrame,
    EventsFrame,
    HelloFrame,
    ReadyFrame,
    ReauthedFrame,
    ReauthFrame,
    ServerPingFrame,
    ServerPongFrame,
    UnreadTotalsOut,
)
from app.modules.messages.sync import (
    SyncCursorExpiredError,
    decode_sync_cursor,
    encode_sync_cursor,
    read_sync_events,
    sync_state,
)

__all__ = [
    "CLOSE_REASONS",
    "IP_LIMITER",
    "USER_LIMITER",
    "CloseReason",
    "ConnectionRegistry",
    "DeliveryConnection",
    "FrameRateGuard",
    "WsCloseError",
    "auth_close_reason",
    "parse_client_frame",
    "serve_websocket",
]

logger = structlog.get_logger(__name__)

IP_LIMITER: Final = "dm-ws-ip"
USER_LIMITER: Final = "dm-ws-user"
_FLOOD_WINDOW_SECONDS: Final = 60.0
# The safety poll interval varies by up to this fraction, so sockets opened
# together do not poll the database together.
_SAFETY_POLL_JITTER: Final = 0.2
# Acknowledged cursors remembered for repeated acks.
_RECENT_ACKS: Final = 64


@dataclass(frozen=True, slots=True)
class CloseReason:
    """A close frame: the code and its stable reason text."""

    code: int
    reason: str


NORMAL: Final = CloseReason(1000, "normal")
GOING_AWAY: Final = CloseReason(1001, "going_away")
BINARY_FRAME: Final = CloseReason(1003, "binary_frame")
FRAME_TOO_LARGE: Final = CloseReason(1009, "frame_too_large")
INTERNAL_ERROR: Final = CloseReason(1011, "internal_error")
AT_CAPACITY: Final = CloseReason(1013, "at_capacity")
MALFORMED_FRAME: Final = CloseReason(4400, "malformed_frame")
UNEXPECTED_FRAME: Final = CloseReason(4400, "unexpected_frame")
NOT_AUTHENTICATED: Final = CloseReason(4401, "not_authenticated")
TOKEN_EXPIRED: Final = CloseReason(4401, "token_expired")
REAUTH_USER_MISMATCH: Final = CloseReason(4401, "reauth_user_mismatch")
AUTH_TIMEOUT: Final = CloseReason(4408, "auth_timeout")
IDLE_TIMEOUT: Final = CloseReason(4408, "idle_timeout")
ACK_TIMEOUT: Final = CloseReason(4408, "ack_timeout")
SEND_TIMEOUT: Final = CloseReason(4408, "send_timeout")
SYNC_CURSOR_EXPIRED: Final = CloseReason(4410, "sync_cursor_expired")
INVALID_CURSOR: Final = CloseReason(4422, "invalid_cursor")
INVALID_ACK: Final = CloseReason(4422, "invalid_ack")
RATE_LIMITED: Final = CloseReason(4429, "rate_limited")
CONNECTION_CAP: Final = CloseReason(4429, "connection_cap")
FLOOD: Final = CloseReason(4429, "flood")

CLOSE_REASONS: Final = (
    NORMAL,
    GOING_AWAY,
    BINARY_FRAME,
    FRAME_TOO_LARGE,
    INTERNAL_ERROR,
    AT_CAPACITY,
    MALFORMED_FRAME,
    UNEXPECTED_FRAME,
    NOT_AUTHENTICATED,
    TOKEN_EXPIRED,
    REAUTH_USER_MISMATCH,
    AUTH_TIMEOUT,
    IDLE_TIMEOUT,
    ACK_TIMEOUT,
    SEND_TIMEOUT,
    SYNC_CURSOR_EXPIRED,
    INVALID_CURSOR,
    INVALID_ACK,
    RATE_LIMITED,
    CONNECTION_CAP,
    FLOOD,
)


class WsCloseError(Exception):
    """Ends the connection with a close frame of ``reason``."""

    def __init__(self, reason: CloseReason) -> None:
        self.reason = reason
        super().__init__(reason.reason)


class _ClientGoneError(Exception):
    """The client disconnected: no close frame is sent any more."""


def auth_close_reason(error: AppError) -> CloseReason:
    """The 4401 close of an authentication failure, reason = the HTTP error code
    (``invalid_token``, ``token_revoked``, ...)."""
    return CloseReason(4401, error.code or NOT_AUTHENTICATED.reason)


def parse_client_frame(message: Mapping[str, Any], *, max_bytes: int) -> ClientFrame:
    """Parse one ``websocket.receive`` message into a client frame.

    A binary frame closes 1003, a text longer than ``max_bytes`` (UTF-8) 1009,
    anything that is not exactly one of the client frames (invalid JSON,
    unknown type, missing or extra fields) 4400.
    """
    if message.get("bytes") is not None:
        raise WsCloseError(BINARY_FRAME)
    text = message.get("text")
    if not isinstance(text, str):
        raise WsCloseError(MALFORMED_FRAME)
    if len(text.encode()) > max_bytes:
        raise WsCloseError(FRAME_TOO_LARGE)
    try:
        return CLIENT_FRAME_ADAPTER.validate_json(text)
    except pydantic.ValidationError:
        raise WsCloseError(MALFORMED_FRAME) from None


class FrameRateGuard:
    """At most ``limit`` client frames per minute on one connection."""

    def __init__(self, limit: int, *, window_seconds: float = _FLOOD_WINDOW_SECONDS) -> None:
        self._limit = limit
        self._window = window_seconds
        self._times: deque[float] = deque()

    def admit(self, now: float) -> bool:
        while self._times and self._times[0] <= now - self._window:
            self._times.popleft()
        if len(self._times) >= self._limit:
            return False
        self._times.append(now)
        return True


# Registry of a user's sockets across processes: a sorted set of connection ids
# scored by their expiry (Redis TIME, ms). Acquire drops expired members and
# adds (or refreshes) the member while fewer than the cap are present.
_ACQUIRE_LUA: Final = """
local key = KEYS[1]
local member = ARGV[1]
local cap = tonumber(ARGV[2])
local ttl_ms = tonumber(ARGV[3])
local now_parts = redis.call('TIME')
local now_ms = tonumber(now_parts[1]) * 1000 + math.floor(tonumber(now_parts[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms)
if not redis.call('ZSCORE', key, member) and redis.call('ZCARD', key) >= cap then
    return 0
end
redis.call('ZADD', key, now_ms + ttl_ms, member)
redis.call('PEXPIRE', key, ttl_ms)
return 1
"""


class ConnectionRegistry:
    """The per-user socket cap across API processes (``{prefix}:dm:ws:{user_id}``)."""

    def __init__(self, redis: Redis, *, key_prefix: str, cap: int, ttl_seconds: float) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._cap = cap
        self._ttl_ms = max(1, int(ttl_seconds * 1000))
        self._script = redis.register_script(_ACQUIRE_LUA)

    def key(self, user_id: uuid.UUID) -> str:
        return f"{self._prefix}:dm:ws:{user_id}"

    async def acquire(self, user_id: uuid.UUID, connection_id: str) -> bool:
        """Add (or refresh) the connection; False when the user is at the cap."""
        admitted = await self._script(
            keys=[self.key(user_id)], args=[connection_id, self._cap, self._ttl_ms]
        )
        return bool(admitted)

    async def release(self, user_id: uuid.UUID, connection_id: str) -> None:
        await self._redis.zrem(self.key(user_id), connection_id)


def _leaves(errors: BaseExceptionGroup[BaseException]) -> list[BaseException]:
    found: list[BaseException] = []
    for error in errors.exceptions:
        if isinstance(error, BaseExceptionGroup):
            found.extend(_leaves(error))
        else:
            found.append(error)
    return found


def _primary_error(errors: BaseExceptionGroup[BaseException]) -> BaseException:
    """The exception that ended a connection's task group: a close request first, then
    the client's disconnect, then anything else."""
    leaves = _leaves(errors)
    for kind in (WsCloseError, _ClientGoneError):
        for error in leaves:
            if isinstance(error, kind):
                return error
    return leaves[0] if leaves else errors


def _jittered(seconds: float) -> float:
    return seconds * (1 + random.uniform(-_SAFETY_POLL_JITTER, _SAFETY_POLL_JITTER))  # noqa: S311


class DeliveryConnection:
    """One WebSocket connection (see the module docstring)."""

    def __init__(self, websocket: WebSocket, *, hub: DeliveryHub, settings: Settings) -> None:
        self._websocket = websocket
        self._hub = hub
        self._settings = settings
        self._policy = settings.messages
        self._codec: CursorCodec = cursor_codec(settings.security)
        self._connection_id = uuid.uuid4().hex
        self._registry = ConnectionRegistry(
            redis_manager.client,
            key_prefix=redis_manager.key_prefix,
            cap=self._policy.ws_max_connections_per_user,
            ttl_seconds=2 * self._policy.ws_idle_timeout_seconds,
        )
        self._send_lock = anyio.Lock()
        self._scope: anyio.CancelScope | None = None
        self._external_close: CloseReason | None = None
        self._principal: Principal | None = None
        self._token = ""
        self._registered = False
        self._waker: Waker | None = None
        self._sent_seq = 0
        self._unacked: OrderedDict[str, int] = OrderedDict()
        self._recent_acks: OrderedDict[str, int] = OrderedDict()
        self._window_full_at: float | None = None
        self._last_client_frame = time.monotonic()
        self._flood = FrameRateGuard(self._policy.ws_frames_per_minute)

    # --- LocalConnection ------------------------------------------------------------------

    def request_close(self, code: int, reason: str) -> None:
        """Close the connection from outside (lifespan shutdown)."""
        self._external_close = CloseReason(code, reason)
        if self._scope is not None:
            self._scope.cancel()

    # --- Lifecycle ------------------------------------------------------------------------

    @property
    def _user_id(self) -> uuid.UUID:
        assert self._principal is not None
        return self._principal.user_id

    async def run(self) -> None:
        """Serve the connection from the handshake to the close frame."""
        started = time.monotonic()
        close: CloseReason | None = NORMAL
        if self._hub.local_connections >= self._policy.ws_max_connections_per_process:
            await self._websocket.accept()
            await self._close(AT_CAPACITY)
            return
        with self._hub.register(self):
            try:
                with anyio.CancelScope() as scope:
                    self._scope = scope
                    if self._external_close is not None:
                        scope.cancel()
                    close = await self._open_and_serve()
                if scope.cancelled_caught:
                    close = self._external_close or GOING_AWAY
            except WsCloseError as error:
                close = error.reason
            except _ClientGoneError:
                close = None
            except Exception as exc:
                logger.error(
                    "dm_ws_failed",
                    connection_id=self._connection_id,
                    error_type=type(exc).__name__,
                )
                close = INTERNAL_ERROR
            finally:
                with anyio.CancelScope(shield=True):
                    if close is not None:
                        await self._close(close)
                    if self._registered:
                        await self._release()
        if self._principal is not None:
            logger.info(
                "dm_ws_closed",
                connection_id=self._connection_id,
                user_id=str(self._user_id),
                close_code=close.code if close is not None else None,
                duration_ms=round((time.monotonic() - started) * 1000),
            )

    async def _close(self, reason: CloseReason) -> None:
        try:
            await self._websocket.close(code=reason.code, reason=reason.reason)
        except (WebSocketDisconnect, RuntimeError, OSError):
            return

    async def _release(self) -> None:
        try:
            await self._registry.release(self._user_id, self._connection_id)
        except Exception as exc:
            logger.warning("dm_ws_release_failed", error_type=type(exc).__name__)

    async def _open_and_serve(self) -> CloseReason:
        try:
            await enforce_limit(
                IP_LIMITER,
                self._policy.ws_ip_connect_limit,
                client_rate_limit_key(self._websocket),
            )
        except RateLimitedError:
            await self._websocket.accept()
            raise WsCloseError(RATE_LIMITED) from None
        await self._websocket.accept()
        hello = await self._receive_hello()
        self._principal = await self._authenticate(hello.token)
        self._token = hello.token
        logger.info("dm_ws_opened", connection_id=self._connection_id, user_id=str(self._user_id))
        try:
            await enforce_limit(
                USER_LIMITER, self._policy.ws_connect_limit, user_limit_key(self._user_id)
            )
        except RateLimitedError:
            raise WsCloseError(RATE_LIMITED) from None
        if not await self._registry.acquire(self._user_id, self._connection_id):
            raise WsCloseError(CONNECTION_CAP)
        self._registered = True
        async with self._hub.listen(self._user_id) as waker:
            self._waker = waker
            await self._start(hello.cursor)
            try:
                async with anyio.create_task_group() as group:
                    group.start_soon(self._receive_loop)
                    group.start_soon(self._send_loop)
            except BaseExceptionGroup as errors:
                raise _primary_error(errors) from None
        return NORMAL

    # --- Handshake ------------------------------------------------------------------------

    async def _receive_message(self) -> Mapping[str, Any]:
        try:
            message = await self._websocket.receive()
        except (WebSocketDisconnect, RuntimeError):
            raise _ClientGoneError from None
        if message["type"] == "websocket.disconnect":
            raise _ClientGoneError
        self._last_client_frame = time.monotonic()
        return message

    async def _receive_hello(self) -> HelloFrame:
        with anyio.move_on_after(self._policy.ws_auth_timeout_seconds) as scope:
            message = await self._receive_message()
        if scope.cancelled_caught:
            raise WsCloseError(AUTH_TIMEOUT)
        frame = parse_client_frame(message, max_bytes=self._policy.ws_max_frame_bytes)
        if not isinstance(frame, HelloFrame):
            raise WsCloseError(MALFORMED_FRAME)
        return frame

    async def _authenticate(self, token: str) -> Principal:
        try:
            return await authenticate_token(self._websocket, token)
        except AppError as error:
            if error.status_code == 401:
                raise WsCloseError(auth_close_reason(error)) from None
            raise

    async def _start(self, cursor: str | None) -> None:
        async with self._hub.fetch_limiter, db.session() as session:
            state = await sync_state(session, self._user_id)
            totals = await service.unread_totals(session, self._user_id)
        if cursor is None:
            start = state.last_seq
        else:
            try:
                start = decode_sync_cursor(self._codec, cursor, user_id=self._user_id)
            except InvalidCursorError:
                raise WsCloseError(INVALID_CURSOR) from None
            if start < state.purged_through_seq:
                raise WsCloseError(SYNC_CURSOR_EXPIRED)
            if start > state.last_seq:
                raise WsCloseError(INVALID_CURSOR)
        self._sent_seq = start
        ready_cursor = encode_sync_cursor(self._codec, self._user_id, start)
        self._remember_ack(ready_cursor, start)
        assert self._principal is not None
        await self._send(
            ReadyFrame(
                cursor=ready_cursor,
                heartbeat_seconds=self._policy.ws_heartbeat_seconds,
                max_unacked=self._policy.ws_max_unacked_frames,
                token_expires_at=self._principal.expires_at,
                unread=UnreadTotalsOut(
                    conversations=totals.conversations, messages=totals.messages
                ),
            )
        )

    # --- Sending --------------------------------------------------------------------------

    async def _send(self, frame: PublicSchema) -> None:
        text = frame.model_dump_json()
        async with self._send_lock:
            with anyio.move_on_after(self._policy.ws_send_timeout_seconds) as scope:
                try:
                    await self._websocket.send_text(text)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    raise _ClientGoneError from None
            if scope.cancelled_caught:
                raise WsCloseError(SEND_TIMEOUT)

    def _remember_ack(self, cursor: str, seq: int) -> None:
        self._recent_acks[cursor] = seq
        while len(self._recent_acks) > _RECENT_ACKS:
            self._recent_acks.popitem(last=False)

    async def _fetch_and_send(self) -> bool:
        """Send the next batch; False when the log had nothing after the last sent entry."""
        async with self._hub.fetch_limiter, db.session() as session:
            try:
                batch = await read_sync_events(
                    session,
                    user_id=self._user_id,
                    after_seq=self._sent_seq,
                    limit=self._policy.ws_batch_size,
                )
            except SyncCursorExpiredError:
                raise WsCloseError(SYNC_CURSOR_EXPIRED) from None
            except InvalidCursorError:
                raise WsCloseError(INVALID_CURSOR) from None
            if not batch.events:
                return False
            items = await render_sync_events(
                session, user_id=self._user_id, events=batch.events, now=datetime.now(UTC)
            )
        cursor = encode_sync_cursor(self._codec, self._user_id, batch.cursor_seq)
        await self._send(EventsFrame(items=items, cursor=cursor))
        self._sent_seq = batch.cursor_seq
        self._unacked[cursor] = batch.cursor_seq
        if len(self._unacked) >= self._policy.ws_max_unacked_frames:
            self._window_full_at = time.monotonic()
        return batch.has_more

    async def _heartbeat(self) -> None:
        if time.monotonic() - self._last_client_frame > self._policy.ws_idle_timeout_seconds:
            raise WsCloseError(IDLE_TIMEOUT)
        principal = self._principal
        assert principal is not None
        if principal.expires_at <= datetime.now(UTC):
            raise WsCloseError(TOKEN_EXPIRED)
        await self._authenticate(self._token)
        if not await self._registry.acquire(self._user_id, self._connection_id):
            raise WsCloseError(CONNECTION_CAP)
        await self._send(ServerPingFrame(ts=time.time()))

    async def _send_loop(self) -> None:
        waker = self._waker
        assert waker is not None
        heartbeat = self._policy.ws_heartbeat_seconds
        next_heartbeat = time.monotonic() + heartbeat
        next_safety_poll = time.monotonic() + _jittered(self._policy.ws_safety_poll_seconds)
        dirty = True
        while True:
            if waker.consume():
                dirty = True
            now = time.monotonic()
            if now >= next_heartbeat:
                await self._heartbeat()
                next_heartbeat = now + heartbeat
            if now >= next_safety_poll:
                async with self._hub.fetch_limiter, db.session() as session:
                    current = await service.current_sync_seq(session, self._user_id)
                if current != self._sent_seq:
                    dirty = True
                next_safety_poll = now + _jittered(self._policy.ws_safety_poll_seconds)
            while dirty and len(self._unacked) < self._policy.ws_max_unacked_frames:
                dirty = await self._fetch_and_send()
            deadline = min(next_heartbeat, next_safety_poll)
            if self._window_full_at is not None:
                ack_deadline = self._window_full_at + self._policy.ws_ack_timeout_seconds
                if time.monotonic() >= ack_deadline:
                    raise WsCloseError(ACK_TIMEOUT)
                deadline = min(deadline, ack_deadline)
            await waker.wait(deadline - time.monotonic())

    # --- Receiving ------------------------------------------------------------------------

    async def _receive_loop(self) -> None:
        while True:
            message = await self._receive_message()
            if not self._flood.admit(time.monotonic()):
                raise WsCloseError(FLOOD)
            frame = parse_client_frame(message, max_bytes=self._policy.ws_max_frame_bytes)
            if isinstance(frame, HelloFrame):
                raise WsCloseError(UNEXPECTED_FRAME)
            if isinstance(frame, AckFrame):
                self._acknowledge(frame.cursor)
            elif isinstance(frame, ClientPingFrame):
                await self._send(ServerPongFrame())
            elif isinstance(frame, ReauthFrame):
                await self._reauthenticate(frame.token)
            else:
                assert isinstance(frame, ClientPongFrame)

    def _acknowledge(self, cursor: str) -> None:
        seq = self._unacked.get(cursor)
        if seq is None:
            if cursor in self._recent_acks:
                return
            raise WsCloseError(INVALID_ACK)
        for sent_cursor, sent_seq in list(self._unacked.items()):
            if sent_seq > seq:
                break
            del self._unacked[sent_cursor]
            self._remember_ack(sent_cursor, sent_seq)
        if len(self._unacked) < self._policy.ws_max_unacked_frames:
            self._window_full_at = None
        else:
            self._window_full_at = time.monotonic()
        assert self._waker is not None
        self._waker.nudge()

    async def _reauthenticate(self, token: str) -> None:
        principal = await self._authenticate(token)
        if principal.user_id != self._user_id:
            raise WsCloseError(REAUTH_USER_MISMATCH)
        self._principal = principal
        self._token = token
        await self._send(ReauthedFrame(token_expires_at=principal.expires_at))


async def serve_websocket(websocket: WebSocket) -> None:
    """Entry point of the ``/messages/ws`` route."""
    settings: Settings = websocket.app.state.settings
    hub: DeliveryHub = websocket.app.state.dm_hub
    await DeliveryConnection(websocket, hub=hub, settings=settings).run()
