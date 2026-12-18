"""Feed use cases: post metadata, the ranked home and explore feeds, hydration.

Read path (contract 7.5 as corrected by 15.7)
---------------------------------------------
``GET /feed`` (home, authenticated) and ``GET /feed/explore`` (optional
principal) answer from a SNAPSHOT: the ranked candidate list of the first
page, stored for ``snapshot_ttl_seconds`` and paged by offset.

First page:

1. Candidates. Home: the newest ``candidate_limit`` ids of
   ``feed:home:{viewer}``, plus the newest ``celebrity_candidates`` of each
   followed celebrity's author timeline (celebrities are pulled, not pushed:
   ``feed:celeb`` flags, missing ones filled with one capped follower count),
   plus the newest explore ids while there are fewer than
   ``explore_fill_min`` candidates. Explore: the newest ``candidate_limit``
   explore ids. A missing timeline is rebuilt from PostgreSQL
   (:meth:`~app.modules.feed.timeline.TimelineStore.ensure`).
2. Metadata: ``feed:post`` hashes, missing ones built from PostgreSQL
   (:func:`build_post_metas`) and written back (create-only).
3. Filter: deleted or not feed eligible (removed from the timeline they came
   from), authors in a block relation with the viewer, authors that are not
   active or whose profile the viewer may not see, followers-only posts of
   authors the viewer does not follow (unless the viewer is the author),
   private posts (never stored), non-public posts in explore.
4. Rank with :class:`~app.modules.feed.scorer.FeedScorer` and store the
   snapshot with its owner (``viewer``: user id or ``anon``) and ``kind``.
   The snapshot keeps the ORDER only (rank positions, :func:`rank_order`),
   never the scores: they contain the viewer's proximity to every post.

Every page (first and cursor pages) is then checked against PostgreSQL
before it is returned: a post that is missing, deleted, not feed eligible or
not public/followers, or whose observation is missing, deleted, not verified
or private, is tombstoned and removed from the timelines it may be in; a
followers-only post (post or observation) the viewer may not see, or a post
whose author is not active, blocked or not viewable, is skipped for this
viewer only. Skipped items are replaced from the snapshot ("top up"), and the
cursor is the snapshot position after the last item looked at:
``codec.encode("feed.home" | "feed.explore", [snapshot_id, offset])``.

A cursor whose snapshot has expired is 410 ``feed_expired`` (the client
reloads the first page); one whose snapshot belongs to another caller or the
other endpoint is 422 ``invalid_cursor``.

Anonymous explore readers share one snapshot per resolution-4 ancestor of
``near`` (``feed:explore:shared:{near_r4 or none}``) for
``explore_snapshot_ttl_seconds``, ranked with the centre of that ancestor;
authenticated snapshots use the request's ``near`` centre and never store it.

Reuse of a viewer's ranking: an authenticated first page WITHOUT ``near``
reuses the viewer's previous ranking of the same feed for up to
``snapshot_reuse_seconds`` (``feed:snapreuse:{viewer}:{kind}``) while nothing
it was built from has changed. The pointer records the timelines the
candidates were read from and a fingerprint of the ranking's inputs: the
viewer's accepted followees, mutual follows and block relations, the state
(size, newest and oldest entries, :func:`~app.modules.feed.timeline.timeline_state`)
of each source timeline when it was read, the scorer and the candidate
settings. A new post fanned out to the viewer's home timeline, a post of a
followed celebrity, a removal, a new follow or block: each changes the
fingerprint and the next first page ranks afresh. A ranking that read a
missing (empty) timeline is never reused: fan-out never writes into a
missing timeline, so its state would not show a new post. What may be up to
``snapshot_reuse_seconds`` old in a reused ranking is the order (time decay,
engagement counters) and which candidates passed the ranking's filters (an
author who became viewable again, a post the timeline state cannot see, see
:func:`~app.modules.feed.timeline.timeline_state`); the page check below
still runs against PostgreSQL on every page, reused or not, so deleted,
hidden, blocked or no longer visible posts are never shown. Rankings made
with ``near`` are never reused (the pointer would have to depend on
``near``, which is never stored).

Phase 4 (contract 10.1): post hashes carry ``posts.revision`` and every
Redis write is revision-guarded; tombstones are written only for PERMANENT
states (the post or its observation is missing, deleted or no longer
verified, :func:`post_state`); held, removed or privately observed posts are
TRANSIENT: they are dropped from the timelines they were read from
(``drop`` with the post's revision, so a stale read never undoes a newer
publish) and come back with a newer revision. Rankings read the engagement
counters from PostgreSQL (:func:`app.modules.social.service.post_counters`,
one query per ranking). A home candidate whose only source is the viewer's
home timeline and whose author is neither the viewer nor an accepted
followee (an unfollow or a block since it was pushed) is left out and
removed from that timeline.

Hydration is batched (posts with the viewer's likes and bookmarks,
observation cards, author briefs and privacy, species briefs, media briefs,
photo post media) and renders :class:`~app.modules.feed.schemas.FeedItemOut`
through :func:`app.modules.social.service.present_posts`: a page costs a
fixed number of queries whatever its size.

Cold reads never pin a database connection while they wait for other
requests: before a timeline rebuild (which may wait for another request's
rebuild of the same timeline) and before the per-process locks that fill
missing celebrity flags and post hashes one request at a time, the reader
gives its read session's connection back to the pool
(:func:`app.core.db.release_read_connection`). Otherwise, after a cold
start, the requests queued on those locks hold the whole pool while the
requests behind them time out waiting for a connection.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import Final, Generic, TypeVar

import h3
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import FeedSettings, Settings
from app.core.db import release_read_connection
from app.core.enums import ContentVisibility
from app.core.errors import AppError
from app.core.geo import PublicPoint
from app.core.pagination import CursorCodec, InvalidCursorError
from app.core.singleflight import loop_lock
from app.core.viewer import ViewerRelations as CoreViewer
from app.modules.auth import service as auth_service
from app.modules.feed.schemas import FeedItemOut
from app.modules.feed.scorer import FeedCandidate, FeedScorer, ViewerContext
from app.modules.feed.timeline import (
    ANONYMOUS_VIEWER,
    MISSING_TIMELINE_STATE,
    EntryLoader,
    PostMeta,
    PostTombstone,
    SnapshotReuse,
    SnapshotSlice,
    StoredPost,
    Timeline,
    TimelineRead,
    TimelineStore,
    created_ms,
    tombstone_fields,
)
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus, VerificationMethod
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

HOME_CURSOR_SCOPE: Final = "feed.home"
EXPLORE_CURSOR_SCOPE: Final = "feed.explore"
# Resolution of the ``near`` ancestor that keys the shared anonymous explore ranking.
SHARED_EXPLORE_RESOLUTION: Final = 4
# Page assembly reads at most this many snapshot slices per request; a page
# can come back short (with a cursor) when nearly everything was skipped.
MAX_PAGE_ROUNDS: Final = 4
# A page round checks the items it still needs plus a quarter more (at least one), so
# that a few skipped items (deleted, hidden) are replaced without another round.
PAGE_SLICE_SPARE_FRACTION: Final = 4


def page_slice(need: int) -> int:
    """How many snapshot entries a page round reads when ``need`` items are missing."""
    return need + max(1, -(-need // PAGE_SLICE_SPARE_FRACTION))


# Largest snapshot offset a cursor may carry (snapshots are far smaller).
MAX_SNAPSHOT_OFFSET: Final = 1_000_000
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{32}")
# Content visibilities a feed item may have.
FEED_VISIBILITIES: Final = frozenset({ContentVisibility.PUBLIC, ContentVisibility.FOLLOWERS})
EXPERT_CONFIDENCE: Final = 1.0

# Rebuilds a missing timeline: ``(post_id, created_ms)`` rows, newest first.
TimelineLoader = EntryLoader
KeysQuery = Callable[[], Awaitable[list[tuple[uuid.UUID, datetime]]]]


class FeedKind(StrEnum):
    """Which feed a snapshot ranks (``feed:snapmeta`` ``kind``)."""

    HOME = "home"
    EXPLORE = "explore"


CURSOR_SCOPES: Final[Mapping[FeedKind, str]] = {
    FeedKind.HOME: HOME_CURSOR_SCOPE,
    FeedKind.EXPLORE: EXPLORE_CURSOR_SCOPE,
}


class FeedExpiredError(AppError):
    """The snapshot a cursor pages through has expired; reload the first page."""

    status_code = HTTPStatus.GONE
    default_code = "feed_expired"
    default_detail = "This feed page has expired. Reload the feed."


# --- Post metadata ----------------------------------------------------------------------


def verification_confidence(facts: observations_service.ProjectionFacts) -> float | None:
    """1.0 for an expert decision, the automatic confidence score, else ``None``."""
    if facts.verification_method is VerificationMethod.EXPERT:
        return EXPERT_CONFIDENCE
    if facts.verification_method is VerificationMethod.AUTOMATIC:
        return facts.confidence_score
    return None


def post_meta(
    post: social_service.PostRow,
    facts: observations_service.ProjectionFacts | None,
    rarity: species_service.RarityFacts | None,
) -> PostMeta:
    """The ``feed:post`` content of ``post`` (public location representation only).

    ``visibility`` is the EFFECTIVE visibility (the stricter of the post's and
    its observation's); ``revision`` is the post's.
    """
    point = facts.public_point if facts is not None else None
    return PostMeta(
        post_id=post.id,
        author_id=post.author_id,
        kind=post.kind,
        observation_id=post.observation_id,
        created_ms=created_ms(post.created_at),
        visibility=effective_visibility(post, facts),
        species_id=facts.species_id if facts is not None else None,
        rarity=species_service.rarity_of(rarity) if rarity is not None else None,
        confidence=verification_confidence(facts) if facts is not None else None,
        latitude=point.latitude if point is not None else None,
        longitude=point.longitude if point is not None else None,
        deleted=post.is_deleted,
        eligible=post.is_feed_eligible,
        revision=post.revision,
    )


class PostState(StrEnum):
    """What PostgreSQL says about a post for the feeds (contract 10.1)."""

    # Live, published, effective visibility public or followers, observation verified.
    PUBLISHABLE = "publishable"
    # Not shown now but may come back (held, removed, observation private): drop.
    TRANSIENT = "transient"
    # Gone for good (post or observation missing, deleted, not verified): tombstone.
    PERMANENT = "permanent"


Observation = observations_service.ProjectionFacts | observations_service.ObservationCard


def post_state(post: social_service.PostRow | None, observation: Observation | None) -> PostState:
    """Classify a post with its observation's facts (``None`` for posts without one)."""
    if post is None or post.is_deleted:
        return PostState.PERMANENT
    if post.observation_id is not None and (
        observation is None
        or observation.is_deleted
        or observation.status is not ObservationStatus.VERIFIED
    ):
        return PostState.PERMANENT
    if not post.is_feed_eligible:
        return PostState.TRANSIENT
    if effective_visibility(post, observation) not in FEED_VISIBILITIES:
        return PostState.TRANSIENT
    return PostState.PUBLISHABLE


def is_publishable(post: social_service.PostRow | None, observation: Observation | None) -> bool:
    """Whether a post may appear in any feed at all (PostgreSQL's view, :func:`post_state`).

    The post exists, is live, feed eligible and its effective visibility is
    public or followers-only; an observation post's observation exists, is
    live and verified.
    """
    return post_state(post, observation) is PostState.PUBLISHABLE


_STRICTNESS: Final[Mapping[ContentVisibility, int]] = {
    ContentVisibility.PUBLIC: 0,
    ContentVisibility.FOLLOWERS: 1,
    ContentVisibility.PRIVATE: 2,
}


def effective_visibility(
    post: social_service.PostRow, observation: Observation | None
) -> ContentVisibility:
    """The stricter of the post's and its observation's content visibility."""
    if observation is None or _STRICTNESS[observation.visibility] <= _STRICTNESS[post.visibility]:
        return post.visibility
    return observation.visibility


async def build_post_metas(
    session: AsyncSession, posts: Iterable[social_service.PostRow]
) -> dict[uuid.UUID, tuple[PostMeta, PostState]]:
    """``(meta, state)`` of every post, from PostgreSQL in three queries at most."""
    rows = list(posts)
    facts = await observations_service.get_projection_facts(
        session, {post.observation_id for post in rows if post.observation_id is not None}
    )
    rarities = await species_service.rarity_facts(
        session, {fact.species_id for fact in facts.values() if fact.species_id is not None}
    )
    built: dict[uuid.UUID, tuple[PostMeta, PostState]] = {}
    for post in rows:
        fact = facts.get(post.observation_id) if post.observation_id is not None else None
        rarity = rarities.get(fact.species_id) if fact is not None and fact.species_id else None
        built[post.id] = (post_meta(post, fact, rarity), post_state(post, fact))
    return built


def tombstone_of(post: social_service.PostRow) -> dict[str, str]:
    """The complete tombstone fields of a post."""
    return tombstone_fields(
        author_id=post.author_id,
        created=created_ms(post.created_at),
        visibility=post.visibility,
        kind=post.kind,
        observation_id=post.observation_id,
    )


def rank_order(scores: Mapping[uuid.UUID, float]) -> list[uuid.UUID]:
    """Post ids best first: higher score first, ties by the post id's text descending
    (deterministic; the order a ZSET of raw scores read from its top would give).

    The canonical text of a UUID is its 128-bit value in fixed-width hex, so
    comparing the integers orders exactly like comparing the texts, without
    formatting hundreds of ids per ranking.
    """
    return sorted(scores, key=lambda post_id: (scores[post_id], post_id.int), reverse=True)


def _ranking_candidate(
    meta: PostMeta, counters: social_service.PostCounters | None
) -> FeedCandidate:
    """The scorer's view of a live post with its counters from PostgreSQL."""
    if counters is None:
        return meta.candidate(likes=0, comments=0, bookmarks=0)
    return meta.candidate(
        likes=counters.likes, comments=counters.comments, bookmarks=counters.bookmarks
    )


# --- Viewer -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ViewerState:
    """The scorer's viewer context plus the viewer's block relations."""

    context: ViewerContext
    blocked: frozenset[uuid.UUID]

    @property
    def viewer_id(self) -> uuid.UUID | None:
        return self.context.viewer_id

    @property
    def label(self) -> str:
        """The ``feed:snapmeta`` viewer of this caller."""
        return str(self.viewer_id) if self.viewer_id is not None else ANONYMOUS_VIEWER

    def may_see_followers_only(self, author_id: uuid.UUID) -> bool:
        return author_id == self.viewer_id or author_id in self.context.followee_ids

    def relations_digest(self) -> bytes:
        """A digest of the viewer's followees, mutual follows and block relations."""
        digest = hashlib.blake2b(digest_size=16)
        for group in (self.context.followee_ids, self.context.mutual_ids, self.blocked):
            digest.update(len(group).to_bytes(8, "big"))
            for value in sorted(user_id.int for user_id in group):
                digest.update(value.to_bytes(16, "big"))
        return digest.digest()


async def viewer_state(
    session: AsyncSession, viewer_id: uuid.UUID | None, *, near: PublicPoint | None, now: datetime
) -> ViewerState:
    """Follows (accepted), mutual follows and blocks of the viewer (none when anonymous;
    one query otherwise)."""
    if viewer_id is None:
        context = ViewerContext(None, frozenset(), frozenset(), near, now)
        return ViewerState(context=context, blocked=frozenset())
    relations = await social_service.viewer_relations(session, viewer_id)
    context = ViewerContext(viewer_id, relations.followee_ids, relations.mutual_ids, near, now)
    return ViewerState(context=context, blocked=relations.blocked_ids)


@dataclass(frozen=True, slots=True)
class AuthorGate:
    """Which authors the viewer may see, and their public briefs.

    An author passes when they are the viewer, or when they are active, in
    no block relation with the viewer and their profile is public or
    followed by the viewer (``social.can_view_profile``, evaluated in batch).
    """

    briefs: Mapping[uuid.UUID, auth_service.UserBrief]
    allowed: frozenset[uuid.UUID]


def allowed_authors(
    state: ViewerState, *, active: Iterable[uuid.UUID], restricted: set[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """The :class:`AuthorGate` rule: among the ``active`` authors, the viewer, and the
    others in no block relation with the viewer whose profile is public (not in
    ``restricted``) or followed by the viewer (``social.can_view_profile``)."""
    allowed: set[uuid.UUID] = set()
    for author in active:
        if author == state.viewer_id:
            allowed.add(author)
            continue
        if author in state.blocked:
            continue
        if author not in restricted or author in state.context.followee_ids:
            allowed.add(author)
    return frozenset(allowed)


async def author_gate(
    session: AsyncSession, state: ViewerState, author_ids: Iterable[uuid.UUID]
) -> AuthorGate:
    """The :class:`AuthorGate` of ``author_ids``, from PostgreSQL (two queries)."""
    authors = set(author_ids)
    if not authors:
        return AuthorGate(briefs={}, allowed=frozenset())
    briefs = await auth_service.get_user_briefs(session, authors)
    active = {author for author, brief in briefs.items() if brief.is_active}
    restricted = await settings_service.restricted_profile_ids(session, active)
    return AuthorGate(
        briefs=briefs, allowed=allowed_authors(state, active=active, restricted=restricted)
    )


# --- Results ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeedPage:
    items: list[FeedItemOut]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DeadPost:
    """A candidate that is not rankable: its author if known and, unless the hash
    is a tombstone (``revision`` ``None``), the revision to drop it with."""

    author_id: uuid.UUID | None
    revision: int | None


@dataclass(frozen=True, slots=True)
class NearCell:
    """A validated ``near`` cell (lowercase hex) and its centre."""

    cell: str
    centre: PublicPoint

    def ancestor(self, resolution: int) -> str:
        if h3.get_resolution(self.cell) <= resolution:
            return self.cell
        return str(h3.cell_to_parent(self.cell, resolution))


def cell_centre(cell: str) -> PublicPoint:
    latitude, longitude = h3.cell_to_latlng(cell)
    return PublicPoint(latitude=float(latitude), longitude=float(longitude))


@dataclass(slots=True)
class _Checked:
    post: social_service.PostRow
    card: observations_service.ObservationCard | None
    species: species_service.SpeciesBrief | None
    liked: bool
    bookmarked: bool


@dataclass(slots=True)
class _Candidates:
    """Candidate post ids in arrival order with the timelines they came from, and
    the state of each timeline when it was read (``reusable`` is False when a
    timeline could not be read from Redis and its rows came from PostgreSQL, or
    when it is missing: an empty timeline does not exist and fan-out never
    creates one, so its state would not change when a post arrives)."""

    sources: dict[uuid.UUID, list[str]] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    reusable: bool = True

    def add(self, post_ids: Iterable[uuid.UUID], key: str) -> None:
        for post_id in post_ids:
            keys = self.sources.setdefault(post_id, [])
            if key not in keys:
                keys.append(key)

    def __len__(self) -> int:
        return len(self.sources)


_Key = TypeVar("_Key")
_Value = TypeVar("_Value")


class ShortLivedCache(Generic[_Key, _Value]):
    """Values kept by this process for a few seconds (callers pass the TTL), the
    least recently stored dropped beyond ``max_entries``. Thread safe."""

    def __init__(self, *, max_entries: int) -> None:
        self._max_entries = max_entries
        self._entries: OrderedDict[_Key, tuple[float, _Value]] = OrderedDict()
        self._lock = threading.Lock()

    def get_many(
        self, keys: Iterable[_Key], *, ttl_seconds: float
    ) -> tuple[dict[_Key, _Value], list[_Key]]:
        """``(found, missing)``: the values stored within ``ttl_seconds``, and the
        other keys (all of them when ``ttl_seconds`` is 0)."""
        if ttl_seconds <= 0:
            return {}, list(keys)
        oldest = time.monotonic() - ttl_seconds
        found: dict[_Key, _Value] = {}
        missing: list[_Key] = []
        with self._lock:
            for key in keys:
                entry = self._entries.get(key)
                if entry is not None and entry[0] >= oldest:
                    found[key] = entry[1]
                else:
                    missing.append(key)
        return found, missing

    def put_many(self, items: Iterable[tuple[_Key, _Value]]) -> None:
        now = time.monotonic()
        with self._lock:
            for key, value in items:
                self._entries[key] = (now, value)
                self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


# Species briefs are shown on feed items (names, flags, the card's category) and
# decide nothing: a page takes them from this process for up to a minute, so a
# renamed or recategorised species shows its new data within that time.
SPECIES_DISPLAY_CACHE_SECONDS: Final = 60.0
SPECIES_DISPLAY_CACHE_ENTRIES: Final = 20_000
display_species: ShortLivedCache[uuid.UUID, species_service.SpeciesBrief] = ShortLivedCache(
    max_entries=SPECIES_DISPLAY_CACHE_ENTRIES
)


async def display_species_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, species_service.SpeciesBrief]:
    """Species briefs for display (:data:`display_species`, else PostgreSQL)."""
    found, missing = display_species.get_many(set(ids), ttl_seconds=SPECIES_DISPLAY_CACHE_SECONDS)
    if missing:
        fresh = await species_service.get_species_briefs(session, missing)
        display_species.put_many(fresh.items())
        found.update(fresh)
    return found


# Per-process critical sections of cold starts (app.core.singleflight.loop_lock).
POST_METAS_LOCK: Final = "feed:post-metas"
CELEBRITY_FLAGS_LOCK: Final = "feed:celebrity-flags"

# What RANKINGS may take from this process instead of Redis and PostgreSQL for
# ``feed.ranking_meta_cache_seconds``: the live metadata of posts (tombstones and
# missing hashes are never kept) and whether authors are active and have a
# restricted profile. A ranking reads them for hundreds of candidates, mostly the
# same posts and authors for every viewer. What may be a few seconds old is the
# order and which candidates get a rank: every page is checked against Redis
# tombstones and PostgreSQL (posts, observations, authors) before it is shown.
RANKING_CACHE_ENTRIES: Final = 50_000
ranking_metas: ShortLivedCache[uuid.UUID, PostMeta] = ShortLivedCache(
    max_entries=RANKING_CACHE_ENTRIES
)
ranking_authors: ShortLivedCache[uuid.UUID, tuple[bool, bool]] = ShortLivedCache(
    max_entries=RANKING_CACHE_ENTRIES
)


class _Unread:
    """Marker type: the caller did not read the timeline (see ``_timeline_ids``)."""


UNREAD: Final = _Unread()


def candidate_settings(feed: FeedSettings) -> bytes:
    """The settings, apart from the scorer's weights, that decide which candidates a
    ranking reads and how its features value them (part of every fingerprint)."""
    return repr(
        (
            feed.candidate_limit,
            feed.celebrity_candidates,
            feed.explore_fill_min,
            feed.celebrity_follower_threshold,
            feed.recency_half_life_hours,
            feed.engagement_scale,
            feed.proximity_scale_km,
        )
    ).encode()


# --- Reader -----------------------------------------------------------------------------


class FeedReader:
    """The read path of one request (see the module docstring)."""

    def __init__(
        self,
        session: AsyncSession,
        store: TimelineStore,
        *,
        settings: Settings,
        scorer: FeedScorer,
        codec: CursorCodec,
        now: datetime | None = None,
    ) -> None:
        self._session = session
        self._store = store
        self._settings = settings
        self._feed = settings.feed
        self._scorer = scorer
        self._codec = codec
        self._now = now or datetime.now(UTC)

    @property
    def _since(self) -> datetime:
        return self._now - timedelta(days=self._feed.rebuild_lookback_days)

    # --- Public entry points --------------------------------------------------------------

    async def home(
        self, viewer_id: uuid.UUID, *, near: NearCell | None, limit: int, cursor: str | None
    ) -> FeedPage:
        """A page of the viewer's ranked home feed."""
        centre = near.centre if near is not None else None
        state = await viewer_state(self._session, viewer_id, near=centre, now=self._now)
        if cursor is not None:
            snapshot_id, offset, first = await self._resume(cursor, FeedKind.HOME, state, limit)
            return await self._page(
                snapshot_id,
                offset=offset,
                limit=limit,
                kind=FeedKind.HOME,
                state=state,
                first=first,
            )
        reuse = self._may_reuse(near)
        if reuse:
            reused = await self._reused_snapshot(FeedKind.HOME, state, limit)
            if reused is not None:
                return await self._page(
                    reused[0],
                    offset=0,
                    limit=limit,
                    kind=FeedKind.HOME,
                    state=state,
                    first=reused[1],
                )
        candidates = await self._home_candidates(state)
        snapshot_id = await self._snapshot(candidates, FeedKind.HOME, state, reuse=reuse)
        return await self._page(snapshot_id, offset=0, limit=limit, kind=FeedKind.HOME, state=state)

    async def explore(
        self,
        viewer_id: uuid.UUID | None,
        *,
        near: NearCell | None,
        limit: int,
        cursor: str | None,
    ) -> FeedPage:
        """A page of the ranked explore feed (anonymous readers share a snapshot)."""
        if viewer_id is None:
            near_r4 = near.ancestor(SHARED_EXPLORE_RESOLUTION) if near is not None else None
            centre = cell_centre(near_r4) if near_r4 is not None else None
        else:
            near_r4 = None
            centre = near.centre if near is not None else None
        state = await viewer_state(self._session, viewer_id, near=centre, now=self._now)
        if cursor is not None:
            snapshot_id, offset, first = await self._resume(cursor, FeedKind.EXPLORE, state, limit)
            return await self._page(
                snapshot_id,
                offset=offset,
                limit=limit,
                kind=FeedKind.EXPLORE,
                state=state,
                first=first,
            )
        if viewer_id is None:
            snapshot_id = await self._shared_explore_snapshot(near_r4, state)
            return await self._page(
                snapshot_id, offset=0, limit=limit, kind=FeedKind.EXPLORE, state=state
            )
        reuse = self._may_reuse(near)
        if reuse:
            reused = await self._reused_snapshot(FeedKind.EXPLORE, state, limit)
            if reused is not None:
                return await self._page(
                    reused[0],
                    offset=0,
                    limit=limit,
                    kind=FeedKind.EXPLORE,
                    state=state,
                    first=reused[1],
                )
        candidates = await self._explore_candidates()
        snapshot_id = await self._snapshot(candidates, FeedKind.EXPLORE, state, reuse=reuse)
        return await self._page(
            snapshot_id, offset=0, limit=limit, kind=FeedKind.EXPLORE, state=state
        )

    # --- Reuse of a viewer's ranking ----------------------------------------------------

    def _may_reuse(self, near: NearCell | None) -> bool:
        """Only rankings made without ``near`` are reused (module docstring)."""
        return near is None and self._feed.snapshot_reuse_seconds > 0

    def _fingerprint(self, kind: FeedKind, state: ViewerState, states: Mapping[str, str]) -> str:
        """Digest of everything a ranking of ``kind`` depends on, apart from time."""
        digest = hashlib.blake2b(digest_size=16)
        digest.update(kind.value.encode())
        digest.update(self._scorer.signature.encode())
        digest.update(candidate_settings(self._feed))
        digest.update(state.relations_digest())
        for key in sorted(states):
            digest.update(f"\n{key}={states[key]}".encode())
        return digest.hexdigest()

    async def _reused_snapshot(
        self, kind: FeedKind, state: ViewerState, limit: int
    ) -> tuple[str, SnapshotSlice] | None:
        """The viewer's previous ranking of ``kind`` and the first slice a page of
        ``limit`` items reads, if its fingerprint still holds."""
        pointer = await self._store.reusable_snapshot(state.label, kind.value)
        if pointer is None or not _SNAPSHOT_ID.fullmatch(pointer.snapshot_id):
            return None
        current = await self._store.reuse_states(pointer, page_size=page_slice(limit))
        if current is None:
            return None
        states = dict(zip(pointer.sources, current[0], strict=True))
        if self._fingerprint(kind, state, states) != pointer.fingerprint:
            return None
        return pointer.snapshot_id, current[1]

    # --- Cursors --------------------------------------------------------------------------

    def _cursor(self, kind: FeedKind, snapshot_id: str, offset: int) -> str:
        return self._codec.encode(CURSOR_SCOPES[kind], [snapshot_id, offset])

    async def _resume(
        self, cursor: str, kind: FeedKind, state: ViewerState, limit: int
    ) -> tuple[str, int, SnapshotSlice]:
        """The cursor's snapshot and offset, checked against the snapshot's owner and
        kind, with the first slice a page of ``limit`` items reads (one round trip)."""
        raw_id, raw_offset = self._codec.decode(cursor, scope=CURSOR_SCOPES[kind], types=(str, int))
        if not isinstance(raw_id, str) or not _SNAPSHOT_ID.fullmatch(raw_id):
            raise InvalidCursorError
        if not isinstance(raw_offset, int) or not 0 <= raw_offset <= MAX_SNAPSHOT_OFFSET:
            raise InvalidCursorError
        meta, first = await self._store.snapshot_page_with_meta(
            raw_id, raw_offset, page_slice(limit)
        )
        if meta is None:
            raise FeedExpiredError
        if meta.get("kind") != kind.value or meta.get("viewer") != state.label:
            raise InvalidCursorError
        return raw_id, raw_offset, first

    # --- Candidates -----------------------------------------------------------------------

    async def _timeline_ids(
        self,
        timeline: Timeline,
        count: int,
        loader: TimelineLoader,
        candidates: _Candidates,
        *,
        read: TimelineRead | _Unread | None = UNREAD,
    ) -> list[uuid.UUID]:
        """The newest ``count`` ids of the timeline (rebuilt first if it is missing);
        records the timeline's state in ``candidates``. ``read`` is the timeline's
        :meth:`~TimelineStore.read` if the caller already made it."""
        if isinstance(read, _Unread):
            read = await self._store.read(timeline, count)
        if read is None:
            # The rebuild may wait for another request's rebuild of this timeline.
            await release_read_connection(self._session)
            fallback = await self._store.ensure(timeline, loader)
            read = await self._store.read(timeline, count)
            if fallback is not None and read is None:
                # Another request is still rebuilding the timeline: its rows straight
                # from PostgreSQL serve this page, never a reusable ranking.
                candidates.reusable = False
                return [post_id for post_id, _ in fallback[:count]]
        if read is None:
            # Rebuilt empty (an empty ZSET does not exist), or a new rebuild began.
            # Fan-out never writes into a missing timeline, so its state would not
            # change when a post arrives: a ranking read from it is never reused.
            candidates.states[timeline.key] = MISSING_TIMELINE_STATE
            candidates.reusable = False
            return []
        candidates.states[timeline.key] = read.state
        return read.ids

    def _keys_loader(self, keys_of: KeysQuery) -> TimelineLoader:
        async def load() -> list[tuple[uuid.UUID, int]]:
            return [(post_id, created_ms(created)) for post_id, created in await keys_of()]

        return load

    def _home_loader(self, state: ViewerState) -> TimelineLoader:
        viewer_id = state.viewer_id
        assert viewer_id is not None
        authors = {*state.context.followee_ids, viewer_id}

        async def keys() -> list[tuple[uuid.UUID, datetime]]:
            return await social_service.recent_post_keys_of_authors(
                self._session, authors, since=self._since, limit=self._feed.home_timeline_max
            )

        return self._keys_loader(keys)

    def _author_loader(self, author_id: uuid.UUID) -> TimelineLoader:
        async def keys() -> list[tuple[uuid.UUID, datetime]]:
            return await social_service.recent_post_keys_of_authors(
                self._session, [author_id], since=self._since, limit=self._feed.author_timeline_max
            )

        return self._keys_loader(keys)

    def _explore_loader(self) -> TimelineLoader:
        async def keys() -> list[tuple[uuid.UUID, datetime]]:
            return await social_service.recent_public_post_keys(
                self._session, since=self._since, limit=self._feed.explore_max
            )

        return self._keys_loader(keys)

    async def followed_celebrities(self, followee_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        """Followees flagged as celebrities; missing flags are filled with one capped count.

        Requests of one process fill missing flags one at a time and read them
        again first (:func:`~app.core.singleflight.loop_lock`): after a cold
        start the viewers of the same authors count them once, not each.
        """
        followees = sorted(set(followee_ids))
        flags = await self._store.celebrity_flags(followees)
        missing = [author for author in followees if author not in flags]
        if missing:
            await release_read_connection(self._session)
            async with loop_lock(CELEBRITY_FLAGS_LOCK):
                flags.update(await self._store.celebrity_flags(missing))
                missing = [author for author in followees if author not in flags]
                if missing:
                    threshold = self._feed.celebrity_follower_threshold
                    counts = await social_service.accepted_follower_count_capped(
                        self._session, missing, cap=threshold
                    )
                    fresh = {author: counts.get(author, 0) >= threshold for author in missing}
                    await self._store.set_celebrity_flags(fresh)
                    flags.update(fresh)
        return {author for author, flag in flags.items() if flag}

    async def _home_candidates(self, state: ViewerState) -> _Candidates:
        viewer_id = state.viewer_id
        assert viewer_id is not None
        candidates = _Candidates()
        home = self._store.home(viewer_id)
        candidates.add(
            await self._timeline_ids(
                home, self._feed.candidate_limit, self._home_loader(state), candidates
            ),
            home.key,
        )
        celebrities = sorted(await self.followed_celebrities(state.context.followee_ids))
        timelines = [self._store.author(celebrity) for celebrity in celebrities]
        reads = await self._store.read_many(timelines, self._feed.celebrity_candidates)
        for celebrity, timeline, read in zip(celebrities, timelines, reads, strict=True):
            ids = await self._timeline_ids(
                timeline,
                self._feed.celebrity_candidates,
                self._author_loader(celebrity),
                candidates,
                read=read,
            )
            candidates.add(ids, timeline.key)
        if len(candidates) < self._feed.explore_fill_min:
            explore = self._store.explore()
            newest = await self._timeline_ids(
                explore, self._feed.candidate_limit, self._explore_loader(), candidates
            )
            for post_id in newest:
                if len(candidates) >= self._feed.explore_fill_min:
                    break
                candidates.add([post_id], explore.key)
        return candidates

    async def _explore_candidates(self) -> _Candidates:
        candidates = _Candidates()
        explore = self._store.explore()
        candidates.add(
            await self._timeline_ids(
                explore, self._feed.candidate_limit, self._explore_loader(), candidates
            ),
            explore.key,
        )
        return candidates

    # --- Metadata and ranking -------------------------------------------------------------

    async def _metas(
        self, post_ids: Sequence[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, PostMeta], dict[uuid.UUID, DeadPost]]:
        """``(live, dead)``: live metadata, and the dead ids (:class:`DeadPost`).

        Dead: a tombstone, ``eligible = 0`` or an effective visibility private.
        Missing hashes are built from PostgreSQL: publishable posts are written
        back (create-only), permanently gone ones are tombstoned, transient
        ones are dead for this ranking and nothing is written. Live metadata
        read within ``ranking_meta_cache_seconds`` comes from
        :data:`ranking_metas` (rankings only; pages are always checked).
        """
        ttl = self._feed.ranking_meta_cache_seconds
        cached, uncached = ranking_metas.get_many(post_ids, ttl_seconds=ttl)
        stored: dict[uuid.UUID, StoredPost | DeadPost] = {
            **cached,
            **await self._store.load(uncached),
        }
        if ttl > 0:
            ranking_metas.put_many(
                (post_id, item)
                for post_id in uncached
                if isinstance(item := stored.get(post_id), PostMeta) and item.is_live
            )
        missing = [post_id for post_id in post_ids if post_id not in stored]
        if missing:
            # One rebuild at a time per process, each reading Redis again first: a
            # cold start's concurrent rankings of the same posts build them once.
            await release_read_connection(self._session)
            async with loop_lock(POST_METAS_LOCK):
                stored.update(await self._store.load(missing))
                missing = [post_id for post_id in missing if post_id not in stored]
                if missing:
                    stored.update(await self._rebuild_metas(missing))
        live: dict[uuid.UUID, PostMeta] = {}
        dead: dict[uuid.UUID, DeadPost] = {}
        for post_id in post_ids:
            item = stored[post_id]
            if isinstance(item, DeadPost):
                dead[post_id] = item
            elif isinstance(item, PostTombstone):
                dead[post_id] = DeadPost(author_id=item.author_id, revision=None)
            elif not item.is_live:
                dead[post_id] = DeadPost(author_id=item.author_id, revision=item.revision)
            else:
                live[post_id] = item
        return live, dead

    async def _rebuild_metas(
        self, missing: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, StoredPost | DeadPost]:
        """Build missing hashes from PostgreSQL (:func:`post_state`): publishable
        posts are written back (create-only), permanently gone ones are
        tombstoned, transient ones are only reported dead."""
        posts = await social_service.get_posts(self._session, missing)
        built = await build_post_metas(self._session, posts.values())
        await self._store.fill_missing(
            meta for meta, state in built.values() if state is PostState.PUBLISHABLE
        )
        stored: dict[uuid.UUID, StoredPost | DeadPost] = {}
        for post_id in missing:
            entry = built.get(post_id)
            post = posts.get(post_id)
            if entry is not None and entry[1] is PostState.PUBLISHABLE:
                stored[post_id] = entry[0]
            elif entry is not None and post is not None and entry[1] is PostState.TRANSIENT:
                stored[post_id] = DeadPost(author_id=post.author_id, revision=post.revision)
            else:
                fields = tombstone_of(post) if post is not None else {}
                await self._store.tombstone(post_id, fields=fields)
                stored[post_id] = PostTombstone(
                    post_id=post_id, author_id=post.author_id if post is not None else None
                )
        return stored

    async def _ranking_authors(
        self, state: ViewerState, author_ids: set[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The authors among ``author_ids`` the viewer may see (:func:`allowed_authors`),
        for ranking: facts read within ``ranking_meta_cache_seconds`` come from
        :data:`ranking_authors`, the others from PostgreSQL (two lean queries)."""
        ttl = self._feed.ranking_meta_cache_seconds
        facts, missing = ranking_authors.get_many(author_ids, ttl_seconds=ttl)
        if missing:
            active = await auth_service.active_user_ids(self._session, missing)
            restricted = await settings_service.restricted_profile_ids(self._session, active)
            fresh = {author: (author in active, author in restricted) for author in missing}
            if ttl > 0:
                ranking_authors.put_many(fresh.items())
            facts.update(fresh)
        return allowed_authors(
            state,
            active={author for author, (is_active, _) in facts.items() if is_active},
            restricted={author for author, (_, is_restricted) in facts.items() if is_restricted},
        )

    @staticmethod
    def _visible_meta(meta: PostMeta, kind: FeedKind, state: ViewerState) -> bool:
        if meta.visibility is ContentVisibility.PUBLIC:
            return True
        if kind is FeedKind.EXPLORE or meta.visibility is not ContentVisibility.FOLLOWERS:
            return False
        return state.may_see_followers_only(meta.author_id)

    async def _snapshot(
        self, candidates: _Candidates, kind: FeedKind, state: ViewerState, *, reuse: bool = False
    ) -> str:
        """Rank the candidates and store the snapshot; returns its id.

        Candidates whose author the viewer may not see are left out (a lean
        author gate: pages check their own authors again, with their briefs).

        With ``reuse`` (an authenticated ranking made without ``near``), the
        viewer's ``feed:snapreuse`` pointer is written with it, unless a
        timeline's rows came from PostgreSQL instead of Redis.
        """
        post_ids = list(candidates.sources)
        live, dead = await self._metas(post_ids)
        for post_id, gone in dead.items():
            if gone.revision is None:
                await self._store.remove(post_id, candidates.sources[post_id])
            else:
                await self._store.drop(post_id, gone.revision, candidates.sources[post_id])
        stray = await self._stray_home_posts(candidates, kind, state, live)
        allowed = await self._ranking_authors(state, {meta.author_id for meta in live.values()})
        ranked = [
            meta
            for meta in live.values()
            if meta.post_id not in stray
            and meta.author_id in allowed
            and self._visible_meta(meta, kind, state)
        ]
        counters = await social_service.post_counters(
            self._session, [meta.post_id for meta in ranked]
        )
        scores = dict(
            zip(
                (meta.post_id for meta in ranked),
                self._scorer.score_many(
                    [_ranking_candidate(meta, counters.get(meta.post_id)) for meta in ranked],
                    state.context,
                ),
                strict=True,
            )
        )
        snapshot_id = self._store.new_snapshot_id()
        pointer = None
        if reuse and candidates.reusable and state.viewer_id is not None:
            pointer = SnapshotReuse(
                snapshot_id=snapshot_id,
                sources=tuple(sorted(candidates.states)),
                fingerprint=self._fingerprint(kind, state, candidates.states),
            )
        await self._store.write_snapshot(
            snapshot_id,
            viewer=state.label,
            kind=kind.value,
            ranking=rank_order(scores),
            reuse=pointer,
        )
        return snapshot_id

    async def _stray_home_posts(
        self,
        candidates: _Candidates,
        kind: FeedKind,
        state: ViewerState,
        live: Mapping[uuid.UUID, PostMeta],
    ) -> set[uuid.UUID]:
        """Home candidates read only from the viewer's home timeline whose author is
        neither the viewer nor an accepted followee (an unfollow or a block since
        the post was pushed): left out and removed from that timeline."""
        viewer_id = state.viewer_id
        if kind is not FeedKind.HOME or viewer_id is None:
            return set()
        home = self._store.home(viewer_id).key
        stray = {
            meta.post_id
            for meta in live.values()
            if candidates.sources.get(meta.post_id) == [home]
            and meta.author_id != viewer_id
            and meta.author_id not in state.context.followee_ids
        }
        for post_id in stray:
            await self._store.remove(post_id, [home])
        return stray

    async def _shared_explore_snapshot(self, near_r4: str | None, state: ViewerState) -> str:
        shared = await self._store.shared_explore_snapshot(near_r4)
        if shared is not None and _SNAPSHOT_ID.fullmatch(shared):
            meta = await self._store.snapshot_meta(shared)
            if meta == {"viewer": ANONYMOUS_VIEWER, "kind": FeedKind.EXPLORE.value}:
                return shared
        candidates = await self._explore_candidates()
        snapshot_id = await self._snapshot(candidates, FeedKind.EXPLORE, state)
        winner = await self._store.share_explore_snapshot(near_r4, snapshot_id)
        if winner != snapshot_id and _SNAPSHOT_ID.fullmatch(winner):
            meta = await self._store.snapshot_meta(winner)
            if meta == {"viewer": ANONYMOUS_VIEWER, "kind": FeedKind.EXPLORE.value}:
                return winner
        return snapshot_id

    # --- Pages ----------------------------------------------------------------------------

    def _drop_keys(
        self, kind: FeedKind, state: ViewerState, author_id: uuid.UUID | None
    ) -> list[str]:
        """Timelines a globally dead post is removed from when a page meets it."""
        keys = [self._store.explore().key]
        if author_id is not None:
            keys.append(self._store.author(author_id).key)
        if kind is FeedKind.HOME and state.viewer_id is not None:
            keys.append(self._store.home(state.viewer_id).key)
        return keys

    async def _check(
        self,
        post_ids: Sequence[uuid.UUID],
        need: int,
        kind: FeedKind,
        state: ViewerState,
        gate: AuthorGate | None,
    ) -> tuple[list[_Checked], int, AuthorGate]:
        """Check ``post_ids`` (in rank order) against PostgreSQL until ``need`` pass.

        Returns the passing items, how many ids were looked at and the
        author gate (extended to these authors).
        """
        tombstoned = await self._store.deleted_ids(post_ids)
        viewed = await self._viewed_posts(post_ids, state)
        posts = {post_id: item.post for post_id, item in viewed.items()}
        cards, species = await observations_service.observation_cards_with_species(
            self._session,
            {post.observation_id for post in posts.values() if post.observation_id is not None},
            species_briefs=display_species_briefs,
        )
        authors = {post.author_id for post in posts.values()}
        known = gate.briefs if gate is not None else {}
        unknown = authors - set(known)
        if gate is None or unknown:
            extra = await author_gate(self._session, state, unknown)
            gate = AuthorGate(
                briefs={**known, **extra.briefs},
                allowed=(gate.allowed if gate is not None else frozenset()) | extra.allowed,
            )
        passed: list[_Checked] = []
        looked = 0
        for post_id in post_ids:
            looked += 1
            post = posts.get(post_id)
            card = (
                cards.get(post.observation_id)
                if post is not None and post.observation_id is not None
                else None
            )
            if post_id in tombstoned:
                continue
            verdict = post_state(post, card)
            if verdict is PostState.PERMANENT or post is None:
                await self._store.tombstone(
                    post_id,
                    fields=tombstone_of(post) if post is not None else {},
                    remove_from=self._drop_keys(
                        kind, state, post.author_id if post is not None else None
                    ),
                )
                continue
            if verdict is PostState.TRANSIENT:
                # Held, removed or observation private: gone for everyone until a
                # newer revision publishes it again (a stale drop is refused).
                await self._store.drop(
                    post_id, post.revision, self._drop_keys(kind, state, post.author_id)
                )
                continue
            visibility = effective_visibility(post, card)
            if kind is FeedKind.EXPLORE and visibility is not ContentVisibility.PUBLIC:
                await self._store.drop(post_id, post.revision, [self._store.explore().key])
                continue
            if visibility is ContentVisibility.FOLLOWERS and not state.may_see_followers_only(
                post.author_id
            ):
                continue
            if post.author_id not in gate.allowed:
                continue
            item = viewed[post_id]
            passed.append(
                _Checked(
                    post=post,
                    card=card,
                    species=(
                        species.get(card.species_id)
                        if card is not None and card.species_id is not None
                        else None
                    ),
                    liked=item.liked,
                    bookmarked=item.bookmarked,
                )
            )
            if len(passed) >= need:
                break
        return passed, looked, gate

    async def _viewed_posts(
        self, post_ids: Sequence[uuid.UUID], state: ViewerState
    ) -> dict[uuid.UUID, social_service.ViewedPost]:
        """The posts from PostgreSQL with the viewer's like/bookmark state (one query)."""
        if state.viewer_id is not None:
            return await social_service.get_posts_for_viewer(
                self._session, post_ids, state.viewer_id
            )
        posts = await social_service.get_posts(self._session, post_ids)
        return {
            post_id: social_service.ViewedPost(post=post, liked=False, bookmarked=False)
            for post_id, post in posts.items()
        }

    async def _page(
        self,
        snapshot_id: str,
        *,
        offset: int,
        limit: int,
        kind: FeedKind,
        state: ViewerState,
        first: SnapshotSlice | None = None,
    ) -> FeedPage:
        """A page from ``offset``; ``first`` is the slice of ``page_slice(limit)``
        ids from ``offset`` when the caller already read it. The author gate is
        built from PostgreSQL by the first round and extended by later ones."""
        position = offset
        checked: list[_Checked] = []
        gate: AuthorGate | None = None
        if first is None:
            first = await self._store.snapshot_page(snapshot_id, position, page_slice(limit))
        total, post_ids = first.total, first.ids
        rounds = 0
        while len(checked) < limit and position < total and rounds < MAX_PAGE_ROUNDS:
            rounds += 1
            need = limit - len(checked)
            if rounds > 1:
                post_ids = await self._store.snapshot_range(snapshot_id, position, page_slice(need))
            if not post_ids:
                break
            passed, looked, gate = await self._check(post_ids, need, kind, state, gate)
            checked.extend(passed)
            position += looked
        next_cursor = self._cursor(kind, snapshot_id, position) if position < total else None
        briefs = gate.briefs if gate is not None else {}
        return FeedPage(items=await self._hydrate(checked, state, briefs), next_cursor=next_cursor)

    async def _hydrate(
        self,
        checked: Sequence[_Checked],
        state: ViewerState,
        briefs: Mapping[uuid.UUID, auth_service.UserBrief],
    ) -> list[FeedItemOut]:
        """Render the page (:func:`app.modules.social.service.present_posts`) with the
        facts the page check already read: only photo post media are read here."""
        if not checked:
            return []
        viewer = CoreViewer(
            user_id=state.viewer_id,
            followee_ids=state.context.followee_ids,
            blocked_ids=state.blocked,
        )
        cards = {item.card.observation_id: item.card for item in checked if item.card is not None}
        species = {
            item.card.species_id: item.species
            for item in checked
            if item.card is not None and item.card.species_id is not None and item.species
        }
        rendered = await social_service.present_posts(
            self._session,
            viewer,
            [item.post for item in checked],
            briefs=briefs,
            cards=cards,
            species=species,
            states={item.post.id: (item.liked, item.bookmarked) for item in checked},
            card_type=FeedItemOut,
        )
        return [item for item in rendered if isinstance(item, FeedItemOut)]


# --- Account erasure (contract 9.10, step E1) -------------------------------------------


async def erase_author_cache(
    session_factory: async_sessionmaker[AsyncSession],
    store: TimelineStore,
    author_id: uuid.UUID,
    *,
    batch_size: int,
) -> int:
    """Remove a deleted account's posts and keys from Redis; how many posts were tombstoned.

    Every post of the author still in PostgreSQL (deleted ones included) gets
    a complete minimal tombstone and leaves ``feed:explore``; then
    ``feed:author:{u}``, ``feed:home:{u}`` and ``feed:celeb:{u}`` are deleted.
    Followers' homes are cleaned lazily by the read path. Idempotent; runs
    before the author's posts are hard-deleted (step E3). Each batch of
    ``batch_size`` posts is read in a short session of its own.
    """
    if batch_size < 1:
        msg = "batch_size must be >= 1"
        raise ValueError(msg)
    explore = [store.explore().key]
    tombstoned = 0
    after: uuid.UUID | None = None
    while True:
        async with session_factory() as session:
            rows = await social_service.author_post_rows(
                session, author_id, after=after, limit=batch_size
            )
            await session.rollback()
        for post in rows:
            await store.tombstone(post.id, fields=tombstone_of(post), remove_from=explore)
        tombstoned += len(rows)
        if len(rows) < batch_size:
            break
        after = rows[-1].id
    await store.delete_keys(
        [
            store.author(author_id).key,
            store.home(author_id).key,
            store.celebrity_key(author_id),
        ]
    )
    return tombstoned
