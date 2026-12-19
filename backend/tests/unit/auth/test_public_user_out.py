"""``auth.schemas.public_user_out``: the one null rule of every Phase 4 user object."""

from __future__ import annotations

import uuid

from app.core.viewer import ANONYMOUS_VIEWER, ViewerRelations
from app.modules.auth.schemas import PublicUserOut, public_user_out
from app.modules.auth.service import UserBrief


def _brief(user_id: uuid.UUID, *, active: bool = True) -> UserBrief:
    if not active:
        return UserBrief(
            id=user_id, username=None, display_name=None, avatar_url=None, is_active=False
        )
    return UserBrief(
        id=user_id,
        username="ayse.doga",
        display_name="Ayşe Yılmaz",  # noqa: RUF001 - Turkish dotless i
        avatar_url="https://cdn.example.org/derived/avatar/2026/06/x/thumb_256.webp",
        is_active=True,
    )


def test_an_active_user_is_rendered() -> None:
    user_id = uuid.uuid4()

    rendered = public_user_out(_brief(user_id), ANONYMOUS_VIEWER)

    assert rendered == PublicUserOut(
        id=user_id,
        username="ayse.doga",
        display_name="Ayşe Yılmaz",  # noqa: RUF001 - Turkish dotless i
        avatar_url="https://cdn.example.org/derived/avatar/2026/06/x/thumb_256.webp",
    )
    assert set(PublicUserOut.model_fields) == {"id", "username", "display_name", "avatar_url"}


def test_missing_inactive_and_anonymised_users_are_null() -> None:
    assert public_user_out(None, ANONYMOUS_VIEWER) is None
    assert public_user_out(_brief(uuid.uuid4(), active=False), ANONYMOUS_VIEWER) is None


def test_block_relations_in_either_direction_are_null() -> None:
    me, other = uuid.uuid4(), uuid.uuid4()
    viewer = ViewerRelations(user_id=me, blocked_ids=frozenset({other}))

    assert public_user_out(_brief(other), viewer) is None
    assert public_user_out(_brief(me), viewer) is not None
    assert public_user_out(_brief(uuid.uuid4()), viewer) is not None
