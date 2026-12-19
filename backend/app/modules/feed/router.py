"""Feed API.

* ``GET /feed`` (authenticated) - the caller's ranked home feed: posts of the
  users they follow (accepted follows), their own, pulled posts of followed
  celebrities and, when that is thin, explore posts.
* ``GET /feed/explore`` (anonymous callers allowed; a present but invalid
  token is still 401) - the ranked public feed. Anonymous callers share one
  ranking per resolution-4 area of ``near`` for a few seconds.

Parameters: ``limit`` (default ``feed.page_size_default``; values above
``feed.page_size_max`` are lowered to it, above 100 are a 422), ``cursor``
(the previous page's ``next_cursor``) and ``near`` (optional H3 cell at
resolution 5..7 computed by the client; anything else, an over-long value
included, is 422 ``invalid_cell``; used for the proximity signal only, never
stored or logged). A cursor pages through the
ranking made for the first page: 410 ``feed_expired`` once it has expired
(reload the first page), 422 ``invalid_cursor`` when it belongs to another
caller or the other endpoint. Both routes count against the feed read limit
(``feed-read``, ``feed.requests_per_window`` per ``feed.window_seconds``; 429
``rate_limited`` with ``Retry-After``), not against the map's.

Items are post cards (:class:`~app.modules.feed.schemas.FeedItemOut`): an
observation post carries the public representation of its observation's
location and its photo derivatives (public URLs, or short-lived presigned
URLs for followers-only content); a photo post carries its EXIF-free photos
(always presigned, with ``expires_at``); never the raw point, the GPS
altitude or EXIF.

The ranking (:func:`~app.modules.feed.scorer.build_scorer`: the built-in
features, ``feed.feature_plugins`` and ``feed.weights``) is built when the
application starts (:func:`lifespan`, merged into the app's lifespan by
``include_router``): a weight naming no registered feature or a plugin that
cannot be loaded aborts the start-up instead of failing every feed request.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_read_db_session
from app.core.pagination import (
    MAX_CURSOR_LENGTH,
    MAX_PAGE_LIMIT,
    CursorCodec,
    CursorCodecDep,
    CursorPage,
)
from app.core.public_read import feed_read_rate_limit, parse_near
from app.core.redis import redis_manager
from app.modules.auth.dependencies import CurrentPrincipal, OptionalPrincipal
from app.modules.feed import service
from app.modules.feed.schemas import FeedItemOut
from app.modules.feed.scorer import FeedScorer, build_scorer
from app.modules.feed.timeline import TimelineStore

logger = structlog.get_logger(__name__)

# The scorer of the last settings object seen (plugins are loaded once per settings).
_scorer_cache: list[tuple[Settings, FeedScorer]] = []


def scorer_for(settings: Settings) -> FeedScorer:
    """The :class:`FeedScorer` of ``settings``, built once per settings object.

    Raises :class:`ValueError` (a weight naming no registered feature) or
    :class:`~app.core.plugins.PluginLoadError` (a feature plugin that cannot
    be loaded); :func:`lifespan` calls it at start-up, so a misconfigured
    process never serves.
    """
    if _scorer_cache and _scorer_cache[0][0] is settings:
        return _scorer_cache[0][1]
    scorer = build_scorer(settings)
    _scorer_cache[:] = [(settings, scorer)]
    return scorer


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build (and so validate) the feed ranking before the application serves."""
    settings: Settings = app.state.settings
    scorer = scorer_for(settings)
    logger.info("feed_scorer_ready", features=sorted(scorer.feature_names))
    yield


router = APIRouter(
    prefix="/feed",
    tags=["feed"],
    dependencies=[Depends(feed_read_rate_limit)],
    lifespan=lifespan,
)

# Read-only routes: no BEGIN/ROLLBACK round trips (app.core.db.get_read_db_session).
SessionDep = Annotated[AsyncSession, Depends(get_read_db_session)]

LimitParam = Annotated[
    int | None,
    Query(ge=1, le=MAX_PAGE_LIMIT, description="Items per page (at most feed.page_size_max)"),
]
CursorParam = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=MAX_CURSOR_LENGTH,
        description="Opaque cursor from the previous page's next_cursor",
    ),
]
# No ``max_length``: parse_near rejects over-long values before parsing them and
# answers with the documented code (invalid_cell).
NearParam = Annotated[
    str | None,
    Query(description="H3 cell (hex) at resolution 5..7 computed locally (proximity ranking)"),
]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _reader(session: AsyncSession, settings: Settings, codec: CursorCodec) -> service.FeedReader:
    store = TimelineStore(
        redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings.feed
    )
    return service.FeedReader(
        session, store, settings=settings, scorer=scorer_for(settings), codec=codec
    )


def _limit(settings: Settings, requested: int | None) -> int:
    if requested is None:
        return settings.feed.page_size_default
    return min(requested, settings.feed.page_size_max)


def _near(value: str | None) -> service.NearCell | None:
    if value is None:
        return None
    centre = parse_near(value)
    return service.NearCell(cell=value.strip().lower(), centre=centre)


def _page_out(page: service.FeedPage) -> CursorPage[FeedItemOut]:
    return CursorPage[FeedItemOut](items=page.items, next_cursor=page.next_cursor)


# --- Routes ---------------------------------------------------------------------------------


@router.get("", response_model=CursorPage[FeedItemOut])
async def home_feed(
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
    near: NearParam = None,
) -> CursorPage[FeedItemOut]:
    """The caller's ranked home feed."""
    settings = _settings(request)
    page = await _reader(session, settings, codec).home(
        principal.user_id, near=_near(near), limit=_limit(settings, limit), cursor=cursor
    )
    return _page_out(page)


@router.get("/explore", response_model=CursorPage[FeedItemOut])
async def explore_feed(
    request: Request,
    principal: OptionalPrincipal,
    session: SessionDep,
    *,
    codec: CursorCodecDep,
    limit: LimitParam = None,
    cursor: CursorParam = None,
    near: NearParam = None,
) -> CursorPage[FeedItemOut]:
    """The ranked public feed (anonymous callers allowed)."""
    settings = _settings(request)
    page = await _reader(session, settings, codec).explore(
        principal.user_id if principal is not None else None,
        near=_near(near),
        limit=_limit(settings, limit),
        cursor=cursor,
    )
    return _page_out(page)
