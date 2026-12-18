"""Concurrency of reports, resolutions, holds, unsends and account deletion (contract 7.11, 15.7).

Commit orders are forced with explicit transactions: the first transaction
takes its locks and stays open while the second one is started and must
wait; the test then commits the first and lets the second finish.
"""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import TypeVar

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.messages import service as messages_service
from app.modules.messages.models import DirectMessage
from app.modules.social import reports
from app.modules.social import service as social_service
from app.modules.social.enums import (
    ContentStatus,
    ModerationAction,
    ReportReason,
    ReportTargetType,
)
from app.modules.social.models import ModerationReport, Post
from app.modules.social.report_targets import AfterCommit, default_resolvers
from tests.factories.auth import DEFAULT_PASSWORD
from tests.factories.messages import add_message, create_conversation
from tests.integration.moderation.helpers import (
    API,
    HOLD,
    ActorFactory,
    moderator,
    note,
    report,
    reports_of,
)
from tests.locks import backend_pid, wait_until_blocked

pytestmark = pytest.mark.usefixtures("counters_consistent")
T = TypeVar("T")


async def _waits(observer: AsyncSession, holder: AsyncSession, task: asyncio.Task[T]) -> None:
    """Until ``task``'s transaction waits for a lock of ``holder``'s open transaction."""
    await wait_until_blocked(observer, task, holder_pid=await backend_pid(holder))


def _now() -> datetime:
    return datetime.now(UTC)


async def _resolve(
    report_id: uuid.UUID, moderator_id: uuid.UUID, action: ModerationAction
) -> reports.Resolution:
    registry = default_resolvers()
    async with db.sessionmaker() as work:
        effects = AfterCommit()
        resolution = await reports.resolve_report(
            work,
            resolver_for=registry.get,
            report_id=report_id,
            action=action,
            moderator_id=moderator_id,
            note=None,
            now=_now(),
            effects=effects,
        )
        await work.commit()
    await effects.run()
    return resolution


async def _held_without_open_report(session: AsyncSession) -> list[uuid.UUID]:
    await session.commit()
    rows = await session.scalars(
        sa.select(Post.id).where(
            Post.status == ContentStatus.HELD,
            Post.deleted_at.is_(None),
            ~sa.exists().where(
                ModerationReport.target_type == ReportTargetType.POST,
                ModerationReport.target_id == Post.id,
                ModerationReport.status.in_(["open", "reviewing"]),
            ),
        )
    )
    return list(rows)


@pytest.mark.parametrize("action", [ModerationAction.DISMISS, ModerationAction.REMOVE_CONTENT])
async def test_holds_and_resolutions_never_leave_held_content_without_an_open_report(
    session: AsyncSession,
    worker_resources: Settings,
    actors: ActorFactory,
    api_settings: Settings,
    action: ModerationAction,
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    posts = [await note(session, author.id) for _ in range(6)]
    report_ids: list[uuid.UUID] = []
    registry = default_resolvers()
    for post in posts:
        async with db.sessionmaker() as work:
            filed = await reports.create_report(
                work,
                resolver=registry.get(ReportTargetType.POST),
                reporter_id=reporter.id,
                target_id=post.id,
                reason=ReportReason.SPAM,
                details=None,
            )
            await work.commit()
        report_ids.append(filed.id)

    async def hold(post_id: uuid.UUID) -> None:
        async with db.sessionmaker() as work:
            try:
                await social_service.edit_post(
                    work,
                    post_id=post_id,
                    author_id=author.id,
                    body="Yeniden yazılmış not",
                    hold=HOLD,
                )
                await work.commit()
            except social_service.PostRemovedError:
                await work.rollback()

    await asyncio.gather(
        *(hold(post.id) for post in posts),
        *(_resolve(report_id, mod.id, action) for report_id in report_ids),
    )

    assert await _held_without_open_report(session) == []


async def test_a_report_committed_before_an_unsend_keeps_the_content(
    session: AsyncSession, worker_resources: Settings, actors: ActorFactory
) -> None:
    sender, recipient = await actors(), await actors()
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id, body="Kanıt mesajı")
    registry = default_resolvers()

    async def unsend() -> None:
        async with db.sessionmaker() as work:
            await messages_service.delete_message(
                work,
                user_id=sender.id,
                conversation_id=conversation.id,
                message_id=message.id,
                now=_now(),
            )
            await work.commit()

    async with db.sessionmaker() as first:
        await reports.create_report(
            first,
            resolver=registry.get(ReportTargetType.MESSAGE),
            reporter_id=recipient.id,
            target_id=message.id,
            reason=ReportReason.HARASSMENT,
            details=None,
        )
        second = asyncio.create_task(unsend())
        await _waits(session, first, second)
        await first.commit()
    await second

    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is not None
    assert row.deleted_at is not None
    assert row.body == "Kanıt mesajı"
    assert len(await reports_of(session, ReportTargetType.MESSAGE, message.id)) == 1


async def test_an_unsend_committed_before_a_report_makes_it_not_found(
    session: AsyncSession, worker_resources: Settings, actors: ActorFactory
) -> None:
    sender, recipient = await actors(), await actors()
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id, body="Silinecek mesaj")
    registry = default_resolvers()

    async def file_report() -> None:
        async with db.sessionmaker() as work:
            await reports.create_report(
                work,
                resolver=registry.get(ReportTargetType.MESSAGE),
                reporter_id=recipient.id,
                target_id=message.id,
                reason=ReportReason.HARASSMENT,
                details=None,
            )
            await work.commit()

    async with db.sessionmaker() as first:
        await messages_service.delete_message(
            first,
            user_id=sender.id,
            conversation_id=conversation.id,
            message_id=message.id,
            now=_now(),
        )
        second = asyncio.create_task(file_report())
        await _waits(session, first, second)
        await first.commit()
    with pytest.raises(reports.ReportTargetNotFoundError):
        await second

    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is not None
    assert row.body is None
    assert await reports_of(session, ReportTargetType.MESSAGE, message.id) == []


async def test_a_ban_waits_for_an_account_deletion_and_answers_user_not_found(
    session: AsyncSession, worker_resources: Settings, actors: ActorFactory, api_settings: Settings
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    registry = default_resolvers()
    async with db.sessionmaker() as work:
        filed = await reports.create_report(
            work,
            resolver=registry.get(ReportTargetType.POST),
            reporter_id=reporter.id,
            target_id=post.id,
            reason=ReportReason.SPAM,
            details=None,
        )
        await work.commit()

    async with db.sessionmaker() as first:
        assert await auth_service.begin_account_deletion(first, author.id) is not None
        second = asyncio.create_task(_resolve(filed.id, mod.id, ModerationAction.BAN_USER))
        await _waits(session, first, second)
        await first.commit()
    with pytest.raises(auth_service.UserNotFoundError):
        await second

    assert len(await reports_of(session, ReportTargetType.POST, post.id)) == 1
    (still_open,) = await reports_of(session, ReportTargetType.POST, post.id)
    assert still_open.status == "open"
    assert await auth_service.account_status(session, author.id) is UserStatus.DELETED


async def test_an_account_deletion_waits_for_a_ban(
    session: AsyncSession, worker_resources: Settings, actors: ActorFactory, api_settings: Settings
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    registry = default_resolvers()
    async with db.sessionmaker() as work:
        filed = await reports.create_report(
            work,
            resolver=registry.get(ReportTargetType.POST),
            reporter_id=reporter.id,
            target_id=post.id,
            reason=ReportReason.SPAM,
            details=None,
        )
        await work.commit()

    async def delete_account() -> None:
        async with db.sessionmaker() as work:
            await auth_service.begin_account_deletion(work, author.id)
            await work.commit()

    effects = AfterCommit()
    async with db.sessionmaker() as first:
        await reports.resolve_report(
            first,
            resolver_for=registry.get,
            report_id=filed.id,
            action=ModerationAction.BAN_USER,
            moderator_id=mod.id,
            note=None,
            now=_now(),
            effects=effects,
        )
        second = asyncio.create_task(delete_account())
        await _waits(session, first, second)
        await first.commit()
    await second

    await session.commit()
    assert await auth_service.account_status(session, author.id) is UserStatus.DELETED
    (closed,) = await reports_of(session, ReportTargetType.POST, post.id)
    assert closed.action is ModerationAction.BAN_USER


async def test_a_ban_and_the_owners_account_deletion_both_finish_over_http(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory, api_settings: Settings
) -> None:
    author, reporter = await actors(), await actors()
    mod = await moderator(session, api_settings)
    post = await note(session, author.id)
    filed = await report(client, reporter, "post", post.id)

    resolution, deletion = await asyncio.gather(
        client.post(
            f"{API}/admin/reports/{filed['id']}/resolve",
            json={"action": "ban_user"},
            headers=mod.headers,
        ),
        client.post(
            f"{API}/account/delete",
            json={"password": DEFAULT_PASSWORD},
            headers=author.headers,
        ),
    )

    # Deletion first: the ban finds a deleted account (404). Ban first: the banned
    # account's token is already revoked (401 token_revoked), or it can no longer
    # re-authenticate (403 invalid_password) when the ban commits during the request.
    outcome = (resolution.status_code, deletion.status_code)
    assert outcome in {(200, 204), (404, 204), (200, 401), (200, 403)}, (
        resolution.text,
        deletion.text,
    )
    if resolution.status_code == 404:
        assert resolution.json()["code"] == "user_not_found"
    if deletion.status_code == 401:
        assert deletion.json()["code"] == "token_revoked"
    if deletion.status_code == 403:
        assert deletion.json()["code"] == "invalid_password"


async def test_resolving_a_message_report_and_an_unsend_both_complete(
    client: httpx.AsyncClient, session: AsyncSession, actors: ActorFactory, api_settings: Settings
) -> None:
    sender, recipient = await actors(), await actors()
    mod = await moderator(session, api_settings)
    conversation = await create_conversation(session, sender.id, recipient.id)
    message = await add_message(session, conversation.id, sender.id, body="Rahatsız edici")
    filed = await report(client, recipient, "message", message.id, reason="harassment")

    resolution, unsend = await asyncio.gather(
        client.post(
            f"{API}/admin/reports/{filed['id']}/resolve",
            json={"action": "remove_content"},
            headers=mod.headers,
        ),
        client.delete(
            f"{API}/messages/conversations/{conversation.id}/messages/{message.id}",
            headers=sender.headers,
        ),
    )

    assert resolution.status_code == 200, resolution.text
    assert unsend.status_code == 204, unsend.text
    await session.commit()
    row = await session.get(DirectMessage, message.id, populate_existing=True)
    assert row is None or (row.deleted_at is not None and row.body is None)
