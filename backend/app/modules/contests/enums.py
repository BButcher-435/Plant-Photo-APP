"""Enumerations of the contests module (contests, announcements, community events)."""

from __future__ import annotations

from enum import StrEnum


class ContestScoring(StrEnum):
    """How a participant's score is computed from their counted entries."""

    UNIQUE_SPECIES = "unique_species"
    VERIFIED_COUNT = "verified_count"
    RARITY_WEIGHTED = "rarity_weighted"
    ENDEMIC_COUNT = "endemic_count"


class ContestStatus(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    FINISHED = "finished"
    ARCHIVED = "archived"


class EntryStatus(StrEnum):
    """``pending`` until the entry's observation is verified and checked against the rules."""

    COUNTED = "counted"
    PENDING = "pending"
    DISQUALIFIED = "disqualified"


class AnnouncementKind(StrEnum):
    SYSTEM = "system"
    CONTEST = "contest"
    EVENT = "event"
    MAINTENANCE = "maintenance"


class EventKind(StrEnum):
    FIELD_TRIP = "field_trip"
    WORKSHOP = "workshop"
    BIOBLITZ = "bioblitz"
    CEREMONY = "ceremony"
    ONLINE = "online"
    OTHER = "other"


class EventStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
