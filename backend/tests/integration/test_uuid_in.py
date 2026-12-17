"""``app.core.orm.uuid_in`` (``= ANY(:uuid[])``) selects exactly what ``IN`` would
(regression of the Phase 3 latency fix that replaced expanding ``IN`` lists in
the batched lookups of the read paths)."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import uuid_in
from app.modules.auth.models import User
from tests.factories.auth import create_user


async def test_uuid_in_matches_the_listed_rows_only(session: AsyncSession) -> None:
    users = [await create_user(session) for _ in range(3)]
    wanted = [users[0].id, users[2].id, *(uuid.uuid4() for _ in range(200))]

    found = set(await session.scalars(sa.select(User.id).where(uuid_in(User.id, wanted))))
    nothing = list(await session.scalars(sa.select(User.id).where(uuid_in(User.id, []))))
    duplicates = list(
        await session.scalars(sa.select(User.id).where(uuid_in(User.id, [users[1].id] * 3)))
    )

    assert found == {users[0].id, users[2].id}
    assert nothing == []
    assert duplicates == [users[1].id]
