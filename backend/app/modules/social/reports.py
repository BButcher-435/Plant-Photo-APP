"""User reports and the moderation queue (internal module of ``social``; contract 7.10 and 15.7).

One report endpoint serves every target type (decision D24): a
:class:`~app.modules.social.report_targets.ReportTargetResolver` per
:class:`~app.modules.social.enums.ReportTargetType` decides whether the
reporter may report the target, locks it, previews it for moderators and
removes or restores it. This module holds the use cases the report routers
run; it never imports the resolvers (only routers do), it receives them.

Rules:

* A report locks its target first (``resolver.lock``), then resolves it, then
  inserts (15.7): a report committed before the author's deletion keeps the
  content; a deletion committed first makes the report 404
  ``report_target_not_found``.
* One open report per reporter and target
  (``uq_moderation_reports_open_user``): a repeated report returns the open
  one. Priority comes from the reason (``sensitive_location`` 0,
  ``harassment`` 1, ``inappropriate`` and ``copyright`` 2, the rest 3).
* A resolution acts on the whole target: it locks the target, then every open
  or reviewing report of the target ``FOR UPDATE ORDER BY id``, applies the
  action once and closes all of them with the same action, moderator, time
  and note; then ``resolver.release`` wipes content its author deleted while
  it was reported. A ``ban_user`` resolution locks the owner's account first
  (``auth.lock_account``) and bans it after the removal.
* Nobody moderates themselves (422 ``cannot_moderate_self``); moderators
  cannot be banned (``auth.ban_account``, 403 ``cannot_target_staff``).

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; work that must wait for the commit (media purges, realtime wake-ups,
media bucket moves) is queued on an
:class:`~app.modules.social.report_targets.AfterCommit` the router runs.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.orm import uuid7, uuid_in
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.modules.auth import service as auth_service
from app.modules.social.enums import (
    ModerationAction,
    ReportReason,
    ReportSource,
    ReportStatus,
    ReportTargetType,
)
from app.modules.social.holds import report_priority
from app.modules.social.models import ModerationReport
from app.modules.social.records import OPEN_REPORT_STATUSES

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.modules.social.report_targets import AfterCommit, ReportTargetResolver

    ResolverLookup = Callable[[ReportTargetType], ReportTargetResolver]

logger = structlog.get_logger(__name__)

MY_REPORTS_CURSOR_SCOPE: Final = "social.my_reports"
QUEUE_CURSOR_SCOPE: Final = "moderation.queue"
HANDLED_CURSOR_SCOPE: Final = "moderation.handled"
# Longest report details and resolution note (column widths).
DETAILS_MAX_CHARS: Final = 2000
NOTE_MAX_CHARS: Final = 2000
_OPEN_USER_REPORT = sa.text("source = 'user' AND status IN ('open', 'reviewing')")
HANDLED_STATUSES: Final = frozenset({ReportStatus.ACTIONED, ReportStatus.DISMISSED})


class ReportNotFoundError(NotFoundError):
    default_code = "report_not_found"
    default_detail = "The report was not found."


class ReportTargetNotFoundError(NotFoundError):
    """The target does not exist or the reporter may not see it (never revealed which)."""

    default_code = "report_target_not_found"
    default_detail = "The reported content was not found."


class CannotReportOwnContentError(ValidationError):
    default_code = "cannot_report_own_content"
    default_detail = "You cannot report your own account or content."


class ReportAlreadyResolvedError(ConflictError):
    default_code = "report_already_resolved"
    default_detail = "The report has already been resolved."


class CannotModerateSelfError(ValidationError):
    default_code = "cannot_moderate_self"
    default_detail = "Moderators cannot moderate their own account or content."


@dataclass(frozen=True, slots=True)
class ReportRow:
    """A report as the report API renders it (``details`` and the note are never logged)."""

    id: uuid.UUID
    source: ReportSource
    reporter_id: uuid.UUID | None
    target_type: ReportTargetType
    target_id: uuid.UUID
    target_owner_id: uuid.UUID | None
    reason: ReportReason
    priority: int
    details: str | None = field(repr=False)
    rule_name: str | None
    status: ReportStatus
    action: ModerationAction | None
    handled_by_id: uuid.UUID | None
    handled_at: datetime | None
    resolution_note: str | None = field(repr=False)
    created_at: datetime

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_REPORT_STATUSES


_REPORT_COLUMNS: Final[tuple[Any, ...]] = (
    ModerationReport.id,
    ModerationReport.source,
    ModerationReport.reporter_id,
    ModerationReport.target_type,
    ModerationReport.target_id,
    ModerationReport.target_owner_id,
    ModerationReport.reason,
    ModerationReport.priority,
    ModerationReport.details,
    ModerationReport.rule_name,
    ModerationReport.status,
    ModerationReport.action,
    ModerationReport.handled_by_id,
    ModerationReport.handled_at,
    ModerationReport.resolution_note,
    ModerationReport.created_at,
)


def _row(row: Any) -> ReportRow:
    return ReportRow(
        id=row.id,
        source=ReportSource(row.source),
        reporter_id=row.reporter_id,
        target_type=ReportTargetType(row.target_type),
        target_id=row.target_id,
        target_owner_id=row.target_owner_id,
        reason=ReportReason(row.reason),
        priority=row.priority,
        details=row.details,
        rule_name=row.rule_name,
        status=ReportStatus(row.status),
        action=ModerationAction(row.action) if row.action is not None else None,
        handled_by_id=row.handled_by_id,
        handled_at=row.handled_at,
        resolution_note=row.resolution_note,
        created_at=row.created_at,
    )


def _open() -> sa.ColumnElement[bool]:
    return ModerationReport.status.in_(sorted(OPEN_REPORT_STATUSES))


# --- Creating reports -----------------------------------------------------------------------


async def _open_user_report(
    session: AsyncSession,
    *,
    reporter_id: uuid.UUID,
    target_type: ReportTargetType,
    target_id: uuid.UUID,
) -> ReportRow | None:
    row = (
        await session.execute(
            sa.select(*_REPORT_COLUMNS).where(
                ModerationReport.reporter_id == reporter_id,
                ModerationReport.target_type == target_type,
                ModerationReport.target_id == target_id,
                ModerationReport.source == ReportSource.USER,
                _open(),
            )
        )
    ).first()
    return _row(row) if row is not None else None


async def create_report(
    session: AsyncSession,
    *,
    resolver: ReportTargetResolver,
    reporter_id: uuid.UUID,
    target_id: uuid.UUID,
    reason: ReportReason,
    details: str | None,
) -> ReportRow:
    """``POST /reports``: file (or return the open) report of ``reporter_id`` on the target.

    Locks the target (``resolver.lock``), then resolves it: 404
    ``report_target_not_found`` when it does not exist or the reporter may
    not see it (blocks ignored), 422 ``cannot_report_own_content`` for the
    reporter's own account or content. ``INSERT ... ON CONFLICT DO NOTHING``
    on the one-open-report index; a repeated report returns the open one.
    The caller commits.
    """
    target_type = resolver.target_type
    await resolver.lock(session, target_id)
    target = await resolver.resolve(session, reporter_id=reporter_id, target_id=target_id)
    if target is None:
        raise ReportTargetNotFoundError
    if target.owner_id == reporter_id:
        raise CannotReportOwnContentError
    inserted = (
        await session.execute(
            pg_insert(ModerationReport)
            .values(
                id=uuid7(),
                reporter_id=reporter_id,
                target_type=target_type,
                target_id=target_id,
                target_owner_id=target.owner_id,
                reason=reason,
                details=details,
                status=ReportStatus.OPEN,
                source=ReportSource.USER,
                priority=report_priority(reason),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    ModerationReport.reporter_id,
                    ModerationReport.target_type,
                    ModerationReport.target_id,
                ],
                index_where=_OPEN_USER_REPORT,
            )
            .returning(*_REPORT_COLUMNS)
        )
    ).first()
    if inserted is not None:
        report = _row(inserted)
        logger.info(
            "report_created",
            report_id=str(report.id),
            target_type=target_type.value,
            reason=reason.value,
        )
        return report
    existing = await _open_user_report(
        session, reporter_id=reporter_id, target_type=target_type, target_id=target_id
    )
    if existing is None:
        # The target lock serialises reports with resolutions, so the open report
        # that conflicted is still open; anything else is a broken invariant.
        msg = "an open report conflicted but cannot be read"
        raise RuntimeError(msg)
    return existing


# --- Reading --------------------------------------------------------------------------------


async def get_report(session: AsyncSession, report_id: uuid.UUID) -> ReportRow:
    """The report (no lock); 404 ``report_not_found``."""
    row = (
        await session.execute(sa.select(*_REPORT_COLUMNS).where(ModerationReport.id == report_id))
    ).first()
    if row is None:
        raise ReportNotFoundError
    return _row(row)


async def list_own_reports(
    session: AsyncSession,
    reporter_id: uuid.UUID,
    *,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[ReportRow], str | None]:
    """The reporter's own reports, newest first (``created_at DESC, id DESC``)."""
    after = codec.decode_optional(
        cursor, scope=MY_REPORTS_CURSOR_SCOPE, types=(datetime, uuid.UUID)
    )
    query = sa.select(*_REPORT_COLUMNS).where(
        ModerationReport.reporter_id == reporter_id,
        ModerationReport.source == ReportSource.USER,
    )
    if after is not None:
        own_columns: tuple[Any, ...] = (ModerationReport.created_at, ModerationReport.id)
        query = query.where(keyset_condition(own_columns, after, descending=True))
    rows = (
        await session.execute(
            query.order_by(ModerationReport.created_at.desc(), ModerationReport.id.desc()).limit(
                limit + 1
            )
        )
    ).all()
    return paginate(
        [_row(row) for row in rows],
        limit=limit,
        codec=codec,
        scope=MY_REPORTS_CURSOR_SCOPE,
        key=lambda report: (report.created_at, report.id),
    )


@dataclass(frozen=True, slots=True)
class QueueFilter:
    """Filters of ``GET /admin/reports`` (``status`` None: the open queue)."""

    status: ReportStatus | None = None
    target_type: ReportTargetType | None = None
    reason: ReportReason | None = None
    source: ReportSource | None = None

    @property
    def handled(self) -> bool:
        return self.status in HANDLED_STATUSES


async def list_queue(
    session: AsyncSession,
    queue: QueueFilter,
    *,
    limit: int,
    codec: CursorCodec,
    cursor: str | None,
) -> tuple[list[ReportRow], str | None]:
    """The moderation queue.

    Open and reviewing reports (``status`` open, reviewing or none) by
    ``priority ASC, created_at ASC, id ASC`` (``ix_moderation_reports_queue``);
    handled ones (``actioned``, ``dismissed``) by ``handled_at DESC, id DESC``
    (``ix_moderation_reports_handled``). Cursors of the two orders are not
    interchangeable (422 ``invalid_cursor``).
    """
    query = sa.select(*_REPORT_COLUMNS)
    if queue.status is None:
        query = query.where(_open())
    else:
        query = query.where(ModerationReport.status == queue.status)
    if queue.target_type is not None:
        query = query.where(ModerationReport.target_type == queue.target_type)
    if queue.reason is not None:
        query = query.where(ModerationReport.reason == queue.reason)
    if queue.source is not None:
        query = query.where(ModerationReport.source == queue.source)
    if queue.handled:
        handled_after = codec.decode_optional(
            cursor, scope=HANDLED_CURSOR_SCOPE, types=(datetime, uuid.UUID)
        )
        columns: tuple[Any, ...] = (ModerationReport.handled_at, ModerationReport.id)
        if handled_after is not None:
            query = query.where(keyset_condition(columns, handled_after, descending=True))
        query = query.order_by(ModerationReport.handled_at.desc(), ModerationReport.id.desc())
        rows = (await session.execute(query.limit(limit + 1))).all()
        return paginate(
            [_row(row) for row in rows],
            limit=limit,
            codec=codec,
            scope=HANDLED_CURSOR_SCOPE,
            key=lambda report: (_handled_at(report), report.id),
        )
    queue_after = codec.decode_optional(
        cursor, scope=QUEUE_CURSOR_SCOPE, types=(int, datetime, uuid.UUID)
    )
    queue_columns: tuple[Any, ...] = (
        ModerationReport.priority,
        ModerationReport.created_at,
        ModerationReport.id,
    )
    if queue_after is not None:
        query = query.where(keyset_condition(queue_columns, queue_after))
    query = query.order_by(*queue_columns)
    rows = (await session.execute(query.limit(limit + 1))).all()
    return paginate(
        [_row(row) for row in rows],
        limit=limit,
        codec=codec,
        scope=QUEUE_CURSOR_SCOPE,
        key=lambda report: (report.priority, report.created_at, report.id),
    )


def _handled_at(report: ReportRow) -> datetime:
    assert report.handled_at is not None  # handled statuses carry handled_at (CHECK)
    return report.handled_at


async def open_report_counts(
    session: AsyncSession, targets: Iterable[tuple[ReportTargetType, uuid.UUID]]
) -> dict[tuple[ReportTargetType, uuid.UUID], int]:
    """Open and reviewing reports per target (one GROUP BY for a page)."""
    wanted = set(targets)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(ModerationReport.target_type, ModerationReport.target_id, sa.func.count())
        .where(
            ModerationReport.target_type.in_(sorted({target_type for target_type, _ in wanted})),
            uuid_in(ModerationReport.target_id, {target_id for _, target_id in wanted}),
            _open(),
        )
        .group_by(ModerationReport.target_type, ModerationReport.target_id)
    )
    counts = {(ReportTargetType(row[0]), row[1]): int(row[2]) for row in rows}
    return {target: counts.get(target, 0) for target in wanted}


# --- Resolving ------------------------------------------------------------------------------


async def _lock_open_reports(
    session: AsyncSession, target_type: ReportTargetType, target_id: uuid.UUID
) -> list[uuid.UUID]:
    """Lock every open or reviewing report of the target (``FOR UPDATE ORDER BY id``)."""
    rows = await session.scalars(
        sa.select(ModerationReport.id)
        .where(
            ModerationReport.target_type == target_type,
            ModerationReport.target_id == target_id,
            _open(),
        )
        .order_by(ModerationReport.id)
        .with_for_update()
    )
    return list(rows)


async def _close_reports(
    session: AsyncSession,
    report_ids: Collection[uuid.UUID],
    *,
    action: ModerationAction,
    moderator_id: uuid.UUID,
    note: str | None,
    now: datetime,
) -> int:
    """Close the (locked) reports: ``dismissed`` for ``dismiss``, else ``actioned``."""
    if not report_ids:
        return 0
    status = ReportStatus.DISMISSED if action is ModerationAction.DISMISS else ReportStatus.ACTIONED
    await session.execute(
        sa.update(ModerationReport)
        .where(uuid_in(ModerationReport.id, set(report_ids)))
        .values(
            status=status,
            action=action,
            handled_by_id=moderator_id,
            handled_at=now,
            resolution_note=note,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    return len(report_ids)


@dataclass(frozen=True, slots=True)
class Resolution:
    """What a resolution did: the action, the target and how many reports it closed."""

    action: ModerationAction
    target_type: ReportTargetType
    target_id: uuid.UUID
    resolved_reports: int
    banned_user_id: uuid.UUID | None = None


async def resolve_report(
    session: AsyncSession,
    *,
    resolver_for: ResolverLookup,
    report_id: uuid.UUID,
    action: ModerationAction,
    moderator_id: uuid.UUID,
    note: str | None,
    now: datetime,
    effects: AfterCommit,
) -> Resolution:
    """``POST /admin/reports/{report_id}/resolve`` in one transaction (module docstring).

    404 ``report_not_found``; 422 ``cannot_moderate_self`` when the target's
    owner is the moderator; 409 ``report_already_resolved`` when the report
    is no longer open; ``ban_account`` errors propagate (404
    ``user_not_found`` for an owner deleted meanwhile, 403
    ``cannot_target_staff``). ``dismiss`` restores a held target;
    ``remove_content`` removes it; ``ban_user`` removes it and bans its owner.
    The caller commits, then runs ``effects`` and, after a ban,
    ``auth.invalidate_auth_state``.
    """
    report = await get_report(session, report_id)
    owner_id = report.target_owner_id
    if owner_id is not None and owner_id == moderator_id:
        raise CannotModerateSelfError
    if action is ModerationAction.BAN_USER:
        if owner_id is None:
            raise auth_service.UserNotFoundError
        await auth_service.lock_account(session, owner_id)
    resolver = resolver_for(report.target_type)
    await resolver.lock(session, report.target_id)
    open_ids = await _lock_open_reports(session, report.target_type, report.target_id)
    if report.id not in open_ids:
        raise ReportAlreadyResolvedError
    if action is ModerationAction.DISMISS:
        await resolver.restore(
            session,
            report.target_id,
            moderator_id=moderator_id,
            now=now,
            effects=effects,
            held_only=True,
        )
    else:
        await resolver.remove(
            session, report.target_id, moderator_id=moderator_id, now=now, effects=effects
        )
    banned: uuid.UUID | None = None
    if action is ModerationAction.BAN_USER:
        assert owner_id is not None  # checked above
        await auth_service.ban_account(session, actor_id=moderator_id, user_id=owner_id)
        banned = owner_id
    resolved = await _close_reports(
        session, open_ids, action=action, moderator_id=moderator_id, note=note, now=now
    )
    await resolver.release(session, report.target_id, effects=effects)
    logger.info(
        "reports_resolved",
        report_id=str(report.id),
        target_type=report.target_type.value,
        target_id=str(report.target_id),
        action=action.value,
        resolved=resolved,
        moderator_id=str(moderator_id),
    )
    return Resolution(
        action=action,
        target_type=report.target_type,
        target_id=report.target_id,
        resolved_reports=resolved,
        banned_user_id=banned,
    )


async def moderate_content(
    session: AsyncSession,
    *,
    resolver: ReportTargetResolver,
    target_id: uuid.UUID,
    moderator_id: uuid.UUID,
    restore: bool,
    note: str | None,
    now: datetime,
    effects: AfterCommit,
) -> int:
    """Direct remove or restore of a post or comment (``content:moderate``).

    404 through ``resolver.owner`` for an unknown target; 422
    ``cannot_moderate_self`` for the moderator's own content. Locks the
    target, then its open reports; removes (or restores) it; closes the open
    reports as ``actioned``/``remove_content`` (a restore: ``dismissed``/
    ``dismiss``); releases content deleted while reported. Returns how many
    reports were closed. The caller commits, then runs ``effects``.
    """
    owner_id = await resolver.owner(session, target_id)
    if owner_id == moderator_id:
        raise CannotModerateSelfError
    await resolver.lock(session, target_id)
    open_ids = await _lock_open_reports(session, resolver.target_type, target_id)
    if restore:
        await resolver.restore(
            session, target_id, moderator_id=moderator_id, now=now, effects=effects
        )
        action = ModerationAction.DISMISS
    else:
        await resolver.remove(
            session, target_id, moderator_id=moderator_id, now=now, effects=effects
        )
        action = ModerationAction.REMOVE_CONTENT
    resolved = await _close_reports(
        session, open_ids, action=action, moderator_id=moderator_id, note=note, now=now
    )
    await resolver.release(session, target_id, effects=effects)
    logger.info(
        "content_moderated",
        target_type=resolver.target_type.value,
        target_id=str(target_id),
        restore=restore,
        resolved=resolved,
        moderator_id=str(moderator_id),
    )
    return resolved
