"""Moderator transitions of posts and the system reports of held content
(contract 7.10.4, 7.10.5; the queue itself belongs to the moderation module)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility, UserRole
from app.core.moderation import ModerationCategory, ModerationVerdict, RuleFinding
from app.modules.auth.models import UserProfile
from app.modules.social import service
from app.modules.social.enums import (
    ContentStatus,
    ModerationAction,
    PostKind,
    ReportReason,
    ReportStatus,
    ReportTargetType,
)
from app.modules.social.errors import PostNotFoundError
from app.modules.social.models import ModerationReport
from app.modules.social.records import PostRow
from tests.factories.auth import create_user
from tests.integration.social.helpers import events_of, system_reports

pytestmark = pytest.mark.usefixtures("counters_consistent")

FINDING = RuleFinding(
    rule="location_words",
    version="1",
    verdict=ModerationVerdict.REVIEW,
    code="nest_site_named",
    category=ModerationCategory.SENSITIVE_LOCATION,
    details={},
)


async def _post_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    await session.commit()
    count = await session.scalar(
        sa.select(UserProfile.post_count).where(UserProfile.user_id == user_id)
    )
    return int(count or 0)


async def _note(session: AsyncSession, author_id: uuid.UUID, *, hold: bool = False) -> PostRow:
    post = await service.create_post(
        session,
        author_id=author_id,
        kind=PostKind.NOTE,
        body="Moderasyon icin bir not",
        visibility=ContentVisibility.PUBLIC,
        hold=FINDING if hold else None,
    )
    await session.commit()
    return post


async def _moderate(
    session: AsyncSession, post: PostRow, moderator_id: uuid.UUID, *, restore: bool
) -> PostRow:
    updated = await service.set_post_status_by_moderator(
        session, post_id=post.id, moderator_id=moderator_id, restore=restore
    )
    await session.commit()
    return updated


async def _changes(session: AsyncSession, post_id: uuid.UUID) -> list[str]:
    return [
        event["change"]
        for event in await events_of(session, "post.state_changed")
        if event["post_id"] == str(post_id)
    ]


async def test_removing_and_restoring_a_published_post(
    session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    moderator = await create_user(session, settings=api_settings.security, role=UserRole.MODERATOR)
    author_id, moderator_id = author.id, moderator.id
    post = await _note(session, author_id)
    assert await _post_count(session, author_id) == 1

    removed = await _moderate(session, post, moderator_id, restore=False)

    assert (removed.status, removed.moderation_reason) == (ContentStatus.REMOVED, "moderator")
    assert (removed.is_feed_eligible, removed.revision) == (False, post.revision + 1)
    assert await _post_count(session, author_id) == 0

    again = await _moderate(session, removed, moderator_id, restore=False)
    assert again.revision == removed.revision

    restored = await _moderate(session, removed, moderator_id, restore=True)

    assert (restored.status, restored.moderation_reason) == (ContentStatus.PUBLISHED, None)
    assert (restored.is_feed_eligible, restored.revision) == (True, removed.revision + 1)
    assert await _post_count(session, author_id) == 1
    assert await _changes(session, post.id) == ["published", "removed", "restored"]


async def test_a_held_post_is_counted_only_once_released(
    session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    author_id, moderator_id = author.id, uuid.uuid4()
    held = await _note(session, author_id, hold=True)
    assert (held.status, held.moderation_reason) == (ContentStatus.HELD, "nest_site_named")
    assert await _post_count(session, author_id) == 0

    removed = await _moderate(session, held, moderator_id, restore=False)
    assert removed.status is ContentStatus.REMOVED
    assert await _post_count(session, author_id) == 0

    second = await _note(session, author_id, hold=True)
    released = await _moderate(session, second, moderator_id, restore=True)
    assert released.status is ContentStatus.PUBLISHED
    assert await _post_count(session, author_id) == 1
    # Nothing of a held post was public: no event until a moderator acts.
    assert await _changes(session, held.id) == ["removed"]
    assert await _changes(session, second.id) == ["restored"]


async def test_a_deleted_or_unknown_post_is_not_moderated(
    session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    author_id = author.id
    post = await _note(session, author_id)
    deleted = await service.delete_post(session, post_id=post.id, author_id=author_id)
    await session.commit()
    assert deleted is not None

    unchanged = await _moderate(session, post, uuid.uuid4(), restore=False)

    assert unchanged.is_deleted
    assert unchanged.status is ContentStatus.PUBLISHED
    assert unchanged.revision == deleted.revision
    with pytest.raises(PostNotFoundError):
        await service.set_post_status_by_moderator(
            session, post_id=uuid.uuid4(), moderator_id=uuid.uuid4(), restore=True
        )
    await session.rollback()


async def test_held_content_has_one_open_system_report_at_a_time(
    session: AsyncSession, api_settings: Settings
) -> None:
    author = await create_user(session, settings=api_settings.security)
    author_id = author.id
    post = await _note(session, author_id, hold=True)
    report_args: dict[str, Any] = {
        "target_type": ReportTargetType.POST,
        "target_id": post.id,
        "owner_id": author_id,
        "finding": FINDING,
    }

    await service.hold_for_review(session, **report_args)
    await session.commit()

    (report,) = await system_reports(session, post.id)
    assert report.reporter_id is None
    assert report.target_owner_id == author_id
    assert (report.reason, report.priority) == (ReportReason.SENSITIVE_LOCATION, 0)
    assert report.details == "automatic: location_words (nest_site_named)"
    assert report.rule_name == "location_words"
    assert await service.has_open_report(session, ReportTargetType.POST, post.id)
    assert await service.open_report_target_ids(
        session, ReportTargetType.POST, [post.id, uuid.uuid4()]
    ) == {post.id}

    await session.execute(
        sa.update(ModerationReport)
        .where(ModerationReport.id == report.id)
        .values(
            status=ReportStatus.DISMISSED,
            action=ModerationAction.DISMISS,
            handled_at=sa.func.now(),
        )
    )
    await session.commit()
    assert not await service.has_open_report(session, ReportTargetType.POST, post.id)

    await service.hold_for_review(session, **report_args)
    await session.commit()
    reports = await system_reports(session, post.id)
    assert sorted(report.status for report in reports) == [
        ReportStatus.DISMISSED,
        ReportStatus.OPEN,
    ]
