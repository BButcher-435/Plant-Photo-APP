"""Enumerations of the observations module."""

from __future__ import annotations

from enum import StrEnum


class ObservationStatus(StrEnum):
    """Verification lifecycle of an observation.

    ``pending``       - stored, waiting for the verification pipeline.
    ``processing``    - the pipeline is running.
    ``verified``      - accepted; ``species_id`` is set.
    ``expert_review`` - the automatic score was inconclusive; queued for experts.
    ``rejected``      - refused; ``rejection_reason`` is set.
    """

    PENDING = "pending"
    PROCESSING = "processing"
    VERIFIED = "verified"
    EXPERT_REVIEW = "expert_review"
    REJECTED = "rejected"


class RejectionReason(StrEnum):
    DUPLICATE = "duplicate"
    NOT_NATURE = "not_nature"
    LOW_QUALITY = "low_quality"
    MISIDENTIFIED = "misidentified"
    OUT_OF_RANGE = "out_of_range"
    INAPPROPRIATE = "inappropriate"
    OTHER = "other"


class LocationSource(StrEnum):
    """Where the raw coordinates came from (affects their trustworthiness)."""

    EXIF = "exif"
    DEVICE_GPS = "device_gps"
    MANUAL = "manual"


class VerificationMethod(StrEnum):
    """Who made the final verification decision."""

    AUTOMATIC = "automatic"
    EXPERT = "expert"
    COMMUNITY = "community"


class VerificationStep(StrEnum):
    """Stage of the hybrid verification pipeline a log row belongs to."""

    DUPLICATE_CHECK = "duplicate_check"
    VISUAL_RECOGNITION = "visual_recognition"
    HABITAT_MATCH = "habitat_match"
    EXTERNAL_REFERENCE = "external_reference"
    CONTENT_MODERATION = "content_moderation"
    AGGREGATE = "aggregate"
    EXPERT_DECISION = "expert_decision"


class StepOutcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    ERROR = "error"
    SKIPPED = "skipped"
