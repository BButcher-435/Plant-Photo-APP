"""ORM building blocks shared by every module's models.

Conventions (see ``docs/er-diagram.md``):

* Primary keys are UUIDv7 values generated in the application. Within one
  process they are strictly increasing (``uuid7``), so rows created by one
  unit of work sort in creation order; across processes they are ordered at
  millisecond precision only, so an explicit sequence column is used wherever
  order is part of the data (e.g. ``verification_logs.seq``).
* Every timestamp is ``timestamptz`` and stored in UTC.
* Enumerations are stored as ``VARCHAR`` + ``CHECK`` constraint
  (``str_enum``) instead of native PostgreSQL enum types, so adding a value is
  a plain constraint swap in a migration.
* Geometries use SRID 4326 (WGS84). Spatial (GiST) indexes are declared
  explicitly with ``gist_index`` so that they follow the naming convention.
* Columns holding location-revealing data (raw GPS point, GPS altitude, raw
  EXIF) are declared with ``sensitive_column``: they are *deferred with
  raiseload*, so touching them without an explicit ``undefer()`` raises
  instead of silently loading - a structural guard against leaking raw
  coordinates (FOG-6).
* Stored H3 indexes are tied to their declared resolution by a CHECK
  constraint (``h3_cell_at_resolution_sql``).
"""

from __future__ import annotations

import os
import secrets
import threading
import time
import uuid
from collections.abc import Iterable, Iterator
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, QueryableAttribute, mapped_column

from app.core.geo import SRID_WGS84

SENSITIVE_INFO_KEY = "sensitive"
SENSITIVE_COLUMN_INFO: dict[str, Any] = {SENSITIVE_INFO_KEY: True}

# Names of the columns declared with ``sensitive_column`` (raw GPS point, GPS
# altitude, raw EXIF). A constant rather than a metadata query so that the
# response-schema guard (``app.core.schemas.PublicSchema``) works at import
# time, before every model module is registered; a unit test keeps it equal
# to ``{c.name for c in iter_sensitive_columns(metadata)}``.
SENSITIVE_COLUMN_NAMES: Final = frozenset({"raw_location", "altitude_m", "exif"})

DEFAULT_SRID = SRID_WGS84

# The ``uuid[]`` parameter type of :func:`uuid_in` and :func:`uuid_array_param`.
UUID_ARRAY: Final = ARRAY(PG_UUID(as_uuid=True))

_UUID7_VERSION = 0x7
_UUID_VARIANT_RFC4122 = 0b10
_NANOSECONDS_PER_MILLISECOND = 1_000_000
_RAND_A_BITS = 12
_RAND_B_BITS = 62
_MAX_48_BITS = (1 << 48) - 1
_MAX_12_BITS = (1 << _RAND_A_BITS) - 1
_MAX_62_BITS = (1 << _RAND_B_BITS) - 1
# Random part of the increment used when the clock did not advance (see
# ``uuid7``): small enough never to exhaust rand_b in practice, large enough
# that the next id cannot be guessed from the previous one.
_MONOTONIC_STEP_RANDOM_BITS = 32

# Last value issued by this process, as the 122-bit payload
# ``unix_ms(48) | rand_a(12) | rand_b(62)`` (version and variant bits removed,
# so that "+ n" carries from rand_b into rand_a and the timestamp correctly).
_uuid7_last_payload = 0
_uuid7_lock = threading.Lock()


def _reset_uuid7_state_after_fork() -> None:
    # A forked child (Celery prefork pool) inherits the parent's last payload:
    # if both then took the increment path from the same value they would
    # issue the same id. The child starts a fresh sequence instead, and gets a
    # new lock in case another parent thread held it at fork time.
    global _uuid7_last_payload, _uuid7_lock  # noqa: PLW0603 - per-process generator state
    _uuid7_last_payload = 0
    _uuid7_lock = threading.Lock()


if hasattr(os, "register_at_fork"):  # POSIX only
    os.register_at_fork(after_in_child=_reset_uuid7_state_after_fork)


def uuid7() -> uuid.UUID:
    """Return a UUID version 7 (RFC 9562) that is strictly increasing per process.

    Layout: 48-bit Unix epoch milliseconds | ver(4) | rand_a(12) | var(2) | rand_b(62).

    ``rand_a`` carries the sub-millisecond fraction of the clock (RFC 9562
    section 6.2, method 3), so ids generated in the same millisecond still
    sort in creation order. If the clock has not advanced past the previous
    id (same 1/4096 ms tick, or the system clock stepped backwards), the
    previous value plus a random positive step is used instead, which keeps
    the sequence strictly monotonic without making it guessable.

    UUIDv7 keys keep B-tree inserts append-mostly (unlike UUIDv4), and rows
    written by one unit of work (outbox events, audit rows) sort in the order
    they were created.
    """
    global _uuid7_last_payload  # noqa: PLW0603 - per-process generator state
    now_ns = time.time_ns()
    unix_ms = (now_ns // _NANOSECONDS_PER_MILLISECOND) & _MAX_48_BITS
    sub_ms = ((now_ns % _NANOSECONDS_PER_MILLISECOND) << _RAND_A_BITS) // (
        _NANOSECONDS_PER_MILLISECOND
    )
    payload = (
        (unix_ms << (_RAND_A_BITS + _RAND_B_BITS))
        | (sub_ms << _RAND_B_BITS)
        | secrets.randbits(_RAND_B_BITS)
    )
    with _uuid7_lock:
        if payload <= _uuid7_last_payload:
            payload = _uuid7_last_payload + 1 + secrets.randbits(_MONOTONIC_STEP_RANDOM_BITS)
        _uuid7_last_payload = payload

    unix_ms = payload >> (_RAND_A_BITS + _RAND_B_BITS)
    rand_a = (payload >> _RAND_B_BITS) & _MAX_12_BITS
    rand_b = payload & _MAX_62_BITS
    value = (
        ((unix_ms & _MAX_48_BITS) << 80)
        | (_UUID7_VERSION << 76)
        | (rand_a << 64)
        | (_UUID_VARIANT_RFC4122 << 62)
        | rand_b
    )
    return uuid.UUID(int=value)


def str_enum(enum_cls: type[StrEnum], *, name: str, length: int = 32) -> sa.Enum:
    """VARCHAR + CHECK constraint enum column type.

    ``name`` becomes the CHECK constraint name (``ck_<table>_<name>``); use the
    column name so that two enum columns of one table never collide.
    """
    longest = max(len(member.value) for member in enum_cls)
    if longest > length:
        msg = f"{enum_cls.__name__} has a value longer than {length} characters"
        raise ValueError(msg)
    return sa.Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=length,
        validate_strings=True,
        values_callable=lambda cls: [member.value for member in cls],
    )


def geometry(geometry_type: str, *, srid: int = DEFAULT_SRID) -> Geometry:
    """Geometry column type (index declared separately via ``gist_index``)."""
    return Geometry(geometry_type=geometry_type, srid=srid, spatial_index=False)


def gist_index(table_name: str, column_name: str) -> sa.Index:
    """Explicitly named GiST index for a geometry column."""
    return sa.Index(f"ix_{table_name}_{column_name}", column_name, postgresql_using="gist")


# H3 index bit layout (64 bits): reserved(1) | mode(4) | mode-dependent(3) |
# resolution(4) | base cell(7) | 15 x digit(3). Mode 1 is a cell; vertices
# and directed edges use other modes and are never stored.
_H3_MODE_OFFSET = 59
_H3_RESOLUTION_OFFSET = 52
_H3_FIELD_MASK = 0b1111
_H3_CELL_MODE = 1


def h3_cell_at_resolution_sql(index_column: str, resolution_column: str) -> str:
    """CHECK expression: ``index_column`` holds an H3 cell index whose embedded
    resolution equals ``resolution_column``.

    Guards the privacy bound on sensitive locations: a cell computed at the
    wrong (finer) resolution cannot be stored under a coarser declared one.
    """
    return (
        f"(({index_column} >> {_H3_RESOLUTION_OFFSET}) & {_H3_FIELD_MASK}) = {resolution_column}"
        f" AND (({index_column} >> {_H3_MODE_OFFSET}) & {_H3_FIELD_MASK}) = {_H3_CELL_MODE}"
    )


def uuid_in(
    column: sa.ColumnElement[Any] | QueryableAttribute[Any], ids: Iterable[uuid.UUID]
) -> sa.ColumnElement[bool]:
    """``column = ANY(:ids)`` with a single ``uuid[]`` parameter.

    Means the same as ``column IN (...)`` and uses the same indexes, but the
    statement is compiled (and cached) once whatever the number of ids: an
    expanding ``IN`` list is re-rendered and bound element by element on every
    execution, which costs measurable CPU in the batched lookups of the feed
    and map read paths (hundreds of ids per request).
    """
    return column == sa.any_(sa.bindparam(None, list(ids), type_=UUID_ARRAY))


def uuid_array_param(name: str) -> sa.BindParameter[Any]:
    """A named ``uuid[]`` bind parameter without a value, for statements built once
    at import time (``column == sa.any_(uuid_array_param("ids"))``) and executed
    with ``{name: [ids...]}``.

    A prebuilt statement skips the construction and the cache key generation
    (memoized per statement object) that :func:`uuid_in` pays on every call;
    the hot read paths (feed pages, map points) use it.
    """
    return sa.bindparam(name, type_=UUID_ARRAY)


def sensitive_column(*args: Any, **kwargs: Any) -> Any:
    """``mapped_column`` for location-revealing data (deferred + raiseload).

    Reading such a column requires an explicit ``undefer()`` in the query, so
    serialising an entity loaded the default way can never include it.
    """
    info = dict(kwargs.pop("info", {}) or {})
    info.update(SENSITIVE_COLUMN_INFO)
    return mapped_column(*args, deferred=True, deferred_raiseload=True, info=info, **kwargs)


def iter_sensitive_columns(metadata: sa.MetaData) -> Iterator[sa.Column[Any]]:
    """Yield every column flagged as sensitive in the given metadata."""
    for table in metadata.sorted_tables:
        for column in table.columns:
            if column.info.get(SENSITIVE_INFO_KEY):
                yield column


class UUIDPrimaryKeyMixin:
    """``id`` UUIDv7 primary key."""

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7, sort_order=-100)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        server_default=sa.func.now(), nullable=False, sort_order=100
    )


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        server_default=sa.func.now(), onupdate=sa.func.now(), nullable=False, sort_order=101
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(nullable=True, sort_order=102)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
