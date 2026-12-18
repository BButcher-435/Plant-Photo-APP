"""ORM building blocks: UUIDv7 generation and VARCHAR+CHECK enums."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from enum import StrEnum
from itertools import pairwise
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.core import orm
from app.core.db import NAMING_CONVENTION
from app.core.orm import str_enum, uuid7

_MS = 1_000_000


class _Colour(StrEnum):
    LIGHT_GREEN = "light_green"
    DARK_BROWN = "dark_brown"


def test_uuid7_version_and_variant() -> None:
    value = uuid7()

    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_embeds_current_unix_milliseconds() -> None:
    before = time.time_ns() // 1_000_000
    value = uuid7()
    after = time.time_ns() // 1_000_000

    assert before <= value.int >> 80 <= after


def test_uuid7_orders_by_creation_time_across_milliseconds() -> None:
    values = []
    for _ in range(20):
        values.append(uuid7())
        time.sleep(0.002)

    assert sorted(values) == values
    assert sorted(str(value) for value in values) == [str(value) for value in values]


def test_uuid7_is_unique() -> None:
    assert len({uuid7() for _ in range(10_000)}) == 10_000


def test_uuid7_is_strictly_increasing_within_a_millisecond() -> None:
    values = [uuid7() for _ in range(10_000)]
    same_millisecond = sum(1 for a, b in pairwise(values) if a.int >> 80 == b.int >> 80)

    assert all(a < b for a, b in pairwise(values))
    assert all(str(a) < str(b) for a, b in pairwise(values))
    # Most neighbours share their millisecond, so the sub-millisecond ordering
    # (not the timestamp alone) is what the first assertion exercised.
    assert same_millisecond > 1_000


def _fake_clock(monkeypatch: pytest.MonkeyPatch, readings: list[int]) -> None:
    clock: Iterator[int] = iter(readings)
    # Replaces the module's reference only, not the process-wide time.time_ns.
    monkeypatch.setattr(orm, "time", SimpleNamespace(time_ns=lambda: next(clock)))
    # Start from a clean generator state; monkeypatch restores the real one.
    monkeypatch.setattr(orm, "_uuid7_last_payload", 0)


def test_uuid7_encodes_the_sub_millisecond_fraction(monkeypatch: pytest.MonkeyPatch) -> None:
    unix_ms = time.time_ns() // _MS
    _fake_clock(monkeypatch, [unix_ms * _MS + _MS // 2])

    value = uuid7()

    assert value.int >> 80 == unix_ms
    # rand_a = 12-bit fraction of the millisecond: half a millisecond -> 2048.
    assert (value.int >> 64) & 0xFFF == 2048


def test_uuid7_stays_monotonic_when_the_clock_repeats_or_steps_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = time.time_ns()
    _fake_clock(monkeypatch, [now, now, now, now - 5 * _MS, now - 5 * _MS, now + _MS])

    values = [uuid7() for _ in range(6)]

    assert all(a < b for a, b in pairwise(values))
    assert all(value.version == 7 and value.variant == uuid.RFC_4122 for value in values)
    # While the clock lagged, ids kept the newest timestamp instead of going back.
    assert {value.int >> 80 for value in values[:5]} == {now // _MS}
    assert values[5].int >> 80 == now // _MS + 1


def _enum_table() -> sa.Table:
    metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)
    return sa.Table(
        "plants",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("colour", str_enum(_Colour, name="colour"), nullable=False),
    )


def test_str_enum_is_varchar_with_named_check_constraint() -> None:
    ddl = str(CreateTable(_enum_table()).compile(dialect=postgresql.dialect()))

    assert "colour VARCHAR(32) NOT NULL" in ddl
    assert "CONSTRAINT ck_plants_colour CHECK (colour IN ('light_green', 'dark_brown'))" in ddl


def test_str_enum_round_trips_enum_values() -> None:
    column_type = _enum_table().c.colour.type
    assert isinstance(column_type, sa.Enum)

    assert column_type.native_enum is False
    assert column_type.enums == ["light_green", "dark_brown"]
    to_db = column_type.bind_processor(postgresql.dialect())
    from_db = column_type.result_processor(postgresql.dialect(), None)
    assert to_db is not None
    assert from_db is not None
    assert to_db(_Colour.DARK_BROWN) == "dark_brown"
    assert from_db("dark_brown") is _Colour.DARK_BROWN


def test_str_enum_rejects_unknown_values() -> None:
    to_db = _enum_table().c.colour.type.bind_processor(postgresql.dialect())
    assert to_db is not None

    with pytest.raises(LookupError):
        to_db("purple")


def test_str_enum_rejects_values_longer_than_column() -> None:
    with pytest.raises(ValueError, match="longer than 5"):
        str_enum(_Colour, name="colour", length=5)


def test_uuid_in_compiles_to_one_array_parameter_whatever_the_number_of_ids() -> None:
    table = sa.table("posts", sa.column("id", postgresql.UUID(as_uuid=True)))
    few = sa.select(table.c.id).where(orm.uuid_in(table.c.id, [uuid7()]))
    many = sa.select(table.c.id).where(orm.uuid_in(table.c.id, [uuid7() for _ in range(300)]))

    sql = str(many.compile(dialect=postgresql.dialect()))

    assert "= ANY (" in sql
    assert " IN " not in sql
    # One cached statement for any list length (the ids are a bound value).
    assert few._generate_cache_key() == many._generate_cache_key()
