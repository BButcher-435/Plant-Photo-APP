"""Scenario 5 (marker ``slow``): the full stack with a real Celery worker process.

The production worker command (``celery -A app.workers.celery_app worker``,
solo pool) consumes ``outbox_relay``, ``outbox`` and ``verification`` on the
test vhost, with the same database, Redis and S3 buckets as the API under
test. Nothing is driven by hand: the API commits the observation and its
``observation.submitted`` event, kicks the relay after the 202 (relay kicks
are on here), the worker's relay task publishes the verify task, and the
worker verifies the observation with the adapters it loaded at start-up.

* Scenario 5 (FOG-2): with the default (mock) adapters the observation must
  be verified within 5 s of the 202. The test measures the time from the 202
  (and, stricter, from sending the POST) until the observer's
  ``GET /observations/{id}`` answers ``verified``, asserts the target and
  reports both times (stdout and the JUnit properties
  ``verified_after_202_seconds`` / ``verified_after_request_seconds``).
* Scenario 4 on the real stack (FOG-4): the worker's classifier
  (:class:`tests.integration.e2e.plugins.FlakyClassifier`, configured by
  import path) is unavailable on the first attempt; the task retries itself
  through the broker after the configured backoff and the second attempt
  verifies the observation. Nothing is lost and nothing is dead-lettered.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, Final, cast

import anyio
import pytest
from celery import Celery
from kombu import Connection

from app.core.config import Settings
from app.core.storage import Bucket
from app.events.enums import OutboxStatus
from app.events.publisher import dispatch_task_id
from app.modules.observations.enums import StepOutcome
from app.modules.observations.verification.pipeline import VERIFICATION_CONSUMER
from app.workers.celery_app import OUTBOX_RELAY_QUEUE_NAME, celery_app
from tests.factories.verification import is_processed, load_observation, verification_logs
from tests.integration.e2e.helpers import (
    ALL_PASSED,
    SPIL,
    MobileUser,
    Platform,
    anemone_body,
    assert_metadata_free_webp,
    derivative_buckets,
    generalised_location,
    is_public_url,
    only_in,
    outbox_rows,
    photo_at,
    trail,
)
from tests.integration.e2e.plugins import STATE_FILE_ENV, UNAVAILABLE_MESSAGE
from tests.integration.events.helpers import purged_queue
from tests.integration.workers.helpers import WorkerProcess, contains_dead_letter, run_worker

pytestmark = pytest.mark.slow

# FOG-2: upload + pre-assessment within 5 s.
LATENCY_TARGET_SECONDS: Final = 5.0
WORKER_QUEUES: Final = (OUTBOX_RELAY_QUEUE_NAME, "outbox", "verification")
POLL_INTERVAL_SECONDS: Final = 0.05
# Upper bound of every wait, far above the target, so a failure shows the worker log.
GIVE_UP_SECONDS: Final = 60.0
# The FOG-4 worker's backoff before the second attempt.
RETRY_BASE_SECONDS: Final = 1.0
FLAKY_CLASSIFIER: Final = "tests.integration.e2e.plugins:FlakyClassifier"
# Log events of a worker that failed to do its job.
WORKER_FAILURES: Final = (
    "worker_runtime_init_failed",
    "outbox_relay_failed",
    "verification_task_failed",
    "verification_dependencies_invalid",
    "Traceback",
)


@pytest.fixture
def api_settings(api_settings: Settings) -> Settings:
    """Relay kicks on: the API asks the worker for a relay run after the 202."""
    return api_settings.model_copy(
        update={"outbox": api_settings.outbox.model_copy(update={"kick_on_commit": True})}
    )


def worker_environment(settings: Settings, broker_url: str) -> dict[str, str]:
    """What the worker needs beyond the inherited test environment: the session's buckets."""
    storage = settings.storage
    assert storage.endpoint_url is not None
    environment = {
        "CIRCUIF_BROKER__URL": broker_url,
        "CIRCUIF_STORAGE__ENDPOINT_URL": storage.endpoint_url,
        "CIRCUIF_STORAGE__REGION": storage.region,
        "CIRCUIF_STORAGE__ACCESS_KEY": storage.access_key.get_secret_value(),
        "CIRCUIF_STORAGE__SECRET_KEY": storage.secret_key.get_secret_value(),
        "CIRCUIF_STORAGE__ORIGINALS_BUCKET": storage.originals_bucket,
        "CIRCUIF_STORAGE__PUBLIC_BUCKET": storage.public_bucket,
        "CIRCUIF_STORAGE__MAX_UPLOAD_BYTES": str(storage.max_upload_bytes),
    }
    if storage.presign_endpoint_url is not None:
        environment["CIRCUIF_STORAGE__PRESIGN_ENDPOINT_URL"] = storage.presign_endpoint_url
    return environment


@contextmanager
def solo_worker(
    settings: Settings, broker_url: str, log_dir: Path, extra_env: Mapping[str, str]
) -> Iterator[WorkerProcess]:
    """A solo-pool worker on the relay, outbox and verification queues (emptied first)."""
    with ExitStack() as stack:
        for queue in WORKER_QUEUES:
            stack.enter_context(purged_queue(broker_url, queue))
        yield stack.enter_context(
            run_worker(
                cast("Celery[Any]", celery_app),
                log_dir,
                env={**worker_environment(settings, broker_url), **extra_env},
                queues=WORKER_QUEUES,
                pool="solo",
            )
        )


@pytest.fixture
def verification_worker(
    api_settings: Settings, test_broker_url: str, tmp_path: Path
) -> Iterator[WorkerProcess]:
    """The worker with the default adapters (mock classifier and external reference)."""
    with solo_worker(api_settings, test_broker_url, tmp_path, {}) as worker:
        yield worker


@pytest.fixture
def classifier_state(tmp_path: Path) -> Path:
    """The marker file of the flaky classifier (absent: its next call fails)."""
    return tmp_path / "classifier-was-unavailable"


@pytest.fixture
def flaky_classifier_worker(
    api_settings: Settings, test_broker_url: str, tmp_path: Path, classifier_state: Path
) -> Iterator[WorkerProcess]:
    """The worker with a classifier that is unavailable once, and a 1 s retry backoff."""
    extra_env = {
        "CIRCUIF_VERIFICATION__CLASSIFIER": FLAKY_CLASSIFIER,
        "CIRCUIF_VERIFICATION__RETRY_BASE_SECONDS": str(RETRY_BASE_SECONDS),
        STATE_FILE_ENV: str(classifier_state),
    }
    with solo_worker(api_settings, test_broker_url, tmp_path, extra_env) as worker:
        yield worker


async def wait_for(
    condition: Callable[[], Awaitable[bool]], worker: WorkerProcess, what: str
) -> None:
    """Poll ``condition`` until it holds; fail with the worker log after GIVE_UP_SECONDS."""
    deadline = time.monotonic() + GIVE_UP_SECONDS
    while not await condition():
        if time.monotonic() > deadline or not worker.is_running():
            pytest.fail(f"{what} did not happen within {GIVE_UP_SECONDS} s:\n{worker.log()}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def wait_for_decision(
    user: MobileUser, observation_id: uuid.UUID, worker: WorkerProcess
) -> str:
    """Poll the observer's GET until the observation left pending/processing; its status."""
    statuses: list[str] = []

    async def decided() -> bool:
        current = await user.observation(observation_id)
        assert current.status_code == 200, current.text
        statuses.append(current.json()["status"])
        return statuses[-1] not in {"pending", "processing"}

    await wait_for(decided, worker, "a decision")
    return statuses[-1]


def assert_clean_worker_log(worker: WorkerProcess) -> None:
    """No failure, and nothing private, in the worker's log lines (structlog, Celery)."""
    log = worker.log()
    for failure in WORKER_FAILURES:
        assert failure not in log, log
    for secret in ("ingested/", "uploads/", str(SPIL.latitude), str(SPIL.longitude)):
        assert secret not in log, secret


async def test_scenario_5_a_real_worker_verifies_the_anemone_within_five_seconds(
    platform: Platform,
    verification_worker: WorkerProcess,
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    session = platform.session
    observer = await platform.register("observer")
    media_id = await observer.upload_photo(platform.upload_to_presigned, photo_at(505, SPIL))
    body = anemone_body(media_id, platform.anemone, SPIL)

    sent = time.perf_counter()
    response = await observer.submit(body)
    accepted = time.perf_counter()
    assert response.status_code == 202, response.text
    observation_id = uuid.UUID(response.json()["id"])

    status = await wait_for_decision(observer, observation_id, verification_worker)
    verified_at = time.perf_counter()
    after_202, after_request = verified_at - accepted, verified_at - sent
    record_testsuite_property("verified_after_202_seconds", round(after_202, 3))
    record_testsuite_property("verified_after_request_seconds", round(after_request, 3))
    print(
        f"\nFOG-2: verified {after_202:.3f} s after the 202 "
        f"({after_request:.3f} s after sending the POST; target {LATENCY_TARGET_SECONDS} s)"
    )
    assert status == "verified", (status, verification_worker.log())
    assert after_202 <= LATENCY_TARGET_SECONDS, (after_202, verification_worker.log())

    verified = (await observer.observation(observation_id)).json()
    assert verified["species"]["id"] == str(platform.anemone.id)
    assert verified["verification_method"] == "automatic"
    assert verified["location"] == generalised_location(SPIL)
    SPIL.assert_not_in(verified)
    logs = await verification_logs(session, observation_id)
    assert trail(logs) == ALL_PASSED

    # After the decision's commit the worker publishes the photo and relays
    # observation.verified (its own kick).
    async def photo_public() -> bool:
        return await derivative_buckets(session, media_id) == only_in(Bucket.PUBLIC)

    async def events_published() -> bool:
        rows = await outbox_rows(session, observation_id)
        return [row.event_type for row in rows] == [
            "observation.submitted",
            "observation.verified",
        ] and all(row.status is OutboxStatus.PUBLISHED for row in rows)

    await wait_for(photo_public, verification_worker, "the move to the public bucket")
    await wait_for(events_published, verification_worker, "relaying observation.verified")
    submitted, _ = await outbox_rows(session, observation_id)
    assert await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    public = (await platform.view(None, observation_id)).json()
    assert public["status"] == "verified"
    assert is_public_url(public["media"]["display_url"])
    await assert_metadata_free_webp(public["media"]["display_url"], longest_side=1280)
    SPIL.assert_not_in(public)

    assert_clean_worker_log(verification_worker)


async def test_scenario_4_on_the_real_stack_the_retry_waits_in_the_broker_and_verifies(
    platform: Platform,
    flaky_classifier_worker: WorkerProcess,
    classifier_state: Path,
    test_broker_url: str,
) -> None:
    session = platform.session
    observer = await platform.register("observer")
    media_id = await observer.upload_photo(platform.upload_to_presigned, photo_at(606, SPIL))
    response = await observer.submit(anemone_body(media_id, platform.anemone, SPIL))
    assert response.status_code == 202, response.text
    observation_id = uuid.UUID(response.json()["id"])

    status = await wait_for_decision(observer, observation_id, flaky_classifier_worker)

    assert status == "verified", (status, flaky_classifier_worker.log())
    # The first attempt met the unavailable classifier.
    assert await anyio.Path(classifier_state).exists()
    observation = await load_observation(session, observation_id)
    assert observation.verification_attempts == 2
    assert observation.species_id == platform.anemone.id
    logs = await verification_logs(session, observation_id)
    reason = f"ClassifierUnavailableError: {UNAVAILABLE_MESSAGE}"
    assert trail(logs) == [
        (1, 0, "content_moderation", StepOutcome.PASSED),
        (1, 1, "duplicate_check", StepOutcome.PASSED),
        (1, 2, "visual_recognition", StepOutcome.ERROR),
        (1, 3, "aggregate", StepOutcome.ERROR),
        *[(2, seq, name, outcome) for _, seq, name, outcome in ALL_PASSED],
    ]
    assert logs[2].explanation == reason
    # The second attempt ran only after the backoff (both stamps are database time).
    assert logs[4].created_at - logs[3].created_at >= timedelta(seconds=RETRY_BASE_SECONDS)

    # One delivery id throughout (Celery retries keep the task id), never dead-lettered.
    submitted, verified = await outbox_rows(session, observation_id)
    assert verified.event_type == "observation.verified"
    assert await is_processed(session, submitted.id, VERIFICATION_CONSUMER)
    task_id = dispatch_task_id(submitted.id, VERIFICATION_CONSUMER)
    log = flaky_classifier_worker.log()
    assert log.count(f"circuif.verification.verify_observation[{task_id}] received") == 2
    assert reason in log  # the retry's recorded cause: the fixed, redacted text
    with Connection(test_broker_url) as connection:
        assert not await asyncio.to_thread(contains_dead_letter, connection, task_id)
    verified_view = (await observer.observation(observation_id)).json()
    assert verified_view["location"] == generalised_location(SPIL)
    SPIL.assert_not_in(verified_view)
    assert_clean_worker_log(flaky_classifier_worker)
