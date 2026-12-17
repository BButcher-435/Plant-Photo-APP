"""Response bodies of the feed API (``/feed``, ``/feed/explore``).

Species, photos and locations reuse the observation response models
(:class:`~app.modules.observations.schemas.ObservationSpeciesOut`,
:class:`~app.modules.observations.schemas.ObservationMediaOut`,
:class:`~app.modules.observations.schemas.ObservationLocationOut`); the
location is the public representation of the observation's location
(nothing for a hidden one). The author is the public user object
``{id, username, display_name, avatar_url}``, ``null`` for non-active or
anonymised accounts and for users in a block relation with the viewer.
"""

from __future__ import annotations

import uuid

from pydantic import AwareDatetime

from app.core.enums import ContentVisibility
from app.core.schemas import PublicSchema
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.social.enums import PostKind


class FeedPostOut(PublicSchema):
    """The post: kind, counters and the viewer's own like/bookmark state."""

    id: uuid.UUID
    kind: PostKind
    created_at: AwareDatetime
    visibility: ContentVisibility
    body: str | None
    like_count: int
    comment_count: int
    bookmark_count: int
    liked_by_me: bool
    bookmarked_by_me: bool


class FeedAuthorOut(PublicSchema):
    """A public user object."""

    id: uuid.UUID
    username: str
    display_name: str | None
    avatar_url: str | None


class FeedObservationOut(PublicSchema):
    """The verified observation an ``observation`` post shares."""

    id: uuid.UUID
    species: ObservationSpeciesOut | None
    category_code: str | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    location: ObservationLocationOut


class FeedItemOut(PublicSchema):
    """One feed item (``observation`` is ``null`` for photo and note posts)."""

    post: FeedPostOut
    author: FeedAuthorOut | None
    observation: FeedObservationOut | None
