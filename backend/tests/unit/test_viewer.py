"""``app.core.viewer.ViewerRelations``."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations


def test_the_anonymous_viewer_has_no_relations() -> None:
    someone = uuid.uuid4()

    assert ANONYMOUS_VIEWER.is_anonymous
    assert not ANONYMOUS_VIEWER.is_self(someone)
    assert not ANONYMOUS_VIEWER.follows(someone)
    assert not ANONYMOUS_VIEWER.blocks(someone)


def test_relations_of_a_signed_in_viewer() -> None:
    me, friend, blocked, stranger = (uuid.uuid4() for _ in range(4))
    viewer = ViewerRelations(
        user_id=me, followee_ids=frozenset({friend}), blocked_ids=frozenset({blocked})
    )

    assert not viewer.is_anonymous
    assert viewer.is_self(me)
    assert not viewer.is_self(friend)
    assert viewer.follows(friend)
    assert not viewer.follows(stranger)
    assert viewer.blocks(blocked)
    assert not viewer.blocks(friend)
    assert not viewer.blocks(stranger)


def test_the_viewer_never_blocks_itself() -> None:
    me = uuid.uuid4()
    viewer = ViewerRelations(user_id=me, blocked_ids=frozenset({me}))

    assert not viewer.blocks(me)


def test_relations_are_frozen() -> None:
    viewer = ViewerRelations(user_id=uuid.uuid4())

    with pytest.raises(dataclasses.FrozenInstanceError):
        viewer.user_id = None  # type: ignore[misc]
    assert viewer.followee_ids == frozenset()
    assert viewer.blocked_ids == frozenset()
