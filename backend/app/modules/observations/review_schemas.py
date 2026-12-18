"""Request and response bodies of the expert review API (``/api/v1/review``).

The decision body is a discriminated union on ``action``: ``approve`` (the
predicted species, else the suggested one), ``correct_and_approve`` (with
``species_id``) and ``reject`` (with ``rejection_reason``). Every variant
carries the ``version_id`` the expert saw (optimistic lock) and an optional
``comment``. Every variant accepts the whole contract body ``{action,
species_id?, rejection_reason?, comment?, version_id}``: a member that does
not apply to the action may be absent or null, a value there is a 422, and
unknown fields are a 422.

Responses are :class:`~app.core.schemas.PublicSchema` models. They never
contain the raw point, the GPS altitude, EXIF or an original upload key: the
location is either the res-6 region (``location.region``) or exactly the
public representation (``location.public``), see
:func:`app.modules.observations.review_service.expert_location`.
"""

from __future__ import annotations

import unicodedata
import uuid
from typing import Annotated, Any, Final, Literal

from pydantic import AwareDatetime, Field, field_validator

from app.core.schemas import PublicSchema, RequestSchema
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import (
    ObservationStatus,
    RejectionReason,
    StepOutcome,
    VerificationMethod,
    VerificationStep,
)
from app.modules.observations.review_service import COMMENT_MAX_LENGTH, CopyAction, ReviewAction
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationSpeciesOut,
)

# Raw input bound, so an oversized comment costs no normalisation work.
COMMENT_INPUT_MAX_LENGTH: Final = 4 * COMMENT_MAX_LENGTH
# ``observations.version_id`` is a 32-bit integer.
MAX_VERSION_ID: Final = 2**31 - 1
CATEGORY_FILTER_MAX_LENGTH: Final = 32
# Line breaks and tabs are text; every other control character is rejected.
_ALLOWED_CONTROLS: Final = frozenset("\n\t")
# Bidirectional embedding/override/isolate controls (rendering spoofing).
_BIDI_CONTROLS: Final = frozenset(
    chr(code) for code in (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))
)


def normalize_comment(value: str | None) -> str | None:
    """NFC normalised, line endings unified to ``\\n`` and stripped; blank becomes ``None``.

    At most :data:`~app.modules.observations.review_service.COMMENT_MAX_LENGTH`
    characters. Control characters other than line breaks and tabs (NUL
    included, which PostgreSQL cannot store) and bidirectional controls are
    rejected.
    """
    if value is None:
        return None
    candidate = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    candidate = candidate.strip()
    if not candidate:
        return None
    if len(candidate) > COMMENT_MAX_LENGTH:
        msg = f"comment must be at most {COMMENT_MAX_LENGTH} characters"
        raise ValueError(msg)
    if any(
        char in _BIDI_CONTROLS
        or (unicodedata.category(char) == "Cc" and char not in _ALLOWED_CONTROLS)
        for char in candidate
    ):
        msg = "comment must not contain control characters"
        raise ValueError(msg)
    return candidate


# --- Decision request -------------------------------------------------------------


class _DecisionBody(RequestSchema):
    version_id: int = Field(
        ge=1,
        le=MAX_VERSION_ID,
        description="The observation's version_id as shown by the review detail",
    )
    comment: str | None = Field(
        default=None,
        max_length=COMMENT_INPUT_MAX_LENGTH,
        description=f"Optional note for the audit trail, at most {COMMENT_MAX_LENGTH} characters",
    )

    @field_validator("comment")
    @classmethod
    def _comment(cls, value: str | None) -> str | None:
        return normalize_comment(value)


_UNUSED_SPECIES = "Only for correct_and_approve: absent or null here"
_UNUSED_REASON = "Only for reject: absent or null here"


class ApproveDecision(_DecisionBody):
    """Approve the predicted species (else the user's suggestion)."""

    action: Literal[ReviewAction.APPROVE]
    # The contract body has every member; a client sending one DTO for all
    # three actions sends the members that do not apply as null. A value
    # there is still a 422: approve never takes a species from the body.
    species_id: None = Field(default=None, description=_UNUSED_SPECIES)
    rejection_reason: None = Field(default=None, description=_UNUSED_REASON)


class CorrectAndApproveDecision(_DecisionBody):
    """Approve the observation as ``species_id`` (an active encyclopedia entry)."""

    action: Literal[ReviewAction.CORRECT_AND_APPROVE]
    species_id: uuid.UUID
    rejection_reason: None = Field(default=None, description=_UNUSED_REASON)


class RejectDecision(_DecisionBody):
    """Reject the observation for ``rejection_reason``."""

    action: Literal[ReviewAction.REJECT]
    rejection_reason: RejectionReason
    species_id: None = Field(default=None, description=_UNUSED_SPECIES)


ReviewDecisionRequest = Annotated[
    ApproveDecision | CorrectAndApproveDecision | RejectDecision,
    Field(discriminator="action"),
]


# --- Responses --------------------------------------------------------------------


class ReviewQueueItem(PublicSchema):
    """One observation waiting for an expert decision.

    ``predicted_species`` is the stored top-1 prediction (what ``approve``
    decides) and ``predicted_confidence`` the classifier's confidence for it;
    ``confidence_score`` is the aggregate automatic score and ``reasons`` the
    review reasons of the pipeline's last decision.
    """

    observation_id: uuid.UUID
    created_at: AwareDatetime
    category_code: str | None
    thumb_url: str | None
    predicted_species: ObservationSpeciesOut | None
    predicted_confidence: float | None
    suggested_species: ObservationSpeciesOut | None
    confidence_score: float | None
    reasons: list[str]
    is_location_sensitive: bool


class ReviewPredictionOut(PublicSchema):
    """A classifier prediction of the last recognition run, best first."""

    species: ObservationSpeciesOut | None
    scientific_name: str | None
    confidence: float


class ReviewHabitatOut(PublicSchema):
    """The habitat match of the last run: inside the range, distance in whole km."""

    outcome: StepOutcome
    score: float | None
    explanation: str | None
    species_id: uuid.UUID | None
    inside: bool | None
    distance_km: int | None
    in_season: bool | None


class ReviewExternalReferenceOut(PublicSchema):
    """The external reference check of the last run."""

    outcome: StepOutcome
    score: float | None
    explanation: str | None
    source: str | None
    matched: bool | None


class ReviewPointOut(PublicSchema):
    latitude: float
    longitude: float


class ReviewRegionOut(PublicSchema):
    """An H3 cell at resolution 6 (or coarser) and its centre."""

    h3: str
    resolution: int
    center: ReviewPointOut


class ReviewLocationOut(PublicSchema):
    """Exactly one of ``region`` (sensitive, unknown species or hidden) and ``public``."""

    region: ReviewRegionOut | None
    public: ObservationLocationOut | None


class ReviewTrailEntryOut(PublicSchema):
    """One ``verification_logs`` row, ordered by ``(attempt, seq)``; details are sanitised."""

    attempt: int
    seq: int
    step: VerificationStep
    rule_name: str
    rule_version: str
    outcome: StepOutcome
    score: float | None
    weight: float | None
    explanation: str | None
    details: dict[str, Any]
    duration_ms: int | None
    created_at: AwareDatetime


class ReviewSimilarOut(PublicSchema):
    """A visually similar image and, for an observation photo, its observation."""

    purpose: MediaPurpose
    similarity: float | None
    phash_distance: int | None
    dhash_distance: int | None
    observation_id: uuid.UUID | None
    observation_status: ObservationStatus | None
    observation_deleted: bool | None


class ReviewDetailOut(ReviewQueueItem):
    """Everything an expert needs to decide, on one screen."""

    status: ObservationStatus
    observed_at: AwareDatetime
    version_id: int
    display_url: str | None
    predictions: list[ReviewPredictionOut]
    habitat: ReviewHabitatOut | None
    external_reference: ReviewExternalReferenceOut | None
    location: ReviewLocationOut
    trail: list[ReviewTrailEntryOut]
    similar: list[ReviewSimilarOut]


class ReviewDuplicateCopyOut(PublicSchema):
    """A later copy the approval rejected as a duplicate of the approved original.

    ``revoked``: it was verified (its verification is revoked); ``rejected``:
    it was waiting in expert review. Either way it is now ``rejected`` with
    ``rejection_reason = duplicate``.
    """

    observation_id: uuid.UUID
    action: CopyAction


class ReviewDecisionOut(PublicSchema):
    """The observation after the decision (``version_id`` is the new version).

    ``duplicate_copies`` lists the later copies an approval settled (see
    :func:`app.modules.observations.review_service.settle_duplicate_copies`);
    empty for rejections and for observations without conflicting copies.
    """

    observation_id: uuid.UUID
    status: ObservationStatus
    species: ObservationSpeciesOut | None
    rejection_reason: RejectionReason | None
    verification_method: VerificationMethod | None
    verified_at: AwareDatetime | None
    is_location_sensitive: bool
    version_id: int
    duplicate_copies: list[ReviewDuplicateCopyOut]
