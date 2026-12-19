"""Which later copies an approval settles, and the order they are locked in."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects import postgresql

from app.modules.observations import review_service as service
from app.modules.observations.enums import StepOutcome, VerificationStep
from app.modules.observations.models import Observation, VerificationLog


def _duplicate_check(details: dict[str, Any]) -> VerificationLog:
    return VerificationLog(
        observation_id=uuid.uuid4(),
        attempt=1,
        seq=1,
        step=VerificationStep.DUPLICATE_CHECK,
        rule_name="duplicate_check",
        rule_version="2",
        outcome=StepOutcome.INCONCLUSIVE,
        details=details,
    )


def _match(observation_id: object, **values: Any) -> dict[str, Any]:
    match: dict[str, Any] = {
        "media_id": str(uuid.uuid4()),
        "kind": "exact",
        "purpose": "observation",
        "phash_distance": 0,
        "dhash_distance": 0,
        "similarity": 1.0,
        "observation_id": observation_id,
        "observation_status": "verified",
        "counted": False,
        "conflict": True,
        "ignored_reason": None,
    }
    match.update(values)
    return match


def test_conflicting_matches_name_the_copies() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    log = _duplicate_check(
        {
            "matches": [
                _match(str(first)),
                _match(str(second), observation_status="expert_review"),
                _match(str(first)),
            ],
            "duplicate_of_id": None,
        }
    )

    assert service.conflicting_copy_ids(log) == {first, second}


def test_only_conflicts_that_were_judged_duplicates_count() -> None:
    copy = uuid.uuid4()
    log = _duplicate_check(
        {
            "matches": [
                _match(str(uuid.uuid4()), conflict=False, ignored_reason="later"),
                _match(str(uuid.uuid4()), conflict=True, ignored_reason="deleted"),
                _match(str(uuid.uuid4()), conflict=True, counted=True),
                _match(str(uuid.uuid4()), conflict="true"),
                _match(str(uuid.uuid4()), conflict=1),
                _match(None),
                _match("not-a-uuid"),
                _match(17),
                "a malformed entry",
                ["another"],
                _match(str(copy)),
            ]
        }
    )

    assert service.conflicting_copy_ids(log) == {copy}


def test_rows_without_matches_name_nothing() -> None:
    assert service.conflicting_copy_ids(None) == frozenset()
    assert service.conflicting_copy_ids(_duplicate_check({})) == frozenset()
    assert service.conflicting_copy_ids(_duplicate_check({"matches": "x"})) == frozenset()
    assert service.conflicting_copy_ids(_duplicate_check({"matches": []})) == frozenset()


def test_copies_are_locked_after_the_original_in_creation_order() -> None:
    original = Observation(id=uuid.uuid4(), created_at=datetime(2026, 4, 12, 10, tzinfo=UTC))
    copies = [uuid.uuid4(), uuid.uuid4()]

    statement = service.later_copies_statement(original, copies)
    sql = " ".join(
        str(statement.compile(dialect=postgresql.dialect())).split()  # type: ignore[no-untyped-call]
    )

    assert "WHERE observations.id IN (__[POSTCOMPILE_id_1])" in sql
    assert (
        "(observations.created_at, observations.id) > "
        "(%(param_1)s::TIMESTAMP WITH TIME ZONE, %(param_2)s::UUID)"
    ) in sql
    # Sorted, then locked as returned: one global lock order for every decision.
    assert sql.endswith("ORDER BY observations.created_at, observations.id FOR UPDATE")
    # The raw columns are loaded for the re-generalisation.
    assert "observations.raw_location" in sql
    assert "observations.altitude_m" in sql
