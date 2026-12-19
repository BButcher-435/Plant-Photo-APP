"""JSON encoding and decoding for every internal use of the application.

Problem bodies, Redis caches, JSONB columns, signed cursors, structured logs
and third-party responses all go through :func:`dumps` and :func:`loads`,
which are built on the C accelerated codec of the standard library.

orjson is not used: every release up to and including 3.13.0 has unpatched
memory-safety defects (PYSEC-2026-4403, -4404, -4405, -4406): a list holding
attacker-chosen strings can overflow the output buffer of ``dumps`` and two
object keys with the same 64-bit hash are confused by ``loads``. User text
reaches both (validation error locations, display names in cached cards and
cursor sort keys).

The output matches what the code produced before: compact separators, UTF-8
text, UUIDs as their canonical string, ``datetime``/``date``/``time`` in ISO
8601, enums by value, dataclasses as objects, and (for dictionaries) keys of
those types converted to strings. Unlike the standard library defaults,
``NaN``/``Infinity`` are refused in both directions (they are not JSON) and
every malformed document, invalid UTF-8, excessive nesting and over-long
integers included, raises :class:`JSONDecodeError`.
"""

from __future__ import annotations

import dataclasses
import enum
import json
import uuid
from collections.abc import Callable
from datetime import date, datetime, time
from typing import Any, Final

JSONDecodeError = json.JSONDecodeError

Fallback = Callable[[Any], Any]


def _scalar_text(value: object) -> str | None:
    """The string form of a value JSON has no type for, or ``None`` if unsupported."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return None


def _default(value: object) -> Any:
    text = _scalar_text(value)
    if text is not None:
        return text
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    msg = f"Type is not JSON serializable: {type(value).__name__}"
    raise TypeError(msg)


def _key(key: object) -> object:
    if isinstance(key, str | int | float | bool) or key is None:
        return key
    text = _scalar_text(key)
    if text is not None:
        return text
    if isinstance(key, enum.Enum):
        return _key(key.value)
    msg = f"Dict key of type {type(key).__name__} has no JSON form"
    raise TypeError(msg)


def _string_keys(value: object) -> object:
    """``value`` with the dictionary keys of non-JSON types converted to strings."""
    if isinstance(value, dict):
        return {_key(key): _string_keys(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_string_keys(item) for item in value]
    return value


def _encoder(*, sort_keys: bool, default: Fallback) -> json.JSONEncoder:
    return json.JSONEncoder(
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=sort_keys,
        default=default,
    )


_ENCODER: Final = _encoder(sort_keys=False, default=_default)
_SORTED_ENCODER: Final = _encoder(sort_keys=True, default=_default)


def _chained(fallback: Fallback) -> Fallback:
    def default(value: object) -> Any:
        try:
            return _default(value)
        except TypeError:
            return fallback(value)

    return default


def dumps_text(value: Any, *, sort_keys: bool = False, default: Fallback | None = None) -> str:
    """``value`` as compact JSON text.

    ``default`` is consulted for objects none of the built-in conversions
    handles (structlog passes its ``repr`` fallback). Raises ``TypeError`` for
    an unsupported type and ``ValueError`` for ``NaN``/``Infinity``.
    """
    if default is not None:
        encoder = _encoder(sort_keys=sort_keys, default=_chained(default))
    else:
        encoder = _SORTED_ENCODER if sort_keys else _ENCODER
    try:
        return encoder.encode(value)
    except TypeError:
        # A key of a type the standard encoder only takes as a value (UUID,
        # date/time, enum): convert the keys once and encode again.
        return encoder.encode(_string_keys(value))


def dumps(value: Any, *, sort_keys: bool = False) -> bytes:
    """``value`` as compact UTF-8 encoded JSON (see :func:`dumps_text`)."""
    return dumps_text(value, sort_keys=sort_keys).encode()


def _reject_constant(name: str) -> Any:
    msg = f"{name} is not a JSON value"
    raise JSONDecodeError(msg, name, 0)


_DECODER: Final = json.JSONDecoder(parse_constant=_reject_constant)


def loads(data: bytes | bytearray | memoryview | str) -> Any:
    """The value of the JSON document ``data`` (UTF-8 if given as bytes).

    Raises :class:`JSONDecodeError` for anything that is not one well-formed
    document, including invalid UTF-8, nesting deeper than the interpreter
    can recurse and integers longer than the interpreter converts
    (``sys.get_int_max_str_digits``, 4300 digits by default).
    """
    try:
        text = data if isinstance(data, str) else bytes(data).decode()
        return _DECODER.decode(text)
    except JSONDecodeError:
        raise
    except UnicodeDecodeError as error:
        msg = "the document is not valid UTF-8"
        raise JSONDecodeError(msg, "", error.start) from None
    except RecursionError:
        msg = "the document is nested too deeply"
        raise JSONDecodeError(msg, "", 0) from None
    except ValueError:
        # The integer digit limit, raised as a plain ValueError by int().
        msg = "the document holds a number that cannot be decoded"
        raise JSONDecodeError(msg, "", 0) from None
