"""The hybrid verification pipeline: claim, process, evaluate, decide, finalise, recover.

:func:`handle_observation_submitted` is the ``verification`` consumer of
``observation.submitted`` (the Celery task in :mod:`app.workers.verify` only
runs it). One delivery is one *attempt*:

1. **Claim** (own transaction): ``UPDATE observations SET status='processing',
   verification_attempts = verification_attempts + 1, version_id = version_id + 1,
   updated_at = now() WHERE id = :id AND status IN ('pending', 'processing')
   AND deleted_at IS NULL RETURNING verification_attempts``. No row: the
   observation was decided or deleted meanwhile; the event is recorded in
   ``processed_events`` and nothing else happens. An event already recorded
   there is skipped at once (idempotent redelivery). If the claimed attempt
   exceeds ``verification.max_attempts`` (deliveries that crashed or timed out
   before finalising), the observation goes to ``expert_review``
   (``retries_exhausted``) without touching the photo.
2. **Media**: :func:`app.modules.media.processing.process_media` with private
   derivatives (photos stay private until verified), committed in its own
   transaction before any rule runs. ``ImageRejected`` rejects the
   observation (``low_quality``); a missing photo sends it to expert review
   (``media_unavailable``); storage and database outages retry.
3. **Rules**: the :class:`~app.modules.observations.verification.rules.RuleRegistry`
   of :class:`VerificationDeps` in order (built in:
   :mod:`.builtin_rules`), each with a fresh session and no transaction left
   open between rules. The first hard failure stops the run. A
   :class:`~app.modules.observations.verification.rules.RuleUnavailableError`
   (or a transient infrastructure error: database, storage, Redis
   connections) is logged as an ERROR row and handled by the rule's
   ``on_error``: ``skip`` continues without the rule, ``retry`` stops the run
   (on the last attempt the remaining rules still run, for the experts).
   After the ``visual_recognition`` step the top-1 prediction is resolved and
   becomes the context's ``candidate_species``.
4. **Decision** (:func:`decide`): hard failure -> ``rejected``; a ``retry``
   error -> back to ``pending`` with a backoff of
   ``min(retry_max, retry_base * 2**(attempt - 1))`` seconds, or
   ``expert_review`` (``retries_exhausted``) on the last attempt; otherwise
   ``expert_review`` with every applicable reason (``no_prediction``,
   ``conflict``, ``low_confidence``, and the reasons rules asked for such as
   the duplicate check's ``duplicate_conflict``), else ``verified`` -- or
   ``expert_review`` (``mock_classifier``) in staging/production while the
   classifier is the mock. The score is the weighted mean
   (``verification.weights``) of the PASSED/FAILED/INCONCLUSIVE rule scores.
5. **Finalise** (one transaction): the observation is re-read ``FOR UPDATE``
   (``populate_existing``); if it is no longer ``processing`` with the claimed
   attempt, a newer attempt owns it and this one is discarded. If it was
   deleted meanwhile, the rule rows and an aggregate row ``{"discarded":
   "deleted"}`` are written and the event is claimed, nothing else. Otherwise
   one ``verification_logs`` row per evaluated rule (``attempt``, ``seq`` in
   execution order), the ``aggregate`` row, the new state, the domain event
   (``ObservationVerified`` / ``ObservationRejected`` /
   ``ObservationReviewRequested``) and, for final decisions, the
   ``processed_events`` claim. Location sensitivity fails closed: only a
   ``verified`` decision takes the species' sensitivity, every other outcome
   sets it to True; the public location is then re-generalised from the raw
   point and the requested visibility.
6. **After commit**: a relay kick, and the photo is made public (verified
   public content) or private (rejected) through
   :func:`sync_media_visibility`; failures are logged and repaired by the
   reconcile task.

:func:`reconcile_verifications` (task ``circuif.verification.reconcile``)
recovers observations stuck in ``pending``/``processing`` (lost deliveries,
dead outbox rows, crashed workers) and :func:`reconcile_media_visibility`
repairs photos left in the wrong bucket: recent changes at the next run, and
every other decided or deleted observation through a sweep that resumes
where the previous run stopped, so no misplaced photo is ever abandoned.

Privacy (FOG-6, KVKK): the raw point is read only to build the rule context
and to re-generalise; it never reaches a log line, a ``verification_logs``
row, an event, an error text or a task result. Persisted and logged error
texts are ``"<ExceptionClass>: <fixed message>"``
(:func:`~app.modules.observations.verification.rules.error_text`), redacted.
"""

from __future__ import annotations

import asyncio
import functools
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Protocol

import sqlalchemy as sa
import structlog
from botocore.exceptions import BotoCoreError, ClientError
from geoalchemy2.shape import to_shape
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from app.core.config import GeoSettings, Settings, get_settings
from app.core.db import db
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.logging import redact_sensitive_text
from app.core.redis import RedisNotInitializedError, redis_manager
from app.core.storage import Bucket, ObjectNotFoundError
from app.events.consumer import PermanentEventError, claim_event, is_event_claimed, parse_envelope
from app.events.enums import OutboxStatus
from app.events.events import (
    DomainEvent,
    ObservationRejected,
    ObservationReviewRequested,
    ObservationSubmitted,
    ObservationVerified,
)
from app.events.models import OutboxEvent
from app.events.outbox import CORRELATION_ID_HEADER, record_event, requeue_dead_events
from app.events.publisher import EVENT_NAMESPACE, build_envelope, request_relay_sync
from app.events.subscriptions import Subscription, subscriptions_for
from app.modules.media.embedding import ImageEmbedder
from app.modules.media.processing import (
    ImageRejected,
    ProcessedMedia,
    default_embedder,
    process_media,
)
from app.modules.media.service import (
    MediaBrief,
    MediaNotFoundError,
    MediaNotReadyError,
    get_media_briefs,
    set_visibility,
)
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.geo import generalize_location, point_wkb
from app.modules.observations.models import Observation, VerificationLog
from app.modules.observations.verification.builtin_rules import (
    DUPLICATE_OF_KEY,
    MediaObservation,
    PredictionOutcome,
    build_rule_registry,
    ranked,
    resolve_top_prediction,
)
from app.modules.observations.verification.classifier import (
    MOCK_CLASSIFIER,
    MockClassifier,
    SpeciesClassifier,
    load_classifier,
)
from app.modules.observations.verification.external import (
    ExternalReferenceSource,
    load_external_reference,
)
from app.modules.observations.verification.moderation import (
    ContentModerationPipeline,
    build_moderation_pipeline,
)
from app.modules.observations.verification.rules import (
    MediaFacts,
    OnError,
    RuleContext,
    RuleRegistry,
    RuleResult,
    RuleUnavailableError,
    VerificationRule,
    error_text,
)
from app.modules.species.service import SpeciesBrief
from app.workers.runtime import RetryRequested

logger = structlog.get_logger(__name__)

# ``processed_events.consumer`` of this consumer (its subscription's name).
VERIFICATION_CONSUMER: Final = "verification"

# Review reasons (``ObservationReviewRequested.reasons`` and the aggregate row).
REASON_RETRIES_EXHAUSTED: Final = "retries_exhausted"
REASON_MEDIA_UNAVAILABLE: Final = "media_unavailable"
REASON_NO_PREDICTION: Final = "no_prediction"
REASON_CONFLICT: Final = "conflict"
REASON_LOW_CONFIDENCE: Final = "low_confidence"
REASON_MOCK_CLASSIFIER: Final = "mock_classifier"

# Pseudo-rule logged when the photo cannot be processed (no row on success).
MEDIA_PROCESSING_RULE: Final = "media_processing"
MEDIA_PROCESSING_VERSION: Final = "1"
AGGREGATE_RULE: Final = "aggregate"
AGGREGATE_VERSION: Final = "1"

# Fixed texts for errors that carry no safe message of their own.
TRANSIENT_ERROR_MESSAGE: Final = "transient infrastructure error"
MEDIA_UNAVAILABLE_MESSAGE: Final = "the photo is not available"
MAX_EXPLANATION_LENGTH: Final = 1000
_SCORE_DECIMALS: Final = 4

# Reconcile: extra grace on top of the task time limit and the longest retry
# backoff before an unfinished observation counts as stuck.
RECONCILE_GRACE_SECONDS: Final = 60
RECONCILE_BATCH_SIZE: Final = 100
# Photo visibility repair (reconcile_media_visibility), two passes per run
# over decided or deleted observations not changed within the grace period
# (the pipeline may be moving their photos right now):
# * recent: changed within the lookback, newest first, at most
#   VISIBILITY_MAX_PAGES pages: recent failures are repaired at the next run;
# * sweep: every such observation in primary-key order, VISIBILITY_SWEEP_PAGES
#   pages per run, resumed where the previous run stopped (position in
#   Redis) and started again from the first row after the last: every
#   misplaced photo is eventually repaired, however old it is and however
#   many observations changed after it.
VISIBILITY_LOOKBACK: Final = timedelta(days=7)
VISIBILITY_GRACE: Final = timedelta(seconds=60)
VISIBILITY_PAGE_SIZE: Final = 200
VISIBILITY_MAX_PAGES: Final = 10
VISIBILITY_SWEEP_PAGES: Final = 25
VISIBILITY_SWEEP_KEY: Final = ("verification", "visibility_sweep")

_SCORING_OUTCOMES: Final = frozenset(
    {StepOutcome.PASSED, StepOutcome.FAILED, StepOutcome.INCONCLUSIVE}
)
_CLAIMABLE_STATUSES: Final = (ObservationStatus.PENDING, ObservationStatus.PROCESSING)
_HTTP_SERVER_ERROR: Final = 500
_S3_THROTTLING_CODES: Final = frozenset({"SlowDown", "Throttling", "RequestTimeout"})

# Connection-level failures of the database, object storage and Redis: an
# outage, not a defect, so they are retried like RuleUnavailableError.
TRANSIENT_ERRORS: Final[tuple[type[BaseException], ...]] = (
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
    BotoCoreError,
    RedisConnectionError,
    RedisTimeoutError,
    ConnectionError,
    TimeoutError,
)


def is_transient(exc: BaseException) -> bool:
    """Whether ``exc`` is an infrastructure outage worth retrying.

    Database, storage and Redis connection errors and timeouts, plus S3
    server errors (5xx) and throttling answers.
    """
    if isinstance(exc, TRANSIENT_ERRORS):
        return True
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return (isinstance(status, int) and status >= _HTTP_SERVER_ERROR) or (
            error.get("Code") in _S3_THROTTLING_CODES
        )
    return False


def _is_unavailable(exc: BaseException) -> bool:
    return isinstance(exc, RuleUnavailableError) or is_transient(exc)


def retry_countdown(attempt: int, *, base_seconds: float, max_seconds: float) -> float:
    """Seconds before the next attempt: ``min(max, base * 2**(attempt - 1))``."""
    exponent = min(max(attempt - 1, 0), 60)
    return float(min(max_seconds, base_seconds * 2**exponent))


def _safe_explanation(text: str) -> str:
    return redact_sensitive_text(text)[:MAX_EXPLANATION_LENGTH]


def _verification_subscription() -> Subscription:
    for subscription in subscriptions_for(ObservationSubmitted.event_type):
        if subscription.consumer == VERIFICATION_CONSUMER:
            return subscription
    msg = f"{ObservationSubmitted.event_type!r} has no {VERIFICATION_CONSUMER!r} subscription"
    raise LookupError(msg)


# --- Dependencies ---------------------------------------------------------------------------


async def observations_by_media(
    session: AsyncSession, media_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, MediaObservation]:
    """The observations whose photo is one of ``media_ids`` (deleted ones included).

    The media-id -> observation lookup of the duplicate check (an
    observation has exactly one photo), with each observation's order key
    and current state.
    """
    wanted = set(media_ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(
            Observation.id,
            Observation.media_id,
            Observation.created_at,
            Observation.deleted_at,
            Observation.status,
        ).where(Observation.media_id.in_(wanted))
    )
    return {
        row.media_id: MediaObservation(
            observation_id=row.id,
            media_id=row.media_id,
            created_at=row.created_at,
            deleted=row.deleted_at is not None,
            status=row.status,
        )
        for row in rows
    }


@dataclass(frozen=True, slots=True)
class VerificationDeps:
    """The adapters and rules one worker process verifies with.

    Build it with :meth:`create` (anything not given is loaded from the
    settings; ``rules`` defaults to the built-in rules over the given
    adapters). ``settings`` ``None`` means the process settings.
    """

    classifier: SpeciesClassifier
    external_reference: ExternalReferenceSource
    moderation: ContentModerationPipeline
    embedder: ImageEmbedder
    rules: RuleRegistry
    settings: Settings | None = None

    @classmethod
    def create(
        cls,
        settings: Settings | None = None,
        *,
        classifier: SpeciesClassifier | None = None,
        external_reference: ExternalReferenceSource | None = None,
        moderation: ContentModerationPipeline | None = None,
        embedder: ImageEmbedder | None = None,
        rules: RuleRegistry | None = None,
    ) -> VerificationDeps:
        """Load what is missing from ``settings`` (raises ``PluginLoadError`` on bad config)."""
        config = settings or get_settings()
        classifier = classifier or load_classifier(config)
        external_reference = external_reference or load_external_reference(config)
        moderation = moderation or build_moderation_pipeline(config)
        if rules is None:
            rules = build_rule_registry(
                moderation=moderation,
                classifier=classifier,
                external_reference=external_reference,
                lookup=observations_by_media,
            )
        return cls(
            classifier=classifier,
            external_reference=external_reference,
            moderation=moderation,
            embedder=embedder or default_embedder(),
            rules=rules,
            settings=settings,
        )

    def current_settings(self) -> Settings:
        return self.settings or get_settings()


@functools.cache
def default_deps() -> VerificationDeps:
    """The process-wide dependencies, loaded once (worker start-up loads them eagerly)."""
    return VerificationDeps.create()


def uses_mock_classifier(deps: VerificationDeps, settings: Settings) -> bool:
    """Whether decisions would rest on the deterministic mock classifier."""
    return settings.verification.classifier == MOCK_CLASSIFIER or isinstance(
        deps.classifier, MockClassifier
    )


# --- Attempt state --------------------------------------------------------------------------


class HandlingResult(StrEnum):
    """What one delivery of ``observation.submitted`` did."""

    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPERT_REVIEW = "expert_review"
    RETRY = "retry"  # back to pending; the handler raises RetryRequested
    STALE = "stale"  # a newer attempt owns the observation; nothing written
    DELETED = "deleted"  # deleted while processing; logs written, no decision
    ALREADY_HANDLED = "already_handled"  # the event is in processed_events
    NOT_CLAIMABLE = "not_claimable"  # already decided, deleted or unknown


@dataclass(frozen=True, slots=True)
class LogEntry:
    """One ``verification_logs`` row of the running attempt (``seq`` is its position)."""

    rule_name: str
    rule_version: str
    step: VerificationStep
    outcome: StepOutcome
    score: float | None
    weight: float | None
    explanation: str
    details: dict[str, Any]
    duration_ms: int


@dataclass(frozen=True, slots=True)
class Contribution:
    """A rule score that enters the weighted mean."""

    rule: str
    score: float
    weight: float


@dataclass(slots=True)
class AttemptRun:
    """What the media processing and the rules of one attempt produced."""

    entries: list[LogEntry] = field(default_factory=list)
    contributions: list[Contribution] = field(default_factory=list)
    hard_failure: RejectionReason | None = None
    duplicate_of_id: uuid.UUID | None = None
    retry_error: str | None = None
    last_error: str | None = None
    errored_rules: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    media_unavailable: bool = False
    recognition_ran: bool = False
    predicted: SpeciesBrief | None = None
    decided: SpeciesBrief | None = None

    def add_error(
        self,
        name: str,
        version: str,
        step: VerificationStep,
        *,
        text: str,
        duration_ms: int,
        details: dict[str, Any],
    ) -> None:
        self.entries.append(
            LogEntry(name, version, step, StepOutcome.ERROR, None, None, text, details, duration_ms)
        )
        self.errored_rules.append(name)
        self.last_error = text


def aggregate_score(contributions: Iterable[Contribution]) -> float | None:
    """Weighted mean of the contributing scores (``None`` when nothing contributed)."""
    items = list(contributions)
    total = sum(item.weight for item in items)
    if total <= 0:
        return None
    score = sum(item.score * item.weight for item in items) / total
    return min(1.0, max(0.0, score))


class DecisionKind(StrEnum):
    VERIFIED = "verified"
    REJECTED = "rejected"
    EXPERT_REVIEW = "expert_review"
    RETRY = "retry"


@dataclass(frozen=True, slots=True)
class Decision:
    """The outcome of an attempt: kind, review reasons, rejection reason, species."""

    kind: DecisionKind
    reasons: tuple[str, ...] = ()
    rejection_reason: RejectionReason | None = None
    species: SpeciesBrief | None = None

    @property
    def status(self) -> ObservationStatus:
        return {
            DecisionKind.VERIFIED: ObservationStatus.VERIFIED,
            DecisionKind.REJECTED: ObservationStatus.REJECTED,
            DecisionKind.EXPERT_REVIEW: ObservationStatus.EXPERT_REVIEW,
            DecisionKind.RETRY: ObservationStatus.PENDING,
        }[self.kind]

    @property
    def is_final(self) -> bool:
        return self.kind is not DecisionKind.RETRY


def decide(
    *,
    hard_failure: RejectionReason | None,
    retry_error: bool,
    media_unavailable: bool,
    attempt: int,
    max_attempts: int,
    decided: SpeciesBrief | None,
    suggested_species_id: uuid.UUID | None,
    score: float | None,
    threshold: float,
    mock_in_production: bool,
    review_reasons: Sequence[str] = (),
) -> Decision:
    """The decision rule of the pipeline (see the module docstring); pure.

    ``review_reasons`` are the reasons rules asked for
    (:attr:`RuleResult.review_reasons`): they are added after the built-in
    ones and prevent an automatic verification.
    """
    if hard_failure is not None:
        return Decision(DecisionKind.REJECTED, rejection_reason=hard_failure)
    if retry_error:
        if attempt < max_attempts:
            return Decision(DecisionKind.RETRY)
        return Decision(DecisionKind.EXPERT_REVIEW, reasons=(REASON_RETRIES_EXHAUSTED,))
    if media_unavailable:
        return Decision(DecisionKind.EXPERT_REVIEW, reasons=(REASON_MEDIA_UNAVAILABLE,))
    reasons: list[str] = []
    if decided is None:
        reasons.append(REASON_NO_PREDICTION)
    elif suggested_species_id is not None and suggested_species_id != decided.id:
        reasons.append(REASON_CONFLICT)
    if score is None or score < threshold:
        reasons.append(REASON_LOW_CONFIDENCE)
    reasons.extend(reason for reason in review_reasons if reason not in reasons)
    if not reasons and mock_in_production:
        reasons.append(REASON_MOCK_CLASSIFIER)
    if reasons:
        return Decision(DecisionKind.EXPERT_REVIEW, reasons=tuple(reasons))
    return Decision(DecisionKind.VERIFIED, species=decided)


# --- Claim ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class ObservationSnapshot:
    """The claimed observation as the rules see it (raw point server-side only)."""

    observation_id: uuid.UUID
    user_id: uuid.UUID
    media_id: uuid.UUID
    category_code: str | None
    suggested_species_id: uuid.UUID | None
    observed_at: datetime
    location_cell: int
    location_visibility: LocationVisibility
    is_sensitive: bool
    latitude: float = field(repr=False)
    longitude: float = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Trace:
    """The event an attempt handles: its id (claimed, causation) and correlation id."""

    event_id: uuid.UUID | None
    correlation_id: str | None


@dataclass(frozen=True, slots=True)
class _Claim:
    result: HandlingResult | None
    attempt: int = 0
    snapshot: ObservationSnapshot | None = None


def _claim_statement(observation_id: uuid.UUID) -> sa.Update:
    return (
        sa.update(Observation)
        .where(
            Observation.id == observation_id,
            Observation.status.in_(_CLAIMABLE_STATUSES),
            Observation.deleted_at.is_(None),
        )
        .values(
            status=ObservationStatus.PROCESSING,
            verification_attempts=Observation.verification_attempts + 1,
            version_id=Observation.version_id + 1,
            updated_at=sa.func.now(),
        )
        .returning(Observation.verification_attempts)
        .execution_options(synchronize_session=False)
    )


def _raw_point(observation: Observation) -> tuple[float, float]:
    point = to_shape(observation.raw_location)
    return float(point.y), float(point.x)


async def _load_snapshot(session: AsyncSession, observation_id: uuid.UUID) -> ObservationSnapshot:
    observation = (
        await session.scalars(
            sa.select(Observation)
            .where(Observation.id == observation_id)
            .options(undefer(Observation.raw_location))
            .execution_options(populate_existing=True)
        )
    ).one()
    latitude, longitude = _raw_point(observation)
    return ObservationSnapshot(
        observation_id=observation.id,
        user_id=observation.user_id,
        media_id=observation.media_id,
        category_code=observation.category_code,
        suggested_species_id=observation.user_suggested_species_id,
        observed_at=observation.observed_at,
        location_cell=observation.generalized_grid_id,
        location_visibility=observation.location_visibility,
        is_sensitive=observation.is_location_sensitive,
        latitude=latitude,
        longitude=longitude,
    )


async def _claim(
    session_factory: async_sessionmaker[AsyncSession], observation_id: uuid.UUID, trace: _Trace
) -> _Claim:
    async with session_factory() as session:
        if trace.event_id is not None and await is_event_claimed(
            session, VERIFICATION_CONSUMER, trace.event_id
        ):
            return _Claim(HandlingResult.ALREADY_HANDLED)
        attempt = await session.scalar(_claim_statement(observation_id))
        if attempt is None:
            if trace.event_id is not None:
                await claim_event(session, VERIFICATION_CONSUMER, trace.event_id)
            await session.commit()
            return _Claim(HandlingResult.NOT_CLAIMABLE)
        snapshot = await _load_snapshot(session, observation_id)
        await session.commit()
    return _Claim(None, attempt=int(attempt), snapshot=snapshot)


# --- Media and rules ------------------------------------------------------------------------


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def media_facts(processed: ProcessedMedia) -> MediaFacts:
    """The rules' view of the processed photo."""
    return MediaFacts(
        media_id=processed.media_id,
        content_type=processed.content_type,
        sha256=processed.sha256,
        phash=processed.phash,
        dhash=processed.dhash,
        width=processed.width,
        height=processed.height,
        embedding=processed.embedding,
        image=processed.image,
    )


async def _process_media(
    session_factory: async_sessionmaker[AsyncSession],
    snapshot: ObservationSnapshot,
    deps: VerificationDeps,
    settings: Settings,
    run: AttemptRun,
) -> ProcessedMedia | None:
    """Process the photo (private derivatives) and commit; ``None`` if it failed."""
    started = time.perf_counter()
    step = VerificationStep.CONTENT_MODERATION
    try:
        async with session_factory() as session:
            processed = await process_media(
                session,
                snapshot.media_id,
                visibility=ContentVisibility.PRIVATE,
                settings=settings,
                embedder=deps.embedder,
            )
            await session.commit()
    except ImageRejected as exc:
        run.entries.append(
            LogEntry(
                MEDIA_PROCESSING_RULE,
                MEDIA_PROCESSING_VERSION,
                step,
                StepOutcome.FAILED,
                None,
                None,
                exc.explanation,
                {"stage": MEDIA_PROCESSING_RULE, "reason": exc.reason.value},
                _elapsed_ms(started),
            )
        )
        run.hard_failure = exc.reason
        return None
    except (MediaNotFoundError, MediaNotReadyError, ObjectNotFoundError) as exc:
        run.add_error(
            MEDIA_PROCESSING_RULE,
            MEDIA_PROCESSING_VERSION,
            step,
            text=error_text(exc, fallback=MEDIA_UNAVAILABLE_MESSAGE),
            duration_ms=_elapsed_ms(started),
            details={"stage": MEDIA_PROCESSING_RULE, "error_type": type(exc).__name__},
        )
        run.media_unavailable = True
        return None
    except Exception as exc:
        if not is_transient(exc):
            raise
        text = error_text(exc, fallback=TRANSIENT_ERROR_MESSAGE)
        run.add_error(
            MEDIA_PROCESSING_RULE,
            MEDIA_PROCESSING_VERSION,
            step,
            text=text,
            duration_ms=_elapsed_ms(started),
            details={
                "stage": MEDIA_PROCESSING_RULE,
                "error_type": type(exc).__name__,
                "on_error": OnError.RETRY.value,
            },
        )
        run.retry_error = text
        return None
    return processed


def _build_context(
    snapshot: ObservationSnapshot, attempt: int, processed: ProcessedMedia, settings: Settings
) -> RuleContext:
    return RuleContext(
        observation_id=snapshot.observation_id,
        user_id=snapshot.user_id,
        attempt=attempt,
        category_code=snapshot.category_code,
        suggested_species_id=snapshot.suggested_species_id,
        observed_at=snapshot.observed_at,
        latitude=snapshot.latitude,
        longitude=snapshot.longitude,
        location_cell=snapshot.location_cell,
        location_visibility=snapshot.location_visibility,
        is_sensitive_snapshot=snapshot.is_sensitive,
        media=media_facts(processed),
        settings=settings.verification,
    )


def _duplicate_of(result: RuleResult) -> uuid.UUID | None:
    value = result.details.get(DUPLICATE_OF_KEY)
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


async def _evaluate(
    rule: VerificationRule,
    ctx: RuleContext,
    session_factory: async_sessionmaker[AsyncSession],
    run: AttemptRun,
    settings: Settings,
) -> RuleContext:
    """Run one rule, record its row; return the context for the next rule."""
    started = time.perf_counter()
    recognition: PredictionOutcome | None = None
    try:
        async with session_factory() as session:
            result = await rule.evaluate(ctx, session)
            if not isinstance(result, RuleResult):
                msg = f"rule {rule.name!r} must return a RuleResult"
                raise TypeError(msg)
            if rule.step is VerificationStep.VISUAL_RECOGNITION and result.outcome not in {
                StepOutcome.ERROR,
                StepOutcome.SKIPPED,
            }:
                recognition = await resolve_top_prediction(
                    session,
                    result.predictions,
                    min_confidence=settings.verification.min_prediction_confidence,
                )
    except Exception as exc:
        if not _is_unavailable(exc):
            raise
        text = error_text(exc, fallback=TRANSIENT_ERROR_MESSAGE)
        run.add_error(
            rule.name,
            rule.version,
            rule.step,
            text=text,
            duration_ms=_elapsed_ms(started),
            details={"error_type": type(exc).__name__, "on_error": rule.on_error.value},
        )
        if rule.on_error is OnError.RETRY and run.retry_error is None:
            run.retry_error = text
        return ctx

    weight = settings.verification.weights.get(rule.name)
    contributes = (
        result.outcome in _SCORING_OUTCOMES
        and result.score is not None
        and weight is not None
        and weight > 0
    )
    if contributes and result.score is not None and weight is not None:
        run.contributions.append(Contribution(rule.name, float(result.score), float(weight)))
    run.entries.append(
        LogEntry(
            rule.name,
            rule.version,
            rule.step,
            result.outcome,
            result.score,
            weight if contributes else None,
            _safe_explanation(result.explanation),
            result.details,
            _elapsed_ms(started),
        )
    )
    if result.hard_failure is not None:
        run.hard_failure = result.hard_failure
        if result.hard_failure is RejectionReason.DUPLICATE:
            run.duplicate_of_id = _duplicate_of(result)
    run.review_reasons.extend(
        reason for reason in result.review_reasons if reason not in run.review_reasons
    )
    if recognition is not None:
        run.recognition_ran = True
        run.predicted = recognition.predicted
        run.decided = recognition.decided
        ctx = replace(
            ctx, predictions=ranked(result.predictions), candidate_species=recognition.decided
        )
    return ctx


async def run_attempt(
    session_factory: async_sessionmaker[AsyncSession],
    snapshot: ObservationSnapshot,
    attempt: int,
    deps: VerificationDeps,
    settings: Settings,
) -> AttemptRun:
    """Process the photo and run the rules of one attempt (nothing is decided here)."""
    run = AttemptRun()
    processed = await _process_media(session_factory, snapshot, deps, settings, run)
    if processed is None:
        return run
    ctx = _build_context(snapshot, attempt, processed, settings)
    last_attempt = attempt >= settings.verification.max_attempts
    for rule in deps.rules.rules():
        ctx = await _evaluate(rule, ctx, session_factory, run, settings)
        if run.hard_failure is not None:
            break
        if run.retry_error is not None and not last_attempt:
            break
    return run


# --- Finalise -------------------------------------------------------------------------------


async def _lock_observation(session: AsyncSession, observation_id: uuid.UUID) -> Observation | None:
    observation: Observation | None = await session.scalar(
        sa.select(Observation)
        .where(Observation.id == observation_id)
        .with_for_update()
        .options(undefer(Observation.raw_location), undefer(Observation.altitude_m))
        .execution_options(populate_existing=True)
    )
    return observation


async def _next_seq(session: AsyncSession, observation_id: uuid.UUID, attempt: int) -> int:
    current = await session.scalar(
        sa.select(sa.func.max(VerificationLog.seq)).where(
            VerificationLog.observation_id == observation_id, VerificationLog.attempt == attempt
        )
    )
    return 0 if current is None else int(current) + 1


def regeneralize(observation: Observation, *, sensitive: bool, geo: GeoSettings) -> None:
    """Set the sensitivity snapshot and recompute the public location from the raw point.

    The observation must be loaded with ``raw_location`` and ``altitude_m``
    undeferred.
    """
    latitude, longitude = _raw_point(observation)
    location = generalize_location(
        latitude=latitude,
        longitude=longitude,
        altitude_m=observation.altitude_m,
        requested=observation.requested_location_visibility,
        is_sensitive=sensitive,
        geo=geo,
    )
    observation.is_location_sensitive = sensitive
    observation.location_visibility = location.location_visibility
    observation.generalized_grid_id = location.grid_id
    observation.grid_resolution = location.grid_resolution
    if location.public_latitude is None or location.public_longitude is None:
        observation.public_location = None
    else:
        observation.public_location = point_wkb(location.public_latitude, location.public_longitude)
    observation.public_altitude_m = location.public_altitude_m


_AGGREGATE_OUTCOMES: Final = {
    DecisionKind.VERIFIED: StepOutcome.PASSED,
    DecisionKind.REJECTED: StepOutcome.FAILED,
    DecisionKind.EXPERT_REVIEW: StepOutcome.INCONCLUSIVE,
    DecisionKind.RETRY: StepOutcome.ERROR,
}


def _rounded(score: float | None) -> float | None:
    return None if score is None else round(score, _SCORE_DECIMALS)


def _explain(decision: Decision) -> str:
    if decision.kind is DecisionKind.VERIFIED:
        return "verified automatically"
    if decision.kind is DecisionKind.REJECTED:
        reason = decision.rejection_reason.value if decision.rejection_reason else "other"
        return f"rejected: {reason}"
    if decision.kind is DecisionKind.RETRY:
        return "a dependency is unavailable; retry scheduled"
    return "expert review: " + ", ".join(decision.reasons)


def _aggregate_entry(
    decision: Decision,
    run: AttemptRun,
    *,
    score: float | None,
    observation: Observation,
    settings: Settings,
    duration_ms: int,
) -> LogEntry:
    outcome = _AGGREGATE_OUTCOMES[decision.kind]
    details: dict[str, Any] = {
        "decision": decision.kind.value,
        "status": decision.status.value,
        "score": _rounded(score),
        "threshold": settings.verification.auto_verify_threshold,
        "reasons": list(decision.reasons),
        "rejection_reason": (
            decision.rejection_reason.value if decision.rejection_reason is not None else None
        ),
        "species_id": str(decision.species.id) if decision.species is not None else None,
        "predicted_species_id": str(run.predicted.id) if run.predicted is not None else None,
        "duplicate_of_id": str(run.duplicate_of_id) if run.duplicate_of_id else None,
        "contributions": [
            {"rule": item.rule, "score": _rounded(item.score), "weight": item.weight}
            for item in run.contributions
        ],
        "errors": list(run.errored_rules),
        "is_location_sensitive": observation.is_location_sensitive,
        "location_visibility": observation.location_visibility.value,
        "grid_resolution": observation.grid_resolution,
    }
    return LogEntry(
        AGGREGATE_RULE,
        AGGREGATE_VERSION,
        VerificationStep.AGGREGATE,
        outcome,
        None if outcome is StepOutcome.ERROR else _rounded(score),
        None,
        _explain(decision),
        details,
        duration_ms,
    )


def _discarded_entry(duration_ms: int) -> LogEntry:
    return LogEntry(
        AGGREGATE_RULE,
        AGGREGATE_VERSION,
        VerificationStep.AGGREGATE,
        StepOutcome.SKIPPED,
        None,
        None,
        "the observation was deleted while it was being verified",
        {"discarded": "deleted"},
        duration_ms,
    )


def _add_logs(
    session: AsyncSession,
    observation_id: uuid.UUID,
    attempt: int,
    first_seq: int,
    entries: Iterable[LogEntry],
) -> None:
    session.add_all(
        VerificationLog(
            observation_id=observation_id,
            attempt=attempt,
            seq=first_seq + offset,
            step=entry.step,
            rule_name=entry.rule_name,
            rule_version=entry.rule_version,
            outcome=entry.outcome,
            score=entry.score,
            weight=entry.weight,
            explanation=entry.explanation,
            details=entry.details,
            duration_ms=entry.duration_ms,
        )
        for offset, entry in enumerate(entries)
    )


def _apply_decision(
    observation: Observation,
    decision: Decision,
    run: AttemptRun,
    *,
    score: float | None,
    settings: Settings,
    now: datetime,
) -> DomainEvent | None:
    """Write the decision onto the locked observation; return its domain event."""
    verified = decision.species if decision.kind is DecisionKind.VERIFIED else None
    sensitive = verified.is_location_sensitive if verified is not None else True
    regeneralize(observation, sensitive=sensitive, geo=settings.geo)
    observation.status = decision.status
    if run.last_error is not None:
        observation.last_verification_error = run.last_error
    if decision.is_final and run.recognition_ran:
        observation.predicted_species_id = run.predicted.id if run.predicted else None
        observation.confidence_score = score
    if verified is not None:
        observation.species_id = verified.id
        observation.verification_method = VerificationMethod.AUTOMATIC
        observation.verified_at = now
        observation.rejection_reason = None
        return ObservationVerified(
            observation_id=observation.id,
            user_id=observation.user_id,
            species_id=verified.id,
            category_code=verified.category_code,
            verification_method=VerificationMethod.AUTOMATIC.value,
            confidence_score=score,
            is_location_sensitive=sensitive,
            observed_at=observation.observed_at,
            verified_at=now,
        )
    if decision.kind is DecisionKind.REJECTED and decision.rejection_reason is not None:
        observation.rejection_reason = decision.rejection_reason
        observation.verification_method = VerificationMethod.AUTOMATIC
        if decision.rejection_reason is RejectionReason.DUPLICATE:
            observation.duplicate_of_id = run.duplicate_of_id
        return ObservationRejected(
            observation_id=observation.id,
            user_id=observation.user_id,
            rejection_reason=decision.rejection_reason.value,
            verification_method=VerificationMethod.AUTOMATIC.value,
        )
    if decision.kind is DecisionKind.EXPERT_REVIEW:
        return ObservationReviewRequested(
            observation_id=observation.id,
            user_id=observation.user_id,
            category_code=observation.category_code,
            reasons=list(decision.reasons),
        )
    return None


@dataclass(frozen=True, slots=True)
class _Finalised:
    result: HandlingResult
    event_recorded: bool = False


_RESULT_BY_DECISION: Final = {
    DecisionKind.VERIFIED: HandlingResult.VERIFIED,
    DecisionKind.REJECTED: HandlingResult.REJECTED,
    DecisionKind.EXPERT_REVIEW: HandlingResult.EXPERT_REVIEW,
    DecisionKind.RETRY: HandlingResult.RETRY,
}


async def _finalise(
    session_factory: async_sessionmaker[AsyncSession],
    observation_id: uuid.UUID,
    *,
    attempt: int,
    statuses: Collection[ObservationStatus],
    run: AttemptRun,
    decision: Decision,
    score: float | None,
    settings: Settings,
    trace: _Trace,
    duration_ms: int,
) -> _Finalised:
    """Write the attempt's outcome in one transaction (see the module docstring, step 5)."""
    async with session_factory() as session, session.begin():
        observation = await _lock_observation(session, observation_id)
        if (
            observation is None
            or observation.status not in statuses
            or observation.verification_attempts != attempt
        ):
            return _Finalised(HandlingResult.STALE)
        first_seq = await _next_seq(session, observation_id, attempt)
        if observation.deleted_at is not None:
            _add_logs(
                session,
                observation_id,
                attempt,
                first_seq,
                [*run.entries, _discarded_entry(duration_ms)],
            )
            if trace.event_id is not None:
                await claim_event(session, VERIFICATION_CONSUMER, trace.event_id)
            return _Finalised(HandlingResult.DELETED)
        event = _apply_decision(
            observation, decision, run, score=score, settings=settings, now=datetime.now(UTC)
        )
        aggregate = _aggregate_entry(
            decision,
            run,
            score=score,
            observation=observation,
            settings=settings,
            duration_ms=duration_ms,
        )
        _add_logs(session, observation_id, attempt, first_seq, [*run.entries, aggregate])
        if event is not None:
            record_event(
                session, event, correlation_id=trace.correlation_id, causation_id=trace.event_id
            )
        if decision.is_final and trace.event_id is not None:
            await claim_event(session, VERIFICATION_CONSUMER, trace.event_id)
    return _Finalised(_RESULT_BY_DECISION[decision.kind], event_recorded=event is not None)


# --- After commit ---------------------------------------------------------------------------


async def _kick_relay(settings: Settings) -> None:
    # Blocking publish (with its own timeouts) off the event loop.
    await asyncio.to_thread(request_relay_sync, settings)


@dataclass(frozen=True, slots=True)
class _VisibilityTarget:
    media_id: uuid.UUID
    visibility: ContentVisibility


def desired_media_visibility(
    *, status: ObservationStatus, visibility: ContentVisibility, deleted: bool
) -> ContentVisibility:
    """PUBLIC only for verified, public, non-deleted observations; PRIVATE otherwise."""
    if status is ObservationStatus.VERIFIED and visibility is ContentVisibility.PUBLIC:
        return ContentVisibility.PRIVATE if deleted else ContentVisibility.PUBLIC
    return ContentVisibility.PRIVATE


async def _visibility_target(
    session: AsyncSession, observation_id: uuid.UUID
) -> _VisibilityTarget | None:
    row = (
        await session.execute(
            sa.select(
                Observation.media_id,
                Observation.status,
                Observation.visibility,
                Observation.deleted_at,
            ).where(Observation.id == observation_id)
        )
    ).first()
    await session.commit()
    if row is None:
        return None
    return _VisibilityTarget(
        row.media_id,
        desired_media_visibility(
            status=row.status, visibility=row.visibility, deleted=row.deleted_at is not None
        ),
    )


async def sync_media_visibility(
    session_factory: async_sessionmaker[AsyncSession], observation_id: uuid.UUID
) -> bool:
    """Put the observation's photo derivatives where its current state says.

    Public bucket for verified public observations, private bucket for
    everything else (:func:`app.modules.media.service.set_visibility`, which
    owns its transactions and holds no lock during storage I/O). After a move
    to the public bucket the observation is read again: if it became
    non-public meanwhile (deleted, say), the photo is moved back at once.
    Call it after the change was committed. Idempotent; returns whether
    derivatives were moved; storage and database errors propagate.
    """
    async with session_factory() as session:
        target = await _visibility_target(session, observation_id)
        if target is None:
            return False
        moved = await set_visibility(session, target.media_id, target.visibility)
        if target.visibility is ContentVisibility.PUBLIC:
            again = await _visibility_target(session, observation_id)
            if again is None or again.visibility is not ContentVisibility.PUBLIC:
                await set_visibility(session, target.media_id, ContentVisibility.PRIVATE)
                return True
    return moved


async def _sync_media_visibility_safely(
    session_factory: async_sessionmaker[AsyncSession], observation_id: uuid.UUID
) -> None:
    try:
        await sync_media_visibility(session_factory, observation_id)
    except Exception as exc:
        # The reconcile task retries; variant_url serves either bucket meanwhile.
        logger.warning(
            "verification_media_visibility_failed",
            observation_id=str(observation_id),
            error_type=type(exc).__name__,
        )


async def _after_commit(
    session_factory: async_sessionmaker[AsyncSession],
    observation_id: uuid.UUID,
    finalised: _Finalised,
    settings: Settings,
) -> None:
    if finalised.event_recorded:
        await _kick_relay(settings)
    if finalised.result in {HandlingResult.VERIFIED, HandlingResult.REJECTED}:
        await _sync_media_visibility_safely(session_factory, observation_id)


# --- The consumer ---------------------------------------------------------------------------


def _trace_of(event_id: uuid.UUID | None, headers: Mapping[str, Any] | None) -> _Trace:
    correlation = (headers or {}).get(CORRELATION_ID_HEADER)
    return _Trace(event_id, correlation if isinstance(correlation, str) else None)


def _retry_request(attempt: int, reason: str, settings: Settings) -> RetryRequested:
    countdown = retry_countdown(
        attempt,
        base_seconds=settings.verification.retry_base_seconds,
        max_seconds=settings.verification.retry_max_seconds,
    )
    return RetryRequested(countdown=countdown, reason=reason)


async def _finalise_or_retry(
    session_factory: async_sessionmaker[AsyncSession],
    observation_id: uuid.UUID,
    *,
    attempt: int,
    statuses: Collection[ObservationStatus],
    run: AttemptRun,
    decision: Decision,
    score: float | None,
    settings: Settings,
    trace: _Trace,
    duration_ms: int,
) -> _Finalised:
    try:
        return await _finalise(
            session_factory,
            observation_id,
            attempt=attempt,
            statuses=statuses,
            run=run,
            decision=decision,
            score=score,
            settings=settings,
            trace=trace,
            duration_ms=duration_ms,
        )
    except Exception as exc:
        if not is_transient(exc):
            raise
        # Nothing was written; the next attempt claims the observation again.
        reason = error_text(exc, fallback=TRANSIENT_ERROR_MESSAGE)
        raise _retry_request(attempt, reason, settings) from None


def _log_finished(
    observation_id: uuid.UUID,
    attempt: int,
    result: HandlingResult,
    decision: Decision,
    score: float | None,
) -> None:
    logger.info(
        "verification_finished",
        observation_id=str(observation_id),
        attempt=attempt,
        result=result.value,
        reasons=list(decision.reasons),
        rejection_reason=decision.rejection_reason.value if decision.rejection_reason else None,
        score=_rounded(score),
    )


async def handle_observation_submitted(
    envelope: Mapping[str, Any], *, deps: VerificationDeps | None = None
) -> HandlingResult:
    """Verify the observation of an ``observation.submitted`` envelope (one attempt).

    Raises :class:`~app.events.consumer.PermanentEventError` for an envelope
    that is malformed or not an ``observation.submitted`` event, and
    :class:`~app.workers.runtime.RetryRequested` when the attempt must be
    retried later (the observation is ``pending`` again). Returns what the
    delivery did. ``deps`` defaults to the process-wide
    :func:`default_deps`.
    """
    parsed, event = parse_envelope(envelope)
    if not isinstance(event, ObservationSubmitted):
        msg = f"the {VERIFICATION_CONSUMER} consumer does not handle {parsed.event_type!r}"
        raise PermanentEventError(msg)
    deps = deps or default_deps()
    settings = deps.current_settings()
    session_factory = db.sessionmaker
    trace = _trace_of(parsed.event_id, parsed.headers)
    observation_id = event.observation_id
    try:
        claim = await _claim(session_factory, observation_id, trace)
    except Exception as exc:
        if not is_transient(exc):
            raise
        reason = error_text(exc, fallback=TRANSIENT_ERROR_MESSAGE)
        raise _retry_request(1, reason, settings) from None
    if claim.result is not None or claim.snapshot is None:
        result = claim.result or HandlingResult.NOT_CLAIMABLE
        logger.info("verification_skipped", observation_id=str(observation_id), result=result.value)
        return result

    attempt, started = claim.attempt, time.perf_counter()
    verification = settings.verification
    if attempt > verification.max_attempts:
        run = AttemptRun()
        decision = Decision(DecisionKind.EXPERT_REVIEW, reasons=(REASON_RETRIES_EXHAUSTED,))
        score = None
    else:
        run = await run_attempt(session_factory, claim.snapshot, attempt, deps, settings)
        score = aggregate_score(run.contributions)
        decision = decide(
            hard_failure=run.hard_failure,
            retry_error=run.retry_error is not None,
            media_unavailable=run.media_unavailable,
            attempt=attempt,
            max_attempts=verification.max_attempts,
            decided=run.decided,
            suggested_species_id=claim.snapshot.suggested_species_id,
            score=score,
            threshold=verification.auto_verify_threshold,
            mock_in_production=settings.is_production_like and uses_mock_classifier(deps, settings),
            review_reasons=run.review_reasons,
        )
    finalised = await _finalise_or_retry(
        session_factory,
        observation_id,
        attempt=attempt,
        statuses=(ObservationStatus.PROCESSING,),
        run=run,
        decision=decision,
        score=score,
        settings=settings,
        trace=trace,
        duration_ms=_elapsed_ms(started),
    )
    _log_finished(observation_id, attempt, finalised.result, decision, score)
    await _after_commit(session_factory, observation_id, finalised, settings)
    if finalised.result is HandlingResult.RETRY:
        raise _retry_request(attempt, run.retry_error or TRANSIENT_ERROR_MESSAGE, settings)
    return finalised.result


# --- Recovery -------------------------------------------------------------------------------

# ``(task_name, envelope, task_id) -> None``: publishes one verify task
# (blocking; called in a worker thread). app.workers.verify provides the
# Celery implementation.
TaskSender = Callable[[str, dict[str, Any], str], None]


def reconcile_task_id(event_id: uuid.UUID, attempts: int) -> str:
    """Task id of a reconcile re-send of ``event_id`` at ``attempts`` attempts."""
    return str(
        uuid.uuid5(EVENT_NAMESPACE, f"{event_id}:{VERIFICATION_CONSUMER}:reconcile:{attempts}")
    )


def stuck_after(settings: Settings) -> timedelta:
    """How long an unfinished observation may stay unchanged before it counts as stuck."""
    return timedelta(
        seconds=settings.broker.task_time_limit_seconds
        + settings.verification.retry_max_seconds
        + RECONCILE_GRACE_SECONDS
    )


@dataclass(frozen=True, slots=True)
class _Leased:
    observation_id: uuid.UUID
    user_id: uuid.UUID
    media_id: uuid.UUID
    attempts: int


async def _lease_stuck(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, batch_size: int
) -> list[_Leased]:
    """Select stuck observations and touch them, so concurrent or later runs skip them
    for another stuck period (no row lock is held afterwards)."""
    stuck = (
        sa.select(Observation.id)
        .where(
            Observation.status.in_(_CLAIMABLE_STATUSES),
            Observation.deleted_at.is_(None),
            Observation.updated_at < sa.func.now() - stuck_after(settings),
        )
        .order_by(Observation.updated_at, Observation.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    statement = (
        sa.update(Observation)
        .where(Observation.id.in_(stuck.scalar_subquery()))
        .values(updated_at=sa.func.now(), version_id=Observation.version_id + 1)
        .returning(
            Observation.id,
            Observation.user_id,
            Observation.media_id,
            Observation.verification_attempts,
        )
        .execution_options(synchronize_session=False)
    )
    async with session_factory() as session, session.begin():
        rows = (await session.execute(statement)).all()
    return [
        _Leased(row.id, row.user_id, row.media_id, int(row.verification_attempts)) for row in rows
    ]


async def _submitted_event(
    session_factory: async_sessionmaker[AsyncSession], observation_id: uuid.UUID
) -> OutboxEvent | None:
    """The latest ``observation.submitted`` outbox row of the observation."""
    async with session_factory() as session:
        row: OutboxEvent | None = await session.scalar(
            sa.select(OutboxEvent)
            .where(
                OutboxEvent.event_type == ObservationSubmitted.event_type,
                OutboxEvent.aggregate_type == ObservationSubmitted.aggregate_type,
                OutboxEvent.aggregate_id == str(observation_id),
            )
            .order_by(OutboxEvent.occurred_at.desc(), OutboxEvent.id.desc())
            .limit(1)
        )
    return row


async def _resubmit(session_factory: async_sessionmaker[AsyncSession], item: _Leased) -> bool:
    """Record a fresh ``observation.submitted`` (its outbox row no longer exists)."""
    async with session_factory() as session, session.begin():
        observation = await session.scalar(
            sa.select(Observation)
            .where(
                Observation.id == item.observation_id,
                Observation.status.in_(_CLAIMABLE_STATUSES),
                Observation.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if observation is None:
            return False
        record_event(
            session,
            ObservationSubmitted(
                observation_id=item.observation_id, user_id=item.user_id, media_id=item.media_id
            ),
        )
    return True


class ReconcileAction(StrEnum):
    EXPIRED = "expired"  # attempts exhausted -> expert_review
    REQUEUED = "requeued"  # dead outbox row reset to pending
    RESENT = "resent"  # verify task sent again
    RESUBMITTED = "resubmitted"  # new observation.submitted recorded
    SKIPPED = "skipped"  # changed meanwhile


async def _reconcile_one(
    session_factory: async_sessionmaker[AsyncSession],
    item: _Leased,
    *,
    settings: Settings,
    send_task: TaskSender,
) -> ReconcileAction:
    row = await _submitted_event(session_factory, item.observation_id)
    if item.attempts >= settings.verification.max_attempts:
        finalised = await _finalise(
            session_factory,
            item.observation_id,
            attempt=item.attempts,
            statuses=_CLAIMABLE_STATUSES,
            run=AttemptRun(),
            decision=Decision(DecisionKind.EXPERT_REVIEW, reasons=(REASON_RETRIES_EXHAUSTED,)),
            score=None,
            settings=settings,
            trace=_trace_of(row.id if row else None, row.headers if row else None),
            duration_ms=0,
        )
        if finalised.result is HandlingResult.EXPERT_REVIEW:
            return ReconcileAction.EXPIRED
        return ReconcileAction.SKIPPED
    if row is None:
        resubmitted = await _resubmit(session_factory, item)
        return ReconcileAction.RESUBMITTED if resubmitted else ReconcileAction.SKIPPED
    if row.status is OutboxStatus.DEAD:
        async with session_factory() as session, session.begin():
            await requeue_dead_events(session, event_ids=[row.id])
        return ReconcileAction.REQUEUED
    subscription = _verification_subscription()
    await asyncio.to_thread(
        send_task,
        subscription.task_name,
        build_envelope(row),
        reconcile_task_id(row.id, item.attempts),
    )
    return ReconcileAction.RESENT


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """What one reconcile run did (counts only: safe to log)."""

    expired: int = 0
    requeued: int = 0
    resent: int = 0
    resubmitted: int = 0
    skipped: int = 0
    visibility_fixed: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "expired": self.expired,
            "requeued": self.requeued,
            "resent": self.resent,
            "resubmitted": self.resubmitted,
            "skipped": self.skipped,
            "visibility_fixed": self.visibility_fixed,
            "failures": self.failures,
        }


def _needs_move(brief: MediaBrief, visibility: ContentVisibility) -> bool:
    wrong = Bucket.ORIGINALS if visibility is ContentVisibility.PUBLIC else Bucket.PUBLIC
    return wrong in brief.variant_buckets


def _expired(deadline: float | None) -> bool:
    """Whether the ``time.monotonic()`` deadline of a run has passed."""
    return deadline is not None and time.monotonic() >= deadline


class SweepCursor(Protocol):
    """Where the visibility sweep stopped: the id of the last observation it handled."""

    async def load(self) -> uuid.UUID | None: ...

    async def save(self, position: uuid.UUID | None) -> None: ...


class RedisSweepCursor:
    """The sweep position in Redis (key :data:`VISIBILITY_SWEEP_KEY`, no expiry).

    Losing it (Redis flushed or unavailable) only restarts the sweep from
    the first observation; failures are logged, never raised.
    """

    def _key(self) -> str:
        return redis_manager.key(*VISIBILITY_SWEEP_KEY)

    async def load(self) -> uuid.UUID | None:
        try:
            raw = await redis_manager.client.get(self._key())
        except (RedisError, RedisNotInitializedError, OSError) as exc:
            logger.warning(
                "verification_visibility_sweep_cursor_failed", error_type=type(exc).__name__
            )
            return None
        if raw is None:
            return None
        try:
            return uuid.UUID(raw.decode() if isinstance(raw, bytes) else str(raw))
        except ValueError:
            return None

    async def save(self, position: uuid.UUID | None) -> None:
        try:
            if position is None:
                await redis_manager.client.delete(self._key())
            else:
                await redis_manager.client.set(self._key(), str(position))
        except (RedisError, RedisNotInitializedError, OSError) as exc:
            logger.warning(
                "verification_visibility_sweep_cursor_failed", error_type=type(exc).__name__
            )


@dataclass(slots=True)
class _RepairTally:
    """Counts of one repair run; ``seen`` avoids handling a row twice in a run."""

    fixed: int = 0
    failed: int = 0
    seen: set[uuid.UUID] = field(default_factory=set)


# (id, media_id, status, visibility, deleted_at, updated_at) of a repair candidate.
_CandidateSelect = sa.Select[
    uuid.UUID, uuid.UUID, ObservationStatus, ContentVisibility, datetime | None, datetime
]
_CandidateRow = sa.Row[
    uuid.UUID, uuid.UUID, ObservationStatus, ContentVisibility, datetime | None, datetime
]


def _repair_candidates(grace: timedelta) -> _CandidateSelect:
    """Decided or deleted observations not changed within ``grace``."""
    return sa.select(
        Observation.id,
        Observation.media_id,
        Observation.status,
        Observation.visibility,
        Observation.deleted_at,
        Observation.updated_at,
    ).where(
        Observation.updated_at < sa.func.now() - grace,
        sa.or_(
            Observation.status.in_([ObservationStatus.VERIFIED, ObservationStatus.REJECTED]),
            Observation.deleted_at.is_not(None),
        ),
    )


async def _repair_rows(
    session_factory: async_sessionmaker[AsyncSession],
    query: _CandidateSelect,
    tally: _RepairTally,
    deadline: float | None,
) -> tuple[list[_CandidateRow], int]:
    """Load one page and move the photos in the wrong bucket.

    Returns the page and how many of its rows were handled (fewer than the
    page only when the deadline passed).
    """
    async with session_factory() as session:
        rows = list((await session.execute(query)).all())
        briefs = await get_media_briefs(session, [row.media_id for row in rows])
    for handled, row in enumerate(rows):
        if _expired(deadline):
            return rows, handled
        if row.id in tally.seen:
            continue
        tally.seen.add(row.id)
        brief = briefs.get(row.media_id)
        target = desired_media_visibility(
            status=row.status, visibility=row.visibility, deleted=row.deleted_at is not None
        )
        if brief is None or not _needs_move(brief, target):
            continue
        try:
            await sync_media_visibility(session_factory, row.id)
        except Exception as exc:
            tally.failed += 1
            logger.warning(
                "verification_media_visibility_failed",
                observation_id=str(row.id),
                error_type=type(exc).__name__,
            )
        else:
            tally.fixed += 1
    return rows, len(rows)


def _recent_page(
    *,
    lookback: timedelta,
    grace: timedelta,
    page_size: int,
    keyset: tuple[datetime, uuid.UUID] | None,
) -> _CandidateSelect:
    """One page of the recent pass: candidates changed within ``lookback``, newest
    first, after ``keyset`` (read backwards from ``ix_observations_updated_at_id``)."""
    query = (
        _repair_candidates(grace)
        .where(Observation.updated_at >= sa.func.now() - lookback)
        .order_by(Observation.updated_at.desc(), Observation.id.desc())
        .limit(page_size)
    )
    if keyset is not None:
        query = query.where(sa.tuple_(Observation.updated_at, Observation.id) < sa.tuple_(*keyset))
    return query


async def _repair_recent(
    session_factory: async_sessionmaker[AsyncSession],
    tally: _RepairTally,
    *,
    lookback: timedelta,
    grace: timedelta,
    page_size: int,
    pages: int,
    deadline: float | None,
) -> None:
    keyset: tuple[datetime, uuid.UUID] | None = None
    for _ in range(pages):
        if _expired(deadline):
            return
        query = _recent_page(lookback=lookback, grace=grace, page_size=page_size, keyset=keyset)
        rows, handled = await _repair_rows(session_factory, query, tally, deadline)
        if handled < len(rows) or len(rows) < page_size:
            return
        keyset = (rows[-1].updated_at, rows[-1].id)


async def _repair_sweep(
    session_factory: async_sessionmaker[AsyncSession],
    tally: _RepairTally,
    *,
    grace: timedelta,
    page_size: int,
    pages: int,
    cursor: SweepCursor,
    deadline: float | None,
) -> None:
    position = await cursor.load()
    for _ in range(pages):
        if _expired(deadline):
            break
        query = _repair_candidates(grace).order_by(Observation.id).limit(page_size)
        if position is not None:
            query = query.where(Observation.id > position)
        rows, handled = await _repair_rows(session_factory, query, tally, deadline)
        if handled:
            position = rows[handled - 1].id
        if handled < len(rows):
            break
        if len(rows) < page_size:
            # The end: the next run starts again from the first observation.
            position = None
            break
    await cursor.save(position)


async def reconcile_media_visibility(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    lookback: timedelta = VISIBILITY_LOOKBACK,
    grace: timedelta = VISIBILITY_GRACE,
    page_size: int = VISIBILITY_PAGE_SIZE,
    max_pages: int = VISIBILITY_MAX_PAGES,
    sweep_pages: int = VISIBILITY_SWEEP_PAGES,
    cursor: SweepCursor | None = None,
    deadline: float | None = None,
) -> tuple[int, int]:
    """Move photos left in the wrong bucket; returns ``(fixed, failed)``.

    Candidates: verified, rejected or deleted observations not changed
    within ``grace``. A verified public observation whose derivatives are
    still private is published; a rejected, deleted or non-public one whose
    derivatives are still public is made private
    (:func:`sync_media_visibility`, which re-reads the state). Two passes
    (see :data:`VISIBILITY_SWEEP_PAGES`): the recent one (changed within
    ``lookback``, newest first, ``max_pages`` pages) and the sweep over
    every candidate in id order (``sweep_pages`` pages, resumed from
    ``cursor``, default :class:`RedisSweepCursor`), so nothing is left
    behind however old or however many newer rows there are. A failed move
    is counted, logged and retried by a later run. No new page or move is
    started after ``deadline`` (a ``time.monotonic()`` value); the sweep
    position is saved, so the next run continues there.
    """
    tally = _RepairTally()
    await _repair_recent(
        session_factory,
        tally,
        lookback=lookback,
        grace=grace,
        page_size=page_size,
        pages=max_pages,
        deadline=deadline,
    )
    await _repair_sweep(
        session_factory,
        tally,
        grace=grace,
        page_size=page_size,
        pages=sweep_pages,
        cursor=cursor or RedisSweepCursor(),
        deadline=deadline,
    )
    return tally.fixed, tally.failed


async def reconcile_verifications(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    send_task: TaskSender,
    batch_size: int = RECONCILE_BATCH_SIZE,
    deadline: float | None = None,
) -> ReconcileReport:
    """Recover observations stuck in ``pending``/``processing`` and misplaced photos.

    Stuck: unchanged for :func:`stuck_after` (task time limit + longest
    retry backoff + 60 s). Per stuck observation: attempts exhausted ->
    ``expert_review`` (``retries_exhausted``, aggregate row,
    ``ObservationReviewRequested``); else a ``dead`` ``observation.submitted``
    row is reset to pending (attempts 0); else the verify task is sent again
    with the envelope rebuilt from that row (same event id, task id
    :func:`reconcile_task_id`); an outbox row that no longer exists (purged)
    is replaced by a new ``observation.submitted`` event. Then
    :func:`reconcile_media_visibility`. Failures of one observation are
    logged and do not stop the others.

    ``deadline`` (a ``time.monotonic()`` value) bounds the run: no new
    observation, page or photo move is started after it, and the rest is
    left to the next run (stuck observations leased but not reached are
    picked up again after another stuck period, the photo sweep continues
    where it stopped). The task passes its time budget minus a margin, so a
    long backlog never makes the run exceed its time limit.
    """
    counts: dict[ReconcileAction, int] = dict.fromkeys(ReconcileAction, 0)
    failures = 0
    leased = [] if _expired(deadline) else await _lease_stuck(session_factory, settings, batch_size)
    for item in leased:
        if _expired(deadline):
            break
        try:
            action = await _reconcile_one(
                session_factory, item, settings=settings, send_task=send_task
            )
        except Exception as exc:
            failures += 1
            logger.warning(
                "verification_reconcile_failed",
                observation_id=str(item.observation_id),
                error_type=type(exc).__name__,
            )
            continue
        counts[action] += 1
        logger.info(
            "verification_reconciled",
            observation_id=str(item.observation_id),
            action=action.value,
            attempts=item.attempts,
        )
    fixed, failed = await reconcile_media_visibility(session_factory, deadline=deadline)
    if (
        counts[ReconcileAction.EXPIRED]
        or counts[ReconcileAction.REQUEUED]
        or counts[ReconcileAction.RESUBMITTED]
    ):
        await _kick_relay(settings)
    return ReconcileReport(
        expired=counts[ReconcileAction.EXPIRED],
        requeued=counts[ReconcileAction.REQUEUED],
        resent=counts[ReconcileAction.RESENT],
        resubmitted=counts[ReconcileAction.RESUBMITTED],
        skipped=counts[ReconcileAction.SKIPPED],
        visibility_fixed=fixed,
        failures=failures + failed,
    )
