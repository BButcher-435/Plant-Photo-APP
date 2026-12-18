"""WebSocket frames: client frame parsing, flood guard, close codes (section 8.8)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.core.security import InvalidTokenError
from app.modules.auth.service import TokenRevokedError
from app.modules.messages.schemas import (
    AckFrame,
    ClientPingFrame,
    ClientPongFrame,
    EventsFrame,
    HelloFrame,
    ReadyFrame,
    ReauthFrame,
    UnreadTotalsOut,
)
from app.modules.messages.ws import (
    CLOSE_REASONS,
    FrameRateGuard,
    WsCloseError,
    _ClientGoneError,
    _primary_error,
    auth_close_reason,
    parse_client_frame,
)

MAX = 8192


def _text(value: Any) -> dict[str, Any]:
    return {"type": "websocket.receive", "text": json.dumps(value)}


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ({"type": "hello", "token": "t"}, HelloFrame),
        ({"type": "hello", "token": "t", "cursor": "c"}, HelloFrame),
        ({"type": "hello", "token": "t", "cursor": None}, HelloFrame),
        ({"type": "ack", "cursor": "c"}, AckFrame),
        ({"type": "ping"}, ClientPingFrame),
        ({"type": "ping", "ts": 1.5}, ClientPingFrame),
        ({"type": "pong"}, ClientPongFrame),
        ({"type": "pong", "ts": 2}, ClientPongFrame),
        ({"type": "reauth", "token": "t"}, ReauthFrame),
    ],
)
def test_every_client_frame_type_parses(frame: dict[str, Any], expected: type) -> None:
    assert isinstance(parse_client_frame(_text(frame), max_bytes=MAX), expected)


@pytest.mark.parametrize(
    "frame",
    [
        {"type": "hello"},
        {"type": "hello", "token": ""},
        {"type": "hello", "token": "t", "extra": True},
        {"type": "ack"},
        {"type": "ack", "cursor": "c", "seq": 3},
        {"type": "ping", "payload": "x"},
        {"type": "reauth"},
        {"type": "send", "body": "hi"},
        {"token": "t"},
        [],
        "hello",
        None,
    ],
)
def test_invalid_frames_close_4400(frame: Any) -> None:
    with pytest.raises(WsCloseError) as raised:
        parse_client_frame(_text(frame), max_bytes=MAX)
    assert (raised.value.reason.code, raised.value.reason.reason) == (4400, "malformed_frame")


def test_invalid_json_binary_and_oversize_frames() -> None:
    with pytest.raises(WsCloseError) as raised:
        parse_client_frame({"type": "websocket.receive", "text": "{oops"}, max_bytes=MAX)
    assert raised.value.reason.code == 4400
    with pytest.raises(WsCloseError) as raised:
        parse_client_frame({"type": "websocket.receive", "bytes": b"\x00"}, max_bytes=MAX)
    assert raised.value.reason.code == 1003
    with pytest.raises(WsCloseError) as raised:
        parse_client_frame({"type": "websocket.receive"}, max_bytes=MAX)
    assert raised.value.reason.code == 4400
    # The bound counts UTF-8 bytes, not characters.
    near = {"type": "ping", "ts": 1}
    padding = " " * (512 - len(json.dumps(near)))
    exact = json.dumps(near) + padding
    assert len(exact.encode()) == 512
    assert isinstance(
        parse_client_frame({"type": "websocket.receive", "text": exact}, max_bytes=512),
        ClientPingFrame,
    )
    multibyte = json.dumps({"type": "hello", "token": "ş" * 300}, ensure_ascii=False)
    assert len(multibyte) < 512 < len(multibyte.encode())
    with pytest.raises(WsCloseError) as raised:
        parse_client_frame({"type": "websocket.receive", "text": multibyte}, max_bytes=512)
    assert (raised.value.reason.code, raised.value.reason.reason) == (1009, "frame_too_large")


def test_the_flood_guard_counts_a_sliding_minute() -> None:
    guard = FrameRateGuard(3, window_seconds=60)
    assert [guard.admit(t) for t in (0.0, 1.0, 2.0)] == [True, True, True]
    assert not guard.admit(3.0)
    assert not guard.admit(59.9)
    assert guard.admit(60.5)
    assert not guard.admit(60.6)


def test_close_codes_are_the_protocols_and_reasons_are_stable_codes() -> None:
    allowed = {1000, 1001, 1003, 1009, 1011, 1013, 4400, 4401, 4408, 4410, 4422, 4429}
    assert {reason.code for reason in CLOSE_REASONS} == allowed
    assert len({(reason.code, reason.reason) for reason in CLOSE_REASONS}) == len(CLOSE_REASONS)
    for reason in CLOSE_REASONS:
        assert reason.reason.replace("_", "").isalnum()
        assert reason.reason == reason.reason.lower()
        assert len(reason.reason.encode()) <= 123  # the WebSocket close reason limit


def test_authentication_failures_close_4401_with_their_error_code() -> None:
    assert auth_close_reason(InvalidTokenError()).code == 4401
    assert auth_close_reason(InvalidTokenError()).reason == "invalid_token"
    assert auth_close_reason(TokenRevokedError()).reason == "token_revoked"


def test_the_primary_error_of_a_task_group() -> None:
    close = WsCloseError(CLOSE_REASONS[0])
    gone = _ClientGoneError()
    other = RuntimeError("boom")
    assert _primary_error(BaseExceptionGroup("g", [other, gone, close])) is close
    assert _primary_error(BaseExceptionGroup("g", [other, BaseExceptionGroup("h", [gone])])) is gone
    assert _primary_error(BaseExceptionGroup("g", [other])) is other


def test_server_frames_are_typed_public_schemas() -> None:
    from datetime import UTC, datetime  # noqa: PLC0415

    ready = ReadyFrame(
        cursor="c",
        heartbeat_seconds=25.0,
        max_unacked=4,
        token_expires_at=datetime(2026, 12, 1, tzinfo=UTC),
        unread=UnreadTotalsOut(conversations=1, messages=2),
    )
    assert json.loads(ready.model_dump_json())["type"] == "ready"
    events = EventsFrame(items=[], cursor="c")
    assert json.loads(events.model_dump_json()) == {"type": "events", "items": [], "cursor": "c"}
