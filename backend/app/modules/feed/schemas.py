"""Response bodies of the feed API (``/feed``, ``/feed/explore``).

A feed item is a post card (:class:`app.modules.social.schemas.PostCardOut`,
decision D66): the post with its counters and the viewer's like/bookmark
state, its author as a public user object (``null`` for non-active or
anonymised accounts and for users in a block relation with the viewer), the
shared observation for observation posts (its PUBLIC location
representation, nothing for a hidden one) and the EXIF-free photos of photo
posts (presigned URLs with ``expires_at``). The JSON is a superset of the
Phase 3 item: ``media``, ``post.edited_at``, ``post.status`` and
``post.moderation_reason`` (the last two for the author only) are new.
"""

from __future__ import annotations

from app.modules.social.schemas import PostCardOut


class FeedItemOut(PostCardOut):
    """One feed item (``observation`` is ``null`` for photo and note posts)."""
