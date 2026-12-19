"""Redis layout of the feed: post metadata, timelines, snapshots, flags and locks.

Every key lives under the configured key prefix (``redis.key_prefix``):

============================================ ======= ===============================================
``feed:post:{post_id}``                      HASH    ``author_id, kind, observation_id, created_ms,
                                                     visibility`` (EFFECTIVE: the stricter of the
                                                     post's and its observation's), ``species_id,
                                                     rarity, confidence, lat, lon, deleted,
                                                     eligible, rev`` (``posts.revision``); TTL
                                                     ``post_meta_ttl_seconds``
``feed:home:{user_id}``                      ZSET    post ids by ``created_ms``, at most
                                                     ``home_timeline_max``
``feed:author:{user_id}``                    ZSET    the author's recent live posts, at most
                                                     ``author_timeline_max``
``feed:explore``                             ZSET    public feed-eligible posts, at most
                                                     ``explore_max``
``feed:snap:{snapshot_id}``                  ZSET    ranked candidates, score = RANK POSITION
                                                     (0 = best), never the FeedScorer score;
                                                     TTL ``snapshot_ttl_seconds``
``feed:snapmeta:{snapshot_id}``              HASH    ``viewer`` (user id or ``anon``), ``kind``
                                                     (``home``/``explore``); same TTL
``feed:explore:shared:{near_r4 or none}``    STRING  id of the shared anonymous explore snapshot;
                                                     TTL ``explore_snapshot_ttl_seconds``
``feed:snapreuse:{user_id}:{kind}``          STRING  the viewer's reusable first-page ranking:
                                                     snapshot id, the timelines it was built
                                                     from and their fingerprint (never ``near``);
                                                     TTL ``snapshot_reuse_seconds`` +-20 %
                                                     (deterministic per viewer)
``feed:rebuild:{timeline}``                  STRING  rebuild lock (``SET NX PX 10000``)
``feed:celeb:{author_id}``                   STRING  ``1``/``0``: the author has at least
                                                     ``celebrity_follower_threshold`` accepted
                                                     followers; TTL 600 s
============================================ ======= ===============================================

The three timelines carry the TTL ``home_timeline_ttl_seconds``, refreshed
whenever they are read: a timeline nobody reads expires and is rebuilt from
PostgreSQL on its next read.

Privacy: the hash holds the PUBLIC representation of an observation's
location only (``lat``/``lon`` are the exact public point or the generalised
cell centre, absent when the location is hidden); never a raw coordinate,
an altitude, EXIF or an object key. A snapshot stores the ORDER of its
ranking only (positions 0, 1, 2, ...): the scores include the viewer's
``geo_proximity`` term, and since every other term can be recomputed from
Redis and PostgreSQL, raw scores stored next to the viewer's id would let
anyone reading Redis trilaterate the viewer's ``near`` cell.

Consistency rules (contract 15.7, revision guards of Phase 4 10.1):

* Every write of ``feed:post:{id}`` goes through one Lua script
  (:data:`_POST_SCRIPT`), guarded by the post's revision ``rev``
  (``posts.revision`` read with the facts that are written; a hash without
  ``rev`` counts as 0): ``live`` (replace the hash, add to timelines) and
  ``push`` (add to timelines) write only when the hash is no tombstone and
  its ``rev`` is not newer; ``drop`` removes the id from timelines only when
  the hash's ``rev`` is not newer; ``fill`` (read path) only creates a
  missing hash. A refused write answers :attr:`WriteResult.STALE` (Redis
  holds a newer state: the caller reads PostgreSQL again) or
  :attr:`WriteResult.TOMBSTONED`. Engagement counters are not in the hash
  (rankings read them from PostgreSQL), so a revision covers everything a
  hash holds.
* ``deleted=1`` is a sticky tombstone written ONLY for permanent states (the
  post or its observation is gone, deleted or no longer verified): once
  written, nothing writes the hash or adds the id to a timeline any more. A
  tombstone holds the minimal fields only (``author_id``, ``created_ms``,
  ``kind``, ``observation_id``, ``visibility``): never a location, species,
  rarity, confidence or eligibility. Every other reason a post is not shown
  (held, removed, its observation private, its author hidden, a block, a
  followers-only post for a non-follower) is transient: the hash is
  rewritten with ``live`` and the id is dropped from timelines.
* Timelines are written only if they EXIST (checked inside the script), so
  fan-out never creates a timeline: a missing one is rebuilt from
  PostgreSQL by :meth:`TimelineStore.ensure`, which first adds the
  rebuild marker ``"_"`` (the key then exists and concurrent fan-outs
  write into it), then adds the database rows (never ``DEL``/``RENAME`` over
  the key), removes ``"_"`` and caps. Readers ignore ``"_"`` and treat a
  timeline holding it as still being rebuilt.
* Capped timelines never grow past their cap: every add trims in the same
  script call.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import math
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

from redis.asyncio import Redis

from app.core import jsoncodec
from app.core.config import FeedSettings
from app.core.enums import ContentVisibility
from app.core.geo import PublicPoint
from app.core.redis import KeyPart, build_key
from app.core.singleflight import SingleFlight
from app.modules.feed.scorer import FeedCandidate
from app.modules.social.enums import PostKind

# Member that marks a timeline under (re)construction; readers ignore it.
REBUILD_MARKER: Final = "_"
REBUILD_LOCK_MS: Final = 10_000
# How long a reader that lost the rebuild lock waits for the winner.
REBUILD_WAIT_SECONDS: Final = 2.0
REBUILD_POLL_SECONDS: Final = 0.025
# Database rows added per script call while rebuilding a timeline.
REBUILD_CHUNK: Final = 500
CELEBRITY_FLAG_TTL_SECONDS: Final = 600
# ``feed:snapmeta`` viewer of anonymous explore snapshots.
ANONYMOUS_VIEWER: Final = "anon"
# ``feed:explore:shared`` key part when the anonymous request had no ``near``.
NO_NEAR: Final = "none"

_TRUE: Final = "1"
_FALSE: Final = "0"
# Every field a ``feed:post:{id}`` hash may hold (live hashes and tombstones), in the
# order the bulk read (:data:`_LOAD_SCRIPT`) returns their values. Fields written by
# earlier versions (Phase 3 counters) are never read.
_HASH_FIELDS: Final = (
    "author_id",
    "kind",
    "observation_id",
    "created_ms",
    "visibility",
    "species_id",
    "rarity",
    "confidence",
    "lat",
    "lon",
    "deleted",
    "eligible",
    "rev",
)
# The only fields a tombstone keeps (besides ``deleted``).
TOMBSTONE_FIELDS: Final = frozenset(
    {"author_id", "created_ms", "kind", "observation_id", "visibility"}
)
# ``feed:snapreuse`` lifetimes vary by up to this fraction per viewer (contract 17.2).
REUSE_TTL_JITTER: Final = 0.2
# Parsed ids kept per process: the same post, author and observation ids recur in
# every feed request, and parsing thousands of them per request is measurable.
_UUID_CACHE_SIZE: Final = 65_536
# Parsed post hashes kept per process (see :func:`stored_post`).
_PARSED_CACHE_SIZE: Final = 16_384

# The one script for every write of ``feed:post:{id}`` (see the module docstring).
#   KEYS[1]      the post hash; KEYS[2..] timelines
#   ARGV[1]      mode: 'live' (write path: replace the hash, add to the existing
#                timelines), 'fill' (read path: create the hash only if missing),
#                'push' (fan-out: add to the existing timelines only), 'drop' (remove
#                the id from the timelines), 'tombstone' (write deleted=1 with the
#                given minimal fields, remove the id from the timelines)
#   ARGV[2]      the post id (timeline member); ARGV[3] its created_ms (score)
#   ARGV[4]      hash TTL in seconds; ARGV[5] the incoming revision r
#   ARGV[6]      number n of field/value pairs; ARGV[7..6+2n] the pairs; then one cap
#                per timeline key ('live'/'push')
# Returns 1 when it wrote, 0 when it wrote nothing because the hash is a tombstone
# ('live'/'push') or exists ('fill'), 2 when the stored revision is newer than r.
_POST_SCRIPT = """
local mode = ARGV[1]
local member = ARGV[2]
local score = ARGV[3]
local ttl = tonumber(ARGV[4])
local rev = tonumber(ARGV[5])
local npairs = tonumber(ARGV[6])
local pairs_ = {}
for i = 1, 2 * npairs do pairs_[i] = ARGV[6 + i] end
local caps = 6 + 2 * npairs
if mode == 'tombstone' then
    redis.call('DEL', KEYS[1])
    if npairs > 0 then redis.call('HSET', KEYS[1], unpack(pairs_)) end
    redis.call('HSET', KEYS[1], 'deleted', '1')
    redis.call('EXPIRE', KEYS[1], ttl)
    for k = 2, #KEYS do redis.call('ZREM', KEYS[k], member) end
    return 1
end
local exists = redis.call('EXISTS', KEYS[1]) == 1
if mode == 'fill' then
    if exists then return 0 end
    redis.call('HSET', KEYS[1], unpack(pairs_))
    redis.call('EXPIRE', KEYS[1], ttl)
    return 1
end
local stored = redis.call('HMGET', KEYS[1], 'deleted', 'rev')
local newer = exists and tonumber(stored[2] or '0') > rev
if mode == 'drop' then
    if newer then return 2 end
    for k = 2, #KEYS do redis.call('ZREM', KEYS[k], member) end
    return 1
end
if stored[1] == '1' then return 0 end
if newer then return 2 end
if mode == 'live' then
    redis.call('DEL', KEYS[1])
    redis.call('HSET', KEYS[1], unpack(pairs_))
    redis.call('EXPIRE', KEYS[1], ttl)
end
for k = 2, #KEYS do
    if redis.call('EXISTS', KEYS[k]) == 1 then
        redis.call('ZADD', KEYS[k], score, member)
        redis.call('ZREMRANGEBYRANK', KEYS[k], 0, -(tonumber(ARGV[caps + k - 1]) + 1))
    end
end
return 1
"""

# Add posts to an EXISTING timeline (a new follow's backfill), skipping tombstoned
# posts: KEYS[1] timeline, KEYS[2..] the post hash of each entry; ARGV[1] cap, then
# score, member pairs. Returns how many entries were added (0 when the timeline is
# missing: its next read rebuilds it from PostgreSQL with these posts anyway).
_BACKFILL_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
local added = 0
for i = 2, #KEYS do
    if redis.call('HGET', KEYS[i], 'deleted') ~= '1' then
        redis.call('ZADD', KEYS[1], ARGV[2 * (i - 2) + 2], ARGV[2 * (i - 2) + 3])
        added = added + 1
    end
end
redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -(tonumber(ARGV[1]) + 1))
return added
"""

# Start a rebuild: KEYS[1] timeline; ARGV[1] rebuild marker, ARGV[2] TTL seconds.
# Returns 0 (and changes nothing) when the timeline exists and is complete.
_REBUILD_BEGIN_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 and not redis.call('ZSCORE', KEYS[1], ARGV[1]) then
    return 0
end
redis.call('ZADD', KEYS[1], 'NX', 0, ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""

# Add database rows to a timeline being rebuilt, skipping tombstoned posts:
# KEYS[1] timeline, KEYS[2..] the post hash of each row; ARGV score, member pairs.
_REBUILD_ADD_SCRIPT = """
local added = 0
for i = 2, #KEYS do
    if redis.call('HGET', KEYS[i], 'deleted') ~= '1' then
        redis.call('ZADD', KEYS[1], ARGV[2 * (i - 2) + 1], ARGV[2 * (i - 2) + 2])
        added = added + 1
    end
end
return added
"""

# Finish a rebuild: KEYS[1] timeline; ARGV[1] rebuild marker, ARGV[2] cap.
_REBUILD_END_SCRIPT = """
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -(tonumber(ARGV[2]) + 1))
return redis.call('ZCARD', KEYS[1])
"""

# Read many post hashes in one call: KEYS the post hashes, ARGV the field names.
# Returns one list of values per key (nil for an absent field; all nil for a missing
# hash). One command instead of one HGETALL per post keeps a feed read cheap: a
# ranking loads the metadata of hundreds of candidates.
_LOAD_SCRIPT = """
local result = {}
for i = 1, #KEYS do
    result[i] = redis.call('HMGET', KEYS[i], unpack(ARGV))
end
return result
"""

# Store a ranking: KEYS[1] snapshot meta, KEYS[2] snapshot ZSET, KEYS[3] the viewer's
# reuse pointer; ARGV[1] snapshot TTL, ARGV[2] viewer, ARGV[3] kind, ARGV[4] pointer
# value ('' for none), ARGV[5] pointer TTL, ARGV[6..] post ids best first (no
# duplicates): member ARGV[5 + i] gets score i - 1. One atomic call; the scores are
# made here, so a ranking travels as its ids only.
_SNAPSHOT_SCRIPT = """
redis.call('HSET', KEYS[1], 'viewer', ARGV[2], 'kind', ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[1])
if #ARGV > 5 then
    local batch = {}
    for i = 6, #ARGV do
        batch[#batch + 1] = i - 6
        batch[#batch + 1] = ARGV[i]
        if #batch >= 1000 then
            redis.call('ZADD', KEYS[2], unpack(batch))
            batch = {}
        end
    end
    if #batch > 0 then redis.call('ZADD', KEYS[2], unpack(batch)) end
    redis.call('EXPIRE', KEYS[2], ARGV[1])
end
if ARGV[4] ~= '' then redis.call('SET', KEYS[3], ARGV[4], 'EX', ARGV[5]) end
return 1
"""

# The ``deleted`` field of many post hashes in one call: KEYS the post hashes.
_DELETED_SCRIPT = """
local result = {}
for i = 1, #KEYS do
    result[i] = redis.call('HGET', KEYS[i], 'deleted')
end
return result
"""

# Release a lock only while it still holds our token.
_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def created_ms(moment: datetime) -> int:
    """Milliseconds since the epoch of an aware datetime (the timeline score)."""
    return math.floor(moment.timestamp() * 1000)


def from_created_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


@functools.lru_cache(maxsize=_UUID_CACHE_SIZE)
def parse_uuid(text: str) -> uuid.UUID:
    """``uuid.UUID(text)``, cached (UUIDs are immutable); :class:`ValueError` if malformed."""
    return uuid.UUID(text)


class WriteResult(StrEnum):
    """What a guarded write of :data:`_POST_SCRIPT` did."""

    WRITTEN = "written"
    # The hash is a tombstone ('live', 'push') or already exists ('fill').
    TOMBSTONED = "tombstoned"
    # Redis holds a newer revision of the post: read PostgreSQL again.
    STALE = "stale"


_RESULTS: Final[Mapping[int, WriteResult]] = {
    0: WriteResult.TOMBSTONED,
    1: WriteResult.WRITTEN,
    2: WriteResult.STALE,
}


@dataclass(frozen=True, slots=True)
class PostMeta:
    """The content of a live ``feed:post:{id}`` hash (public data only).

    ``visibility`` is the EFFECTIVE visibility (the stricter of the post's and
    its observation's); ``revision`` is ``posts.revision`` as read with these
    facts. Engagement counters are not part of it: rankings read them from
    PostgreSQL (:meth:`candidate`).
    """

    post_id: uuid.UUID
    author_id: uuid.UUID
    kind: PostKind
    observation_id: uuid.UUID | None
    created_ms: int
    visibility: ContentVisibility
    species_id: uuid.UUID | None
    rarity: float | None
    confidence: float | None
    latitude: float | None
    longitude: float | None
    deleted: bool
    eligible: bool
    revision: int = 0

    @property
    def created_at(self) -> datetime:
        return from_created_ms(self.created_ms)

    @property
    def location(self) -> PublicPoint | None:
        if self.latitude is None or self.longitude is None:
            return None
        return PublicPoint(latitude=self.latitude, longitude=self.longitude)

    @property
    def is_live(self) -> bool:
        """Not deleted, feed eligible and not private: rankable."""
        return (
            not self.deleted and self.eligible and self.visibility is not ContentVisibility.PRIVATE
        )

    def candidate(self, *, likes: int, comments: int, bookmarks: int) -> FeedCandidate:
        """What the scorer sees of this post, with its current engagement counters."""
        return FeedCandidate(
            post_id=self.post_id,
            author_id=self.author_id,
            kind=self.kind,
            created_at=self.created_at,
            species_rarity=self.rarity,
            verification_confidence=self.confidence,
            like_count=likes,
            comment_count=comments,
            bookmark_count=bookmarks,
            location=self.location,
        )

    def fields(self) -> dict[str, str]:
        """The hash fields (optional ones absent when ``None``)."""
        values: dict[str, str] = {
            "author_id": str(self.author_id),
            "kind": self.kind.value,
            "created_ms": str(self.created_ms),
            "visibility": self.visibility.value,
            "deleted": _TRUE if self.deleted else _FALSE,
            "eligible": _TRUE if self.eligible else _FALSE,
            "rev": str(self.revision),
        }
        optional: dict[str, object | None] = {
            "observation_id": self.observation_id,
            "species_id": self.species_id,
            "rarity": self.rarity,
            "confidence": self.confidence,
            "lat": self.latitude,
            "lon": self.longitude,
        }
        for name, value in optional.items():
            if value is not None:
                values[name] = repr(value) if isinstance(value, float) else str(value)
        return values

    @classmethod
    def parse(cls, post_id: uuid.UUID, raw: Mapping[str, str]) -> PostMeta:
        """The meta of a complete live hash; :class:`ValueError`/:class:`KeyError` if malformed.

        A hash without ``rev`` (written before revisions existed) has revision 0.
        """

        def optional_uuid(name: str) -> uuid.UUID | None:
            return parse_uuid(raw[name]) if name in raw else None

        def optional_float(name: str) -> float | None:
            if name not in raw:
                return None
            number = float(raw[name])
            if not math.isfinite(number):
                msg = f"{name} must be finite"
                raise ValueError(msg)
            return number

        return cls(
            post_id=post_id,
            author_id=parse_uuid(raw["author_id"]),
            kind=PostKind(raw["kind"]),
            observation_id=optional_uuid("observation_id"),
            created_ms=int(raw["created_ms"]),
            visibility=ContentVisibility(raw["visibility"]),
            species_id=optional_uuid("species_id"),
            rarity=optional_float("rarity"),
            confidence=optional_float("confidence"),
            latitude=optional_float("lat"),
            longitude=optional_float("lon"),
            deleted=raw["deleted"] == _TRUE,
            eligible=raw["eligible"] == _TRUE,
            revision=int(raw.get("rev", "0")),
        )


@dataclass(frozen=True, slots=True)
class PostTombstone:
    """A ``feed:post:{id}`` hash with ``deleted=1`` (``author_id`` if it was recorded)."""

    post_id: uuid.UUID
    author_id: uuid.UUID | None


StoredPost = PostMeta | PostTombstone


@functools.lru_cache(maxsize=_PARSED_CACHE_SIZE)
def stored_post(post_id: uuid.UUID, values: tuple[bytes | str | None, ...]) -> StoredPost | None:
    """What a post hash holds, from its values in :data:`_HASH_FIELDS` order: a
    tombstone, the live metadata, or ``None`` (missing or malformed hash).

    A pure function of its arguments with immutable results, so it is cached: a
    feed request reads the hashes of hundreds of candidates, mostly the same ones
    as the previous request, and any change of a hash changes ``values``.
    """
    fields = {
        name: _text(value)
        for name, value in zip(_HASH_FIELDS, values, strict=True)
        if value is not None
    }
    if not fields:
        return None
    if fields.get("deleted") == _TRUE:
        author = fields.get("author_id")
        try:
            author_id = parse_uuid(author) if author is not None else None
        except ValueError:
            author_id = None
        return PostTombstone(post_id=post_id, author_id=author_id)
    try:
        return PostMeta.parse(post_id, fields)
    except (KeyError, ValueError):
        return None


def tombstone_fields(
    *,
    author_id: uuid.UUID | None,
    created: int | None,
    visibility: ContentVisibility | None,
    kind: PostKind | None = None,
    observation_id: uuid.UUID | None = None,
) -> dict[str, str]:
    """The minimal fields written with ``deleted=1`` (those that are known;
    :data:`TOMBSTONE_FIELDS`)."""
    values: dict[str, object | None] = {
        "author_id": author_id,
        "created_ms": created,
        "visibility": visibility.value if visibility is not None else None,
        "kind": kind.value if kind is not None else None,
        "observation_id": observation_id,
    }
    return {name: str(value) for name, value in values.items() if value is not None}


@dataclass(frozen=True, slots=True)
class Timeline:
    """A timeline ZSET with its rebuild lock, cap and TTL."""

    key: str
    lock_key: str
    cap: int
    ttl_seconds: int


EntryLoader = Callable[[], Awaitable[list[tuple[uuid.UUID, int]]]]

# Rebuild attempts in progress in this process, by timeline key (TimelineStore.ensure).
_ensure_flights: SingleFlight[list[tuple[uuid.UUID, int]] | None] = SingleFlight()


TimelineEntries = Sequence[tuple[bytes | str, float]]


def _entry_text(entries: TimelineEntries) -> str:
    if not entries:
        return "|"
    member, score = entries[0]
    return f"{_text(member)}|{score!r}"


def timeline_state(size: int, newest: TimelineEntries, oldest: TimelineEntries = ()) -> str:
    """A timeline's state for snapshot reuse: its size, newest and oldest entries.

    A post added to a timeline changes its size, or (at its cap, where every add
    trims the oldest entry in the same script call) its newest entry or its
    oldest one; a removal changes its size. A missing timeline is
    :data:`MISSING_TIMELINE_STATE`. What the state cannot see is a removal and
    an add between two reads that leave the size and both ends as they were:
    a reused ranking then misses the added post until the reuse window ends.
    """
    return f"{size}|{_entry_text(newest)}|{_entry_text(oldest)}"


MISSING_TIMELINE_STATE: Final = timeline_state(0, ())
# State of a timeline whose rebuild marker is present (never equal to a ready state).
REBUILDING_TIMELINE_STATE: Final = "rebuilding"
# Commands :meth:`TimelineStore._queue_state` adds to a pipeline per timeline.
_STATE_COMMANDS: Final = 4


@dataclass(frozen=True, slots=True)
class SnapshotSlice:
    """The size of a ranking and some of its post ids (best first)."""

    total: int
    ids: list[uuid.UUID]


def _snapshot_ids(members: Sequence[bytes | str], count: int) -> list[uuid.UUID]:
    return [parse_uuid(_text(member)) for member in members] if count > 0 else []


@dataclass(frozen=True, slots=True)
class TimelineRead:
    """The newest post ids of a ready timeline and its :func:`timeline_state`,
    read in one round trip (the state before the ids)."""

    ids: list[uuid.UUID]
    state: str


@dataclass(frozen=True, slots=True)
class SnapshotReuse:
    """What lets a viewer's next first page reuse a ranking (``feed:snapreuse``).

    ``sources`` are the timelines the candidates were read from and
    ``fingerprint`` digests everything the ranking depends on (see
    :class:`~app.modules.feed.service.FeedReader`). It never holds ``near``:
    only rankings made without one are reused.
    """

    snapshot_id: str
    sources: tuple[str, ...]
    fingerprint: str

    def to_json(self) -> bytes:
        return jsoncodec.dumps(
            {"s": self.snapshot_id, "k": list(self.sources), "f": self.fingerprint}
        )

    @classmethod
    def from_json(cls, raw: bytes | str) -> SnapshotReuse | None:
        """The decoded value, or ``None`` for anything malformed."""
        try:
            data = jsoncodec.loads(raw)
            snapshot_id, sources, fingerprint = data["s"], data["k"], data["f"]
        except (jsoncodec.JSONDecodeError, KeyError, TypeError):
            return None
        if (
            not isinstance(snapshot_id, str)
            or not isinstance(fingerprint, str)
            or not isinstance(sources, list)
            or not all(isinstance(source, str) for source in sources)
        ):
            return None
        return cls(snapshot_id=snapshot_id, sources=tuple(sources), fingerprint=fingerprint)


def reuse_ttl_seconds(settings: FeedSettings, viewer: str) -> int:
    """The lifetime of a viewer's ``feed:snapreuse`` pointer (contract 17.2).

    ``snapshot_reuse_seconds`` varied by up to :data:`REUSE_TTL_JITTER` in
    either direction, derived deterministically from the viewer, so the
    pointers of users who started together do not all expire at once. At
    least 1 second and below ``snapshot_ttl_seconds`` (a reused ranking's
    pages still find their snapshot).
    """
    base = settings.snapshot_reuse_seconds
    digest = hashlib.blake2b(viewer.encode(), digest_size=8).digest()
    fraction = int.from_bytes(digest, "big") / float(1 << 64)
    jittered = round(base * (1 + REUSE_TTL_JITTER * (2 * fraction - 1)))
    return max(1, min(jittered, settings.snapshot_ttl_seconds - 1))


class TimelineStore:
    """The feed's Redis operations (see the module docstring)."""

    def __init__(self, redis: Redis, *, key_prefix: str, settings: FeedSettings) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._settings = settings
        self._post_script = redis.register_script(_POST_SCRIPT)
        self._load_script = redis.register_script(_LOAD_SCRIPT)
        self._begin_script = redis.register_script(_REBUILD_BEGIN_SCRIPT)
        self._add_script = redis.register_script(_REBUILD_ADD_SCRIPT)
        self._end_script = redis.register_script(_REBUILD_END_SCRIPT)
        self._release_script = redis.register_script(_RELEASE_SCRIPT)
        self._deleted_script = redis.register_script(_DELETED_SCRIPT)
        self._snapshot_script = redis.register_script(_SNAPSHOT_SCRIPT)
        self._backfill_script = redis.register_script(_BACKFILL_SCRIPT)
        # ``post_key`` runs for every candidate of every ranking: prefix built once.
        self._post_prefix = self.key("post")

    @property
    def redis(self) -> Redis:
        return self._redis

    # --- Keys ---------------------------------------------------------------------------

    def key(self, *parts: KeyPart) -> str:
        return build_key(self._prefix, "feed", *parts)

    def post_key(self, post_id: uuid.UUID) -> str:
        return f"{self._post_prefix}:{post_id}"

    def _timeline(self, cap: int, *name: KeyPart) -> Timeline:
        return Timeline(
            key=self.key(*name),
            lock_key=self.key("rebuild", *name),
            cap=cap,
            ttl_seconds=self._settings.home_timeline_ttl_seconds,
        )

    def home(self, user_id: uuid.UUID) -> Timeline:
        return self._timeline(self._settings.home_timeline_max, "home", user_id)

    def author(self, user_id: uuid.UUID) -> Timeline:
        return self._timeline(self._settings.author_timeline_max, "author", user_id)

    def explore(self) -> Timeline:
        return self._timeline(self._settings.explore_max, "explore")

    def snapshot_key(self, snapshot_id: str) -> str:
        return self.key("snap", snapshot_id)

    def snapshot_meta_key(self, snapshot_id: str) -> str:
        return self.key("snapmeta", snapshot_id)

    def shared_explore_key(self, near_r4: str | None) -> str:
        return self.key("explore", "shared", near_r4 or NO_NEAR)

    def celebrity_key(self, author_id: uuid.UUID) -> str:
        return self.key("celeb", author_id)

    def snapshot_reuse_key(self, viewer: str, kind: str) -> str:
        return self.key("snapreuse", viewer, kind)

    # --- Post hashes (the one script) ---------------------------------------------------

    def _post_args(
        self,
        mode: str,
        post_id: uuid.UUID,
        score: int,
        fields: Mapping[str, str],
        caps: Sequence[int] = (),
        *,
        revision: int = 0,
    ) -> list[str | int]:
        flattened = [item for pair in fields.items() for item in pair]
        return [
            mode,
            str(post_id),
            score,
            self._settings.post_meta_ttl_seconds,
            revision,
            len(fields),
            *flattened,
            *caps,
        ]

    async def write_live(self, meta: PostMeta, timelines: Sequence[Timeline]) -> WriteResult:
        """Write path: replace the hash and add the post to the EXISTING ``timelines``.

        Nothing is written for a tombstoned post (:attr:`WriteResult.TOMBSTONED`)
        or when the stored hash has a newer revision (:attr:`WriteResult.STALE`).
        """
        result = await self._post_script(
            keys=[self.post_key(meta.post_id), *(timeline.key for timeline in timelines)],
            args=self._post_args(
                "live",
                meta.post_id,
                meta.created_ms,
                meta.fields(),
                [timeline.cap for timeline in timelines],
                revision=meta.revision,
            ),
        )
        return _RESULTS[int(result)]

    async def push(
        self,
        post_id: uuid.UUID,
        score: int,
        timelines: Sequence[Timeline],
        *,
        revision: int = 0,
    ) -> WriteResult:
        """Fan-out: add the post to the EXISTING ``timelines`` (guarded like
        :meth:`write_live`)."""
        if not timelines:
            return WriteResult.WRITTEN
        result = await self._post_script(
            keys=[self.post_key(post_id), *(timeline.key for timeline in timelines)],
            args=self._post_args(
                "push",
                post_id,
                score,
                {},
                [timeline.cap for timeline in timelines],
                revision=revision,
            ),
        )
        return _RESULTS[int(result)]

    async def drop(self, post_id: uuid.UUID, revision: int, keys: Sequence[str]) -> WriteResult:
        """Remove the id from the timelines ``keys`` unless the stored hash has a
        newer revision than ``revision`` (then :attr:`WriteResult.STALE`). The
        hash is untouched: a transient state, not a tombstone."""
        if not keys:
            return WriteResult.WRITTEN
        result = await self._post_script(
            keys=[self.post_key(post_id), *keys],
            args=self._post_args("drop", post_id, 0, {}, revision=revision),
        )
        return _RESULTS[int(result)]

    async def fill_missing(self, metas: Iterable[PostMeta]) -> None:
        """Read-path write-back: create the hashes that do not exist (one round trip)."""
        pending = list(metas)
        if not pending:
            return
        async with self._redis.pipeline(transaction=False) as pipe:
            for meta in pending:
                await self._post_script(
                    keys=[self.post_key(meta.post_id)],
                    args=self._post_args(
                        "fill", meta.post_id, meta.created_ms, meta.fields(), revision=meta.revision
                    ),
                    client=pipe,
                )
            await pipe.execute()

    async def tombstone(
        self,
        post_id: uuid.UUID,
        *,
        fields: Mapping[str, str],
        remove_from: Sequence[str] = (),
    ) -> None:
        """Replace the hash by ``deleted=1`` with the minimal ``fields``
        (:data:`TOMBSTONE_FIELDS`; other names are ignored) and the hash TTL,
        whether or not it existed, and remove the id from the ``remove_from``
        timelines."""
        minimal = {name: value for name, value in fields.items() if name in TOMBSTONE_FIELDS}
        await self._post_script(
            keys=[self.post_key(post_id), *remove_from],
            args=self._post_args("tombstone", post_id, 0, minimal),
        )

    async def backfill(self, timeline: Timeline, entries: Sequence[tuple[uuid.UUID, int]]) -> int:
        """Add ``(post_id, created_ms)`` entries to the timeline if it EXISTS, skipping
        tombstoned posts, then cap it; how many were added."""
        if not entries:
            return 0
        added = await self._backfill_script(
            keys=[timeline.key, *(self.post_key(post_id) for post_id, _ in entries)],
            args=[
                timeline.cap,
                *(item for post_id, score in entries for item in (score, str(post_id))),
            ],
        )
        return int(added)

    async def delete_keys(self, keys: Sequence[str]) -> None:
        """Delete whole keys (timelines and flags of an erased account)."""
        if keys:
            await self._redis.delete(*keys)

    async def remove(self, post_id: uuid.UUID, keys: Sequence[str]) -> None:
        """Remove the id from the timelines ``keys`` (missing keys stay missing)."""
        if not keys:
            return
        async with self._redis.pipeline(transaction=False) as pipe:
            for key in keys:
                pipe.zrem(key, str(post_id))
            await pipe.execute()

    async def load(self, post_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, StoredPost]:
        """The stored hashes of ``post_ids`` (absent: missing or malformed)."""
        if not post_ids:
            return {}
        rows: list[list[Any]] = await self._load_script(
            keys=[self.post_key(post_id) for post_id in post_ids], args=list(_HASH_FIELDS)
        )
        stored: dict[uuid.UUID, StoredPost] = {}
        for post_id, values in zip(post_ids, rows, strict=True):
            item = stored_post(post_id, tuple(values))
            if item is not None:
                stored[post_id] = item
        return stored

    async def deleted_ids(self, post_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """The ids among ``post_ids`` whose hash is a tombstone (``deleted=1``)."""
        if not post_ids:
            return set()
        flags: list[Any] = await self._deleted_script(
            keys=[self.post_key(post_id) for post_id in post_ids]
        )
        return {
            post_id
            for post_id, flag in zip(post_ids, flags, strict=True)
            if flag is not None and _text(flag) == _TRUE
        }

    # --- Timelines ----------------------------------------------------------------------

    async def is_ready(self, timeline: Timeline) -> bool:
        """Whether the timeline exists and is not being rebuilt."""
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.exists(timeline.key)
            pipe.zscore(timeline.key, REBUILD_MARKER)
            exists, marker = await pipe.execute()
        return bool(exists) and marker is None

    @staticmethod
    def _queue_state(pipe: Any, key: str) -> None:
        """Queue the :data:`_STATE_COMMANDS` reads of a timeline's state."""
        pipe.zscore(key, REBUILD_MARKER)
        pipe.zcard(key)
        pipe.zrevrange(key, 0, 0, withscores=True)
        pipe.zrange(key, 0, 0, withscores=True)

    @staticmethod
    def _state_of(replies: Sequence[Any]) -> str | None:
        """The :func:`timeline_state` from the replies of :meth:`_queue_state`;
        ``None`` while the timeline is being rebuilt."""
        marker, size, newest, oldest = replies
        if marker is not None:
            return None
        return timeline_state(int(size), newest, oldest)

    async def read(self, timeline: Timeline, count: int) -> TimelineRead | None:
        """The newest ``count`` post ids and the :func:`timeline_state` of a READY
        timeline in one round trip; ``None`` when it is missing or being rebuilt.
        Refreshes the TTL.

        The state is read before the ids: a post added in between is in the ids
        but not in the state, so the next comparison of states sees a change (a
        reused ranking may miss nothing that was added after it was built).
        """
        return (await self.read_many([timeline], count))[0]

    async def read_many(
        self, timelines: Sequence[Timeline], count: int
    ) -> list[TimelineRead | None]:
        """:meth:`read` of every timeline, in one round trip (a viewer may follow
        many celebrities, each read from its author timeline)."""
        if not timelines:
            return []
        step = _STATE_COMMANDS + 2
        async with self._redis.pipeline(transaction=False) as pipe:
            for timeline in timelines:
                self._queue_state(pipe, timeline.key)
                pipe.zrevrange(timeline.key, 0, max(0, count - 1))
                pipe.expire(timeline.key, timeline.ttl_seconds)
            replies = await pipe.execute()
        reads: list[TimelineRead | None] = []
        for index in range(len(timelines)):
            start = step * index
            state = self._state_of(replies[start : start + _STATE_COMMANDS])
            if state is None or state == MISSING_TIMELINE_STATE:
                reads.append(None)
                continue
            ids: list[uuid.UUID] = []
            for member in replies[start + _STATE_COMMANDS] if count > 0 else ():
                try:
                    ids.append(parse_uuid(_text(member)))
                except ValueError:
                    continue
            reads.append(TimelineRead(ids=ids, state=state))
        return reads

    async def _acquire(self, lock_key: str) -> str | None:
        token = secrets.token_hex(16)
        acquired = await self._redis.set(lock_key, token, nx=True, px=REBUILD_LOCK_MS)
        return token if acquired else None

    async def _release(self, lock_key: str, token: str) -> None:
        await self._release_script(keys=[lock_key], args=[token])

    async def _rebuild(self, timeline: Timeline, loader: EntryLoader) -> None:
        began = await self._begin_script(
            keys=[timeline.key], args=[REBUILD_MARKER, timeline.ttl_seconds]
        )
        if not began:
            return
        entries = await loader()
        for start in range(0, len(entries), REBUILD_CHUNK):
            chunk = entries[start : start + REBUILD_CHUNK]
            await self._add_script(
                keys=[timeline.key, *(self.post_key(post_id) for post_id, _ in chunk)],
                args=[item for post_id, score in chunk for item in (score, str(post_id))],
            )
        await self._end_script(keys=[timeline.key], args=[REBUILD_MARKER, timeline.cap])

    async def ensure(
        self, timeline: Timeline, loader: EntryLoader
    ) -> list[tuple[uuid.UUID, int]] | None:
        """Make sure the timeline exists, rebuilding it from ``loader`` if needed.

        ``loader`` returns ``(post_id, created_ms)`` rows from PostgreSQL,
        newest first. Returns ``None`` when the timeline is ready in Redis.
        A caller that loses the rebuild lock waits up to
        :data:`REBUILD_WAIT_SECONDS` for the winner; if the timeline is still
        not ready it returns its own ``loader()`` rows without writing them.

        Within one process, concurrent callers for the same timeline share
        one attempt (:data:`_ensure_flights`): a cold timeline that every
        viewer reads (the explore timeline, a celebrity's author timeline)
        costs one rebuild and no lock polling per process, however many
        requests need it at once.
        """
        if await self.is_ready(timeline):
            return None
        return await _ensure_flights.run(
            timeline.key, lambda: self._ensure_missing(timeline, loader)
        )

    async def _ensure_missing(
        self, timeline: Timeline, loader: EntryLoader
    ) -> list[tuple[uuid.UUID, int]] | None:
        token = await self._acquire(timeline.lock_key)
        if token is not None:
            try:
                await self._rebuild(timeline, loader)
            finally:
                await self._release(timeline.lock_key, token)
            return None
        deadline = time.monotonic() + REBUILD_WAIT_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(REBUILD_POLL_SECONDS)
            if await self.is_ready(timeline):
                return None
        return await loader()

    # --- Snapshots ----------------------------------------------------------------------

    @staticmethod
    def new_snapshot_id() -> str:
        return uuid.uuid4().hex

    async def write_snapshot(
        self,
        snapshot_id: str,
        *,
        viewer: str,
        kind: str,
        ranking: Sequence[uuid.UUID],
        reuse: SnapshotReuse | None = None,
    ) -> None:
        """Store a ranking (post ids, best first) and its owner/kind, both for
        ``snapshot_ttl_seconds``; with ``reuse``, also the viewer's
        ``feed:snapreuse`` pointer to it for ``snapshot_reuse_seconds`` with the
        viewer's jitter (:func:`reuse_ttl_seconds`).

        Only the order is stored: member ``ranking[i]`` gets score ``i`` (see
        the module docstring). Duplicate ids keep their first position.
        """
        members = dict.fromkeys(str(post_id) for post_id in ranking)
        await self._snapshot_script(
            keys=[
                self.snapshot_meta_key(snapshot_id),
                self.snapshot_key(snapshot_id),
                self.snapshot_reuse_key(viewer, kind),
            ],
            args=[
                self._settings.snapshot_ttl_seconds,
                viewer,
                kind,
                reuse.to_json() if reuse is not None else b"",
                reuse_ttl_seconds(self._settings, viewer),
                *members,
            ],
        )

    async def reusable_snapshot(self, viewer: str, kind: str) -> SnapshotReuse | None:
        """The viewer's ``feed:snapreuse`` pointer of ``kind``, if any and well formed."""
        raw = await self._redis.get(self.snapshot_reuse_key(viewer, kind))
        return SnapshotReuse.from_json(raw) if raw is not None else None

    async def reuse_states(
        self, reuse: SnapshotReuse, *, page_size: int
    ) -> tuple[list[str], SnapshotSlice] | None:
        """The current states of the pointer's source timelines and the first
        ``page_size`` entries of its ranking, or ``None`` when the snapshot no
        longer exists (one round trip)."""
        snapshot = self.snapshot_key(reuse.snapshot_id)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.exists(self.snapshot_meta_key(reuse.snapshot_id))
            for key in reuse.sources:
                self._queue_state(pipe, key)
            pipe.zcard(snapshot)
            pipe.zrange(snapshot, 0, max(0, page_size - 1))
            replies = await pipe.execute()
        if not replies[0]:
            return None
        states: list[str] = []
        for index in range(len(reuse.sources)):
            start = 1 + _STATE_COMMANDS * index
            state = self._state_of(replies[start : start + _STATE_COMMANDS])
            states.append(REBUILDING_TIMELINE_STATE if state is None else state)
        size, members = replies[-2:]
        return states, SnapshotSlice(total=int(size), ids=_snapshot_ids(members, page_size))

    async def snapshot_meta(self, snapshot_id: str) -> dict[str, str] | None:
        raw = await self._redis.hgetall(self.snapshot_meta_key(snapshot_id))
        if not raw:
            return None
        return {_text(name): _text(value) for name, value in raw.items()}

    async def snapshot_range(self, snapshot_id: str, start: int, count: int) -> list[uuid.UUID]:
        """``count`` post ids from rank ``start`` (best first)."""
        if count < 1:
            return []
        members: list[Any] = list(
            await self._redis.zrange(self.snapshot_key(snapshot_id), start, start + count - 1)
        )
        return [parse_uuid(_text(member)) for member in members]

    async def snapshot_page(self, snapshot_id: str, start: int, count: int) -> SnapshotSlice:
        """The ranking's size and ``count`` post ids from rank ``start`` (one round trip)."""
        key = self.snapshot_key(snapshot_id)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.zcard(key)
            pipe.zrange(key, start, start + max(0, count - 1))
            size, members = await pipe.execute()
        return SnapshotSlice(total=int(size), ids=_snapshot_ids(members, count))

    async def snapshot_page_with_meta(
        self, snapshot_id: str, start: int, count: int
    ) -> tuple[dict[str, str] | None, SnapshotSlice]:
        """:meth:`snapshot_meta` and :meth:`snapshot_page` in one round trip (a cursor
        page checks the snapshot's owner and reads its slice together)."""
        key = self.snapshot_key(snapshot_id)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.hgetall(self.snapshot_meta_key(snapshot_id))
            pipe.zcard(key)
            pipe.zrange(key, start, start + max(0, count - 1))
            raw, size, members = await pipe.execute()
        meta = {_text(name): _text(value) for name, value in raw.items()} if raw else None
        return meta, SnapshotSlice(total=int(size), ids=_snapshot_ids(members, count))

    async def snapshot_ranking(self, snapshot_id: str) -> list[uuid.UUID]:
        """The whole ranking, best first (tests and diagnostics)."""
        members: list[Any] = list(await self._redis.zrange(self.snapshot_key(snapshot_id), 0, -1))
        return [uuid.UUID(_text(member)) for member in members]

    async def shared_explore_snapshot(self, near_r4: str | None) -> str | None:
        value = await self._redis.get(self.shared_explore_key(near_r4))
        return _text(value) if value is not None else None

    async def share_explore_snapshot(self, near_r4: str | None, snapshot_id: str) -> str:
        """Publish ``snapshot_id`` as the shared anonymous ranking unless another
        request did first; returns the id that is shared."""
        key = self.shared_explore_key(near_r4)
        ttl = self._settings.explore_snapshot_ttl_seconds
        if await self._redis.set(key, snapshot_id, nx=True, ex=ttl):
            return snapshot_id
        winner = await self._redis.get(key)
        return _text(winner) if winner is not None else snapshot_id

    # --- Celebrity flags ----------------------------------------------------------------

    async def celebrity_flags(self, author_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, bool]:
        """The cached flags of ``author_ids`` (authors without a cached flag are absent)."""
        if not author_ids:
            return {}
        values = await self._redis.mget([self.celebrity_key(author) for author in author_ids])
        flags: dict[uuid.UUID, bool] = {}
        for author, value in zip(author_ids, values, strict=True):
            if value is None:
                continue
            text = _text(value)
            if text in (_TRUE, _FALSE):
                flags[author] = text == _TRUE
        return flags

    async def set_celebrity_flags(self, flags: Mapping[uuid.UUID, bool]) -> None:
        if not flags:
            return
        async with self._redis.pipeline(transaction=False) as pipe:
            for author, flag in flags.items():
                pipe.set(
                    self.celebrity_key(author),
                    _TRUE if flag else _FALSE,
                    ex=CELEBRITY_FLAG_TTL_SECONDS,
                )
            await pipe.execute()
