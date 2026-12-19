"""Who is looking at a resource: the viewer's follow and block relations.

:class:`ViewerRelations` is a plain value type that the social module builds
(``social.service.load_viewer``) and passes into modules that must not import
``social`` (``observations`` filters followers-only and block-related content
with it). It holds only ids: the viewer's accepted followees and every user in
a block relation with the viewer, in either direction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final

__all__ = ["ANONYMOUS_VIEWER", "ViewerRelations"]


@dataclass(frozen=True, slots=True)
class ViewerRelations:
    """Who is looking: the viewer's accepted followees and block relations (both directions)."""

    user_id: uuid.UUID | None
    followee_ids: frozenset[uuid.UUID] = frozenset()
    blocked_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def is_anonymous(self) -> bool:
        """True for a request without a principal."""
        return self.user_id is None

    def is_self(self, user_id: uuid.UUID) -> bool:
        """True when ``user_id`` is the viewer."""
        return self.user_id is not None and self.user_id == user_id

    def follows(self, user_id: uuid.UUID) -> bool:
        """True when the viewer is an accepted follower of ``user_id``."""
        return user_id in self.followee_ids

    def blocks(self, user_id: uuid.UUID) -> bool:
        """True when the viewer and ``user_id`` are block-related (either direction).

        Never true for the viewer itself.
        """
        return not self.is_self(user_id) and user_id in self.blocked_ids


ANONYMOUS_VIEWER: Final = ViewerRelations(user_id=None)
