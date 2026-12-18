"""Recovery: stuck observations and photos left in the wrong bucket.

``reconcile_verifications`` runs against PostgreSQL and S3 with a recording
task sender (no broker): observations are made "stuck" by moving their
``updated_at`` back past ``stuck_after(settings)``.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.enums import ContentVisibility
from app.core.redis import redis_manager
from app.core.storage import Bucket
from app.events.enums import OutboxStatus
from app.events.models import OutboxEvent
from app.events.publisher import EVENT_NAMESPACE, build_envelope
from app.modules.auth.models import User
from app.modules.media.service import get_media_brief, set_visibility
from app.modules.observations.enums import ObservationStatus, RejectionReason, StepOutcome
from app.modules.observations.verification import pipeline
from app.modules.observations.verification.classifier import ClassifierUnavailableError
from app.modules.observations.verification.pipeline import (
    VERIFICATION_CONSUMER,
    VISIBILITY_SWEEP_KEY,
    HandlingResult,
    ReconcileReport,
    handle_observation_submitted,
    reconcile_media_visibility,
    reconcile_task_id,
    reconcile_verifications,
    stuck_after,
    sync_media_visibility,
)
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested
from tests.factories.auth import create_user
from tests.factories.feed import bulk_observation_posts
from tests.factories.species import create_species
from tests.factories.verification import (
    ScriptedClassifier,
    Submission,
    create_submission,
    is_processed,
    load_observation,
    outbox_events,
    set_observation,
    verification_logs,
)
from tests.integration.observations.verification.conftest import MakeDeps
from tests.logs import capture_module_logs

LONG_AGO = timedelta(hours=3)


class RecordingSender:
    """Records verify tasks instead of publishing them; can be made to fail."""

    def __init__(self, error: Exception | None = None) -> None:
        self.sent: list[tuple[str, dict[str, Any], str]] = []
        self.error = error

    def __call__(self, task_name: str, envelope: dict[str, Any], task_id: str) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append((task_name, envelope, task_id))


async def _make_stuck(session: AsyncSession, observation_id: uuid.UUID, **values: Any) -> None:
    await set_observation(
        session, observation_id, updated_at=datetime.now(UTC) - LONG_AGO, **values
    )


async def _set_outbox(session: AsyncSession, event_id: uuid.UUID, **values: Any) -> None:
    await session.commit()
    await session.execute(sa.update(OutboxEvent).where(OutboxEvent.id == event_id).values(**values))
    await session.commit()


async def _reconcile(settings: Settings, sender: RecordingSender) -> ReconcileReport:
    return await reconcile_verifications(db.sessionmaker, settings=settings, send_task=sender)


async def _buckets(session: AsyncSession, media_id: uuid.UUID) -> frozenset[Bucket]:
    await session.commit()
    brief = await get_media_brief(session, media_id)
    await session.commit()
    assert brief is not None
    return brief.variant_buckets


def test_an_observation_counts_as_stuck_after_the_time_limit_and_the_longest_backoff(
    settings: Settings,
) -> None:
    expected = (
        settings.broker.task_time_limit_seconds + settings.verification.retry_max_seconds + 60
    )
    assert stuck_after(settings) == timedelta(seconds=expected)


def test_reconcile_task_ids_derive_from_the_event_and_the_attempts() -> None:
    event_id = uuid.uuid4()

    assert reconcile_task_id(event_id, 2) == str(
        uuid.uuid5(EVENT_NAMESPACE, f"{event_id}:verification:reconcile:2")
    )
    assert reconcile_task_id(event_id, 2) != reconcile_task_id(event_id, 3)


# --- Stuck observations -----------------------------------------------------------------------


async def test_a_stuck_observation_without_attempts_left_goes_to_experts(
    session: AsyncSession,
    make_deps: MakeDeps,
    worker_resources: Settings,
    submission: Submission,
) -> None:
    classifier = ScriptedClassifier(ClassifierUnavailableError("model server unavailable"))
    with pytest.raises(RetryRequested):
        await handle_observation_submitted(
            submission.envelope, deps=make_deps(classifier=classifier)
        )
    # The retry message was lost; meanwhile the operator lowered max_attempts.
    await _make_stuck(session, submission.observation_id)
    lowered = worker_resources.verification.model_copy(update={"max_attempts": 1})
    settings = worker_resources.model_copy(update={"verification": lowered})
    sender = RecordingSender()

    report = await _reconcile(settings, sender)

    assert report == ReconcileReport(expired=1)
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.EXPERT_REVIEW
    assert observation.is_location_sensitive is True
    logs = await verification_logs(session, submission.observation_id)
    # The aggregate continues the trail of attempt 1.
    assert [(log.attempt, log.seq, log.rule_name, log.outcome) for log in logs][-2:] == [
        (1, 3, "aggregate", StepOutcome.ERROR),
        (1, 4, "aggregate", StepOutcome.INCONCLUSIVE),
    ]
    assert logs[-1].details["reasons"] == ["retries_exhausted"]
    (_, requested) = await outbox_events(session, submission.observation_id)
    assert requested.event_type == "observation.review_requested"
    assert requested.headers["causation_id"] == str(submission.event_id)
    assert await is_processed(session, submission.event_id, VERIFICATION_CONSUMER)
    assert sender.sent == []


async def test_a_dead_submitted_event_is_requeued(
    session: AsyncSession, worker_resources: Settings, submission: Submission
) -> None:
    await _set_outbox(
        session, submission.event_id, status=OutboxStatus.DEAD, attempts=10, last_error="x"
    )
    await _make_stuck(session, submission.observation_id)

    report = await _reconcile(worker_resources, RecordingSender())

    assert report == ReconcileReport(requeued=1)
    (row,) = await outbox_events(session, submission.observation_id)
    assert (row.status, row.attempts) == (OutboxStatus.PENDING, 0)
    observation = await load_observation(session, submission.observation_id)
    assert observation.status is ObservationStatus.PENDING


async def test_a_lost_delivery_is_sent_again_with_the_same_event(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    worker_resources: Settings,
    submission: Submission,
) -> None:
    await _set_outbox(
        session, submission.event_id, status=OutboxStatus.PUBLISHED, published_at=sa.func.now()
    )
    await _make_stuck(session, submission.observation_id)
    sender = RecordingSender()

    report = await _reconcile(worker_resources, sender)

    assert report == ReconcileReport(resent=1)
    (row,) = await outbox_events(session, submission.observation_id)
    ((task_name, envelope, task_id),) = sender.sent
    assert task_name == "circuif.verification.verify_observation"
    assert envelope == build_envelope(row) == submission.envelope
    assert task_id == reconcile_task_id(submission.event_id, 0)
    assert await handle_observation_submitted(envelope, deps=deps) is HandlingResult.VERIFIED


async def test_a_purged_submitted_event_is_recorded_again(
    session: AsyncSession, worker_resources: Settings, submission: Submission
) -> None:
    await session.commit()
    await session.execute(sa.delete(OutboxEvent).where(OutboxEvent.id == submission.event_id))
    await session.commit()
    await _make_stuck(session, submission.observation_id)

    report = await _reconcile(worker_resources, RecordingSender())

    assert report == ReconcileReport(resubmitted=1)
    (row,) = await outbox_events(session, submission.observation_id)
    assert row.id != submission.event_id
    assert row.event_type == "observation.submitted"
    assert row.status is OutboxStatus.PENDING
    assert row.payload == submission.envelope["payload"]


@pytest.mark.parametrize(
    "state",
    [
        {},
        {"status": ObservationStatus.EXPERT_REVIEW, "updated_at": datetime(2026, 1, 1, tzinfo=UTC)},
        {
            "deleted_at": datetime(2026, 1, 1, tzinfo=UTC),
            "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        },
    ],
    ids=["recent", "decided", "deleted"],
)
async def test_recent_decided_and_deleted_observations_are_left_alone(
    session: AsyncSession,
    worker_resources: Settings,
    submission: Submission,
    state: dict[str, Any],
) -> None:
    if state:
        await set_observation(session, submission.observation_id, **state)
    sender = RecordingSender()

    report = await _reconcile(worker_resources, sender)

    assert report == ReconcileReport()
    assert sender.sent == []


async def test_a_reconciled_observation_is_not_touched_again_for_a_stuck_period(
    session: AsyncSession, worker_resources: Settings, submission: Submission
) -> None:
    await _make_stuck(session, submission.observation_id)
    sender = RecordingSender()

    first = await _reconcile(worker_resources, sender)
    second = await _reconcile(worker_resources, sender)

    assert (first.resent, second.resent) == (1, 0)
    assert len(sender.sent) == 1


async def test_a_failure_for_one_observation_does_not_stop_the_others(
    session: AsyncSession, worker_resources: Settings, submission: Submission, author: User
) -> None:
    dead = await create_submission(session, user_id=author.id, seed=21)
    await _set_outbox(session, dead.event_id, status=OutboxStatus.DEAD, attempts=10)
    for stuck in (submission, dead):
        await _make_stuck(session, stuck.observation_id)

    report = await _reconcile(worker_resources, RecordingSender(ConnectionError("broker down")))

    assert (report.failures, report.requeued) == (1, 1)


async def test_reconcile_starts_no_recovery_after_its_deadline(
    session: AsyncSession,
    worker_resources: Settings,
    submission: Submission,
) -> None:
    await _make_stuck(session, submission.observation_id)
    before = await load_observation(session, submission.observation_id)
    sender = RecordingSender()

    report = await reconcile_verifications(
        db.sessionmaker,
        settings=worker_resources,
        send_task=sender,
        deadline=time.monotonic() - 1,
    )

    assert report == ReconcileReport()
    assert sender.sent == []
    # Not even leased: the next run picks it up at once.
    after = await load_observation(session, submission.observation_id)
    assert (after.updated_at, after.version_id) == (before.updated_at, before.version_id)
    assert (await _reconcile(worker_resources, sender)).resent == 1


async def test_the_relay_is_kicked_when_reconcile_recorded_events(
    session: AsyncSession,
    worker_resources: Settings,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kicks: list[Settings] = []
    monkeypatch.setattr(pipeline, "request_relay_sync", kicks.append)
    await _set_outbox(session, submission.event_id, status=OutboxStatus.DEAD)
    await _make_stuck(session, submission.observation_id)

    await _reconcile(worker_resources, RecordingSender())

    assert kicks == [worker_resources]


# --- Photo visibility -------------------------------------------------------------------------


async def _verified_with_private_photo(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify, with the publication of the photo failing (it stays private)."""
    with monkeypatch.context() as patch:

        async def unavailable(*args: Any, **kwargs: Any) -> bool:
            raise ConnectionError("storage down")

        patch.setattr(pipeline, "set_visibility", unavailable)
        assert await handle_observation_submitted(submission.envelope, deps=deps) is (
            HandlingResult.VERIFIED
        )
    assert await _buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_a_verified_public_observation_with_a_private_photo_is_published(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(minutes=10)
    )

    assert await reconcile_media_visibility(db.sessionmaker) == (1, 0)

    assert await _buckets(session, submission.media_id) == {Bucket.PUBLIC}
    # Nothing left to repair.
    assert await reconcile_media_visibility(db.sessionmaker) == (0, 0)


@pytest.mark.parametrize(
    "change",
    [
        {"deleted_at": datetime(2026, 12, 1, tzinfo=UTC)},
        {"status": ObservationStatus.REJECTED, "rejection_reason": RejectionReason.OTHER},
        {"visibility": ContentVisibility.FOLLOWERS},
    ],
    ids=["deleted", "rejected", "followers-only"],
)
async def test_a_public_photo_of_non_public_content_is_made_private(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    change: dict[str, Any],
) -> None:
    await handle_observation_submitted(submission.envelope, deps=deps)
    assert await _buckets(session, submission.media_id) == {Bucket.PUBLIC}
    await set_observation(
        session,
        submission.observation_id,
        updated_at=datetime.now(UTC) - timedelta(minutes=10),
        **change,
    )

    assert await reconcile_media_visibility(db.sessionmaker) == (1, 0)

    assert await _buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_visibility_repair_leaves_changes_within_the_grace_period_alone(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pipeline may be moving the photo right now.
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(seconds=5)
    )

    assert await reconcile_media_visibility(db.sessionmaker) == (0, 0)


async def test_a_photo_misplaced_long_ago_is_repaired_by_the_sweep(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Beyond the recent pass's lookback: only the sweep reaches it.
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(days=30)
    )

    assert await reconcile_media_visibility(db.sessionmaker, max_pages=0) == (1, 0)

    assert await _buckets(session, submission.media_id) == {Bucket.PUBLIC}


async def test_a_misplaced_photo_behind_newer_rows_is_eventually_repaired(
    session: AsyncSession,
    *,
    deps: pipeline.VerificationDeps,
    worker_resources: Settings,
    author: User,
    anemone: SpeciesBrief,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two correctly placed observations changed more recently than the
    # misplaced one fill the recent pass on every run; repaired rows never
    # leave the newest end either. The sweep still reaches the misplaced one.
    placed = []
    for seed in (51, 52):
        item = await create_submission(
            session, user_id=author.id, suggested=anemone, seed=seed, settings=worker_resources
        )
        assert await handle_observation_submitted(item.envelope, deps=deps) is (
            HandlingResult.VERIFIED
        )
        placed.append(item)
    misplaced = await create_submission(
        session, user_id=author.id, suggested=anemone, seed=53, settings=worker_resources
    )
    await _verified_with_private_photo(session, deps, misplaced, monkeypatch)
    now = datetime.now(UTC)
    await set_observation(session, placed[0].observation_id, updated_at=now - timedelta(minutes=10))
    await set_observation(session, placed[1].observation_id, updated_at=now - timedelta(minutes=20))
    await set_observation(session, misplaced.observation_id, updated_at=now - timedelta(hours=1))
    budget: dict[str, Any] = {"page_size": 1, "max_pages": 1, "sweep_pages": 1}

    runs = [await reconcile_media_visibility(db.sessionmaker, **budget) for _ in range(3)]

    # The sweep walks the observations in id order, one per run here.
    assert runs == [(0, 0), (0, 0), (1, 0)]
    assert await _buckets(session, misplaced.media_id) == {Bucket.PUBLIC}
    # After the last row the sweep starts again from the first one.
    assert await reconcile_media_visibility(db.sessionmaker, **budget) == (0, 0)
    assert await redis_manager.client.get(redis_manager.key(*VISIBILITY_SWEEP_KEY)) is None
    assert await reconcile_media_visibility(db.sessionmaker, **budget) == (0, 0)
    position = await redis_manager.client.get(redis_manager.key(*VISIBILITY_SWEEP_KEY))
    assert position == str(placed[0].observation_id).encode()


def _plan_nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [plan, *(node for child in plan.get("Plans", []) for node in _plan_nodes(child))]


@pytest.mark.parametrize(
    "behind",
    [None, timedelta(days=1)],
    ids=["first-page", "next-page"],
)
async def test_recent_repair_pages_are_read_from_the_change_order_index(
    session: AsyncSession, behind: timedelta | None
) -> None:
    # The reconcile task runs every few minutes over the whole table: a page
    # must be a range of ix_observations_updated_at_id read in its order, not
    # a scan and sort of every observation. Sequential scans are disabled, as
    # the planner avoids them on a large table; a small test table would
    # otherwise always get one.
    keyset = None if behind is None else (datetime.now(UTC) - behind, uuid.UUID(int=7))
    query = pipeline._recent_page(
        lookback=pipeline.VISIBILITY_LOOKBACK,
        grace=pipeline.VISIBILITY_GRACE,
        page_size=pipeline.VISIBILITY_PAGE_SIZE,
        keyset=keyset,
    )
    sql = query.compile(dialect=session.get_bind().dialect, compile_kwargs={"literal_binds": True})
    # The plan depends on statistics, so the test builds its own instead of using what
    # other tests left behind: a production-like table whose lookback window holds
    # several pages of changes (2,000 changes ten minutes apart: about 1,000 in the
    # seven-day window against pages of 200; with fewer rows than a page, reading the
    # window and sorting it is rightly cheaper). The next page starts inside the window.
    # Everything happens in one transaction that is rolled back: ANALYZE samples the
    # transaction's own rows and its column statistics roll back with it (the row and
    # page counts it writes in place are reset by the truncation after the test).
    try:
        author = await create_user(session, commit=False)
        species = await create_species(session, commit=False)
        await bulk_observation_posts(
            session,
            author_ids=[author.id],
            species_ids=[species.id],
            posts_per_author=2_000,
            spacing=timedelta(minutes=10),
            commit=False,
        )
        await session.execute(
            sa.text("UPDATE observations SET updated_at = observed_at WHERE user_id = :author"),
            {"author": author.id},
        )
        await session.execute(sa.text("ANALYZE observations"))
        await session.execute(sa.text("SET LOCAL enable_seqscan = off"))
        explained = await session.scalar(sa.text(f"EXPLAIN (FORMAT JSON) {sql}"))
    finally:
        await session.rollback()

    nodes = _plan_nodes(explained[0]["Plan"])
    assert {node.get("Index Name") for node in nodes} & {"ix_observations_updated_at_id"}
    assert all(node["Node Type"] != "Sort" for node in nodes)


async def test_a_failed_repair_is_counted_and_retried_by_the_next_run(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(minutes=10)
    )

    async def unavailable(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("storage down")

    with monkeypatch.context() as patch, capture_module_logs(pipeline) as logs:
        patch.setattr(pipeline, "set_visibility", unavailable)
        # Seen by both passes, attempted and counted once.
        assert await reconcile_media_visibility(db.sessionmaker) == (0, 1)

    failures = [log for log in logs if log["event"] == "verification_media_visibility_failed"]
    assert failures == [
        {
            "event": "verification_media_visibility_failed",
            "observation_id": str(submission.observation_id),
            "error_type": "ConnectionError",
            "log_level": "warning",
        }
    ]
    assert await reconcile_media_visibility(db.sessionmaker) == (1, 0)
    assert await _buckets(session, submission.media_id) == {Bucket.PUBLIC}


async def test_visibility_repair_starts_nothing_after_its_deadline(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(minutes=10)
    )

    expired = time.monotonic() - 1
    assert await reconcile_media_visibility(db.sessionmaker, deadline=expired) == (0, 0)

    assert await _buckets(session, submission.media_id) == {Bucket.ORIGINALS}
    assert await reconcile_media_visibility(db.sessionmaker) == (1, 0)


async def test_the_sweep_works_without_its_saved_position(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(days=30)
    )

    async def redis_down(*args: Any, **kwargs: Any) -> None:
        raise RedisConnectionError("connection refused")

    with monkeypatch.context() as patch, capture_module_logs(pipeline) as logs:
        patch.setattr(redis_manager.client, "get", redis_down)
        patch.setattr(redis_manager.client, "set", redis_down)
        patch.setattr(redis_manager.client, "delete", redis_down)
        # The sweep starts from the first observation.
        assert await reconcile_media_visibility(db.sessionmaker, max_pages=0) == (1, 0)

    events = [log["event"] for log in logs]
    assert events.count("verification_visibility_sweep_cursor_failed") == 2


async def test_a_garbled_sweep_position_restarts_the_sweep(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(days=30)
    )
    await redis_manager.client.set(redis_manager.key(*VISIBILITY_SWEEP_KEY), "not-a-uuid")

    assert await reconcile_media_visibility(db.sessionmaker, max_pages=0) == (1, 0)


async def test_reconcile_reports_the_visibility_repairs(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    worker_resources: Settings,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    await set_observation(
        session, submission.observation_id, updated_at=datetime.now(UTC) - timedelta(minutes=10)
    )

    report = await _reconcile(worker_resources, RecordingSender())

    assert report == ReconcileReport(visibility_fixed=1)


async def test_a_photo_published_while_its_observation_was_deleted_is_moved_back(
    session: AsyncSession,
    deps: pipeline.VerificationDeps,
    submission: Submission,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _verified_with_private_photo(session, deps, submission, monkeypatch)
    calls: list[ContentVisibility] = []

    async def publish_then_delete(
        work: AsyncSession, media_id: uuid.UUID, visibility: ContentVisibility
    ) -> bool:
        calls.append(visibility)
        moved = await set_visibility(work, media_id, visibility)
        if visibility is ContentVisibility.PUBLIC:
            # The owner deletes the observation right after the move.
            await set_observation(session, submission.observation_id, deleted_at=datetime.now(UTC))
        return moved

    monkeypatch.setattr(pipeline, "set_visibility", publish_then_delete)

    assert await sync_media_visibility(db.sessionmaker, submission.observation_id) is True

    assert calls == [ContentVisibility.PUBLIC, ContentVisibility.PRIVATE]
    assert await _buckets(session, submission.media_id) == {Bucket.ORIGINALS}


async def test_syncing_an_unknown_observation_does_nothing(worker_resources: Settings) -> None:
    assert await sync_media_visibility(db.sessionmaker, uuid.uuid4()) is False
