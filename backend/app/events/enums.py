"""Enumerations of the domain event infrastructure."""

from __future__ import annotations

from enum import StrEnum


class OutboxStatus(StrEnum):
    """Delivery state of an outbox row.

    ``dead`` rows exhausted their retry budget and are kept for inspection
    instead of blocking the relay.
    """

    PENDING = "pending"
    PUBLISHED = "published"
    DEAD = "dead"
