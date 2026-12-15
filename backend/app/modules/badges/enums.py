"""Enumerations of the badges module."""

from __future__ import annotations

from enum import StrEnum


class BadgeTier(StrEnum):
    """Visual rank of a badge; ``special`` is for one-off awards (contest prizes, events)."""

    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"
    PLATINUM = "platinum"
    SPECIAL = "special"
