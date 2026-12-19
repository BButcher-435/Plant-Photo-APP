"""Signed keyset cursors, page parameters and the keyset predicate."""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql

from app.core import jsoncodec
from app.core.config import SecuritySettings, Settings
from app.core.errors import register_exception_handlers
from app.core.pagination import (
    CURSOR_KEY_CONTEXT,
    DEFAULT_PAGE_LIMIT,
    MAX_CURSOR_LENGTH,
    MAX_PAGE_LIMIT,
    CursorCodec,
    CursorCodecDep,
    CursorPage,
    InvalidCursorError,
    PageRequestDep,
    cursor_codec,
    keyset_condition,
    paginate,
)
from app.core.schemas import PublicSchema

_SECRET = "pagination-test-secret-" + "0123456789abcdef" * 2
_SCOPE = "observations.mine"
_TYPES = (datetime, UUID)


@pytest.fixture
def codec() -> CursorCodec:
    return CursorCodec.from_secret(_SECRET)


def _key() -> tuple[datetime, UUID]:
    return datetime(2026, 4, 12, 9, 30, 15, 123456, tzinfo=UTC), uuid4()


def _parts(cursor: str) -> tuple[bytes, str]:
    payload, _, tag = cursor.partition(".")
    return base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)), tag


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_round_trip_restores_the_sort_key(codec: CursorCodec) -> None:
    key = _key()

    cursor = codec.encode(_SCOPE, key)

    assert codec.decode(cursor, scope=_SCOPE, types=_TYPES) == key
    assert codec.decode_optional(None, scope=_SCOPE, types=_TYPES) is None


def test_round_trip_of_every_value_type(codec: CursorCodec) -> None:
    offset = timezone(timedelta(hours=3))
    values = ("Anemone coronaria", 42, 0.5, True, datetime(2026, 1, 1, tzinfo=offset), uuid4())

    cursor = codec.encode("species.browse", values)
    decoded = codec.decode(
        cursor, scope="species.browse", types=(str, int, float, bool, datetime, UUID)
    )

    assert decoded == values


def test_cursor_is_url_safe_and_opaque_but_not_secret(codec: CursorCodec) -> None:
    created_at, item_id = _key()

    cursor = codec.encode(_SCOPE, (created_at, item_id))

    assert set(cursor) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
    payload, _ = _parts(cursor)
    assert jsoncodec.loads(payload) == {"s": _SCOPE, "k": [created_at.isoformat(), str(item_id)]}


def test_key_is_derived_from_the_secret_with_a_fixed_context() -> None:
    expected = hmac.new(_SECRET.encode(), CURSOR_KEY_CONTEXT, hashlib.sha256).digest()
    payload = jsoncodec.dumps({"s": _SCOPE, "k": [1]})
    forged = f"{_b64(payload)}.{_b64(hmac.new(expected, payload, hashlib.sha256).digest())}"

    assert CursorCodec.from_secret(_SECRET).decode(forged, scope=_SCOPE, types=(int,)) == (1,)
    # The raw JWT secret is not the cursor key (domain separation).
    raw_signed = f"{_b64(payload)}.{_b64(hmac.new(_SECRET.encode(), payload, 'sha256').digest())}"
    with pytest.raises(InvalidCursorError):
        CursorCodec.from_secret(_SECRET).decode(raw_signed, scope=_SCOPE, types=(int,))


def test_settings_codec_uses_the_jwt_secret() -> None:
    security = SecuritySettings(jwt_secret=SecretStr(_SECRET))
    cursor = CursorCodec.from_secret(_SECRET).encode(_SCOPE, (1,))

    assert CursorCodec.from_settings(security).decode(cursor, scope=_SCOPE, types=(int,)) == (1,)
    assert cursor_codec(security) is cursor_codec(security)


def test_another_secret_rejects_the_cursor(codec: CursorCodec) -> None:
    cursor = codec.encode(_SCOPE, _key())
    other = CursorCodec.from_secret(_SECRET.upper())

    with pytest.raises(InvalidCursorError):
        other.decode(cursor, scope=_SCOPE, types=_TYPES)


def test_tampered_payload_is_rejected(codec: CursorCodec) -> None:
    created_at, item_id = _key()
    cursor = codec.encode(_SCOPE, (created_at, item_id))
    payload, tag = _parts(cursor)
    earlier = payload.replace(created_at.isoformat().encode(), b"2020-01-01T00:00:00+00:00")

    with pytest.raises(InvalidCursorError) as exc_info:
        codec.decode(f"{_b64(earlier)}.{tag}", scope=_SCOPE, types=_TYPES)

    assert exc_info.value.code == "invalid_cursor"
    assert exc_info.value.status_code == 422


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c[:-1] + ("A" if c[-1] != "A" else "B"),  # flipped tag
        lambda c: c.split(".")[0],  # no tag
        lambda c: c + ".extra",  # extra segment
        lambda c: "!" + c,  # not base64url
        lambda c: c.replace(".", ".."),
        lambda c: "",
        lambda c: "x" * (MAX_CURSOR_LENGTH + 1),
        lambda c: "' OR 1=1 --",
    ],
)
def test_malformed_cursors_are_rejected(codec: CursorCodec, mutate: object) -> None:
    cursor = codec.encode(_SCOPE, _key())

    with pytest.raises(InvalidCursorError):
        codec.decode(mutate(cursor), scope=_SCOPE, types=_TYPES)  # type: ignore[operator]


_BASE64URL_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def test_a_cursor_has_exactly_one_accepted_spelling(codec: CursorCodec) -> None:
    # Regression: the 32-byte tag is 43 characters whose last one carries two
    # unused bits; setting them decoded to the same tag, so "flipping" the last
    # character was accepted about once in 16 cursors.
    cursor = codec.encode(_SCOPE, _key())
    payload, _, tag = cursor.partition(".")
    last = _BASE64URL_ALPHABET.index(tag[-1])
    assert last % 4 == 0  # canonical: the unused low bits are clear
    unused_bit_set = tag[:-1] + _BASE64URL_ALPHABET[last + 1]
    assert base64.urlsafe_b64decode(unused_bit_set + "=") == base64.urlsafe_b64decode(tag + "=")
    variants = [
        f"{payload}.{unused_bit_set}",
        f"{payload}.{tag}=",  # padded
        f"{payload}=.{tag}" if len(payload) % 4 else f"{payload}====.{tag}",
        cursor.replace("-", "+").replace("_", "/"),  # standard alphabet
    ]

    for variant in (variant for variant in variants if variant != cursor):
        with pytest.raises(InvalidCursorError):
            codec.decode(variant, scope=_SCOPE, types=_TYPES)
    assert codec.decode(cursor, scope=_SCOPE, types=_TYPES)


def test_cursor_of_another_listing_is_rejected(codec: CursorCodec) -> None:
    cursor = codec.encode("species.browse", _key())

    with pytest.raises(InvalidCursorError):
        codec.decode(cursor, scope=_SCOPE, types=_TYPES)


def _signed(codec: CursorCodec, document: object) -> str:
    payload = jsoncodec.dumps(document)
    return f"{_b64(payload)}.{_b64(codec._sign(payload))}"


@pytest.mark.parametrize(
    "document",
    [
        {"s": _SCOPE, "k": ["2026-01-01T00:00:00", str(uuid4())]},  # naive datetime
        {"s": _SCOPE, "k": ["yesterday", str(uuid4())]},
        {"s": _SCOPE, "k": ["2026-01-01T00:00:00+00:00", "not-a-uuid"]},
        {"s": _SCOPE, "k": ["2026-01-01T00:00:00+00:00"]},  # too short
        {"s": _SCOPE, "k": [1, 2]},
        {"s": _SCOPE, "k": "2026"},
        {"s": _SCOPE},
        {"s": _SCOPE, "k": [], "x": 1},
        [_SCOPE, []],
    ],
)
def test_authentic_but_ill_typed_cursors_are_rejected(codec: CursorCodec, document: object) -> None:
    with pytest.raises(InvalidCursorError):
        codec.decode(_signed(codec, document), scope=_SCOPE, types=_TYPES)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, int), (1, bool), (1, str), ("1", int), (True, float), ("1.5", float)],
)
def test_scalar_types_are_strict(codec: CursorCodec, value: object, expected: type) -> None:
    with pytest.raises(InvalidCursorError):
        codec.decode(_signed(codec, {"s": _SCOPE, "k": [value]}), scope=_SCOPE, types=(expected,))


def test_encoding_rejects_unusable_keys(codec: CursorCodec) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        codec.encode(_SCOPE, (datetime(2026, 1, 1),))  # noqa: DTZ001 - the point of the test
    with pytest.raises(ValueError, match="finite"):
        codec.encode(_SCOPE, (float("nan"),))
    with pytest.raises(TypeError):
        codec.encode(_SCOPE, (None,))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one"):
        codec.encode(_SCOPE, ())
    with pytest.raises(ValueError, match="scope"):
        codec.encode("", (1,))
    with pytest.raises(ValueError, match="too long"):
        codec.encode(_SCOPE, ("x" * MAX_CURSOR_LENGTH,))


def test_short_keys_are_refused() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        CursorCodec(b"short")


def test_paginate_returns_the_next_cursor_only_when_more_rows_exist(codec: CursorCodec) -> None:
    rows = [(index, f"row-{index}") for index in range(5)]

    page, next_cursor = paginate(rows, limit=4, codec=codec, scope=_SCOPE, key=lambda r: (r[0],))
    assert page == rows[:4]
    assert next_cursor is not None
    assert codec.decode(next_cursor, scope=_SCOPE, types=(int,)) == (3,)

    page, next_cursor = paginate(
        rows[:4], limit=4, codec=codec, scope=_SCOPE, key=lambda r: (r[0],)
    )
    assert page == rows[:4]
    assert next_cursor is None

    assert paginate([], limit=4, codec=codec, scope=_SCOPE, key=lambda r: (r,)) == ([], None)


def _sql(clause: sa.ColumnElement[bool]) -> str:
    return str(clause.compile(dialect=postgresql.dialect()))


def test_keyset_condition_compares_row_values() -> None:
    table = sa.table(
        "observations",
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("id", sa.Uuid()),
    )
    columns = (table.c.created_at, table.c.id)

    ascending = keyset_condition(columns, _key())
    descending = keyset_condition(columns, _key(), descending=True)

    assert _sql(ascending).startswith("(observations.created_at, observations.id) >")
    assert _sql(descending).startswith("(observations.created_at, observations.id) <")
    with pytest.raises(ValueError, match="one value per column"):
        keyset_condition(columns, (1,))


class _Item(PublicSchema):
    n: int


def _paging_app(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    register_exception_handlers(app)

    @app.get("/items", response_model=CursorPage[_Item])
    async def items(page: PageRequestDep, codec: CursorCodecDep) -> CursorPage[_Item]:
        start = 0
        if page.cursor is not None:
            (last,) = codec.decode(page.cursor, scope="items", types=(int,))
            start = int(last) + 1
        rows = [_Item(n=n) for n in range(start, min(start + page.limit + 1, 7))]
        chunk, next_cursor = paginate(
            rows, limit=page.limit, codec=codec, scope="items", key=lambda i: (i.n,)
        )
        return CursorPage[_Item](items=chunk, next_cursor=next_cursor)

    return app


async def test_pages_through_an_endpoint(settings: Settings) -> None:
    transport = httpx.ASGITransport(app=_paging_app(settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        seen: list[int] = []
        cursor: str | None = None
        while True:
            params: dict[str, str | int] = {"limit": 3}
            if cursor is not None:
                params["cursor"] = cursor
            body = (await client.get("/items", params=params)).json()
            seen.extend(item["n"] for item in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break

        default = (await client.get("/items")).json()
        tampered = await client.get("/items", params={"cursor": "abc.def"})
        too_big = await client.get("/items", params={"limit": MAX_PAGE_LIMIT + 1})
        zero = await client.get("/items", params={"limit": 0})

    assert seen == list(range(7))
    assert len(default["items"]) == min(DEFAULT_PAGE_LIMIT, 7)
    assert tampered.status_code == 422
    assert tampered.json()["code"] == "invalid_cursor"
    assert too_big.status_code == 422
    assert zero.status_code == 422
