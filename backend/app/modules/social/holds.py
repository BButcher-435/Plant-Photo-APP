"""Moderation of public social content and the reports that keep it (internal module).

Policy of the ``POST`` and ``COMMENT`` surfaces (contract 7.1.3):
``REJECT`` is 422 ``content_rejected`` and nothing is stored; ``REVIEW`` and
an unreachable rule store the content ``held`` with a system report
(:func:`hold_for_review`). :func:`text_hold` and :func:`image_hold` apply it
to a decision.

Open reports keep content: a post, comment or message its author deletes
while it has an open (or reviewing) report keeps its text until the last
report is resolved (decision D14, :func:`has_open_report`).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from typing import Final

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ContentRejectedError
from app.core.moderation import (
    ContentModerationPipeline,
    ImageSubject,
    ModerationCategory,
    ModerationUnavailableError,
    ModerationVerdict,
    RuleFinding,
    TextSubject,
)
from app.core.orm import uuid7, uuid_in
from app.modules.social.enums import ReportReason, ReportSource, ReportStatus, ReportTargetType
from app.modules.social.models import ModerationReport
from app.modules.social.records import OPEN_REPORT_STATUSES

logger = structlog.get_logger(__name__)

# Priority of a report by its reason: 0 is handled first (FOG-6 locations).
REASON_PRIORITIES: Final[Mapping[ReportReason, int]] = {
    ReportReason.SENSITIVE_LOCATION: 0,
    ReportReason.HARASSMENT: 1,
    ReportReason.INAPPROPRIATE: 2,
    ReportReason.COPYRIGHT: 2,
}
DEFAULT_REPORT_PRIORITY: Final = 3
# The reason a system report gets from the category of its finding.
CATEGORY_REASONS: Final[Mapping[ModerationCategory, ReportReason]] = {
    ModerationCategory.SPAM: ReportReason.SPAM,
    ModerationCategory.ABUSE: ReportReason.HARASSMENT,
    ModerationCategory.SENSITIVE_LOCATION: ReportReason.SENSITIVE_LOCATION,
    ModerationCategory.INAPPROPRIATE: ReportReason.INAPPROPRIATE,
    ModerationCategory.UNAVAILABLE: ReportReason.OTHER,
}
# The finding a hold records when a moderation rule or adapter is unreachable.
UNAVAILABLE_FINDING: Final = RuleFinding(
    rule="moderation_unavailable",
    version="1",
    verdict=ModerationVerdict.REVIEW,
    code="moderation_unavailable",
    category=ModerationCategory.UNAVAILABLE,
    details={},
)
# ``moderation_reason`` of content a moderator removed.
MODERATOR_REASON: Final = "moderator"
_OPEN_SYSTEM_REPORT = sa.text("source = 'system' AND status IN ('open', 'reviewing')")


def report_priority(reason: ReportReason) -> int:
    """The queue priority of a report with ``reason`` (0 first, 3 last)."""
    return REASON_PRIORITIES.get(reason, DEFAULT_REPORT_PRIORITY)


def system_report_details(finding: RuleFinding) -> str:
    """The fixed text of a system report (never content: rule name and code only)."""
    return f"automatic: {finding.rule} ({finding.code})"


async def hold_for_review(
    session: AsyncSession,
    *,
    target_type: ReportTargetType,
    target_id: uuid.UUID,
    owner_id: uuid.UUID,
    finding: RuleFinding,
) -> None:
    """File the system report of held content (contract 7.10.4).

    Call it in the transaction that stores the held content, after its row
    lock. At most one open system report per target
    (``uq_moderation_reports_open_system``; a second one is not inserted).
    """
    reason = CATEGORY_REASONS.get(finding.category, ReportReason.OTHER)
    await session.execute(
        pg_insert(ModerationReport)
        .values(
            id=uuid7(),
            reporter_id=None,
            target_type=target_type,
            target_id=target_id,
            target_owner_id=owner_id,
            reason=reason,
            details=system_report_details(finding),
            status=ReportStatus.OPEN,
            source=ReportSource.SYSTEM,
            rule_name=finding.rule[:64],
            priority=report_priority(reason),
        )
        .on_conflict_do_nothing(
            index_elements=[ModerationReport.target_type, ModerationReport.target_id],
            index_where=_OPEN_SYSTEM_REPORT,
        )
    )
    logger.info(
        "content_held_for_review",
        target_type=target_type.value,
        target_id=str(target_id),
        rule=finding.rule,
        code=finding.code,
    )


def _rejection(finding: RuleFinding | None) -> ContentRejectedError:
    assert finding is not None  # a REJECT decision has a finding of its verdict
    return ContentRejectedError(rule=finding.rule, finding_code=finding.code)


async def text_hold(
    pipeline: ContentModerationPipeline, subject: TextSubject
) -> RuleFinding | None:
    """The public-surface policy for a text: the finding to hold the content with, or ``None``.

    ``REJECT`` raises 422 ``content_rejected``; ``REVIEW`` returns the
    decision's primary finding; an unreachable rule returns
    :data:`UNAVAILABLE_FINDING` (logged with the safe error text only).
    """
    try:
        decision = await pipeline.moderate_text(subject)
    except ModerationUnavailableError as exc:
        logger.warning(
            "content_moderation_unavailable", surface=subject.surface.value, error=exc.safe_text
        )
        return UNAVAILABLE_FINDING
    if decision.verdict is ModerationVerdict.REJECT:
        raise _rejection(decision.primary)
    return decision.primary if decision.verdict is ModerationVerdict.REVIEW else None


async def image_hold(
    pipeline: ContentModerationPipeline, subject: ImageSubject
) -> RuleFinding | None:
    """:func:`text_hold` for a processed image."""
    try:
        decision = await pipeline.moderate_image(subject)
    except ModerationUnavailableError as exc:
        logger.warning(
            "content_moderation_unavailable", surface=subject.surface.value, error=exc.safe_text
        )
        return UNAVAILABLE_FINDING
    if decision.verdict is ModerationVerdict.REJECT:
        raise _rejection(decision.primary)
    return decision.primary if decision.verdict is ModerationVerdict.REVIEW else None


def held_reason(finding: RuleFinding) -> str:
    """``moderation_reason`` of content held by ``finding`` (its stable code)."""
    return finding.code[:64]


# --- Open reports ---------------------------------------------------------------------------


def _open_reports() -> sa.ColumnElement[bool]:
    return ModerationReport.status.in_(sorted(OPEN_REPORT_STATUSES))


async def has_open_report(
    session: AsyncSession, target_type: ReportTargetType, target_id: uuid.UUID
) -> bool:
    """Whether the target has an open or reviewing report (user or system)."""
    found = await session.scalar(
        sa.select(sa.literal(True))
        .where(
            ModerationReport.target_type == target_type,
            ModerationReport.target_id == target_id,
            _open_reports(),
        )
        .limit(1)
    )
    return bool(found)


async def open_report_target_ids(
    session: AsyncSession, target_type: ReportTargetType, target_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``target_ids`` with an open or reviewing report.

    One query on ``ix_moderation_reports_target``.
    """
    if not target_ids:
        return set()
    rows = await session.scalars(
        sa.select(ModerationReport.target_id)
        .where(
            ModerationReport.target_type == target_type,
            uuid_in(ModerationReport.target_id, set(target_ids)),
            _open_reports(),
        )
        .distinct()
    )
    return set(rows)
