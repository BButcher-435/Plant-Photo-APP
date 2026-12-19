"""The moderation policy of public social content (contract 7.1.3, 7.10.4)."""

from __future__ import annotations

import uuid

import pytest

from app.core.config import Settings
from app.core.errors import ContentRejectedError
from app.core.moderation import ContentSurface, ModerationCategory, ModerationVerdict, RuleFinding
from app.modules.social import holds
from app.modules.social.enums import ReportReason
from app.modules.social.holds import (
    CATEGORY_REASONS,
    DEFAULT_REPORT_PRIORITY,
    UNAVAILABLE_FINDING,
    held_reason,
    image_hold,
    report_priority,
    system_report_details,
    text_hold,
)
from tests import moderation_doubles
from tests.factories.moderation import (
    REJECT_ALL_IMAGES,
    REJECT_ALL_TEXT,
    REVIEW_ALL_IMAGES,
    REVIEW_ALL_TEXT,
    UNAVAILABLE_IMAGES,
    UNAVAILABLE_TEXT,
    image_subject,
    moderation_pipeline,
    text_subject,
)
from tests.logs import capture_module_logs

CLEAN_TEXT = "Sabah yürüyüşünde çiçekli bademler gördük."


@pytest.fixture(autouse=True)
def forget_seen_subjects() -> None:
    moderation_doubles.reset()


def test_every_category_has_a_report_reason() -> None:
    assert set(CATEGORY_REASONS) == set(ModerationCategory)
    assert CATEGORY_REASONS[ModerationCategory.SENSITIVE_LOCATION] is (
        ReportReason.SENSITIVE_LOCATION
    )


def test_sensitive_locations_are_handled_first() -> None:
    priorities = {reason: report_priority(reason) for reason in ReportReason}
    assert priorities[ReportReason.SENSITIVE_LOCATION] == 0
    assert priorities[ReportReason.HARASSMENT] == 1
    assert priorities[ReportReason.SPAM] == DEFAULT_REPORT_PRIORITY
    assert priorities[ReportReason.OTHER] == DEFAULT_REPORT_PRIORITY
    assert min(priorities.values()) == 0
    assert max(priorities.values()) == DEFAULT_REPORT_PRIORITY


def test_a_system_report_names_the_rule_only() -> None:
    finding = RuleFinding(
        rule="link_spam",
        version="1",
        verdict=ModerationVerdict.REVIEW,
        code="too_many_links",
        category=ModerationCategory.SPAM,
        details={"matched": CLEAN_TEXT},
    )
    details = system_report_details(finding)
    assert details == "automatic: link_spam (too_many_links)"
    assert CLEAN_TEXT not in details


def test_the_held_reason_is_the_findings_code_within_the_column() -> None:
    finding = RuleFinding(
        rule="r",
        version="1",
        verdict=ModerationVerdict.REVIEW,
        code="x" * 80,
        category=ModerationCategory.ABUSE,
        details={},
    )
    assert held_reason(finding) == "x" * 64
    assert held_reason(UNAVAILABLE_FINDING) == "moderation_unavailable"


async def test_clean_text_is_published(settings: Settings) -> None:
    pipeline = moderation_pipeline(settings)
    assert await text_hold(pipeline, text_subject(CLEAN_TEXT)) is None


async def test_text_under_review_is_held_with_the_rules_finding(settings: Settings) -> None:
    pipeline = moderation_pipeline(settings, text_rules=[REVIEW_ALL_TEXT])

    finding = await text_hold(pipeline, text_subject(CLEAN_TEXT, surface=ContentSurface.COMMENT))

    assert finding is not None
    assert (finding.rule, finding.code) == ("review_all_text", "review_all_text_hit")
    assert [subject.surface for subject in moderation_doubles.ReviewAllText.seen] == [
        ContentSurface.COMMENT
    ]


async def test_rejected_text_is_content_rejected(settings: Settings) -> None:
    pipeline = moderation_pipeline(settings, text_rules=[REJECT_ALL_TEXT, REVIEW_ALL_TEXT])

    with pytest.raises(ContentRejectedError) as rejected:
        await text_hold(pipeline, text_subject(CLEAN_TEXT))

    assert rejected.value.extensions == {
        "rule": "reject_all_text",
        "finding_code": "reject_all_text_hit",
    }


async def test_unreachable_text_moderation_holds_without_logging_the_text(
    settings: Settings,
) -> None:
    pipeline = moderation_pipeline(settings, text_rules=[UNAVAILABLE_TEXT])

    with capture_module_logs(holds) as logs:
        finding = await text_hold(pipeline, text_subject(CLEAN_TEXT))

    assert finding is UNAVAILABLE_FINDING
    assert [entry["event"] for entry in logs] == ["content_moderation_unavailable"]
    assert CLEAN_TEXT not in repr(logs)


async def test_image_policy_mirrors_the_text_policy(settings: Settings) -> None:
    subject = image_subject(author_id=uuid.uuid4())
    assert await image_hold(moderation_pipeline(settings), subject) is None
    held = await image_hold(moderation_pipeline(settings, image_rules=[REVIEW_ALL_IMAGES]), subject)
    assert held is not None
    assert held.code == "review_all_images_hit"
    unavailable = moderation_pipeline(settings, image_rules=[UNAVAILABLE_IMAGES])
    assert await image_hold(unavailable, subject) is UNAVAILABLE_FINDING
    with pytest.raises(ContentRejectedError):
        await image_hold(moderation_pipeline(settings, image_rules=[REJECT_ALL_IMAGES]), subject)
