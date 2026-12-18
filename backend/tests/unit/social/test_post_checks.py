"""The request rules of posts (``check_post_draft``, ``check_post_edit``) and the
state transition table (``post_transition``, contract 7.3.2)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.core.enums import ContentVisibility
from app.modules.social.enums import ContentStatus, PostKind
from app.modules.social.errors import (
    InvalidPostError,
    PostNotFoundError,
    PostRemovedError,
    VisibilityNotEditableError,
)
from app.modules.social.posts import (
    UNSET,
    PostTransition,
    PostTrigger,
    StateChange,
    check_post_draft,
    check_post_edit,
    post_transition,
)
from app.modules.social.records import PostRow

MAX_PHOTOS = 4
AUTHOR = uuid.uuid4()


def photos(count: int) -> list[uuid.UUID]:
    return [uuid.uuid4() for _ in range(count)]


@pytest.mark.parametrize(
    ("kind", "body", "media"),
    [
        (PostKind.PHOTO, None, 1),
        (PostKind.PHOTO, "Bir alt yazi", MAX_PHOTOS),
        (PostKind.NOTE, "Bir not", 0),
    ],
)
@pytest.mark.parametrize("visibility", [ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS])
def test_valid_drafts_pass(
    kind: PostKind, body: str | None, media: int, visibility: ContentVisibility
) -> None:
    check_post_draft(
        kind=kind, body=body, visibility=visibility, media_ids=photos(media), max_photos=MAX_PHOTOS
    )


@pytest.mark.parametrize(
    ("kind", "body", "media", "visibility"),
    [
        (PostKind.PHOTO, None, 0, ContentVisibility.PUBLIC),
        (PostKind.PHOTO, None, MAX_PHOTOS + 1, ContentVisibility.PUBLIC),
        (PostKind.NOTE, None, 0, ContentVisibility.PUBLIC),
        (PostKind.NOTE, "Bir not", 1, ContentVisibility.PUBLIC),
        (PostKind.NOTE, "Bir not", 0, ContentVisibility.PRIVATE),
        (PostKind.PHOTO, None, 1, ContentVisibility.PRIVATE),
        (PostKind.OBSERVATION, "Bir not", 0, ContentVisibility.PUBLIC),
    ],
)
def test_invalid_drafts_are_invalid_post(
    kind: PostKind, body: str | None, media: int, visibility: ContentVisibility
) -> None:
    with pytest.raises(InvalidPostError):
        check_post_draft(
            kind=kind,
            body=body,
            visibility=visibility,
            media_ids=photos(media),
            max_photos=MAX_PHOTOS,
        )


def test_a_photo_listed_twice_is_invalid() -> None:
    media = uuid.uuid4()
    with pytest.raises(InvalidPostError):
        check_post_draft(
            kind=PostKind.PHOTO,
            body=None,
            visibility=ContentVisibility.PUBLIC,
            media_ids=[media, media],
            max_photos=MAX_PHOTOS,
        )


POST = PostRow(
    id=uuid.uuid4(),
    author_id=AUTHOR,
    kind=PostKind.NOTE,
    observation_id=None,
    body="Bir not",
    visibility=ContentVisibility.PUBLIC,
    like_count=0,
    comment_count=0,
    bookmark_count=0,
    is_feed_eligible=True,
    created_at=datetime(2026, 5, 1, tzinfo=UTC),
    is_deleted=False,
)


def test_the_author_may_edit_a_live_post() -> None:
    assert check_post_edit(POST, author_id=AUTHOR, body="Yeni", visibility=None) is POST
    held = replace(POST, status=ContentStatus.HELD, is_feed_eligible=False)
    assert (
        check_post_edit(held, author_id=AUTHOR, body=UNSET, visibility=ContentVisibility.FOLLOWERS)
        is held
    )


@pytest.mark.parametrize(
    "post",
    [None, replace(POST, author_id=uuid.uuid4()), replace(POST, is_deleted=True)],
)
def test_someone_elses_or_a_missing_post_is_not_found(post: PostRow | None) -> None:
    with pytest.raises(PostNotFoundError):
        check_post_edit(post, author_id=AUTHOR, body="Yeni", visibility=None)


def test_a_removed_post_cannot_be_edited() -> None:
    removed = replace(POST, status=ContentStatus.REMOVED, is_feed_eligible=False)
    with pytest.raises(PostRemovedError):
        check_post_edit(removed, author_id=AUTHOR, body="Yeni", visibility=None)


def test_an_observation_posts_visibility_follows_its_observation() -> None:
    shared = replace(POST, kind=PostKind.OBSERVATION, observation_id=uuid.uuid4(), body=None)
    with pytest.raises(VisibilityNotEditableError):
        check_post_edit(
            shared, author_id=AUTHOR, body=UNSET, visibility=ContentVisibility.FOLLOWERS
        )
    assert check_post_edit(shared, author_id=AUTHOR, body=None, visibility=None) is shared


def test_a_private_visibility_or_an_empty_note_is_invalid() -> None:
    with pytest.raises(InvalidPostError):
        check_post_edit(POST, author_id=AUTHOR, body=UNSET, visibility=ContentVisibility.PRIVATE)
    with pytest.raises(InvalidPostError):
        check_post_edit(POST, author_id=AUTHOR, body=None, visibility=None)
    photo = replace(POST, kind=PostKind.PHOTO)
    assert check_post_edit(photo, author_id=AUTHOR, body=None, visibility=None) is photo


# --- The transition table (contract 7.3.2) ----------------------------------------------------

PUBLISHED = POST
HELD = replace(POST, status=ContentStatus.HELD, is_feed_eligible=False)
REMOVED = replace(POST, status=ContentStatus.REMOVED, is_feed_eligible=False)


@pytest.mark.parametrize(
    ("post", "trigger", "expected"),
    [
        (PUBLISHED, PostTrigger.HOLD, (ContentStatus.HELD, False, -1, "held")),
        (HELD, PostTrigger.HOLD, None),
        (REMOVED, PostTrigger.HOLD, None),
        (PUBLISHED, PostTrigger.REMOVE, (ContentStatus.REMOVED, False, -1, "removed")),
        (HELD, PostTrigger.REMOVE, (ContentStatus.REMOVED, False, 0, "removed")),
        (REMOVED, PostTrigger.REMOVE, None),
        (PUBLISHED, PostTrigger.RESTORE, None),
        (HELD, PostTrigger.RESTORE, (ContentStatus.PUBLISHED, False, 1, "restored")),
        (REMOVED, PostTrigger.RESTORE, (ContentStatus.PUBLISHED, False, 1, "restored")),
        (PUBLISHED, PostTrigger.DELETE, (ContentStatus.PUBLISHED, True, -1, "deleted")),
        (HELD, PostTrigger.DELETE, (ContentStatus.HELD, True, 0, "deleted")),
        (REMOVED, PostTrigger.DELETE, (ContentStatus.REMOVED, True, 0, "deleted")),
    ],
)
def test_the_transition_table(
    post: PostRow,
    trigger: PostTrigger,
    expected: tuple[ContentStatus, bool, int, StateChange] | None,
) -> None:
    transition = post_transition(post, trigger)
    if expected is None:
        assert transition is None
    else:
        assert transition == PostTransition(*expected)


@pytest.mark.parametrize("trigger", list(PostTrigger))
@pytest.mark.parametrize("post", [PUBLISHED, HELD, REMOVED])
def test_a_deleted_post_is_final(post: PostRow, trigger: PostTrigger) -> None:
    assert post_transition(replace(post, is_deleted=True), trigger) is None


@pytest.mark.parametrize("trigger", list(PostTrigger))
@pytest.mark.parametrize("post", [PUBLISHED, HELD, REMOVED])
def test_post_count_follows_whether_the_post_is_counted(
    post: PostRow, trigger: PostTrigger
) -> None:
    transition = post_transition(post, trigger)
    if transition is None:
        return
    after = replace(post, status=transition.status, is_deleted=transition.deleted)
    assert transition.post_count == int(after.is_counted) - int(post.is_counted)
