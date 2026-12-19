"""Errors of the social module (stable problem+json codes).

Something invisible to the caller answers 404 with a stable code and never
reveals that it exists (section 0 of the Phase 4 contract): a post the caller
may not see is ``post_not_found`` exactly like an unknown id.
"""

from __future__ import annotations

from app.core.errors import ConflictError, NotFoundError, ValidationError


class PostNotFoundError(NotFoundError):
    default_code = "post_not_found"
    default_detail = "The post was not found."


class CommentNotFoundError(NotFoundError):
    default_code = "comment_not_found"
    default_detail = "The comment was not found."


class FollowRequestNotFoundError(NotFoundError):
    default_code = "follow_request_not_found"
    default_detail = "The follow request was not found."


class BookmarkNotFoundError(NotFoundError):
    default_code = "bookmark_not_found"
    default_detail = "The saved item was not found."


class InvalidPostError(ValidationError):
    """A post body whose fields do not fit its kind (decision D1, D3)."""

    default_code = "invalid_post"
    default_detail = (
        "A photo post needs 1 to the allowed number of distinct photos and may have a "
        "caption; a note needs text and no photos; posts are public or followers-only."
    )


class InvalidParentError(ValidationError):
    default_code = "invalid_parent"
    default_detail = "Replies answer top-level comments of the same post only."


class InvalidImageError(ValidationError):
    """A photo that can never be processed; ``detail`` is a fixed explanation."""

    default_code = "invalid_image"
    default_detail = "The image could not be processed."


class EmptyUpdateError(ValidationError):
    default_code = "empty_update"
    default_detail = "The update must change at least one field."


class VisibilityNotEditableError(ValidationError):
    default_code = "visibility_not_editable"
    default_detail = "The visibility of an observation post follows its observation."


class PostRemovedError(ConflictError):
    default_code = "post_removed"
    default_detail = "The post was removed by a moderator and cannot be edited."


class MediaAlreadyUsedError(ConflictError):
    default_code = "media_already_used"
    default_detail = "A photo of this request already belongs to another post."


class CannotFollowSelfError(ValidationError):
    default_code = "cannot_follow_self"
    default_detail = "You cannot follow yourself."


class CannotBlockSelfError(ValidationError):
    default_code = "cannot_block_self"
    default_detail = "You cannot block yourself."


class BlockLimitReachedError(ConflictError):
    default_code = "block_limit_reached"
    default_detail = "You have reached the maximum number of blocked users."
