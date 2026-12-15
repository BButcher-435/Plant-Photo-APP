"""Enumerations of the media module."""

from __future__ import annotations

from enum import StrEnum


class MediaPurpose(StrEnum):
    """Feature an uploaded binary belongs to (drives validation and retention)."""

    OBSERVATION = "observation"
    POST = "post"
    MESSAGE = "message"
    AVATAR = "avatar"
    SPECIES_REFERENCE = "species_reference"
    BADGE_ICON = "badge_icon"
    CONTEST_COVER = "contest_cover"
    EVENT_GALLERY = "event_gallery"


class MediaStatus(StrEnum):
    """Upload / processing lifecycle of a media asset.

    ``pending_upload`` - a presigned upload URL was issued, nothing stored yet.
    ``uploaded``       - the original is in the private bucket.
    ``processed``      - derivatives, hashes and EXIF were extracted.
    ``quarantined``    - withheld by content moderation.
    """

    PENDING_UPLOAD = "pending_upload"
    UPLOADED = "uploaded"
    PROCESSED = "processed"
    FAILED = "failed"
    QUARANTINED = "quarantined"
    DELETED = "deleted"
