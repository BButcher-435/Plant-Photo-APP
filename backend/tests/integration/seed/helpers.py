"""Readers of the seeded world for the seed's integration tests.

:func:`snapshot` captures what a second run must leave unchanged: the row
count of every table in the metadata, the outbox ids, every refresh token
and every seed user's last login. :class:`Sweep` performs API reads as an
anonymous visitor or a logged-in demo user and keeps every response body
for the privacy assertions.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OutboxEvent
from app.model_registry import metadata
from app.modules.auth.models import RefreshToken, User
from app.seed import data
from app.seed.runner import DEFAULT_SEED_PASSWORD

API: Final = "/api/v1"


async def table_counts(session: AsyncSession) -> dict[str, int]:
    """``{table: rows}`` for every table of the application metadata."""
    await session.rollback()
    counts: dict[str, int] = {}
    for table in metadata.sorted_tables:
        counts[table.name] = int(
            await session.scalar(sa.select(sa.func.count()).select_from(table)) or 0
        )
    await session.rollback()
    return counts


@dataclass(frozen=True, slots=True)
class Snapshot:
    tables: Mapping[str, int]
    outbox_ids: frozenset[uuid.UUID]
    refresh_tokens: frozenset[tuple[Any, ...]]
    last_logins: Mapping[str, Any]


async def snapshot(session: AsyncSession) -> Snapshot:
    tables = await table_counts(session)
    outbox = frozenset(await session.scalars(sa.select(OutboxEvent.id)))
    tokens = frozenset(
        tuple(row)
        for row in await session.execute(
            sa.select(
                RefreshToken.id,
                RefreshToken.issued_at,
                RefreshToken.last_used_at,
                RefreshToken.revoked_at,
                RefreshToken.replaced_by_id,
            )
        )
    )
    emails = [user.email for user in data.USERS]
    logins = {
        row.email: row.last_login_at
        for row in await session.execute(
            sa.select(User.email, User.last_login_at).where(User.email.in_(emails))
        )
    }
    await session.rollback()
    return Snapshot(tables, outbox, tokens, logins)


async def user_ids(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Seed user key -> account id."""
    rows = await session.execute(
        sa.select(User.email, User.id).where(User.email.in_([user.email for user in data.USERS]))
    )
    by_email = {email: user_id for email, user_id in rows}
    await session.rollback()
    return {user.key: by_email[user.email] for user in data.USERS}


@dataclass(slots=True)
class Sweep:
    """API reads whose bodies are kept for the privacy checks."""

    http: httpx.AsyncClient
    tokens: dict[str, str] = field(default_factory=dict)
    bodies: list[tuple[str, Any]] = field(default_factory=list)

    async def login(self, key: str) -> None:
        response = await self.http.post(
            f"{API}/auth/login",
            json={"email": data.user(key).email, "password": DEFAULT_SEED_PASSWORD},
        )
        assert response.status_code == 200, response.text
        self.tokens[key] = response.json()["tokens"]["access_token"]

    async def get(
        self,
        path: str,
        *,
        as_user: str | None = None,
        expected: set[int] | None = None,
        **params: Any,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self.tokens[as_user]}"} if as_user else None
        response = await self.http.get(f"{API}{path}", params=params or None, headers=headers)
        assert response.status_code in (expected or {200}), (path, as_user, response.text)
        body = response.json() if response.content else None
        self.bodies.append((f"GET {path} as {as_user or 'anonymous'}", body))
        return body

    async def pages(self, path: str, *, as_user: str | None = None, **params: Any) -> list[Any]:
        """Every item of a cursor-paginated list (at most 20 pages)."""
        items: list[Any] = []
        cursor: str | None = None
        for _ in range(20):
            query = dict(params)
            if cursor:
                query["cursor"] = cursor
            page = await self.get(path, as_user=as_user, **query)
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return items
