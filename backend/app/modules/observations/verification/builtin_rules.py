"""The built-in verification rules, in pipeline order.

1. ``content_moderation`` (hard gate, ``on_error=skip``): runs the
   :class:`~app.modules.observations.verification.moderation.ContentModerationPipeline`;
   a failed stage rejects the observation with the stage's reason.
2. ``duplicate_check`` (hard gate, ``on_error=retry``): exact and near
   duplicates through :func:`app.modules.media.dedup.find_duplicates`. A
   curated species reference image, or the photo of a non-deleted
   observation that precedes this one in ``(created_at, id)``, rejects the
   observation as ``duplicate`` (``duplicate_of_id`` names the earliest
   counted observation). A copy in a non-deleted *later* observation counts
   by that observation's state, so the outcome never depends on the order
   the copies are processed in: rejected -> ignored; verified or in expert
   review -> expert review (``duplicate_conflict``); still pending or
   processing -> the attempt is retried. Deleted and unattached matches are
   recorded as ignored (:class:`DuplicateCheckRule`).
3. ``visual_recognition`` (weight ``visual_recognition``, ``on_error=retry``):
   the classifier's top-k predictions. The decided species is the top-1
   prediction when it resolves to an active encyclopedia entry and its
   confidence reaches ``min_prediction_confidence``; the score is that
   confidence. No prediction, or an unresolved top-1, is INCONCLUSIVE with
   score 0.
4. ``habitat_match`` (weight ``habitat_match``, ``on_error=retry``): the raw
   point against the decided species' range (PostGIS, geodesic): 1.0 inside,
   ``max(0, 1 - distance_km / habitat_max_distance_km)`` outside, halved when
   the observation month (UTC) is outside ``active_months``. SKIPPED without a
   decided species or a range.
5. ``location_consistency`` (step ``habitat_match``, no weight: it never
   changes the score; ``on_error=skip``): the geodesic distance between the
   photo's EXIF GPS point and the submitted point. SKIPPED without an EXIF
   point; PASSED within ``verification.exif_location_tolerance_km``; farther:
   FAILED with the review reason ``exif_location_mismatch`` (expert review,
   never an automatic rejection: EXIF can be missing, stale or edited).
6. ``external_reference`` (weight ``external_reference``, ``on_error=retry``):
   the configured external source for the decided species and the stored H3
   cell. SKIPPED without a decided species, and without calling the source
   when the location is ``hidden`` (no region of a hidden observation is
   ever sent to a third party).

The pipeline (:mod:`.pipeline`) runs whatever its
:class:`~app.modules.observations.verification.rules.RuleRegistry` holds;
:func:`build_rule_registry` registers these six. Every rule gets the
adapters it needs through its constructor (Adapter + Strategy), so another
classifier, source or moderation stage never changes a rule.

``details`` of each rule (persisted in ``verification_logs`` and shown to
experts; plain JSON, never coordinates):

* ``content_moderation``: ``ModerationResult.to_details()`` (``passed``,
  ``failed_stage``, ``reason``, ``stages``).
* ``duplicate_check``: ``matches`` (each ``media_id``, ``kind``, ``purpose``,
  ``phash_distance``, ``dhash_distance``, ``similarity``, ``observation_id``,
  ``observation_status``, ``counted``, ``conflict`` (a later copy that was
  already accepted), ``ignored_reason`` = ``later`` (a later copy that was
  rejected) | ``deleted`` | ``no_observation`` | ``purpose`` | ``null``) and
  ``duplicate_of_id`` (:data:`DUPLICATE_OF_KEY`).
* ``visual_recognition``: ``classifier``, ``classifier_version``, ``top_k``,
  ``min_confidence``, ``predictions`` (``Prediction.to_details()``, best
  first), ``predicted_species_id`` (resolved top-1, any confidence) and
  ``decided_species_id``.
* ``habitat_match``: ``species_id``, ``inside``, ``distance_km`` (whole
  kilometres; 0 inside), ``in_season`` (``null`` without active months),
  ``max_distance_km``; or ``reason`` (``no_species`` | ``no_range``) when
  skipped.
* ``location_consistency``: ``distance_km`` (rounded to
  :data:`DISTANCE_ROUNDING_KM` km) and ``tolerance_km``; or ``reason``
  ``no_exif_location`` when skipped. Never a coordinate, a cell or an EXIF
  value.
* ``external_reference``: ``source``, ``source_version``, ``species_id``,
  ``matched``, ``skipped`` and ``reference`` (the source's own details); or
  ``reason`` (``no_species`` | ``hidden_location``) when skipped.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

import h3
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.media.dedup import (
    DuplicateMatch,
    DuplicateThresholds,
    ImageHashes,
    find_duplicates,
)
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationStep,
)
from app.modules.observations.verification.classifier import SpeciesClassifier
from app.modules.observations.verification.external import ExternalReferenceSource
from app.modules.observations.verification.moderation import ContentModerationPipeline
from app.modules.observations.verification.rules import (
    OnError,
    Prediction,
    RuleContext,
    RuleRegistry,
    RuleResult,
    RuleUnavailableError,
)
from app.modules.species.service import (
    SpeciesBrief,
    SpeciesNotFoundError,
    find_species_by_scientific_names,
    get_species_brief,
    habitat_relation,
)

# Rule names: ``verification_logs.rule_name`` and the keys of ``verification.weights``.
CONTENT_MODERATION_RULE: Final = "content_moderation"
DUPLICATE_CHECK_RULE: Final = "duplicate_check"
VISUAL_RECOGNITION_RULE: Final = "visual_recognition"
HABITAT_MATCH_RULE: Final = "habitat_match"
LOCATION_CONSISTENCY_RULE: Final = "location_consistency"
EXTERNAL_REFERENCE_RULE: Final = "external_reference"

# Details key of a ``duplicate`` hard failure naming the earliest counted
# observation; the pipeline stores it as ``observations.duplicate_of_id``.
DUPLICATE_OF_KEY: Final = "duplicate_of_id"
# Review reason of an observation whose photo a later, already accepted
# observation also has (see DuplicateCheckRule).
REASON_DUPLICATE_CONFLICT: Final = "duplicate_conflict"
# Review reason of an observation submitted far from its photo's EXIF GPS point.
REASON_EXIF_LOCATION_MISMATCH: Final = "exif_location_mismatch"
# location_consistency details carry the distance in multiples of this (never exact).
DISTANCE_ROUNDING_KM: Final = 5
# Number of predictions the visual recognition step asks the classifier for.
DEFAULT_TOP_K: Final = 5
# Factor applied to the habitat score when the observation month is outside
# the species' active months.
OUT_OF_SEASON_FACTOR: Final = 0.5
_METRES_PER_KM: Final = 1000.0
_SIMILARITY_DECIMALS: Final = 4


# --- Content moderation ---------------------------------------------------------------------


class ContentModerationRule:
    """Hard gate: the configured moderation stages, stopping at the first failure."""

    name = CONTENT_MODERATION_RULE
    version = "1"
    step = VerificationStep.CONTENT_MODERATION
    on_error = OnError.SKIP

    def __init__(self, moderation: ContentModerationPipeline) -> None:
        self._moderation = moderation

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        result = await self._moderation.check(ctx.media)
        details = result.to_details()
        if result.passed:
            return RuleResult(
                outcome=StepOutcome.PASSED,
                score=None,
                explanation=result.explanation,
                details=details,
            )
        return RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation=result.explanation,
            details=details,
            hard_failure=result.reason or RejectionReason.OTHER,
        )


# --- Duplicate check ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MediaObservation:
    """The observation a media asset is the photo of (duplicate ordering and state)."""

    observation_id: uuid.UUID
    media_id: uuid.UUID
    created_at: datetime
    deleted: bool
    status: ObservationStatus

    @property
    def order_key(self) -> tuple[datetime, uuid.UUID]:
        return self.created_at, self.observation_id


# ``(session, media_ids) -> {media_id: MediaObservation}``; media without an
# observation are absent. The pipeline provides it
# (:func:`app.modules.observations.verification.pipeline.observations_by_media`).
ObservationLookup = Callable[
    [AsyncSession, Collection[uuid.UUID]], Awaitable[Mapping[uuid.UUID, MediaObservation]]
]


class DuplicateCopyPendingError(RuleUnavailableError):
    """A later observation with a copy of the photo is still being verified.

    Its outcome decides this one's (see :class:`DuplicateCheckRule`), so the
    attempt is retried later (``on_error=retry``); once the attempts are
    exhausted the observation goes to expert review.
    """

    def __init__(self) -> None:
        super().__init__("a later observation with a copy of the photo is still being verified")


def _match_details(match: DuplicateMatch) -> dict[str, Any]:
    similarity = (
        None if match.similarity is None else round(float(match.similarity), _SIMILARITY_DECIMALS)
    )
    return {
        "media_id": str(match.media_id),
        "kind": match.kind.value,
        "purpose": match.purpose.value,
        "phash_distance": match.phash_distance,
        "dhash_distance": match.dhash_distance,
        "similarity": similarity,
        "observation_id": None,
        "observation_status": None,
        "counted": False,
        "conflict": False,
        "ignored_reason": None,
    }


class _Verdict(StrEnum):
    """How one match of the duplicate check counts (see :class:`DuplicateCheckRule`)."""

    COUNTED = "counted"  # a reference image or an earlier observation: duplicate
    CONFLICT = "conflict"  # a later observation already accepted: expert review
    UNDECIDED = "undecided"  # a later observation still being verified: wait
    IGNORED = "ignored"


# A later observation's copy counts by its state: verified or in expert
# review, it already passed its own duplicate check (expert_review may still
# be approved); pending or processing, its outcome is not known yet;
# rejected, it is ignored.
_LATER_COPY_VERDICTS: Final = {
    ObservationStatus.VERIFIED: _Verdict.CONFLICT,
    ObservationStatus.EXPERT_REVIEW: _Verdict.CONFLICT,
    ObservationStatus.PENDING: _Verdict.UNDECIDED,
    ObservationStatus.PROCESSING: _Verdict.UNDECIDED,
}


def _ignored_reason(match: DuplicateMatch, owner: MediaObservation | None) -> str | None:
    """Why a match that is not a reference image never counts (``None``: it may count)."""
    if match.purpose is not MediaPurpose.OBSERVATION:
        return "purpose"
    if owner is None:
        return "no_observation"
    return "deleted" if owner.deleted else None


def _judge(
    match: DuplicateMatch, owner: MediaObservation | None, current: MediaObservation
) -> tuple[_Verdict, str | None]:
    """The verdict of one match and, for an ignored one, why."""
    if match.purpose is MediaPurpose.SPECIES_REFERENCE:
        return _Verdict.COUNTED, None
    ignored_reason = _ignored_reason(match, owner)
    if ignored_reason is not None or owner is None:
        return _Verdict.IGNORED, ignored_reason
    if owner.order_key < current.order_key:
        return _Verdict.COUNTED, None
    verdict = _LATER_COPY_VERDICTS.get(owner.status, _Verdict.IGNORED)
    return verdict, "later" if verdict is _Verdict.IGNORED else None


def _duplicate_result(
    entries: list[dict[str, Any]],
    verdicts: Sequence[_Verdict],
    earliest: MediaObservation | None,
) -> RuleResult:
    """Reject on a counted match, else review on a conflict, else wait, else pass."""
    duplicate_of = None if earliest is None else str(earliest.observation_id)
    details = {"matches": entries, DUPLICATE_OF_KEY: duplicate_of}
    if _Verdict.COUNTED in verdicts:
        explanation = (
            "the photo duplicates an earlier observation"
            if earliest is not None
            else "the photo duplicates a species reference image"
        )
        return RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation=explanation,
            details=details,
            hard_failure=RejectionReason.DUPLICATE,
        )
    if _Verdict.CONFLICT in verdicts:
        return RuleResult(
            outcome=StepOutcome.INCONCLUSIVE,
            score=None,
            explanation=(
                "a later observation with a copy of the photo was already accepted; "
                "experts decide which one is the original"
            ),
            details=details,
            review_reasons=(REASON_DUPLICATE_CONFLICT,),
        )
    if _Verdict.UNDECIDED in verdicts:
        raise DuplicateCopyPendingError
    return RuleResult(
        outcome=StepOutcome.PASSED,
        score=None,
        explanation="only rejected, deleted or unattached copies were found",
        details=details,
    )


class DuplicateCheckRule:
    """Hard gate: the photo must not copy an earlier observation or a reference image.

    ``lookup`` maps media ids to their observations (the module that owns
    observations provides it); the rule decides which matches count:

    * a curated species reference image, or the photo of a non-deleted
      observation that precedes this one in ``(created_at, id)``: counted,
      the observation is rejected as ``duplicate`` (``duplicate_of_id`` names
      the earliest counted observation);
    * the photo of a non-deleted *later* observation: judged by that
      observation's state, because the later copy may have been checked
      before this photo was processed (this attempt was delayed or retried,
      or two workers ran at once) and then could not see it. ``rejected``:
      ignored (``later``). ``verified`` or ``expert_review``: the copy passed
      its own check, so verifying this one too would let two live copies
      pass; the observation goes to expert review
      (:data:`REASON_DUPLICATE_CONFLICT`, ``conflict`` marks the matches).
      ``pending`` or ``processing``: not decided yet (it rejects itself as a
      copy of this one if its check sees this photo), so
      :class:`DuplicateCopyPendingError` retries the attempt later;
    * deleted observations, unattached uploads and other purposes: ignored.

    Hashes are committed before any rule runs, so of two copies checked at
    the same time at least the one whose hashes were committed second sees
    the other: with these rules at most one of two live copies is ever
    verified automatically, whatever order they are processed in.
    """

    name = DUPLICATE_CHECK_RULE
    version = "2"
    step = VerificationStep.DUPLICATE_CHECK
    on_error = OnError.RETRY

    def __init__(self, *, lookup: ObservationLookup) -> None:
        self._lookup = lookup

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        media = ctx.media
        matches = await find_duplicates(
            session,
            media.media_id,
            hashes=ImageHashes(sha256=media.sha256, phash=media.phash, dhash=media.dhash),
            embedding=media.embedding,
            thresholds=DuplicateThresholds.from_settings(ctx.settings),
        )
        if not matches:
            return RuleResult(
                outcome=StepOutcome.PASSED,
                score=None,
                explanation="no duplicate found",
                details={"matches": [], DUPLICATE_OF_KEY: None},
            )
        owners = await self._lookup(session, {media.media_id, *(m.media_id for m in matches)})
        current = owners.get(media.media_id)
        if current is None or current.observation_id != ctx.observation_id:
            msg = "the observation being verified is not the owner of its media"
            raise LookupError(msg)

        entries: list[dict[str, Any]] = []
        verdicts: list[_Verdict] = []
        earliest: MediaObservation | None = None
        for match in matches:
            entry = _match_details(match)
            owner = owners.get(match.media_id)
            if owner is not None:
                entry["observation_id"] = str(owner.observation_id)
                entry["observation_status"] = owner.status.value
            verdict, ignored_reason = _judge(match, owner, current)
            entry["counted"] = verdict is _Verdict.COUNTED
            entry["conflict"] = verdict is _Verdict.CONFLICT
            entry["ignored_reason"] = ignored_reason
            if (
                verdict is _Verdict.COUNTED
                and owner is not None
                and (earliest is None or owner.order_key < earliest.order_key)
            ):
                earliest = owner
            verdicts.append(verdict)
            entries.append(entry)
        return _duplicate_result(entries, verdicts, earliest)


# --- Visual recognition ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PredictionOutcome:
    """The species a list of predictions points to.

    ``top`` is the best prediction (``None`` without predictions);
    ``predicted`` the active encyclopedia entry it resolves to, whatever its
    confidence; ``decided`` is ``predicted`` when ``top`` reaches the minimum
    confidence.
    """

    top: Prediction | None
    predicted: SpeciesBrief | None
    decided: SpeciesBrief | None


def ranked(predictions: Sequence[Prediction]) -> tuple[Prediction, ...]:
    """Predictions best first (stable for equal confidences)."""
    return tuple(sorted(predictions, key=lambda prediction: -prediction.confidence))


async def resolve_top_prediction(
    session: AsyncSession, predictions: Sequence[Prediction], *, min_confidence: float
) -> PredictionOutcome:
    """Resolve the best prediction to an active encyclopedia entry.

    A prediction with a ``species_id`` resolves to that entry if it exists
    and is active; one with only a ``scientific_name`` through
    :func:`app.modules.species.service.find_species_by_scientific_names`.
    Only the top-1 matters: an unresolved top-1 means no decided species.
    """
    ordered = ranked(predictions)
    if not ordered:
        return PredictionOutcome(top=None, predicted=None, decided=None)
    top = ordered[0]
    brief: SpeciesBrief | None = None
    if top.species_id is not None:
        candidate = await get_species_brief(session, top.species_id)
        brief = candidate if candidate is not None and candidate.is_active else None
    elif top.scientific_name is not None:
        found = await find_species_by_scientific_names(session, [top.scientific_name])
        brief = found.get(top.scientific_name)
    decided = brief if brief is not None and top.confidence >= min_confidence else None
    return PredictionOutcome(top=top, predicted=brief, decided=decided)


def _species_id(brief: SpeciesBrief | None) -> str | None:
    return None if brief is None else str(brief.id)


class VisualRecognitionRule:
    """The classifier's top-k predictions; decides the species (see the module docstring)."""

    name = VISUAL_RECOGNITION_RULE
    version = "1"
    step = VerificationStep.VISUAL_RECOGNITION
    on_error = OnError.RETRY

    def __init__(self, classifier: SpeciesClassifier, *, top_k: int = DEFAULT_TOP_K) -> None:
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            msg = "top_k must be a positive integer"
            raise ValueError(msg)
        self._classifier = classifier
        self.top_k = top_k

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        raw = await self._classifier.predict(
            ctx.media,
            category_code=ctx.category_code,
            suggested_species_id=ctx.suggested_species_id,
            top_k=self.top_k,
        )
        if not all(isinstance(prediction, Prediction) for prediction in raw):
            msg = f"classifier {self._classifier.name!r} must return Prediction objects"
            raise TypeError(msg)
        predictions = ranked(raw)[: self.top_k]
        min_confidence = ctx.settings.min_prediction_confidence
        outcome = await resolve_top_prediction(session, predictions, min_confidence=min_confidence)
        details: dict[str, Any] = {
            "classifier": self._classifier.name,
            "classifier_version": self._classifier.version,
            "top_k": self.top_k,
            "min_confidence": min_confidence,
            "predictions": [prediction.to_details() for prediction in predictions],
            "predicted_species_id": _species_id(outcome.predicted),
            "decided_species_id": _species_id(outcome.decided),
        }
        if outcome.top is None:
            return RuleResult(
                outcome=StepOutcome.INCONCLUSIVE,
                score=0.0,
                explanation="the classifier made no prediction",
                details=details,
            )
        if outcome.predicted is None:
            return RuleResult(
                outcome=StepOutcome.INCONCLUSIVE,
                score=0.0,
                explanation="the top prediction is not an active encyclopedia species",
                details=details,
                predictions=predictions,
            )
        confidence = float(outcome.top.confidence)
        if outcome.decided is None:
            return RuleResult(
                outcome=StepOutcome.INCONCLUSIVE,
                score=confidence,
                explanation="the top prediction is below the minimum confidence",
                details=details,
                predictions=predictions,
            )
        return RuleResult(
            outcome=StepOutcome.PASSED,
            score=confidence,
            explanation="the classifier recognised the species",
            details=details,
            predictions=predictions,
        )


# --- Habitat match --------------------------------------------------------------------------


def habitat_score(
    *, inside: bool, distance_m: float, max_distance_km: float, in_season: bool | None
) -> float:
    """1.0 inside the range, else ``max(0, 1 - km / max_km)``; halved out of season."""
    score = 1.0 if inside else max(0.0, 1.0 - (distance_m / _METRES_PER_KM) / max_distance_km)
    if in_season is False:
        score *= OUT_OF_SEASON_FACTOR
    return min(1.0, max(0.0, score))


class HabitatMatchRule:
    """The raw point against the decided species' habitat range (see the module docstring).

    The coordinates are bound parameters of the PostGIS query
    (:func:`app.modules.species.service.habitat_relation`); only whether the
    point is inside and the distance in whole kilometres are recorded.
    """

    name = HABITAT_MATCH_RULE
    version = "1"
    step = VerificationStep.HABITAT_MATCH
    on_error = OnError.RETRY

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        species = ctx.candidate_species
        if species is None:
            return RuleResult(
                outcome=StepOutcome.SKIPPED,
                score=None,
                explanation="no species was decided",
                details={"reason": "no_species"},
            )
        skipped_no_range = RuleResult(
            outcome=StepOutcome.SKIPPED,
            score=None,
            explanation="the species has no habitat range",
            details={"reason": "no_range", "species_id": str(species.id)},
        )
        if not species.has_habitat_range:
            return skipped_no_range
        try:
            relation = await habitat_relation(
                session, species.id, latitude=ctx.latitude, longitude=ctx.longitude
            )
        except SpeciesNotFoundError:
            return skipped_no_range
        if not relation.has_range:
            return skipped_no_range
        inside = bool(relation.inside)
        distance_m = 0.0 if inside else float(relation.distance_m or 0.0)
        months = species.active_months
        in_season = None if not months else ctx.observed_at.month in months
        max_distance_km = ctx.settings.habitat_max_distance_km
        score = habitat_score(
            inside=inside,
            distance_m=distance_m,
            max_distance_km=max_distance_km,
            in_season=in_season,
        )
        if inside and in_season is not False:
            outcome, explanation = StepOutcome.PASSED, "the location is inside the habitat range"
        elif score <= 0.0:
            outcome, explanation = StepOutcome.FAILED, "the location is far outside the range"
        elif inside:
            outcome = StepOutcome.INCONCLUSIVE
            explanation = "inside the habitat range but outside the active months"
        else:
            outcome, explanation = StepOutcome.INCONCLUSIVE, "the location is outside the range"
        return RuleResult(
            outcome=outcome,
            score=score,
            explanation=explanation,
            details={
                "species_id": str(species.id),
                "inside": inside,
                "distance_km": round(distance_m / _METRES_PER_KM),
                "in_season": in_season,
                "max_distance_km": max_distance_km,
            },
        )


# --- Location consistency -------------------------------------------------------------------


def rounded_distance_km(distance_km: float) -> int:
    """``distance_km`` rounded to the nearest multiple of :data:`DISTANCE_ROUNDING_KM`."""
    return int(round(distance_km / DISTANCE_ROUNDING_KM) * DISTANCE_ROUNDING_KM)


class LocationConsistencyRule:
    """The photo's EXIF GPS point against the submitted point (see the module docstring).

    A photo taken far from where it is said to have been taken is the main
    way to fake a sighting for a regional contest. The distance is computed
    on the server and recorded only rounded to :data:`DISTANCE_ROUNDING_KM`
    km, with the tolerance: never a coordinate, a cell or an EXIF value. A
    mismatch asks for an expert review and never rejects (EXIF can be
    missing, stale or edited); the rule has no weight, so it never changes
    the score.
    """

    name = LOCATION_CONSISTENCY_RULE
    version = "1"
    step = VerificationStep.HABITAT_MATCH
    on_error = OnError.SKIP

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        point = ctx.media.exif_point
        if point is None:
            return RuleResult(
                outcome=StepOutcome.SKIPPED,
                score=None,
                explanation="the photo carries no GPS position",
                details={"reason": "no_exif_location"},
            )
        tolerance_km = ctx.settings.exif_location_tolerance_km
        distance_km = h3.great_circle_distance(point, (ctx.latitude, ctx.longitude), unit="km")
        details = {"distance_km": rounded_distance_km(distance_km), "tolerance_km": tolerance_km}
        if distance_km <= tolerance_km:
            return RuleResult(
                outcome=StepOutcome.PASSED,
                score=None,
                explanation="the photo was taken near the submitted location",
                details=details,
            )
        return RuleResult(
            outcome=StepOutcome.FAILED,
            score=None,
            explanation="the photo was taken far from the submitted location",
            details=details,
            review_reasons=(REASON_EXIF_LOCATION_MISMATCH,),
        )


# --- External reference ---------------------------------------------------------------------


class ExternalReferenceRule:
    """Cross-checks the decided species with the configured external source.

    The source gets the stored H3 cell (a third party such as GBIF receives
    a cell boundary). For a ``hidden`` location nothing is sent: the user
    asked that no region of the observation ever leave the system, so the
    rule is SKIPPED (``reason`` ``hidden_location``) without calling the
    source.
    """

    name = EXTERNAL_REFERENCE_RULE
    version = "2"
    step = VerificationStep.EXTERNAL_REFERENCE
    on_error = OnError.RETRY

    def __init__(self, source: ExternalReferenceSource) -> None:
        self._source = source

    async def evaluate(self, ctx: RuleContext, session: AsyncSession) -> RuleResult:
        species = ctx.candidate_species
        if species is None:
            return RuleResult(
                outcome=StepOutcome.SKIPPED,
                score=None,
                explanation="no species was decided",
                details={"reason": "no_species", "source": self._source.name},
            )
        if ctx.is_location_hidden:
            return RuleResult(
                outcome=StepOutcome.SKIPPED,
                score=None,
                explanation="the location is hidden; it is not sent to an external source",
                details={
                    "reason": "hidden_location",
                    "source": self._source.name,
                    "species_id": str(species.id),
                },
            )
        result = await self._source.lookup(species, cell=ctx.location_cell)
        outcome = result.outcome
        if outcome is StepOutcome.SKIPPED:
            explanation = f"{result.source} check skipped"
        elif outcome is StepOutcome.PASSED:
            explanation = f"{result.source} confirms the species here"
        else:
            explanation = f"{result.source} has no confirmation here"
        return RuleResult(
            outcome=outcome,
            # ExternalReferenceResult guarantees None for skipped results and a
            # finite score within [0, 1] otherwise.
            score=None if result.score is None else float(result.score),
            explanation=explanation,
            details={
                "source": result.source,
                "source_version": self._source.version,
                "species_id": str(species.id),
                "matched": result.matched,
                "skipped": result.skipped,
                "reference": result.details,
            },
        )


# --- Registry -------------------------------------------------------------------------------


def build_rule_registry(
    *,
    moderation: ContentModerationPipeline,
    classifier: SpeciesClassifier,
    external_reference: ExternalReferenceSource,
    lookup: ObservationLookup,
) -> RuleRegistry:
    """The six built-in rules in pipeline order (``location_consistency`` right
    after ``habitat_match``).

    Further rules are added to the returned registry (``register(rule,
    after=...)`` or ``register_plugin(path, settings)``); the pipeline runs
    whatever it holds.
    """
    return RuleRegistry(
        [
            ContentModerationRule(moderation),
            DuplicateCheckRule(lookup=lookup),
            VisualRecognitionRule(classifier),
            HabitatMatchRule(),
            LocationConsistencyRule(),
            ExternalReferenceRule(external_reference),
        ]
    )
