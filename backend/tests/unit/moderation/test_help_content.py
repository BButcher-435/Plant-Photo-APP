"""Help content files and the verification catalogue (contract 9.8, decision D53)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.observations.enums import ObservationStatus, RejectionReason
from app.modules.observations.verification.builtin_rules import (
    MediaObservation,
    build_rule_registry,
)
from app.modules.observations.verification.catalog import (
    BUILTIN_RULE_TYPES,
    RuleDescription,
    describe_pipeline,
)
from app.modules.observations.verification.classifier import MockClassifier
from app.modules.observations.verification.external import MockExternalReference
from app.modules.observations.verification.moderation import ContentModerationPipeline
from app.modules.settings.help import (
    GUIDE,
    REQUIRED_GUIDE_SECTIONS,
    VERIFICATION_TEXTS,
    LocalizedText,
    load_guide,
    load_verification_texts,
)
from app.modules.settings.help_router import check_verification_texts, verification_rules_out


def _texts(content: Any) -> list[str]:
    """Every localised string of a loaded help document."""
    found: list[str] = []
    if isinstance(content, LocalizedText):
        return [content.tr, content.en]
    if isinstance(content, dict):
        for value in content.values():
            found.extend(_texts(value))
    elif isinstance(content, list | tuple):
        for value in content:
            found.extend(_texts(value))
    elif isinstance(content, BaseModel):
        for name in type(content).model_fields:
            found.extend(_texts(getattr(content, name)))
    return found


def test_the_guide_has_every_required_section_in_both_languages() -> None:
    ids = [section.id for section in GUIDE.sections]

    assert set(REQUIRED_GUIDE_SECTIONS) <= set(ids)
    assert len(set(ids)) == len(ids)
    for section in GUIDE.sections:
        for language in ("tr", "en"):
            assert section.title.get(language).strip()
            assert section.body.get(language).strip()


def test_every_builtin_rule_outcome_and_reason_has_texts() -> None:
    check_verification_texts(VERIFICATION_TEXTS)

    for rule in BUILTIN_RULE_TYPES:
        entry = VERIFICATION_TEXTS.rules[rule.name]
        assert entry.title.tr and entry.title.en and entry.description.tr and entry.description.en
    for status in ObservationStatus:
        assert VERIFICATION_TEXTS.outcomes[status.value].title.en
    for reason in RejectionReason:
        assert VERIFICATION_TEXTS.rejection_reasons[reason.value].description.tr


def test_no_help_text_holds_markup() -> None:
    texts = _texts(GUIDE) + _texts(VERIFICATION_TEXTS)

    assert texts
    assert not [text for text in texts if "<" in text]


def test_the_loaders_reject_markup_and_incomplete_files() -> None:
    guide = json.loads(json.dumps(GUIDE.model_dump()))
    guide["sections"][0]["body"]["tr"] = "<script>alert(1)</script>"
    with pytest.raises(ValidationError, match="plain text"):
        load_guide(json.dumps(guide))

    guide = json.loads(json.dumps(GUIDE.model_dump()))
    guide["sections"] = [s for s in guide["sections"] if s["id"] != "support"]
    with pytest.raises(ValidationError, match="support"):
        load_guide(json.dumps(guide))

    guide = json.loads(json.dumps(GUIDE.model_dump()))
    guide["sections"].append(guide["sections"][0])
    with pytest.raises(ValidationError, match="unique"):
        load_guide(json.dumps(guide))

    guide = json.loads(json.dumps(GUIDE.model_dump()))
    del guide["sections"][0]["title"]["en"]
    with pytest.raises(ValidationError):
        load_guide(json.dumps(guide))


def test_incomplete_verification_texts_fail_the_check() -> None:
    texts = json.loads(json.dumps(VERIFICATION_TEXTS.model_dump()))
    del texts["rules"]["habitat_match"]
    del texts["rejection_reasons"]["duplicate"]

    with pytest.raises(ValueError, match="habitat_match") as caught:
        check_verification_texts(load_verification_texts(json.dumps(texts)))
    assert "duplicate" in str(caught.value)


def test_describe_pipeline_equals_the_registry_built_with_mock_adapters() -> None:
    settings = Settings(_env_file=None)
    registry = build_rule_registry(
        moderation=ContentModerationPipeline([]),
        classifier=MockClassifier.from_settings(settings),
        external_reference=MockExternalReference(),
        lookup=_unused_lookup,
    )

    described = describe_pipeline(settings)

    assert [(rule.name, rule.version, rule.step, rule.on_error) for rule in described.rules] == [
        (rule.name, rule.version, rule.step, rule.on_error) for rule in registry.rules()
    ]
    weights = settings.verification.weights
    assert [rule.weight for rule in described.rules] == [
        weights.get(rule.name) for rule in registry.rules()
    ]
    assert described.rules[0] == RuleDescription(
        name="content_moderation",
        version=described.rules[0].version,
        step=described.rules[0].step,
        on_error=described.rules[0].on_error,
        weight=None,
    )


async def _unused_lookup(
    session: AsyncSession, media_ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, MediaObservation]:
    raise AssertionError


def test_describe_pipeline_reads_the_settings() -> None:
    settings = Settings(_env_file=None)
    tuned = settings.model_copy(
        update={
            "verification": settings.verification.model_copy(
                update={"auto_verify_threshold": 0.85, "habitat_max_distance_km": 30.0}
            )
        }
    )

    described = describe_pipeline(tuned)

    assert described.auto_verify_threshold == 0.85
    assert described.habitat_max_distance_km == 30.0
    assert described.sensitive_cell_resolution == settings.geo.sensitive_h3_resolution
    assert described.generalized_cell_resolution == settings.geo.generalized_h3_resolution


@pytest.mark.parametrize("language", ["tr", "en"])
def test_the_verification_page_exposes_no_detection_parameter(language: str) -> None:
    settings = Settings(_env_file=None)

    page = verification_rules_out(settings, language)  # type: ignore[arg-type]
    document = page.model_dump_json()

    assert [rule.name for rule in page.rules] == [rule.name for rule in BUILTIN_RULE_TYPES]
    assert {outcome.status for outcome in page.outcomes} == set(ObservationStatus)
    assert {reason.code for reason in page.rejection_reasons} == set(RejectionReason)
    assert page.location_privacy.sensitive_cell_edge_km == 3.7
    assert page.location_privacy.generalized_cell_edge_km == 1.4
    for hidden in (
        "duplicate_phash_max_distance",
        "duplicate_dhash_max_distance",
        "duplicate_embedding_min_similarity",
        "gbif",
        "mock",
        "classifier",
        "moderation_stages",
        "http",
    ):
        assert hidden not in document
