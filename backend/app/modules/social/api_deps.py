"""Shared pieces of the social API sub-routers: sessions, settings, limiters, paging.

Limiters (contract 3.1, every Phase 4 write is limited per user before any
database or storage work; 429 ``rate_limited`` with ``Retry-After``):
``social-post``, ``social-edit``, ``social-comment``, ``social-reaction``,
``social-follow``, ``social-block``. Public reads use the shared public read
limit (``app.core.public_read``).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Final

from fastapi import Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import RateLimitRule, Settings
from app.core.db import get_db_session, get_read_db_session
from app.core.limits import enforce_user_limit
from app.core.moderation import ContentModerationPipeline, get_moderation_pipeline
from app.core.pagination import MAX_CURSOR_LENGTH, MAX_PAGE_LIMIT, CursorCodec
from app.modules.social.paging import Key

POST_LIMITER: Final = "social-post"
EDIT_LIMITER: Final = "social-edit"
COMMENT_LIMITER: Final = "social-comment"
REACTION_LIMITER: Final = "social-reaction"
FOLLOW_LIMITER: Final = "social-follow"
BLOCK_LIMITER: Final = "social-block"

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
# Read-only routes: no BEGIN/ROLLBACK round trips (app.core.db.get_read_db_session).
ReadSessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]
PipelineDep = Annotated[ContentModerationPipeline, Depends(get_moderation_pipeline)]

LimitParam = Annotated[
    int | None,
    Query(ge=1, le=MAX_PAGE_LIMIT, description="Items per page (at most social.page_size_max)"),
]
CursorParam = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=MAX_CURSOR_LENGTH,
        description="Opaque cursor from the previous page's next_cursor",
    ),
]
# Keyset cursors of the social lists: (timestamp, id).
CURSOR_TYPES: Final = (datetime, uuid.UUID)


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def page_limit(settings: Settings, requested: int | None) -> int:
    """The page size: ``social.page_size_default``, at most ``social.page_size_max``."""
    if requested is None:
        return settings.social.page_size_default
    return min(requested, settings.social.page_size_max)


def decode_cursor(codec: CursorCodec, cursor: str | None, scope: str) -> Key | None:
    """The keyset position of ``cursor`` (``None`` for the first page; 422 ``invalid_cursor``)."""
    values = codec.decode_optional(cursor, scope=scope, types=CURSOR_TYPES)
    return tuple(values) if values is not None else None


def encode_cursor(codec: CursorCodec, key: Key | None, scope: str) -> str | None:
    return codec.encode(scope, list(key)) if key is not None else None


async def limit_user(name: str, rule: RateLimitRule, user_id: uuid.UUID) -> None:
    """The per-user write limiter ``name`` (429 ``rate_limited`` over ``rule``)."""
    await enforce_user_limit(name, rule, user_id)


def check_text_length(value: str | None, max_chars: int, loc: Sequence[str]) -> None:
    """422 (request validation) for a text longer than the configured limit.

    The request models cap texts at their column width; settings may only
    tighten that limit, which is checked here with the same error shape.
    """
    if value is not None and len(value) > max_chars:
        raise RequestValidationError(
            [
                {
                    "loc": tuple(loc),
                    "msg": f"text must be at most {max_chars} characters",
                    "type": "string_too_long",
                }
            ]
        )
