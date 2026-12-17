"""The consumer tests' envelope factory delivers what the outbox relay delivers.

Consumer tests hand ``tests.factories.events.envelope(event)`` to the
handlers instead of relaying an outbox row; if the factory drifted from
:func:`app.events.publisher.build_envelope` (headers, ids, payload mode),
those tests would keep passing against an envelope the relay never sends.
It is also the only envelope builder of the test suite: a private copy (with
other headers or event id versions) would escape this comparison.
"""

from __future__ import annotations

import ast
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.orm import uuid7
from app.events.consumer import parse_envelope
from app.events.events import BadgeAwarded
from app.events.models import OutboxEvent
from app.events.outbox import record_event
from app.events.publisher import build_envelope
from tests.factories.events import envelope

TESTS_ROOT = Path(__file__).resolve().parents[2]
ENVELOPE_FACTORY = TESTS_ROOT / "factories" / "events.py"


def _envelope_constructions(path: Path) -> list[int]:
    """Lines of ``path`` that build an ``EventEnvelope`` (a call or ``model_construct``)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        if isinstance(callee, ast.Attribute) and callee.attr == "model_construct":
            callee = callee.value
        name = (
            callee.id
            if isinstance(callee, ast.Name)
            else callee.attr
            if isinstance(callee, ast.Attribute)
            else None
        )
        if name == "EventEnvelope":
            lines.append(node.lineno)
    return lines


class _RecordingSession:
    """Keeps what ``record_event`` adds (it only calls ``add``)."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, instance: Any) -> None:
        self.added.append(instance)


def _awarded() -> BadgeAwarded:
    return BadgeAwarded(
        user_badge_id=uuid7(),
        user_id=uuid.uuid4(),
        badge_id=uuid.uuid4(),
        badge_code="first_discovery",
        context_key="",
        contest_id=None,
        awarded_at=datetime.now(UTC),
    )


def _relayed(event: BadgeAwarded, **headers: Any) -> dict[str, Any]:
    """The envelope the relay builds from the outbox row ``record_event`` writes."""
    session = _RecordingSession()
    record_event(session, event, **headers)  # type: ignore[arg-type]
    (row,) = session.added
    assert isinstance(row, OutboxEvent)
    row.occurred_at = datetime.now(UTC)  # a server default in the database
    return build_envelope(row)


def test_the_factory_envelope_is_the_relayed_envelope() -> None:
    event = _awarded()
    causation = uuid7()

    for headers in ({}, {"correlation_id": "req-1", "causation_id": causation}):
        relayed = _relayed(event, **headers)
        built = envelope(event, event_id=uuid.UUID(relayed["event_id"]), **headers)

        assert built.keys() == relayed.keys()
        assert {key: built[key] for key in built if key != "occurred_at"} == {
            key: relayed[key] for key in relayed if key != "occurred_at"
        }


def test_the_factory_envelope_parses_back_to_the_event() -> None:
    event = _awarded()

    parsed, decoded = parse_envelope(envelope(event))

    assert decoded == event
    assert parsed.event_id.version == 7
    assert parsed.headers == {"correlation_id": None, "causation_id": None}


def test_no_other_test_module_builds_its_own_envelopes() -> None:
    copies = {
        str(path.relative_to(TESTS_ROOT.parent)): lines
        for path in sorted(TESTS_ROOT.rglob("*.py"))
        if path != ENVELOPE_FACTORY and (lines := _envelope_constructions(path))
    }

    assert copies == {}, "build envelopes with tests.factories.events.envelope"
    # The guard would pass vacuously if it no longer recognised the factory's own call.
    assert _envelope_constructions(ENVELOPE_FACTORY)
