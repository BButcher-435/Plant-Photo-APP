"""Keyset (cursor) pagination with signed, opaque cursors.

List endpoints take ``limit`` (default :data:`DEFAULT_PAGE_LIMIT`, at most
:data:`MAX_PAGE_LIMIT`) and an opaque ``cursor``, and answer
``{"items": [...], "next_cursor": str | null}`` (:class:`CursorPage`).

A cursor is ``base64url(JSON) "." base64url(HMAC-SHA256)``. The JSON holds
the listing's *scope* (e.g. ``"observations.mine"``) and the sort key of the
last item of the page (e.g. ``created_at`` and ``id``). The HMAC key is
derived from the JWT secret with a fixed context string, so cursors cannot
be forged or altered, a cursor of one listing is rejected by another, and
rotating the JWT secret invalidates outstanding cursors. Any malformed,
tampered or foreign cursor is a 422 ``invalid_cursor``, never a database
error. Cursors are not encrypted: they must not contain anything the caller
may not see (sort keys of items already returned to them are fine).

Typical use in a route::

    after = codec.decode_optional(page.cursor, scope=SCOPE, types=(datetime, UUID))
    query = select(Observation).where(Observation.user_id == principal.user_id)
    if after is not None:
        query = query.where(
            keyset_condition((Observation.created_at, Observation.id), after, descending=True)
        )
    query = query.order_by(Observation.created_at.desc(), Observation.id.desc())
    rows = (await session.scalars(query.limit(page.limit + 1))).all()
    items, next_cursor = paginate(
        rows, limit=page.limit, codec=codec, scope=SCOPE, key=lambda o: (o.created_at, o.id)
    )
    return CursorPage[ObservationOut](items=[...], next_cursor=next_cursor)
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any, Final, Generic, TypeVar, cast
from uuid import UUID

import sqlalchemy as sa
from fastapi import Depends, Query, Request
from sqlalchemy.sql.elements import ColumnElement

from app.core import jsoncodec
from app.core.config import SecuritySettings, Settings
from app.core.errors import ValidationError
from app.core.schemas import PublicSchema

DEFAULT_PAGE_LIMIT: Final = 20
MAX_PAGE_LIMIT: Final = 100
MAX_CURSOR_LENGTH: Final = 1024
# Domain separation: the cursor key is useless as a JWT key and vice versa.
CURSOR_KEY_CONTEXT: Final = b"circuif/pagination-cursor/v1"
_SCOPE_MAX_LENGTH = 64

T = TypeVar("T")
R = TypeVar("R")

CursorValue = str | int | float | bool | datetime | UUID


class InvalidCursorError(ValidationError):
    """The cursor is malformed, was altered, or belongs to another listing."""

    default_code = "invalid_cursor"
    default_detail = "The pagination cursor is invalid."


class CursorPage(PublicSchema, Generic[T]):
    """One page of a keyset-paginated listing."""

    items: list[T]
    next_cursor: str | None = None


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    """The strict inverse of :func:`_b64encode`: only its canonical spelling decodes.

    Padding characters, ``+``/``/`` or set unused low bits in the last
    character would otherwise give one cursor several accepted spellings.
    """
    padded = text + "=" * (-len(text) % 4)
    data = base64.b64decode(padded, altchars=b"-_", validate=True)
    if _b64encode(data) != text:
        msg = "not the canonical unpadded base64url spelling"
        raise ValueError(msg)
    return data


def _encode_value(value: CursorValue) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            msg = "cursor datetimes must be timezone-aware"
            raise ValueError(msg)
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        msg = "cursor floats must be finite"
        raise ValueError(msg)
    if isinstance(value, str | int | float | bool):
        return value
    msg = f"unsupported cursor value type {type(value).__name__}"
    raise TypeError(msg)


def _as_datetime(raw: Any) -> datetime:
    parsed = datetime.fromisoformat(raw) if isinstance(raw, str) else None
    if parsed is None or parsed.tzinfo is None:
        raise InvalidCursorError
    return parsed


def _as_uuid(raw: Any) -> UUID:
    if not isinstance(raw, str):
        raise InvalidCursorError
    return UUID(raw)


def _as_exact(expected: type) -> Callable[[Any], CursorValue]:
    def convert(raw: Any) -> CursorValue:
        # bool is an int subclass: neither may stand in for the other.
        if type(raw) is not expected:
            raise InvalidCursorError
        return cast(CursorValue, raw)

    return convert


def _as_float(raw: Any) -> float:
    if type(raw) not in (int, float):
        raise InvalidCursorError
    return float(raw)


_DECODERS: Final[dict[type, Callable[[Any], CursorValue]]] = {
    datetime: _as_datetime,
    UUID: _as_uuid,
    str: _as_exact(str),
    int: _as_exact(int),
    bool: _as_exact(bool),
    float: _as_float,
}


def _decode_value(raw: Any, expected: type) -> CursorValue:
    decoder = _DECODERS.get(expected)
    if decoder is None:
        msg = f"unsupported cursor value type {expected.__name__}"
        raise TypeError(msg)
    try:
        return decoder(raw)
    except ValueError:
        raise InvalidCursorError from None


class CursorCodec:
    """Signs and verifies cursors (see the module docstring)."""

    def __init__(self, key: bytes) -> None:
        if len(key) < hashlib.sha256().digest_size:
            msg = "the cursor key must be at least 32 bytes"
            raise ValueError(msg)
        self._key = key

    @classmethod
    def from_secret(cls, secret: str | bytes) -> CursorCodec:
        """Derive the cursor key from ``secret`` (the JWT secret) and the fixed context."""
        raw = secret.encode() if isinstance(secret, str) else secret
        return cls(hmac.new(raw, CURSOR_KEY_CONTEXT, hashlib.sha256).digest())

    @classmethod
    def from_settings(cls, settings: SecuritySettings) -> CursorCodec:
        return cls.from_secret(settings.jwt_secret.get_secret_value())

    def _sign(self, payload: bytes) -> bytes:
        return hmac.new(self._key, payload, hashlib.sha256).digest()

    def encode(self, scope: str, values: Sequence[CursorValue]) -> str:
        """The cursor that continues ``scope`` after the item with sort key ``values``."""
        if not scope or len(scope) > _SCOPE_MAX_LENGTH:
            msg = f"scope must be 1..{_SCOPE_MAX_LENGTH} characters"
            raise ValueError(msg)
        if not values:
            msg = "a cursor needs at least one sort key value"
            raise ValueError(msg)
        payload = jsoncodec.dumps({"s": scope, "k": [_encode_value(value) for value in values]})
        cursor = f"{_b64encode(payload)}.{_b64encode(self._sign(payload))}"
        if len(cursor) > MAX_CURSOR_LENGTH:
            msg = "the sort key is too long for a cursor"
            raise ValueError(msg)
        return cursor

    def decode(self, cursor: str, *, scope: str, types: Sequence[type]) -> tuple[CursorValue, ...]:
        """The sort key in ``cursor``; :class:`InvalidCursorError` unless it is authentic,
        of ``scope`` and holds exactly ``types``."""
        if not isinstance(cursor, str) or not 0 < len(cursor) <= MAX_CURSOR_LENGTH:
            raise InvalidCursorError
        encoded_payload, separator, encoded_tag = cursor.partition(".")
        if not separator:
            raise InvalidCursorError
        try:
            payload = _b64decode(encoded_payload)
            tag = _b64decode(encoded_tag)
        except (binascii.Error, ValueError):
            raise InvalidCursorError from None
        if not hmac.compare_digest(tag, self._sign(payload)):
            raise InvalidCursorError
        try:
            document = jsoncodec.loads(payload)
        except jsoncodec.JSONDecodeError:
            raise InvalidCursorError from None
        if not isinstance(document, dict) or set(document) != {"s", "k"}:
            raise InvalidCursorError
        values = document["k"]
        if document["s"] != scope or not isinstance(values, list) or len(values) != len(types):
            raise InvalidCursorError
        return tuple(
            _decode_value(raw, expected) for raw, expected in zip(values, types, strict=True)
        )

    def decode_optional(
        self, cursor: str | None, *, scope: str, types: Sequence[type]
    ) -> tuple[CursorValue, ...] | None:
        """:meth:`decode`, or ``None`` for the first page (no cursor)."""
        return None if cursor is None else self.decode(cursor, scope=scope, types=types)


@lru_cache(maxsize=4)
def _codec_for_secret(secret: str) -> CursorCodec:
    return CursorCodec.from_secret(secret)


def cursor_codec(settings: SecuritySettings) -> CursorCodec:
    """The (cached) codec for ``settings``' JWT secret."""
    return _codec_for_secret(settings.jwt_secret.get_secret_value())


async def get_cursor_codec(request: Request) -> CursorCodec:
    """FastAPI dependency: the codec of the application's settings.

    A coroutine although it awaits nothing: FastAPI runs a plain function
    dependency in its thread pool, a thread hop on every request.
    """
    settings: Settings = request.app.state.settings
    return cursor_codec(settings.security)


CursorCodecDep = Annotated[CursorCodec, Depends(get_cursor_codec)]


@dataclass(frozen=True, slots=True)
class PageRequest:
    """``limit`` and ``cursor`` query parameters of a list endpoint."""

    limit: int = DEFAULT_PAGE_LIMIT
    cursor: str | None = None


async def page_request(
    limit: Annotated[
        int, Query(ge=1, le=MAX_PAGE_LIMIT, description="Maximum number of items")
    ] = DEFAULT_PAGE_LIMIT,
    cursor: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=MAX_CURSOR_LENGTH,
            description="Opaque cursor from the previous page's next_cursor",
        ),
    ] = None,
) -> PageRequest:
    """FastAPI dependency parsing the pagination query parameters (a coroutine: no thread
    pool hop, see :func:`get_cursor_codec`)."""
    return PageRequest(limit=limit, cursor=cursor)


PageRequestDep = Annotated[PageRequest, Depends(page_request)]


def keyset_condition(
    columns: Sequence[ColumnElement[Any]],
    values: Sequence[Any],
    *,
    descending: bool = False,
) -> ColumnElement[bool]:
    """Rows strictly after ``values`` in ``ORDER BY columns`` (all ASC or all DESC).

    A row-value comparison ``(c1, c2) > (v1, v2)`` (``<`` when descending),
    which PostgreSQL evaluates with a matching composite index.
    """
    if not columns or len(columns) != len(values):
        msg = "keyset_condition needs one value per column"
        raise ValueError(msg)
    left = sa.tuple_(*columns)
    right = sa.tuple_(
        *(
            sa.literal(value, type_=column.type)
            for column, value in zip(columns, values, strict=True)
        )
    )
    return left < right if descending else left > right


def paginate(
    rows: Sequence[R],
    *,
    limit: int,
    codec: CursorCodec,
    scope: str,
    key: Callable[[R], Sequence[CursorValue]],
) -> tuple[list[R], str | None]:
    """Split rows fetched with ``LIMIT limit + 1`` into the page and its next cursor."""
    page = list(rows[:limit])
    if len(rows) <= limit or not page:
        return page, None
    return page, codec.encode(scope, key(page[-1]))
