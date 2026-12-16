"""The real verify task body (worker runtime, Celery retries) against PostgreSQL.

These tests are synchronous and run the Celery task eagerly
(``task.apply``): the worker runtime owns the process-wide resources (so
neither ``worker_resources`` nor ``app`` is used here) and Celery executes
every ``self.retry`` of an eager task at once, which exercises the retry
mapping and ``max_retries`` end to end. The photo store is replaced by an
outage, so no S3 is needed: every attempt retries until the attempts run out.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import sqlalchemy as sa
from botocore.exceptions import EndpointConnectionError

from app.core.config import Settings, get_settings
from app.core.db import db
from app.events.models import ProcessedEvent
from app.modules.media.enums import MediaStatus
from app.modules.observations.enums import ObservationStatus, StepOutcome
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.verification import pipeline
from app.workers import verify
from app.workers.runtime import run_async, shutdown_runtime
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.factories.verification import Submission, create_submission

_FAST_SECURITY = {
    "argon2_time_cost": 1,
    "argon2_memory_cost_kib": 8 * 1024,
    "argon2_parallelism": 1,
}


@pytest.fixture
def runtime(clean_database: None) -> Iterator[None]:
    """The worker runtime of this process, shut down before the tables are emptied."""
    yield
    shutdown_runtime()


@pytest.fixture
def storage_down(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Every photo read fails with a connection error (the store is down)."""
    attempts: list[uuid.UUID] = []

    async def unreachable(session: Any, media_id: uuid.UUID, **kwargs: Any) -> Any:
        attempts.append(media_id)
        raise EndpointConnectionError(endpoint_url="http://storage.internal:9000")

    monkeypatch.setattr(pipeline, "process_media", unreachable)
    monkeypatch.setattr(pipeline, "request_relay_sync", lambda settings: False)
    return attempts


async def _arrange(settings: Settings) -> Submission:
    security = settings.security.model_copy(update=_FAST_SECURITY)
    async with db.sessionmaker() as session:
        user = await create_user(session, settings=security)
        media_id = await insert_media_asset(session, owner_id=user.id, status=MediaStatus.UPLOADED)
        return await create_submission(session, user_id=user.id, media_id=media_id)


async def _state(observation_id: uuid.UUID, event_id: uuid.UUID) -> dict[str, Any]:
    async with db.sessionmaker() as session:
        observation = (
            await session.execute(
                sa.select(
                    Observation.status,
                    Observation.verification_attempts,
                    Observation.last_verification_error,
                ).where(Observation.id == observation_id)
            )
        ).one()
        logs = (
            await session.execute(
                sa.select(
                    VerificationLog.attempt,
                    VerificationLog.rule_name,
                    VerificationLog.outcome,
                    VerificationLog.details,
                )
                .where(VerificationLog.observation_id == observation_id)
                .order_by(VerificationLog.attempt, VerificationLog.seq)
            )
        ).all()
        claimed = await session.scalar(
            sa.select(sa.func.count())
            .select_from(ProcessedEvent)
            .where(ProcessedEvent.event_id == event_id)
        )
    return {"observation": observation, "logs": logs, "claimed": claimed}


@pytest.mark.usefixtures("runtime")
def test_the_task_retries_through_celery_until_the_attempts_run_out(
    storage_down: list[uuid.UUID],
) -> None:
    max_attempts = get_settings().verification.max_attempts
    submission = run_async(_arrange(get_settings()))

    result = verify.verify_observation.task.apply(kwargs={"envelope": submission.envelope})

    assert result.successful()
    assert result.get() is None
    assert len(storage_down) == max_attempts
    state = run_async(_state(submission.observation_id, submission.event_id))
    status, attempts, last_error = state["observation"]
    assert (status, attempts) == (ObservationStatus.EXPERT_REVIEW, max_attempts)
    assert last_error == "EndpointConnectionError: transient infrastructure error"
    logs = state["logs"]
    assert {log.attempt for log in logs} == set(range(1, max_attempts + 1))
    for attempt in range(1, max_attempts):
        assert [(log.rule_name, log.outcome) for log in logs if log.attempt == attempt] == [
            ("media_processing", StepOutcome.ERROR),
            ("aggregate", StepOutcome.ERROR),
        ]
    final = [log for log in logs if log.attempt == max_attempts]
    assert [(log.rule_name, log.outcome) for log in final] == [
        ("media_processing", StepOutcome.ERROR),
        ("aggregate", StepOutcome.INCONCLUSIVE),
    ]
    assert final[-1].details["reasons"] == ["retries_exhausted"]
    assert state["claimed"] == 1

    # A redelivery of the same message is a no-op.
    again = verify.verify_observation.task.apply(kwargs={"envelope": submission.envelope})

    assert again.successful()
    assert len(storage_down) == max_attempts
    assert run_async(_state(submission.observation_id, submission.event_id)) == state


@pytest.mark.usefixtures("runtime")
def test_a_malformed_envelope_is_rejected_by_the_real_task(
    storage_down: list[uuid.UUID],
) -> None:
    result = verify.verify_observation.task.apply(kwargs={"envelope": {"event_id": "x"}})

    assert result.state == "REJECTED"
    assert storage_down == []
