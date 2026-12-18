"""The expert review request and response schemas."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from app.core.orm import SENSITIVE_COLUMN_NAMES
from app.core.schemas import PublicSchema
from app.modules.observations import review_schemas as schemas
from app.modules.observations.enums import RejectionReason
from app.modules.observations.review_service import COMMENT_MAX_LENGTH, ReviewAction

DECISION = TypeAdapter(schemas.ReviewDecisionRequest)


def test_comments_are_normalised() -> None:
    assert schemas.normalize_comment(None) is None
    assert schemas.normalize_comment("  \n\t ") is None
    assert schemas.normalize_comment(" Line one\r\nline two\rthree\t. ") == (
        "Line one\nline two\nthree\t."
    )
    # NFC: "e" + combining acute accent becomes one character.
    assert schemas.normalize_comment("Cafe\u0301") == "Caf\u00e9"


def test_comments_have_a_length_limit_after_normalisation() -> None:
    assert schemas.normalize_comment("x" * COMMENT_MAX_LENGTH) == "x" * COMMENT_MAX_LENGTH
    assert schemas.normalize_comment(f"  {'x' * COMMENT_MAX_LENGTH}  ") == "x" * 1000
    with pytest.raises(ValueError, match="at most 1000"):
        schemas.normalize_comment("x" * (COMMENT_MAX_LENGTH + 1))


@pytest.mark.parametrize("text", ["nul\x00", "bell\x07", "esc\x1b[31m", "c1\x85control"])
def test_comments_reject_control_characters(text: str) -> None:
    with pytest.raises(ValueError, match="control characters"):
        schemas.normalize_comment(text)


@pytest.mark.parametrize(
    "text",
    [
        "rtl\u202eoverride",
        "iso\u2066x",
        "word\u2060joiner",
        "invisible\u2061times",
        "invisible\u2064plus",
        "bom\ufeffinside",
        "gizli\ufff9not\ufffaek\ufffb",
    ],
)
def test_comments_reject_directional_and_invisible_formatting_characters(text: str) -> None:
    """The rule of every stored user text (``app.core.text.normalize_user_text``)."""
    with pytest.raises(ValueError, match="formatting characters"):
        schemas.normalize_comment(text)

    with pytest.raises(PydanticValidationError) as excinfo:
        DECISION.validate_python({"action": "approve", "version_id": 1, "comment": text})
    assert [error["loc"][-1] for error in excinfo.value.errors()] == ["comment"]


def test_comment_line_and_paragraph_separators_become_line_breaks() -> None:
    assert schemas.normalize_comment("ilk\u2028ikinci\u2029son") == "ilk\nikinci\nson"
    assert schemas.normalize_comment("a" + "\n" * 6 + "b") == "a\n\n\nb"


def test_each_action_parses_to_its_variant() -> None:
    species_id = uuid.uuid4()

    approve = DECISION.validate_python({"action": "approve", "version_id": 3})
    correct = DECISION.validate_python(
        {"action": "correct_and_approve", "species_id": str(species_id), "version_id": 3}
    )
    reject = DECISION.validate_python(
        {"action": "reject", "rejection_reason": "duplicate", "version_id": 3, "comment": " ok "}
    )

    assert isinstance(approve, schemas.ApproveDecision)
    assert approve.action is ReviewAction.APPROVE
    assert approve.comment is None
    assert isinstance(correct, schemas.CorrectAndApproveDecision)
    assert correct.species_id == species_id
    assert isinstance(reject, schemas.RejectDecision)
    assert reject.rejection_reason is RejectionReason.DUPLICATE
    assert reject.comment == "ok"


@pytest.mark.parametrize(
    "body",
    [
        {"version_id": 1},
        {"action": "approve"},
        {"action": "approve", "version_id": 0},
        {"action": "approve", "version_id": 2**31},
        {"action": "approve", "version_id": 1, "rejection_reason": "other"},
        {"action": "correct_and_approve", "version_id": 1},
        {"action": "correct_and_approve", "version_id": 1, "species_id": "nope"},
        {"action": "reject", "version_id": 1},
        {"action": "reject", "version_id": 1, "rejection_reason": "other", "species_id": ""},
        {
            "action": "approve",
            "version_id": 1,
            "species_id": "0193b7c4-0000-7000-8000-000000000001",
        },
        {
            "action": "reject",
            "version_id": 1,
            "rejection_reason": "other",
            "species_id": "0193b7c4-0000-7000-8000-000000000001",
        },
        {
            "action": "correct_and_approve",
            "version_id": 1,
            "species_id": "0193b7c4-0000-7000-8000-000000000001",
            "rejection_reason": "other",
        },
        {"action": "approve", "version_id": 1, "unknown": None},
        {"action": "approve", "version_id": 1, "comment": "x" * (4 * COMMENT_MAX_LENGTH + 1)},
    ],
)
def test_inconsistent_decisions_are_invalid(body: dict[str, Any]) -> None:
    with pytest.raises(PydanticValidationError):
        DECISION.validate_python(body)


@pytest.mark.parametrize(
    ("body", "variant"),
    [
        (
            {
                "action": "approve",
                "species_id": None,
                "rejection_reason": None,
                "comment": None,
                "version_id": 7,
            },
            schemas.ApproveDecision,
        ),
        (
            {
                "action": "correct_and_approve",
                "species_id": "0193b7c4-0000-7000-8000-000000000001",
                "rejection_reason": None,
                "comment": None,
                "version_id": 7,
            },
            schemas.CorrectAndApproveDecision,
        ),
        (
            {
                "action": "reject",
                "species_id": None,
                "rejection_reason": "duplicate",
                "comment": None,
                "version_id": 7,
            },
            schemas.RejectDecision,
        ),
    ],
    ids=["approve", "correct_and_approve", "reject"],
)
def test_the_contract_body_with_null_members_is_accepted_for_every_action(
    body: dict[str, Any], variant: type[Any]
) -> None:
    # One client DTO for all three buttons sends the members that do not
    # apply to the action as null (contract section 11).
    decision = DECISION.validate_python(body)

    assert isinstance(decision, variant)
    assert decision.version_id == 7
    assert decision.comment is None


def test_response_models_are_public_and_carry_no_sensitive_field() -> None:
    models = [
        schemas.ReviewQueueItem,
        schemas.ReviewDetailOut,
        schemas.ReviewDecisionOut,
        schemas.ReviewPredictionOut,
        schemas.ReviewHabitatOut,
        schemas.ReviewExternalReferenceOut,
        schemas.ReviewRegionOut,
        schemas.ReviewLocationOut,
        schemas.ReviewTrailEntryOut,
        schemas.ReviewSimilarOut,
    ]

    for model in models:
        assert issubclass(model, PublicSchema)
        assert not set(model.model_fields) & SENSITIVE_COLUMN_NAMES
