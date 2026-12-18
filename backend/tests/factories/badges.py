"""Badges for tests: catalogue entries beyond the default catalogue, and awards.

The default catalogue (``app.modules.badges.catalogue.DEFAULT_BADGES``) is
always present: revision 0004 seeds it and the integration fixtures
re-insert it after every truncation; ``default_badge_id`` returns the id of
one of its entries. Rows are inserted directly and committed unless
``commit=False``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import uuid7
from app.modules.badges.catalogue import RULE_UNIQUE_SPECIES_COUNT, default_badge
from app.modules.badges.enums import BadgeTier
from app.modules.badges.models import Badge, UserBadge


def default_badge_id(code: str) -> uuid.UUID:
    """The id of the default catalogue entry ``code`` (e.g. ``first_discovery``)."""
    return default_badge(code).id


async def create_badge(
    session: AsyncSession,
    *,
    code: str | None = None,
    rule_type: str = RULE_UNIQUE_SPECIES_COUNT,
    rule_params: dict[str, Any] | None = None,
    tier: BadgeTier = BadgeTier.BRONZE,
    is_repeatable: bool = False,
    is_active: bool = True,
    sort_order: int = 500,
    commit: bool = True,
) -> Badge:
    """Insert a catalogue entry (default: a unique-species badge with threshold 2)."""
    badge = Badge(
        id=uuid7(),
        code=code or f"test_badge_{uuid.uuid4().hex[:12]}",
        name_tr="Deneme Rozeti",
        name_en="Test Badge",
        tier=tier,
        rule_type=rule_type,
        rule_params={"threshold": 2} if rule_params is None else rule_params,
        is_repeatable=is_repeatable,
        is_active=is_active,
        sort_order=sort_order,
    )
    session.add(badge)
    await session.flush()
    if commit:
        await session.commit()
    return badge


async def award_badge(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    badge_id: uuid.UUID,
    context_key: str = "",
    contest_id: uuid.UUID | None = None,
    source_event_id: uuid.UUID | None = None,
    revoked_by_id: uuid.UUID | None = None,
    revoked: bool = False,
    commit: bool = True,
) -> UserBadge:
    """Insert an award; ``revoked`` (or a ``revoked_by_id``) marks it revoked now."""
    award = UserBadge(
        id=uuid7(),
        user_id=user_id,
        badge_id=badge_id,
        context_key=context_key,
        contest_id=contest_id,
        source_event_id=source_event_id,
        revoked_at=datetime.now(UTC) if revoked or revoked_by_id is not None else None,
        revoked_by_id=revoked_by_id,
    )
    session.add(award)
    await session.flush()
    if commit:
        await session.commit()
    return award
