"""The pure visibility rules of posts and comments over every combination.

``post_visible`` with ``author_is_viewable`` (contract 7.4, 15.6) and
``comment_visible`` / ``comment_counted`` (contract 7.5) are compared with
an independent statement of the rule over the whole matrix: viewer relation
x profile privacy x author status x post visibility x observation x status x
deletion x interaction.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal

import pytest

from app.core.enums import ContentVisibility, LocationVisibility
from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.service import ObservationCard, PublicLocation
from app.modules.social.comments import comment_counted, comment_visible
from app.modules.social.enums import ContentStatus, PostKind
from app.modules.social.graph import author_is_viewable
from app.modules.social.posts import effective_visibility, post_visible
from app.modules.social.records import CommentRow, PostRow

AUTHOR = uuid.uuid4()
NOW = datetime(2026, 5, 1, 8, tzinfo=UTC)

Relation = Literal["anonymous", "owner", "follower", "pending", "stranger", "blocked", "blocking"]
RELATIONS: tuple[Relation, ...] = (
    "anonymous",
    "owner",
    "follower",
    "pending",
    "stranger",
    "blocked",
    "blocking",
)
# ``hidden``: an observation post whose observation the viewer may not see.
Observation = Literal["none", "public", "followers", "hidden"]
OBSERVATIONS: tuple[Observation, ...] = ("none", "public", "followers", "hidden")
SHAREABLE = (ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS)


def viewer_for(relation: Relation) -> ViewerRelations:
    """The viewer of ``relation`` to :data:`AUTHOR`.

    A pending follow request is not a follow: the viewer looks like a
    stranger. Blocks are stored in both directions in ``blocked_ids``.
    """
    match relation:
        case "anonymous":
            return ANONYMOUS_VIEWER
        case "owner":
            return ViewerRelations(user_id=AUTHOR)
        case "follower":
            return ViewerRelations(user_id=uuid.uuid4(), followee_ids=frozenset({AUTHOR}))
        case "blocked" | "blocking":
            return ViewerRelations(user_id=uuid.uuid4(), blocked_ids=frozenset({AUTHOR}))
        case _:
            return ViewerRelations(user_id=uuid.uuid4())


def make_post(
    *,
    visibility: ContentVisibility,
    observation: Observation,
    status: ContentStatus,
    deleted: bool,
) -> PostRow:
    return PostRow(
        id=uuid.uuid4(),
        author_id=AUTHOR,
        kind=PostKind.NOTE if observation == "none" else PostKind.OBSERVATION,
        observation_id=None if observation == "none" else uuid.uuid4(),
        body="Bir not",
        visibility=visibility,
        like_count=0,
        comment_count=0,
        bookmark_count=0,
        is_feed_eligible=status is ContentStatus.PUBLISHED,
        created_at=NOW,
        is_deleted=deleted,
        status=status,
    )


def make_card(post: PostRow, observation: Observation) -> ObservationCard | None:
    if post.observation_id is None or observation == "hidden":
        return None
    return ObservationCard(
        observation_id=post.observation_id,
        user_id=AUTHOR,
        species_id=uuid.uuid4(),
        category_code="plant",
        observed_at=NOW,
        verified_at=NOW,
        visibility=ContentVisibility(observation),
        location=PublicLocation(
            visibility=LocationVisibility.HIDDEN,
            latitude=None,
            longitude=None,
            public_altitude_m=None,
            cell=None,
            cell_resolution=None,
        ),
        media_id=uuid.uuid4(),
        is_deleted=False,
        status=ObservationStatus.VERIFIED,
    )


def expected_post_visible(  # noqa: PLR0911 - the rule reads best as a list of exits
    relation: Relation,
    *,
    restricted: bool,
    active: bool,
    visibility: ContentVisibility,
    observation: Observation,
    status: ContentStatus,
    deleted: bool,
    interact: bool,
) -> bool:
    """The rule as the contract states it (independent of the implementation)."""
    if deleted:
        return False
    if interact and status is not ContentStatus.PUBLISHED:
        return False
    if relation == "owner":
        return True
    if status is not ContentStatus.PUBLISHED:
        return False
    if not active or relation in {"blocked", "blocking"}:
        return False
    following = relation == "follower"
    if restricted and not following:
        return False
    if observation == "hidden":
        return False
    levels = [visibility] if observation == "none" else [visibility, ContentVisibility(observation)]
    if ContentVisibility.FOLLOWERS in levels:
        return following
    return True


# An authenticated owner is an active account: (owner, inactive) does not occur.
POST_MATRIX: list[tuple[object, ...]] = [
    case
    for case in itertools.product(
        RELATIONS,
        [False, True],
        [True, False],
        SHAREABLE,
        OBSERVATIONS,
        list(ContentStatus),
        [False, True],
        [False, True],
    )
    if case[0] != "owner" or case[2]
]


PostCase = tuple[Relation, bool, bool, ContentVisibility, Observation, ContentStatus, bool, bool]


@pytest.mark.parametrize("case", POST_MATRIX)
def test_post_visibility_matrix(case: PostCase) -> None:
    relation, restricted, active, visibility, observation, status, deleted, interact = case
    viewer = viewer_for(relation)
    post = make_post(visibility=visibility, observation=observation, status=status, deleted=deleted)
    viewable = author_is_viewable(viewer, AUTHOR, active=active, profile_restricted=restricted)

    shown = post_visible(
        viewer,
        post,
        author_viewable=viewable,
        card=make_card(post, observation),
        interact=interact,
    )

    assert shown is expected_post_visible(
        relation,
        restricted=restricted,
        active=active,
        visibility=visibility,
        observation=observation,
        status=status,
        deleted=deleted,
        interact=interact,
    )


@pytest.mark.parametrize("relation", RELATIONS)
@pytest.mark.parametrize("restricted", [False, True])
@pytest.mark.parametrize("active", [True, False])
def test_author_is_viewable(relation: Relation, restricted: bool, active: bool) -> None:
    viewer = viewer_for(relation)
    expected = relation == "owner" or (
        active
        and relation not in {"blocked", "blocking"}
        and (not restricted or relation == "follower")
    )
    assert author_is_viewable(viewer, AUTHOR, active=active, profile_restricted=restricted) is (
        expected
    )


@pytest.mark.parametrize(
    ("post", "observation", "expected"),
    [
        (ContentVisibility.PUBLIC, ContentVisibility.PUBLIC, ContentVisibility.PUBLIC),
        (ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS, ContentVisibility.FOLLOWERS),
        (ContentVisibility.FOLLOWERS, ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS),
        (ContentVisibility.PUBLIC, ContentVisibility.PRIVATE, ContentVisibility.PRIVATE),
        (ContentVisibility.FOLLOWERS, ContentVisibility.PRIVATE, ContentVisibility.PRIVATE),
    ],
)
def test_effective_visibility_is_the_stricter_one(
    post: ContentVisibility, observation: ContentVisibility, expected: ContentVisibility
) -> None:
    row = make_post(
        visibility=post, observation="public", status=ContentStatus.PUBLISHED, deleted=False
    )
    card = make_card(row, "public")
    assert card is not None
    narrowed = replace(card, visibility=observation)
    assert effective_visibility(row, narrowed) is expected


def test_effective_visibility_without_an_observation_is_the_posts() -> None:
    row = make_post(
        visibility=ContentVisibility.FOLLOWERS,
        observation="none",
        status=ContentStatus.PUBLISHED,
        deleted=False,
    )
    assert effective_visibility(row, None) is ContentVisibility.FOLLOWERS


# --- Comments ---------------------------------------------------------------------------------


def make_comment(
    *, author_id: uuid.UUID, status: ContentStatus, deleted: bool, parent: uuid.UUID | None = None
) -> CommentRow:
    return CommentRow(
        id=uuid.uuid4(),
        post_id=uuid.uuid4(),
        author_id=author_id,
        parent_id=parent,
        status=status,
        created_at=NOW,
        is_deleted=deleted,
    )


COMMENT_MATRIX: list[tuple[object, ...]] = list(
    itertools.product(
        ["anonymous", "owner", "stranger", "blocked"],
        list(ContentStatus),
        [False, True],
        [True, False],
        [True, False],
        [True, False],
    )
)


CommentCase = tuple[Relation, ContentStatus, bool, bool, bool, bool]


@pytest.mark.parametrize("case", COMMENT_MATRIX)
def test_comment_visibility_matrix(case: CommentCase) -> None:
    relation, status, deleted, post_shown, parent_shown, active = case
    viewer = viewer_for(relation)
    comment = make_comment(author_id=AUTHOR, status=status, deleted=deleted)
    own = relation == "owner"
    expected = (
        post_shown
        and parent_shown
        and not deleted
        and (own or (status is ContentStatus.PUBLISHED and active and relation != "blocked"))
    )

    shown = comment_visible(
        viewer,
        comment,
        post_visible=post_shown,
        parent_visible=parent_shown,
        author_active=active,
    )

    assert shown is expected


@pytest.mark.parametrize("status", list(ContentStatus))
@pytest.mark.parametrize("deleted", [False, True])
@pytest.mark.parametrize("parent_state", ["none", "live", "held", "removed", "deleted"])
def test_comment_counted(status: ContentStatus, deleted: bool, parent_state: str) -> None:
    parent = None
    if parent_state != "none":
        parent_status = {
            "live": ContentStatus.PUBLISHED,
            "held": ContentStatus.HELD,
            "removed": ContentStatus.REMOVED,
            "deleted": ContentStatus.PUBLISHED,
        }[parent_state]
        parent = make_comment(
            author_id=AUTHOR, status=parent_status, deleted=parent_state == "deleted"
        )
    comment = make_comment(
        author_id=AUTHOR,
        status=status,
        deleted=deleted,
        parent=parent.id if parent is not None else None,
    )
    expected = (
        status is ContentStatus.PUBLISHED and not deleted and parent_state in {"none", "live"}
    )
    assert comment_counted(comment, parent) is expected


def test_a_post_counts_for_its_author_only_while_live_and_published() -> None:
    for status in ContentStatus:
        for deleted in (False, True):
            post = make_post(
                visibility=ContentVisibility.PUBLIC,
                observation="none",
                status=status,
                deleted=deleted,
            )
            assert post.is_counted is (status is ContentStatus.PUBLISHED and not deleted)
