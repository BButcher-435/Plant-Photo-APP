"""Request and response bodies of the social API (contract 7.9 and 15.2).

Every response model inherits :class:`~app.core.schemas.PublicSchema`. Other
users are :class:`~app.modules.auth.schemas.PublicUserOut` objects
(``null`` for non-active or anonymised accounts and block relations).
Observation posts carry their observation's PUBLIC location representation
(the Phase 3 feed observation object); photo and note posts carry no
location at all. Post photos are EXIF-free derivatives in the private
bucket, served as presigned URLs that expire at ``expires_at``.

Request texts are normalised by :func:`app.core.text.normalize_user_text`
before their length constraints apply (control characters, bidirectional
overrides and over-long texts are 422 validation errors; the constraints in
the OpenAPI document are the effective limits, :mod:`app.core.request_text`);
the configured, possibly tighter, limits are checked by the router.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator

from app.core.enums import ContentVisibility
from app.core.request_text import normalised
from app.core.schemas import PublicSchema, RequestSchema
from app.core.text import normalize_optional_text, normalize_user_text
from app.modules.auth.schemas import PublicUserOut
from app.modules.observations.schemas import (
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.settings.enums import ProfileVisibility
from app.modules.social.enums import ContentStatus, FollowStatus, PostKind

# Column widths: the hard upper bounds of the texts (settings may only tighten them).
POST_BODY_MAX_CHARS = 5000
COMMENT_MAX_CHARS = 2000
# Most photos of a photo post (the ``social.max_post_photos`` default; settings may only
# tighten it).
MAX_POST_PHOTOS = 4
# Longest username a lookup accepts (the column width).
USERNAME_MAX_CHARS = 50


# --- Requests -------------------------------------------------------------------------------


def _post_body(value: str) -> str | None:
    return normalize_optional_text(value, max_length=POST_BODY_MAX_CHARS)


def _comment_body(value: str) -> str:
    return normalize_user_text(value, max_length=COMMENT_MAX_CHARS)


# The visibilities a user post may have (decision D3: ``private`` has no audience).
PostVisibility = Literal["public", "followers"]


class PostCreate(RequestSchema):
    """``POST /posts``: a photo post (1..n photos, optional caption) or a note (text only).

    The kind-dependent rules (1..``social.max_post_photos`` photos and an
    optional caption for a photo post, a text and no photos for a note) are
    422 ``invalid_post``.
    """

    kind: Literal["photo", "note"]
    body: str | None = Field(
        default=None,
        max_length=POST_BODY_MAX_CHARS,
        description="Caption of a photo post, text of a note",
    )
    visibility: PostVisibility = "public"
    media_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=MAX_POST_PHOTOS,
        json_schema_extra={"uniqueItems": True},
        description="The uploaded photos of a photo post, in order (distinct ids)",
    )

    @field_validator("body", mode="before")
    @classmethod
    def _normalise_body(cls, value: object) -> object:
        return normalised(value, _post_body, max_length=POST_BODY_MAX_CHARS)

    @field_validator("media_ids")
    @classmethod
    def _distinct_media(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            msg = "media ids must be distinct"
            raise ValueError(msg)
        return value

    @property
    def content_visibility(self) -> ContentVisibility:
        return ContentVisibility(self.visibility)


class PostUpdate(RequestSchema):
    """``PATCH /posts/{post_id}``: at least one field; ``body: null`` clears a caption."""

    body: str | None = Field(default=None, max_length=POST_BODY_MAX_CHARS)
    visibility: PostVisibility | None = None

    @field_validator("body", mode="before")
    @classmethod
    def _normalise_body(cls, value: object) -> object:
        return normalised(value, _post_body, max_length=POST_BODY_MAX_CHARS)

    @field_validator("visibility")
    @classmethod
    def _visibility_not_null(cls, value: PostVisibility | None) -> PostVisibility:
        if value is None:
            msg = "visibility may not be null"
            raise ValueError(msg)
        return value

    @property
    def content_visibility(self) -> ContentVisibility | None:
        return ContentVisibility(self.visibility) if self.visibility is not None else None


class CommentCreate(RequestSchema):
    """``POST /posts/{post_id}/comments``: a top-level comment or a reply (``parent_id``)."""

    body: str = Field(min_length=1, max_length=COMMENT_MAX_CHARS)
    parent_id: uuid.UUID | None = None

    @field_validator("body", mode="before")
    @classmethod
    def _normalise_body(cls, value: object) -> object:
        return normalised(value, _comment_body, max_length=COMMENT_MAX_CHARS)


# --- Posts ----------------------------------------------------------------------------------


class PostMediaOut(PublicSchema):
    """One photo of a photo post (EXIF-free derivatives, presigned URLs)."""

    position: int
    thumb_url: str | None
    display_url: str | None
    width: int | None
    height: int | None
    expires_at: AwareDatetime | None


class PostObservationOut(PublicSchema):
    """The verified observation an ``observation`` post shares (public location only)."""

    id: uuid.UUID
    species: ObservationSpeciesOut | None
    category_code: str | None
    observed_at: AwareDatetime
    verified_at: AwareDatetime | None
    media: ObservationMediaOut
    location: ObservationLocationOut


class PostOut(PublicSchema):
    """A post with its counters and the viewer's own like/bookmark state.

    ``status`` and ``moderation_reason`` are filled for the author only.
    """

    id: uuid.UUID
    kind: PostKind
    created_at: AwareDatetime
    edited_at: AwareDatetime | None
    visibility: ContentVisibility
    body: str | None
    like_count: int
    comment_count: int
    bookmark_count: int
    liked_by_me: bool
    bookmarked_by_me: bool
    status: ContentStatus | None
    moderation_reason: str | None


class PostCardOut(PublicSchema):
    """A post as every list renders it (``observation`` only for observation posts,
    ``media`` only for photo posts)."""

    post: PostOut
    author: PublicUserOut | None
    observation: PostObservationOut | None
    media: list[PostMediaOut]


class LikeStateOut(PublicSchema):
    liked: bool
    like_count: int


class BookmarkStateOut(PublicSchema):
    bookmarked: bool
    bookmark_count: int


class SpeciesBookmarkOut(PublicSchema):
    bookmarked: bool


# --- Saved items ----------------------------------------------------------------------------


class SavedSpeciesOut(PublicSchema):
    """A saved encyclopedia card (``cover_url``: public URL of its cover image)."""

    id: uuid.UUID
    scientific_name: str
    common_name_tr: str | None
    common_name_en: str | None
    category_code: str
    is_endemic: bool
    is_protected: bool
    cover_url: str | None


class SavedItemOut(PublicSchema):
    """One saved item; ``available = false`` (both objects null) when its target is no
    longer visible to the caller."""

    id: uuid.UUID
    kind: Literal["post", "species"]
    saved_at: AwareDatetime
    available: bool
    post: PostCardOut | None
    species: SavedSpeciesOut | None


# --- Comments -------------------------------------------------------------------------------


class CommentOut(PublicSchema):
    """A comment; ``reply_count`` for top-level comments only, ``status`` for the
    caller's own comments only."""

    id: uuid.UUID
    post_id: uuid.UUID
    parent_id: uuid.UUID | None
    author: PublicUserOut | None
    body: str
    created_at: AwareDatetime
    reply_count: int | None
    status: ContentStatus | None
    can_delete: bool


# --- Profiles and the follow graph ----------------------------------------------------------


class ProfileOut(PublicSchema):
    """A profile header (visible for private profiles too, decision D16).

    ``location_label`` is null unless ``content_visible``.
    """

    id: uuid.UUID
    username: str
    display_name: str | None
    avatar_url: str | None
    bio: str | None
    location_label: str | None
    profile_visibility: ProfileVisibility
    follower_count: int
    following_count: int
    post_count: int
    content_visible: bool
    is_self: bool
    viewer_follow_status: FollowStatus | None
    follows_viewer: bool


class FollowStateOut(PublicSchema):
    status: FollowStatus


class FollowRequestOut(PublicSchema):
    user: PublicUserOut
    requested_at: AwareDatetime


class FollowUserOut(PublicSchema):
    user: PublicUserOut
    since: AwareDatetime
    viewer_follow_status: FollowStatus | None


class BlockedUserOut(PublicSchema):
    """A blocked user (``user_id`` is always there so the caller can unblock)."""

    user_id: uuid.UUID
    user: PublicUserOut | None
    blocked_at: AwareDatetime
