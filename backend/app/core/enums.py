"""Cross-cutting enumerations shared by several modules.

Module-specific enumerations live in ``app/modules/<module>/enums.py``. Only
values that genuinely belong to more than one module (roles, visibility) are
defined here, so that ``core`` never has to import from a module.
"""

from __future__ import annotations

from enum import StrEnum


class UserRole(StrEnum):
    """Authorisation roles (FOG-6)."""

    USER = "user"
    EXPERT = "expert"
    MODERATOR = "moderator"


class ContentVisibility(StrEnum):
    """Who may see a piece of user generated content."""

    PUBLIC = "public"
    FOLLOWERS = "followers"
    PRIVATE = "private"


class LocationVisibility(StrEnum):
    """How an observation's location is exposed to other users.

    ``exact``       - the public point equals the raw GPS point.
    ``generalized`` - the public point is the centre of an H3 cell (km scale).
    ``hidden``      - no public point at all (not shown on the map).

    Sensitive species (endemic / protected / threatened) are always at least
    ``generalized`` regardless of the user's preference.
    """

    EXACT = "exact"
    GENERALIZED = "generalized"
    HIDDEN = "hidden"
