"""The request bodies of the social endpoints (normalisation and shape)."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.enums import ContentVisibility
from app.modules.social.schemas import (
    COMMENT_MAX_CHARS,
    MAX_POST_PHOTOS,
    POST_BODY_MAX_CHARS,
    CommentCreate,
    PostCreate,
    PostUpdate,
)


def test_a_post_defaults_to_public_without_photos() -> None:
    post = PostCreate.model_validate({"kind": "note", "body": "  Bir not \r\n"})
    assert (post.kind, post.body, post.visibility, post.media_ids) == (
        "note",
        "Bir not",
        ContentVisibility.PUBLIC,
        [],
    )


def test_a_blank_caption_is_no_caption() -> None:
    photo = {"kind": "photo", "body": "   ", "media_ids": [str(uuid.uuid4())]}
    post = PostCreate.model_validate(photo)
    assert post.body is None


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "observation", "body": "Bir not"},
        {"kind": "note", "body": "x" * (POST_BODY_MAX_CHARS + 1)},
        {"kind": "note", "body": "Bir\u202enot"},
        {"kind": "note", "body": "Bir not", "extra": 1},
        {"kind": "photo", "media_ids": [str(uuid.uuid4()) for _ in range(MAX_POST_PHOTOS + 1)]},
        {"kind": "photo", "media_ids": [str(uuid.UUID(int=7))] * 2},
        {"kind": "note", "body": "Bir not", "visibility": "private"},
    ],
)
def test_malformed_posts_are_rejected(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PostCreate.model_validate(body)


def test_a_photo_post_takes_up_to_the_published_number_of_distinct_photos() -> None:
    media_ids = [uuid.uuid4() for _ in range(MAX_POST_PHOTOS)]
    post = PostCreate.model_validate(
        {"kind": "photo", "media_ids": [str(media_id) for media_id in media_ids]}
    )
    assert post.media_ids == media_ids
    followers = PostCreate.model_validate({"kind": "note", "body": "x", "visibility": "followers"})
    assert followers.content_visibility is ContentVisibility.FOLLOWERS


def test_an_update_distinguishes_absent_and_null_fields() -> None:
    assert PostUpdate.model_validate({}).model_fields_set == set()
    cleared = PostUpdate.model_validate({"body": None})
    assert (cleared.model_fields_set, cleared.body) == ({"body"}, None)
    moved = PostUpdate.model_validate({"visibility": "followers"})
    assert moved.visibility == "followers"
    assert moved.content_visibility is ContentVisibility.FOLLOWERS
    assert cleared.content_visibility is None


@pytest.mark.parametrize("visibility", [None, "private"])
def test_an_update_may_not_null_the_visibility_or_make_it_private(visibility: str | None) -> None:
    with pytest.raises(ValidationError):
        PostUpdate.model_validate({"visibility": visibility})


def test_a_comment_is_normalised_text_within_the_limit() -> None:
    parent = uuid.uuid4()
    comment = CommentCreate.model_validate({"body": " Güzel kare\r\n", "parent_id": str(parent)})
    assert (comment.body, comment.parent_id) == ("Güzel kare", parent)
    CommentCreate.model_validate({"body": "y" * COMMENT_MAX_CHARS})


@pytest.mark.parametrize("body", ["", "   ", "z" * (COMMENT_MAX_CHARS + 1), "a\u200fb"])
def test_empty_long_or_bidi_comments_are_rejected(body: str) -> None:
    with pytest.raises(ValidationError):
        CommentCreate.model_validate({"body": body})
