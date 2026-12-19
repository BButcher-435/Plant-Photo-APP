"""The application's JSON codec (``app.core.jsoncodec``).

It replaced orjson (unpatched memory-safety defects up to 3.13.0, see the
module docstring), so these tests pin the output the callers relied on and
the strictness of decoding, and prove that no application module imports
orjson any more.
"""

from __future__ import annotations

import enum
import json
import math
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path

import pytest

from app.core import jsoncodec

_BACKEND = Path(__file__).resolve().parents[3]


class _Colour(enum.Enum):
    GREEN = "green"


@dataclass(frozen=True)
class _Point:
    x: int
    label: str


def test_output_is_compact_utf8() -> None:
    assert jsoncodec.dumps({"a": [1, 2.5, True, None], "b": "Çiğdem ü"}) == (
        '{"a":[1,2.5,true,null],"b":"Çiğdem ü"}'.encode()
    )


def test_uuid_datetime_enum_and_dataclass_values() -> None:
    item = uuid.UUID("01890a5d-ac96-774b-bcce-b302099a8057")
    moment = datetime(2026, 12, 18, 9, 30, 0, 123456, tzinfo=UTC)
    value = {
        "id": item,
        "at": moment,
        "day": date(2026, 12, 18),
        "clock": time(9, 30),
        "colour": _Colour.GREEN,
        "point": _Point(1, "x"),
    }
    assert jsoncodec.loads(jsoncodec.dumps(value)) == {
        "id": str(item),
        "at": "2026-12-18T09:30:00.123456+00:00",
        "day": "2026-12-18",
        "clock": "09:30:00",
        "colour": "green",
        "point": {"x": 1, "label": "x"},
    }


def test_non_string_keys_are_converted() -> None:
    item = uuid.uuid4()
    value = {item: {1: "one", date(2026, 1, 2): [{_Colour.GREEN: True}]}}
    assert jsoncodec.loads(jsoncodec.dumps(value)) == {
        str(item): {"1": "one", "2026-01-02": [{"green": True}]}
    }


def test_sorted_keys() -> None:
    assert jsoncodec.dumps({"b": 1, "a": {"d": 2, "c": 3}}, sort_keys=True) == (
        b'{"a":{"c":3,"d":2},"b":1}'
    )


def test_unsupported_values_raise_type_error() -> None:
    with pytest.raises(TypeError):
        jsoncodec.dumps({"value": {1, 2}})
    with pytest.raises(TypeError):
        jsoncodec.dumps({(1, 2): "tuple key"})


def test_fallback_is_used_after_the_built_in_conversions() -> None:
    item = uuid.uuid4()
    text = jsoncodec.dumps_text({"id": item, "other": {1, 2}}, default=lambda _: "fallback")
    assert json.loads(text) == {"id": str(item), "other": "fallback"}


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf])
def test_non_finite_numbers_are_refused(number: float) -> None:
    with pytest.raises(ValueError, match="JSON compliant"):
        jsoncodec.dumps({"score": number})


def test_strings_full_of_escapes_inside_lists_round_trip() -> None:
    # The pattern of the orjson buffer overflow: escape-heavy strings followed
    # by numbers inside a list.
    hostile = '\x00"\\\n' * 4096
    value = [hostile, 1, 2.5, [hostile, [hostile, 3]], 12345678901234567890]
    assert jsoncodec.loads(jsoncodec.dumps(value)) == value


def test_keys_with_equal_prefixes_keep_their_values() -> None:
    document = {f"field_{index:04d}": index for index in range(2000)}
    assert jsoncodec.loads(jsoncodec.dumps(document)) == document


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b'{"a": 1} trailing',
        b"NaN",
        b"[Infinity]",
        b'{"a": -Infinity}',
        b'"\xff\xfe"',
        b"\xef\xbb\xbf{}",
        b"[" * 100_000 + b"]" * 100_000,
        b"1" * 5000,
        b"-" + b"9" * 5000,
        b'{"count": ' + b"9" * 5000 + b"}",
    ],
)
def test_malformed_documents_raise_decode_error(raw: bytes) -> None:
    with pytest.raises(jsoncodec.JSONDecodeError):
        jsoncodec.loads(raw)


def test_decode_error_is_a_value_error() -> None:
    assert issubclass(jsoncodec.JSONDecodeError, ValueError)


def test_loads_accepts_text_and_buffers() -> None:
    assert jsoncodec.loads('{"a":1}') == {"a": 1}
    assert jsoncodec.loads(bytearray(b"[1]")) == [1]
    assert jsoncodec.loads(memoryview(b"true")) is True


def test_no_application_module_imports_orjson() -> None:
    script = (
        "import importlib, pkgutil, sys\n"
        "sys.modules['orjson'] = None\n"
        "import app\n"
        "for module in pkgutil.walk_packages(app.__path__, 'app.'):\n"
        "    importlib.import_module(module.name)\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", script],
        cwd=_BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
