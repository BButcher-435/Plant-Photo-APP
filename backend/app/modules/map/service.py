"""Map use cases: the heatmap ledger, heatmap and point queries, "discoverable here"
and recent nearby observations.

The map never reads a raw location. Everything comes from the observations
service (public points and the stored, already generalised H3 cell, through
:class:`~app.modules.observations.service.ProjectionFacts` and
:class:`~app.modules.observations.service.MapPointRow`), from the species
service and from the module's own tables. Every rule about sensitive
species lives in :class:`~app.modules.map.privacy.SensitiveLocationGuard`.

Heatmap ledger (write side)
---------------------------
``heatmap_contributions`` holds one row per observation that feeds the
heatmap: verified, not deleted, content ``public``, location not hidden
(the stored cell is known) and species known (:func:`contribution_for`).
Followers-only and private observations never feed the heatmap or
"discoverable here". A contribution stores the ancestors of the stored cell
at resolutions 4, 5 and 6 (a stored cell coarser than a resolution leaves
that column NULL), the UTC month of ``observed_at`` and the sensitivity
snapshot.

A ``heatmap_cells`` row is a pure function of the contributions of its
*group* ``(species_id, month, cell_r4)``: every row at a heatmap resolution
descends from exactly one resolution-4 cell. :func:`recompute_group`
recomputes all rows of a group (``count(*)``, ``max(observed_at)``,
``bool_or(is_sensitive)`` and the species' category per cell at every
configured resolution; rows without contributions are deleted) under
``pg_advisory_xact_lock`` keyed by the group (:func:`group_lock_key`), so
concurrent consumers and the rebuild never lose an update: a recompute
starts after the lock is granted and therefore sees every contribution
committed by the previous holder. Counts are exact and independent of the
order in which verifications and deletions arrive.

:func:`rebuild_heatmap` (CLI ``heatmap-rebuild``) recomputes every group,
one group per short transaction under the same lock.

Read side and caching
---------------------
* Heatmap: the cell set of the viewport is *estimated* first
  (:func:`estimate_cell_count`, no H3 call) and the resolution stepped
  coarser while the estimate exceeds ``1.2 * map.max_cells_per_query``;
  still too many at the coarsest served resolution is 422
  ``bbox_too_large``. Only then are the cells enumerated (in a worker
  thread) and the exact count re-checked. Counts are cached per *tile*
  (the ancestor two resolutions up): ``{cell: count}`` per
  ``(resolution, tile, category, species, month)``; missing tiles are
  loaded in one query.
* Points and clusters: the viewport is snapped outward to slippy-map tiles
  at the zoom (coarser when more than :data:`MAX_POINT_TILES` would be
  needed); the public point rows of each tile are cached and filtered to the
  viewport in memory. Each process also keeps the DECODED rows of the cached
  tiles it read (:class:`DecodedTiles`, keyed by the cached bytes themselves,
  bounded by a total row budget), so a tile's JSON is parsed once per cache
  fill instead of on every request; the cluster cells of a tile's rows are
  computed once per resolution the same way.
* Recent nearby: cached per ``(near cell, limit)``; the cache key holds a
  keyed digest of the cell, never the cell itself (:func:`recent_cache_key`).

Caches are bounded by their TTL only (no version keys). User objects,
blocks, the guard and media URLs are applied per request after the cache.
Cached points and recent cards carry an observation's id, its public point
and (through hydration) its owner and photo, so before they are returned
they are checked against PostgreSQL again (:func:`still_public`): an
observation deleted, revoked or no longer public since the cache entry was
written is dropped at once, never served for the rest of the TTL. Point
clusters are counted from re-checked rows as well. Photos are served only
through public-bucket URLs (:func:`public_photos`), never presigned: the map
is public, and a photo that went back to the private bucket (deletion,
revocation, or a verification whose publication is still pending) has no
URL here.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, TypeVar
from zoneinfo import ZoneInfo

import anyio
import h3
import sqlalchemy as sa
import structlog
from redis.asyncio import Redis
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from app.core import jsoncodec
from app.core.config import MapSettings, SecuritySettings
from app.core.enums import ContentVisibility, LocationVisibility
from app.core.errors import ValidationError
from app.core.geo import DISCOVERABLE_H3_RESOLUTION, HEATMAP_H3_RESOLUTIONS, BBox, PublicPoint
from app.core.redis import JsonCache
from app.core.storage import Bucket, KeySpace, object_storage
from app.modules.auth import service as auth_service
from app.modules.map.models import HeatmapCell, HeatmapContribution
from app.modules.map.privacy import SensitiveLocationGuard
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.observations.geo import cell_resolution, parent_cell
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

logger = structlog.get_logger(__name__)

# --- Constants and errors -------------------------------------------------------------------

# Mean Earth radius used by H3 (km); the viewport area estimate uses the same sphere.
EARTH_RADIUS_KM: Final = 6371.007180918475
# The estimate may exceed the cell limit by this factor before stepping coarser
# (the exact count is re-checked after enumeration).
ESTIMATE_SLACK: Final = 1.2
# Heatmap tiles are the ancestors this many resolutions above the served one.
HEATMAP_TILE_LEVELS: Final = 2
# Upper bound of slippy-map tiles cached for one points request.
MAX_POINT_TILES: Final = 16
# Re-check rounds of cached rows against PostgreSQL per request (each one query);
# rows dropped in a round are replaced from the next candidates.
MAX_RECHECK_ROUNDS: Final = 4
# "Discoverable here" defaults to the current month in Turkey.
DISCOVERABLE_TIMEZONE: Final = ZoneInfo("Europe/Istanbul")
MONTHS_PER_YEAR: Final = 12
DEFAULT_REBUILD_BATCH_SIZE: Final = 500
# Cache namespaces (keys ``<prefix>:cache:<namespace>:...``).
# Decoded point rows kept per process (:class:`DecodedTiles`): ~0.5 kB per row.
DECODED_TILE_ROW_BUDGET: Final = 50_000
HEATMAP_CACHE_NAMESPACE: Final = "map-heatmap"
POINTS_CACHE_NAMESPACE: Final = "map-points"
RECENT_CACHE_NAMESPACE: Final = "map-recent"
# Context of the key that pseudonymises ``near`` in the recent cache key.
RECENT_CACHE_KEY_CONTEXT: Final = b"circuif/map-recent-cache/v1"
_RECENT_DIGEST_HEX_CHARS: Final = 32
_ANY_FILTER: Final = "*"

# H3 index bit layout (see app.core.orm.h3_cell_at_resolution_sql): the
# resolution field and the digits below resolution 4 (resolutions 5..15).
_H3_RESOLUTION_OFFSET: Final = 52
_H3_RESOLUTION_MASK: Final = 0b1111 << _H3_RESOLUTION_OFFSET
_H3_DIGIT_BITS: Final = 3
_H3_LOW_DIGITS_BELOW_R4: Final = (1 << (_H3_DIGIT_BITS * (15 - 4))) - 1
_CONTRIBUTION_ROOT_RESOLUTION: Final = 4


class BBoxTooLargeError(ValidationError):
    default_code = "bbox_too_large"
    default_detail = (
        "The viewport holds too many heatmap cells even at the coarsest resolution; zoom in."
    )


class ZoomOrResolutionRequiredError(ValidationError):
    default_code = "zoom_or_resolution_required"
    default_detail = "Either zoom or resolution is required."


# --- Contribution ledger (write side) -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ContributionGroup:
    """The unit of recomputation and locking: one species, month and resolution-4 cell."""

    species_id: uuid.UUID
    month: int
    cell_r4: int


@dataclass(frozen=True, slots=True)
class Contribution:
    """One observation's heatmap contribution (a ``heatmap_contributions`` row)."""

    observation_id: uuid.UUID
    species_id: uuid.UUID
    category_code: str
    month: int
    cell_r4: int
    cell_r5: int | None
    cell_r6: int | None
    is_sensitive: bool
    observed_at: datetime

    @property
    def group(self) -> ContributionGroup:
        return ContributionGroup(self.species_id, self.month, self.cell_r4)


@dataclass(frozen=True, slots=True)
class RecomputeCounts:
    """``heatmap_cells`` rows written (inserted or updated) and deleted by one recompute."""

    written: int = 0
    deleted: int = 0


def contribution_cells(cell: int) -> dict[int, int | None]:
    """The ancestors of a stored cell at every candidate heatmap resolution.

    A resolution finer than the stored cell gets ``None`` (the cell does not
    determine it); never a cell finer than the stored one.
    """
    stored = cell_resolution(cell)
    return {
        resolution: parent_cell(cell, resolution) if stored >= resolution else None
        for resolution in HEATMAP_H3_RESOLUTIONS
    }


def utc_month(moment: datetime) -> int:
    """The UTC calendar month (1..12) of an aware timestamp."""
    return moment.astimezone(UTC).month


def contribution_for(facts: observations_service.ProjectionFacts) -> Contribution | None:
    """The contribution of an observation, or ``None`` when it must not feed the heatmap.

    Requires: verified, not deleted, content visibility ``public``, a known
    stored cell (``None`` for hidden locations) at resolution 4 or finer, and
    a known species with its category.
    """
    if facts.status is not ObservationStatus.VERIFIED or facts.is_deleted:
        return None
    if facts.visibility is not ContentVisibility.PUBLIC:
        return None
    if facts.location_visibility is LocationVisibility.HIDDEN or facts.cell is None:
        return None
    if facts.species_id is None or facts.category_code is None:
        return None
    cells = contribution_cells(facts.cell)
    cell_r4 = cells[_CONTRIBUTION_ROOT_RESOLUTION]
    if cell_r4 is None:
        return None
    return Contribution(
        observation_id=facts.observation_id,
        species_id=facts.species_id,
        category_code=facts.category_code,
        month=utc_month(facts.observed_at),
        cell_r4=cell_r4,
        cell_r5=cells[5],
        cell_r6=cells[6],
        is_sensitive=facts.is_location_sensitive,
        observed_at=facts.observed_at,
    )


def group_lock_key(group: ContributionGroup) -> int:
    """The signed 64-bit advisory lock key of a group (the same in every process)."""
    text = f"heatmap:{group.species_id}:{group.month}:{group.cell_r4}".encode()
    return int.from_bytes(hashlib.blake2b(text, digest_size=8).digest(), "big", signed=True)


async def lock_group(session: AsyncSession, group: ContributionGroup) -> None:
    """Take the group's advisory lock until the current transaction ends (re-entrant)."""
    key = sa.bindparam(None, group_lock_key(group), type_=sa.BigInteger())
    await session.execute(sa.select(sa.func.pg_advisory_xact_lock(key)))


def _cell_column(resolution: int) -> InstrumentedAttribute[Any]:
    columns: dict[int, InstrumentedAttribute[Any]] = {
        4: HeatmapContribution.cell_r4,
        5: HeatmapContribution.cell_r5,
        6: HeatmapContribution.cell_r6,
    }
    try:
        return columns[resolution]
    except KeyError:
        msg = f"no contribution column for resolution {resolution}"
        raise ValueError(msg) from None


def _bigint_array(values: Iterable[int]) -> sa.BindParameter[Any]:
    return sa.bindparam(None, list(values), type_=ARRAY(sa.BigInteger()))


def group_cells(group: ContributionGroup, resolution: int) -> list[int]:
    """Every cell at ``resolution`` that belongs to the group (descendants of ``cell_r4``)."""
    root = h3.int_to_str(group.cell_r4)
    return [int(h3.str_to_int(child)) for child in h3.cell_to_children(root, resolution)]


def _in_group(group: ContributionGroup) -> list[sa.ColumnElement[bool]]:
    return [
        HeatmapContribution.species_id == group.species_id,
        HeatmapContribution.month == group.month,
        HeatmapContribution.cell_r4 == group.cell_r4,
    ]


async def recompute_group(
    session: AsyncSession, group: ContributionGroup, *, resolutions: Sequence[int]
) -> RecomputeCounts:
    """Recompute every ``heatmap_cells`` row of ``group`` at ``resolutions`` from the ledger.

    Takes the group lock first (a no-op when the transaction holds it), so
    the reads below see every contribution committed before the lock was
    granted. Rows of the group without contributions are deleted.
    """
    await lock_group(session, group)
    written = deleted = 0
    for resolution in resolutions:
        column = _cell_column(resolution)
        rows = (
            await session.execute(
                sa.select(
                    column.label("cell"),
                    sa.func.count().label("observations"),
                    sa.func.max(HeatmapContribution.observed_at).label("last_observed_at"),
                    sa.func.bool_or(HeatmapContribution.is_sensitive).label("is_sensitive"),
                    sa.func.max(HeatmapContribution.category_code).label("category_code"),
                )
                .where(*_in_group(group), column.is_not(None))
                .group_by(column)
            )
        ).all()
        present = [int(row.cell) for row in rows]
        if rows:
            insert = pg_insert(HeatmapCell).values(
                [
                    {
                        "resolution": resolution,
                        "h3_index": int(row.cell),
                        "species_id": group.species_id,
                        "month": group.month,
                        "category_code": row.category_code,
                        "is_sensitive": bool(row.is_sensitive),
                        "observation_count": int(row.observations),
                        "last_observed_at": row.last_observed_at,
                    }
                    for row in rows
                ]
            )
            await session.execute(
                insert.on_conflict_do_update(
                    index_elements=[
                        HeatmapCell.resolution,
                        HeatmapCell.h3_index,
                        HeatmapCell.species_id,
                        HeatmapCell.month,
                    ],
                    set_={
                        "category_code": insert.excluded.category_code,
                        "is_sensitive": insert.excluded.is_sensitive,
                        "observation_count": insert.excluded.observation_count,
                        "last_observed_at": insert.excluded.last_observed_at,
                        "updated_at": sa.func.now(),
                    },
                )
            )
            written += len(rows)
        result = await session.execute(
            sa.delete(HeatmapCell).where(
                HeatmapCell.resolution == resolution,
                HeatmapCell.species_id == group.species_id,
                HeatmapCell.month == group.month,
                HeatmapCell.h3_index == sa.any_(_bigint_array(group_cells(group, resolution))),
                HeatmapCell.h3_index != sa.all_(_bigint_array(present)),
            )
        )
        deleted += _rowcount(result)
    return RecomputeCounts(written=written, deleted=deleted)


def _rowcount(result: Any) -> int:
    count = getattr(result, "rowcount", 0)
    return int(count) if isinstance(count, int) and count > 0 else 0


async def _stored_group(
    session: AsyncSession, observation_id: uuid.UUID
) -> ContributionGroup | None:
    row = (
        await session.execute(
            sa.select(
                HeatmapContribution.species_id,
                HeatmapContribution.month,
                HeatmapContribution.cell_r4,
            ).where(HeatmapContribution.observation_id == observation_id)
        )
    ).first()
    return ContributionGroup(row.species_id, row.month, row.cell_r4) if row is not None else None


async def add_contribution(
    session: AsyncSession, contribution: Contribution, *, resolutions: Sequence[int]
) -> bool:
    """Record ``contribution`` (``ON CONFLICT DO NOTHING``) and recompute its group.

    Returns whether a new ledger row was inserted. When the observation
    already has a contribution, that stored row's group is recomputed (the
    ledger is never rewritten here).
    """
    inserted = await session.scalar(
        pg_insert(HeatmapContribution)
        .values(
            observation_id=contribution.observation_id,
            species_id=contribution.species_id,
            category_code=contribution.category_code,
            month=contribution.month,
            cell_r4=contribution.cell_r4,
            cell_r5=contribution.cell_r5,
            cell_r6=contribution.cell_r6,
            is_sensitive=contribution.is_sensitive,
            observed_at=contribution.observed_at,
        )
        .on_conflict_do_nothing(index_elements=[HeatmapContribution.observation_id])
        .returning(HeatmapContribution.observation_id)
    )
    group = (
        contribution.group
        if inserted is not None
        else await _stored_group(session, contribution.observation_id)
    )
    if group is not None:
        await recompute_group(session, group, resolutions=resolutions)
    return inserted is not None


async def remove_contribution(
    session: AsyncSession, observation_id: uuid.UUID, *, resolutions: Sequence[int]
) -> bool:
    """Delete the observation's contribution (if any) and recompute its group.

    Returns whether a ledger row was deleted; a missing row is fine (the
    removal may arrive before, or instead of, the verification).
    """
    group = await _stored_group(session, observation_id)
    if group is None:
        return False
    await lock_group(session, group)
    removed = await session.scalar(
        sa.delete(HeatmapContribution)
        .where(HeatmapContribution.observation_id == observation_id)
        .returning(HeatmapContribution.observation_id)
    )
    await recompute_group(session, group, resolutions=resolutions)
    return removed is not None


async def resync_contribution(
    session: AsyncSession,
    observation_id: uuid.UUID,
    contribution: Contribution | None,
    *,
    resolutions: Sequence[int],
) -> bool:
    """Make the observation's ledger row equal ``contribution`` (``None``: no row).

    For ``observation.visibility_changed``: the advisory locks of the stored
    group (if any) and of the new group (if any) are taken in ascending key
    order, then the stored contribution is removed (its group recomputed) and
    ``contribution`` recorded (its group recomputed). The caller holds the
    observation ``FOR SHARE``. Returns whether the ledger changed.
    """
    stored = await _stored_group(session, observation_id)
    groups = {group for group in (stored, contribution.group if contribution else None) if group}
    for group in sorted(groups, key=group_lock_key):
        await lock_group(session, group)
    removed = await remove_contribution(session, observation_id, resolutions=resolutions)
    added = False
    if contribution is not None:
        added = await add_contribution(session, contribution, resolutions=resolutions)
    return removed or added


async def remove_contributions(
    session: AsyncSession, observation_ids: Sequence[uuid.UUID], *, resolutions: Sequence[int]
) -> int:
    """:func:`remove_contribution` for many observations (account erasure).

    The advisory locks of every stored group are taken first, in ascending
    key order (the order of :func:`resync_contribution`), so two
    transactions touching the same groups never wait for each other in
    opposite orders. Returns how many ledger rows were deleted.
    """
    if not observation_ids:
        return 0
    rows = (
        await session.execute(
            sa.select(
                HeatmapContribution.species_id,
                HeatmapContribution.month,
                HeatmapContribution.cell_r4,
            )
            .where(HeatmapContribution.observation_id.in_(list(observation_ids)))
            .distinct()
        )
    ).all()
    groups = {ContributionGroup(row.species_id, row.month, row.cell_r4) for row in rows}
    for group in sorted(groups, key=group_lock_key):
        await lock_group(session, group)
    removed = 0
    for observation_id in observation_ids:
        if await remove_contribution(session, observation_id, resolutions=resolutions):
            removed += 1
    return removed


# --- Rebuild (CLI heatmap-rebuild) ------------------------------------------------------------


@dataclass(slots=True)
class RebuildReport:
    """What :func:`rebuild_heatmap` did."""

    groups: int = 0
    rows_written: int = 0
    rows_deleted: int = 0
    stale_groups: int = 0
    stale_rows_deleted: int = 0
    unserved_rows_deleted: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "groups": self.groups,
            "rows_written": self.rows_written,
            "rows_deleted": self.rows_deleted,
            "stale_groups": self.stale_groups,
            "stale_rows_deleted": self.stale_rows_deleted,
            "unserved_rows_deleted": self.unserved_rows_deleted,
        }


def parent_r4_sql(column: Any) -> sa.ColumnElement[int]:
    """SQL of the resolution-4 ancestor of an H3 cell (int64) at resolution 4 or finer:
    the resolution field set to 4 and every digit below it set to 7."""
    cleared = column.op("&")(sa.literal(~_H3_RESOLUTION_MASK, sa.BigInteger()))
    with_resolution = cleared.op("|")(
        sa.literal(_CONTRIBUTION_ROOT_RESOLUTION << _H3_RESOLUTION_OFFSET, sa.BigInteger())
    )
    expression: sa.ColumnElement[int] = with_resolution.op("|")(
        sa.literal(_H3_LOW_DIGITS_BELOW_R4, sa.BigInteger())
    )
    return expression


def parent_r4(cell: int) -> int:
    """Python twin of :func:`parent_r4_sql` (for cells at resolution 4 or finer)."""
    return (
        (cell & ~_H3_RESOLUTION_MASK)
        | (_CONTRIBUTION_ROOT_RESOLUTION << _H3_RESOLUTION_OFFSET)
        | _H3_LOW_DIGITS_BELOW_R4
    )


async def _contribution_groups_after(
    session: AsyncSession, after: ContributionGroup | None, limit: int
) -> list[ContributionGroup]:
    key = sa.tuple_(
        HeatmapContribution.species_id, HeatmapContribution.month, HeatmapContribution.cell_r4
    )
    query = sa.select(
        HeatmapContribution.species_id, HeatmapContribution.month, HeatmapContribution.cell_r4
    ).distinct()
    if after is not None:
        query = query.where(key > sa.tuple_(after.species_id, after.month, after.cell_r4))
    rows = await session.execute(
        query.order_by(
            HeatmapContribution.species_id, HeatmapContribution.month, HeatmapContribution.cell_r4
        ).limit(limit)
    )
    return [ContributionGroup(row.species_id, row.month, row.cell_r4) for row in rows]


def _has_contribution_at(resolution: int) -> sa.Exists:
    """Whether a contribution backs the outer ``heatmap_cells`` row at ``resolution``."""
    return sa.exists().where(
        HeatmapContribution.species_id == HeatmapCell.species_id,
        HeatmapContribution.month == HeatmapCell.month,
        _cell_column(resolution) == HeatmapCell.h3_index,
    )


async def _stale_groups(
    session: AsyncSession, resolution: int, limit: int
) -> list[ContributionGroup]:
    """Groups holding ``heatmap_cells`` rows at ``resolution`` that no contribution backs."""
    parent = parent_r4_sql(HeatmapCell.h3_index).label("cell_r4")
    rows = await session.execute(
        sa.select(HeatmapCell.species_id, HeatmapCell.month, parent)
        .where(HeatmapCell.resolution == resolution, ~_has_contribution_at(resolution))
        .distinct()
        .limit(limit)
    )
    return [ContributionGroup(row.species_id, row.month, int(row.cell_r4)) for row in rows]


async def _delete_stale_rows(
    session: AsyncSession, group: ContributionGroup, resolution: int
) -> int:
    await lock_group(session, group)
    result = await session.execute(
        sa.delete(HeatmapCell).where(
            HeatmapCell.resolution == resolution,
            HeatmapCell.species_id == group.species_id,
            HeatmapCell.month == group.month,
            parent_r4_sql(HeatmapCell.h3_index) == group.cell_r4,
            ~_has_contribution_at(resolution),
        )
    )
    return _rowcount(result)


async def _delete_unserved_rows(
    session_factory: async_sessionmaker[AsyncSession], resolutions: Sequence[int], batch_size: int
) -> int:
    """Delete rows at resolutions no consumer maintains, in short batches."""
    deleted = 0
    key = sa.tuple_(
        HeatmapCell.resolution, HeatmapCell.h3_index, HeatmapCell.species_id, HeatmapCell.month
    )
    while True:
        async with session_factory() as session, session.begin():
            batch = (
                sa.select(
                    HeatmapCell.resolution,
                    HeatmapCell.h3_index,
                    HeatmapCell.species_id,
                    HeatmapCell.month,
                )
                .where(HeatmapCell.resolution.not_in(list(resolutions)))
                .limit(batch_size)
            )
            count = _rowcount(await session.execute(sa.delete(HeatmapCell).where(key.in_(batch))))
        deleted += count
        if count < batch_size:
            return deleted


async def rebuild_heatmap(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    resolutions: Sequence[int],
    batch_size: int = DEFAULT_REBUILD_BATCH_SIZE,
) -> RebuildReport:
    """Recompute every ``heatmap_cells`` row from ``heatmap_contributions`` (idempotent).

    1. Every group of the ledger (keyset batches of ``batch_size`` over its
       index), each recomputed at every configured resolution in its own
       short transaction under the group lock: rows are written from the
       contributions and rows of the group without contributions deleted.
    2. Rows that no contribution backs (in particular every row whose
       ``(species_id, month)`` has no contribution at all) are deleted group
       by group under the same lock, re-checked after the lock is granted, so
       a consumer adding a contribution concurrently is never undone.
    3. Rows at resolutions outside ``resolutions`` (left by an earlier
       configuration; no consumer maintains them) are deleted.

    Consumers may run concurrently: every write to a group holds its lock.
    """
    if batch_size < 1:
        msg = "batch_size must be >= 1"
        raise ValueError(msg)
    report = RebuildReport()
    after: ContributionGroup | None = None
    while True:
        async with session_factory() as session:
            groups = await _contribution_groups_after(session, after, batch_size)
        for group in groups:
            async with session_factory() as session, session.begin():
                counts = await recompute_group(session, group, resolutions=resolutions)
            report.groups += 1
            report.rows_written += counts.written
            report.rows_deleted += counts.deleted
        if len(groups) < batch_size:
            break
        after = groups[-1]
    for resolution in resolutions:
        while True:
            async with session_factory() as session:
                stale = await _stale_groups(session, resolution, batch_size)
            if not stale:
                break
            for group in stale:
                async with session_factory() as session, session.begin():
                    report.stale_rows_deleted += await _delete_stale_rows(
                        session, group, resolution
                    )
                report.stale_groups += 1
    report.unserved_rows_deleted = await _delete_unserved_rows(
        session_factory, resolutions, batch_size
    )
    return report


# --- Tile caches ------------------------------------------------------------------------------


class TileCache:
    """JSON values per key, read with one ``MGET`` and written with one pipeline.

    Keys are namespaced like :class:`~app.core.redis.JsonCache` entries
    (``<prefix>:cache:<namespace>:<key>``) and expire after their TTL.
    """

    def __init__(self, redis: Redis, *, key_prefix: str, namespace: str) -> None:
        self._redis = redis
        self._keys = JsonCache(redis, key_prefix=key_prefix, namespace=namespace)

    def key(self, key: str) -> str:
        return self._keys.key(key)

    async def get_many(self, keys: Sequence[str]) -> dict[str, Any]:
        """The cached values among ``keys`` (misses are absent)."""
        raws = await self.get_raw_many(keys)
        return {key: jsoncodec.loads(raw) for key, raw in raws.items()}

    async def get_raw_many(self, keys: Sequence[str]) -> dict[str, bytes]:
        """The cached JSON documents among ``keys``, undecoded (misses are absent)."""
        if not keys:
            return {}
        raws = await self._redis.mget([self.key(key) for key in keys])
        return {
            key: raw if isinstance(raw, bytes) else str(raw).encode()
            for key, raw in zip(keys, raws, strict=True)
            if raw is not None
        }

    async def set_many(self, values: Mapping[str, Any], *, ttl_seconds: float) -> None:
        if not values:
            return
        expiry_ms = max(1, math.ceil(ttl_seconds * 1000))
        async with self._redis.pipeline(transaction=False) as pipeline:
            for key, value in values.items():
                pipeline.set(self.key(key), jsoncodec.dumps(value), px=expiry_ms)
            await pipeline.execute()


def _filter_part(value: object | None) -> str:
    return _ANY_FILTER if value is None else str(value)


# --- Freshness and photos (applied after every cache read) ------------------------------------

_Item = TypeVar("_Item")


async def still_public(
    session: AsyncSession,
    items: Sequence[_Item],
    wanted: int,
    *,
    observation_id: Callable[[_Item], uuid.UUID],
) -> list[_Item]:
    """The first ``wanted`` of ``items`` (in order) whose observation is STILL verified,
    not deleted and content public in PostgreSQL.

    Cached map rows outlive a deletion, a duplicate revocation or a visibility
    change by up to their TTL; this drops them. One query per round
    (:func:`~app.modules.observations.service.public_observation_ids`); a
    round replaces what the previous one dropped from the next items, for at
    most :data:`MAX_RECHECK_ROUNDS` rounds.
    """
    kept: list[_Item] = []
    position = 0
    rounds = 0
    while len(kept) < wanted and position < len(items) and rounds < MAX_RECHECK_ROUNDS:
        rounds += 1
        batch = items[position : position + wanted - len(kept)]
        position += len(batch)
        live = await observations_service.public_observation_ids(
            session, [observation_id(item) for item in batch]
        )
        kept.extend(item for item in batch if observation_id(item) in live)
    return kept


@dataclass(frozen=True, slots=True)
class PublicPhoto:
    """Public (CDN) URLs of an observation photo's derivatives; never presigned."""

    thumb_url: str | None
    display_url: str | None


def _public_variant_url(
    variants: Mapping[str, media_service.VariantLocation], name: str
) -> str | None:
    location = variants.get(name)
    if (
        location is None
        or location.bucket is not Bucket.PUBLIC
        or not location.key.startswith(f"{KeySpace.DERIVED}/")
    ):
        return None
    return object_storage.public_url(location.key)


async def public_photos(
    session: AsyncSession, media_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PublicPhoto]:
    """Public URLs of the photos among ``media_ids`` whose derivatives are ALL in the
    public bucket; the others are absent (shown without a photo).

    The map serves public content to anonymous callers, so it never signs a
    private-bucket URL: a photo moved back to the private bucket (the
    observation was deleted or revoked) or not yet published (verified a
    moment ago) has no URL here. Callers pass only media of observations that
    passed :func:`still_public`.
    """
    variants_of = await media_service.get_media_variants(session, media_ids)
    photos: dict[uuid.UUID, PublicPhoto] = {}
    for media_id, variants in variants_of.items():
        if not variants or {location.bucket for location in variants.values()} != {Bucket.PUBLIC}:
            continue
        photos[media_id] = PublicPhoto(
            thumb_url=_public_variant_url(variants, media_service.THUMBNAIL_VARIANT),
            display_url=_public_variant_url(variants, media_service.DISPLAY_VARIANT),
        )
    return photos


# --- Heatmap ----------------------------------------------------------------------------------


# ``GET /map/heatmap?sensitivity=``: every cell, only the cells of location-sensitive
# species (``heatmap_cells.is_sensitive``), or only the others.
HeatmapSensitivity = Literal["all", "sensitive", "non_sensitive"]


@dataclass(frozen=True, slots=True)
class HeatmapQuery:
    """A heatmap request: ``resolution`` is the finest wanted (already guarded).

    ``sensitivity`` filters on ``heatmap_cells.is_sensitive``. It never changes
    the resolution: every served resolution is coarse enough for sensitive
    species (:class:`~app.modules.map.privacy.SensitiveLocationGuard`).
    """

    bbox: BBox
    resolution: int
    category_code: str | None = None
    species_id: uuid.UUID | None = None
    month: int | None = None
    sensitivity: HeatmapSensitivity = "all"


@dataclass(frozen=True, slots=True)
class HeatmapCellCount:
    """One heatmap cell: the H3 hex string, its count and its centre."""

    cell: str
    count: int
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class HeatmapResult:
    resolution: int
    cells: list[HeatmapCellCount]
    max_count: int


def bbox_area_km2(bbox: BBox) -> float:
    """Area of the viewport on the H3 sphere (km^2)."""
    width = math.radians(bbox.max_lon - bbox.min_lon)
    band = math.sin(math.radians(bbox.max_lat)) - math.sin(math.radians(bbox.min_lat))
    return EARTH_RADIUS_KM * EARTH_RADIUS_KM * width * band


def estimate_cell_count(bbox: BBox, resolution: int) -> float:
    """Approximate number of H3 cells at ``resolution`` covering the viewport (no enumeration)."""
    return bbox_area_km2(bbox) / float(h3.average_hexagon_area(resolution, unit="km^2"))


def enumerate_cells(bbox: BBox, resolution: int) -> list[str]:
    """The cells at ``resolution`` whose centre lies in the viewport, plus the cells
    under its corners and centre (so a viewport smaller than a cell is covered).

    CPU bound: call it through :func:`anyio.to_thread.run_sync` on the event loop.
    """
    polygon = h3.LatLngPoly(
        [
            (bbox.min_lat, bbox.min_lon),
            (bbox.min_lat, bbox.max_lon),
            (bbox.max_lat, bbox.max_lon),
            (bbox.max_lat, bbox.min_lon),
        ]
    )
    cells = set(h3.h3shape_to_cells(polygon, resolution))
    anchors = (
        (bbox.min_lat, bbox.min_lon),
        (bbox.min_lat, bbox.max_lon),
        (bbox.max_lat, bbox.max_lon),
        (bbox.max_lat, bbox.min_lon),
        ((bbox.min_lat + bbox.max_lat) / 2, (bbox.min_lon + bbox.max_lon) / 2),
    )
    cells.update(
        h3.latlng_to_cell(latitude, longitude, resolution) for latitude, longitude in anchors
    )
    return sorted(cells)


async def select_heatmap_cells(
    bbox: BBox, resolution: int, *, guard: SensitiveLocationGuard, max_cells: int
) -> tuple[int, list[str]]:
    """The resolution and cells to serve for the viewport (see the module docstring).

    ``resolution`` is a maximum; coarser served resolutions are tried while
    the estimate (then the exact count) exceeds the limit. Raises
    :class:`BBoxTooLargeError` without enumerating anything when even the
    coarsest resolution's estimate is too large.
    """
    guard.check_heatmap_resolution(resolution)
    for candidate in guard.coarser_or_equal(resolution):
        if estimate_cell_count(bbox, candidate) > ESTIMATE_SLACK * max_cells:
            continue
        cells = await anyio.to_thread.run_sync(enumerate_cells, bbox, candidate)
        if len(cells) <= max_cells:
            return candidate, cells
    raise BBoxTooLargeError


def _heatmap_tile_key(resolution: int, tile: str, query: HeatmapQuery) -> str:
    return ":".join(
        (
            f"r{resolution}",
            tile,
            _filter_part(query.category_code),
            _filter_part(query.species_id),
            _filter_part(query.month),
            query.sensitivity,
        )
    )


async def _heatmap_counts(
    session: AsyncSession, *, resolution: int, cells: Sequence[int], query: HeatmapQuery
) -> dict[int, int]:
    """``SUM(observation_count)`` per cell among ``cells`` at ``resolution`` (filters applied)."""
    if not cells:
        return {}
    statement = sa.select(HeatmapCell.h3_index, sa.func.sum(HeatmapCell.observation_count)).where(
        HeatmapCell.resolution == resolution,
        HeatmapCell.h3_index == sa.any_(_bigint_array(cells)),
    )
    if query.category_code is not None:
        statement = statement.where(HeatmapCell.category_code == query.category_code)
    if query.species_id is not None:
        statement = statement.where(HeatmapCell.species_id == query.species_id)
    if query.month is not None:
        statement = statement.where(HeatmapCell.month == query.month)
    if query.sensitivity == "sensitive":
        statement = statement.where(HeatmapCell.is_sensitive.is_(True))
    elif query.sensitivity == "non_sensitive":
        statement = statement.where(HeatmapCell.is_sensitive.is_(False))
    rows = await session.execute(statement.group_by(HeatmapCell.h3_index))
    return {int(cell): int(total) for cell, total in rows if total}


async def _load_heatmap_tiles(
    session: AsyncSession, tiles: Sequence[str], resolution: int, query: HeatmapQuery
) -> dict[str, dict[str, int]]:
    """``{tile: {cell: count}}`` for ``tiles`` with one query (cells without counts omitted)."""
    owner: dict[int, str] = {}
    for tile in tiles:
        for child in h3.cell_to_children(tile, resolution):
            owner[int(h3.str_to_int(child))] = tile
    counts = await _heatmap_counts(session, resolution=resolution, cells=list(owner), query=query)
    loaded: dict[str, dict[str, int]] = {tile: {} for tile in tiles}
    for cell, total in counts.items():
        loaded[owner[cell]][str(h3.int_to_str(cell))] = total
    return loaded


async def heatmap(
    session: AsyncSession,
    cache: TileCache,
    query: HeatmapQuery,
    *,
    guard: SensitiveLocationGuard,
    settings: MapSettings,
) -> HeatmapResult:
    """Observation counts per H3 cell in the viewport (cells, centres and counts only)."""
    resolution, cells = await select_heatmap_cells(
        query.bbox, query.resolution, guard=guard, max_cells=settings.max_cells_per_query
    )
    tile_resolution = max(resolution - HEATMAP_TILE_LEVELS, 0)
    by_tile: dict[str, list[str]] = {}
    for cell in cells:
        by_tile.setdefault(str(h3.cell_to_parent(cell, tile_resolution)), []).append(cell)
    keys = {tile: _heatmap_tile_key(resolution, tile, query) for tile in by_tile}
    cached = await cache.get_many(list(keys.values()))
    tile_counts: dict[str, Mapping[str, int]] = {}
    missing: list[str] = []
    for tile, key in keys.items():
        value = cached.get(key)
        if isinstance(value, dict):
            tile_counts[tile] = {str(cell): int(total) for cell, total in value.items()}
        else:
            missing.append(tile)
    if missing:
        loaded = await _load_heatmap_tiles(session, missing, resolution, query)
        await cache.set_many(
            {keys[tile]: loaded[tile] for tile in missing},
            ttl_seconds=settings.heatmap_cache_seconds,
        )
        tile_counts.update(loaded)
    result: list[HeatmapCellCount] = []
    for tile, tile_cells in by_tile.items():
        counts = tile_counts.get(tile, {})
        for cell in tile_cells:
            total = counts.get(cell, 0)
            if total > 0:
                latitude, longitude = h3.cell_to_latlng(cell)
                result.append(HeatmapCellCount(cell, total, float(latitude), float(longitude)))
    result.sort(key=lambda item: item.cell)
    return HeatmapResult(
        resolution=resolution,
        cells=result,
        max_count=max((item.count for item in result), default=0),
    )


# --- Points and clusters ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SlippyTile:
    """A web map tile (``z/x/y``, Web Mercator, y growing southwards)."""

    zoom: int
    x: int
    y: int

    def bbox(self) -> BBox:
        n = 1 << self.zoom
        return BBox(
            min_lon=self.x / n * 360.0 - 180.0,
            min_lat=_tile_latitude(self.y + 1, n),
            max_lon=(self.x + 1) / n * 360.0 - 180.0,
            max_lat=_tile_latitude(self.y, n),
        )


def _tile_latitude(y: int, n: int) -> float:
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))


def _tile_x(longitude: float, zoom: int) -> int:
    n = 1 << zoom
    return min(n - 1, max(0, math.floor((longitude + 180.0) / 360.0 * n)))


def _tile_y(latitude: float, zoom: int) -> int:
    n = 1 << zoom
    radians = math.radians(latitude)
    y = math.floor((1 - math.asinh(math.tan(radians)) / math.pi) / 2 * n)
    return min(n - 1, max(0, y))


def tiles_for_bbox(bbox: BBox, zoom: int, *, max_tiles: int = MAX_POINT_TILES) -> list[SlippyTile]:
    """The tiles at ``zoom`` covering the viewport, or at the finest coarser zoom
    needing at most ``max_tiles`` of them (zoom 0 is one tile)."""
    for tile_zoom in range(zoom, -1, -1):
        x_range = range(_tile_x(bbox.min_lon, tile_zoom), _tile_x(bbox.max_lon, tile_zoom) + 1)
        y_range = range(_tile_y(bbox.max_lat, tile_zoom), _tile_y(bbox.min_lat, tile_zoom) + 1)
        if len(x_range) * len(y_range) <= max_tiles or tile_zoom == 0:
            return [SlippyTile(tile_zoom, x, y) for x in x_range for y in y_range]
    msg = "zoom must not be negative"
    raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class PointsQuery:
    bbox: BBox
    zoom: int
    category_code: str | None = None
    species_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class MapPoint:
    """A shown observation: public point, species and photo (hydrated per request)."""

    row: observations_service.MapPointRow
    species: species_service.SpeciesBrief
    photo: PublicPhoto | None


@dataclass(frozen=True, slots=True)
class PointCluster:
    cell: str
    count: int
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class MapObservationsResult:
    mode: Literal["points", "clusters"]
    points: list[MapPoint] = field(default_factory=list)
    clusters: list[PointCluster] = field(default_factory=list)


def encode_point(row: observations_service.MapPointRow) -> list[Any]:
    """A compact JSON form of a point row (cache value)."""
    return [
        str(row.observation_id),
        str(row.species_id),
        row.category_code,
        row.latitude,
        row.longitude,
        row.observed_at.isoformat(),
        str(row.media_id),
        row.location_visibility.value,
        row.cell,
    ]


def decode_point(value: Sequence[Any]) -> observations_service.MapPointRow:
    """The row of :func:`encode_point`; :class:`ValueError` for any other shape (an
    entry written before the location fields were cached is a miss)."""
    (
        observation_id,
        species_id,
        category_code,
        latitude,
        longitude,
        observed_at,
        media_id,
        location_visibility,
        cell,
    ) = value
    return observations_service.MapPointRow(
        observation_id=uuid.UUID(observation_id),
        species_id=uuid.UUID(species_id),
        category_code=str(category_code),
        latitude=float(latitude),
        longitude=float(longitude),
        observed_at=datetime.fromisoformat(observed_at),
        media_id=uuid.UUID(media_id),
        location_visibility=LocationVisibility(location_visibility),
        cell=None if cell is None else str(cell),
    )


def _decode_points(value: Any) -> list[observations_service.MapPointRow] | None:
    """The rows of a cached tile, or ``None`` (a miss) for anything malformed."""
    if not isinstance(value, list):
        return None
    try:
        return [decode_point(item) for item in value]
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class DecodedTile:
    """The decoded rows of one cached point tile, and their H3 cells per resolution
    (computed on first use: clustering asks for the same tiles again and again)."""

    rows: tuple[observations_service.MapPointRow, ...]
    _cells: dict[int, tuple[str, ...]] = field(default_factory=dict)

    def cells(self, resolution: int) -> tuple[str, ...]:
        """The cell of every row at ``resolution``, in row order."""
        cells = self._cells.get(resolution)
        if cells is None:
            cells = tuple(
                str(h3.latlng_to_cell(row.latitude, row.longitude, resolution)) for row in self.rows
            )
            self._cells[resolution] = cells
        return cells


class DecodedTiles:
    """Decoded point tiles of this process, keyed by the cached JSON document.

    A key is the exact bytes read from Redis, so a tile refilled with other
    rows (or another tile with the same rows) is a different key: what is
    returned is always the decoding of what the cache holds right now. The
    least recently used tiles are dropped once the rows kept exceed
    ``row_budget``. Thread safe (a lock around the bookkeeping).
    """

    def __init__(self, row_budget: int) -> None:
        self._row_budget = row_budget
        self._tiles: OrderedDict[bytes, DecodedTile] = OrderedDict()
        self._rows = 0
        self._lock = threading.Lock()

    def get(self, raw: bytes) -> DecodedTile | None:
        """The decoded tile of ``raw``; ``None`` when ``raw`` is malformed."""
        with self._lock:
            tile = self._tiles.get(raw)
            if tile is not None:
                self._tiles.move_to_end(raw)
                return tile
        try:
            rows = _decode_points(jsoncodec.loads(raw))
        except jsoncodec.JSONDecodeError:
            rows = None
        if rows is None:
            return None
        tile = DecodedTile(rows=tuple(rows))
        if len(tile.rows) > self._row_budget:
            return tile
        with self._lock:
            if raw not in self._tiles:
                self._tiles[raw] = tile
                self._rows += len(tile.rows)
                while self._rows > self._row_budget:
                    _, evicted = self._tiles.popitem(last=False)
                    self._rows -= len(evicted.rows)
        return tile

    def clear(self) -> None:
        with self._lock:
            self._tiles.clear()
            self._rows = 0


decoded_tiles = DecodedTiles(DECODED_TILE_ROW_BUDGET)


def _points_tile_key(tile: SlippyTile, query: PointsQuery) -> str:
    return ":".join(
        (
            f"z{tile.zoom}",
            str(tile.x),
            str(tile.y),
            _filter_part(query.category_code),
            _filter_part(query.species_id),
        )
    )


def _point_observation_id(row: observations_service.MapPointRow) -> uuid.UUID:
    return row.observation_id


def _inside(bbox: BBox, latitude: float, longitude: float) -> bool:
    return bbox.min_lat <= latitude <= bbox.max_lat and bbox.min_lon <= longitude <= bbox.max_lon


async def _tile_points(
    session: AsyncSession, cache: TileCache, query: PointsQuery, *, settings: MapSettings
) -> tuple[list[DecodedTile], bool]:
    """The cached (or loaded) point rows of every tile, and whether a tile hit its limit."""
    tiles = tiles_for_bbox(query.bbox, query.zoom)
    keys = {tile: _points_tile_key(tile, query) for tile in tiles}
    cached = await cache.get_raw_many(list(keys.values()))
    loaded: dict[str, list[list[Any]]] = {}
    per_tile: list[DecodedTile] = []
    for tile, key in keys.items():
        raw = cached.get(key)
        decoded = decoded_tiles.get(raw) if raw is not None else None
        if decoded is not None:
            per_tile.append(decoded)
            continue
        rows = await observations_service.public_points_in_bbox(
            session,
            bbox=tile.bbox(),
            category_code=query.category_code,
            species_id=query.species_id,
            limit=settings.points_scan_max,
        )
        loaded[key] = [encode_point(row) for row in rows]
        per_tile.append(DecodedTile(rows=tuple(rows)))
    await cache.set_many(loaded, ttl_seconds=settings.points_cache_seconds)
    truncated = any(len(tile.rows) >= settings.points_scan_max for tile in per_tile)
    return per_tile, truncated


async def map_observations(
    session: AsyncSession,
    cache: TileCache,
    query: PointsQuery,
    *,
    guard: SensitiveLocationGuard,
    settings: MapSettings,
) -> MapObservationsResult:
    """Points (``zoom >= cluster_max_zoom`` or at most ``points_max`` rows) or clusters.

    Points are verified, public observations of NON-sensitive species
    (checked again against the species' current sensitivity, and against
    the observation's current state with :func:`still_public`). Clusters
    count up to ``points_scan_max`` such points per H3 cell at
    ``clamp(zoom - 3, 2, 9)``. Photos are public-bucket URLs only
    (:func:`public_photos`).
    """
    per_tile, truncated = await _tile_points(session, cache, query, settings=settings)
    unique: dict[uuid.UUID, observations_service.MapPointRow] = {}
    for tile in per_tile:
        for row in tile.rows:
            if _inside(query.bbox, row.latitude, row.longitude):
                unique.setdefault(row.observation_id, row)
    species = await species_service.get_species_briefs(
        session, {row.species_id for row in unique.values()}
    )
    shown = sorted(
        (row for row in unique.values() if guard.may_show_point(species.get(row.species_id))),
        key=lambda row: (row.observed_at, row.observation_id),
        reverse=True,
    )
    if query.zoom >= settings.cluster_max_zoom or (
        not truncated and len(shown) <= settings.points_max
    ):
        page = await still_public(
            session, shown, settings.points_max, observation_id=_point_observation_id
        )
        photos = await public_photos(session, [row.media_id for row in page])
        return MapObservationsResult(
            mode="points",
            points=[
                MapPoint(row=row, species=species[row.species_id], photo=photos.get(row.media_id))
                for row in page
            ],
        )
    resolution = guard.cluster_resolution(query.zoom)
    cell_of: dict[uuid.UUID, str] = {}
    for tile in per_tile:
        cells = tile.cells(resolution)
        cell_of.update(zip((row.observation_id for row in tile.rows), cells, strict=True))
    counts: dict[str, int] = {}
    counted = await still_public(
        session, shown, settings.points_scan_max, observation_id=_point_observation_id
    )
    for row in counted:
        cell = cell_of[row.observation_id]
        counts[cell] = counts.get(cell, 0) + 1
    clusters = []
    for cell, total in counts.items():
        latitude, longitude = h3.cell_to_latlng(cell)
        clusters.append(PointCluster(cell, total, float(latitude), float(longitude)))
    clusters.sort(key=lambda cluster: (-cluster.count, cluster.cell))
    return MapObservationsResult(mode="clusters", clusters=clusters)


# --- Discoverable here ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoverableSpecies:
    species: species_service.SpeciesBrief
    score: float
    nearby_observations: int
    in_habitat: bool | None


@dataclass(frozen=True, slots=True)
class DiscoverableResult:
    month: int
    items: list[DiscoverableSpecies]


def current_month(now: datetime | None = None) -> int:
    """The current month in Europe/Istanbul (the default of "discoverable here")."""
    return (now or datetime.now(UTC)).astimezone(DISCOVERABLE_TIMEZONE).month


def month_window(month: int, width: int) -> list[int]:
    """``month`` and ``width`` months on either side, wrapping around the year."""
    if not 1 <= month <= MONTHS_PER_YEAR:
        msg = "month must be within 1..12"
        raise ValueError(msg)
    return sorted(
        {(month - 1 + offset) % MONTHS_PER_YEAR + 1 for offset in range(-width, width + 1)}
    )


def near_ancestor(near_cell: str, resolution: int = DISCOVERABLE_H3_RESOLUTION) -> str:
    """The ancestor of a validated ``near`` cell at ``resolution`` (the cell itself
    when it already is that coarse)."""
    if h3.get_resolution(near_cell) <= resolution:
        return near_cell
    return str(h3.cell_to_parent(near_cell, resolution))


async def _nearby_counts(
    session: AsyncSession, cells: Sequence[str], months: Sequence[int]
) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        sa.select(HeatmapCell.species_id, sa.func.sum(HeatmapCell.observation_count))
        .where(
            HeatmapCell.resolution == DISCOVERABLE_H3_RESOLUTION,
            HeatmapCell.h3_index == sa.any_(_bigint_array(int(h3.str_to_int(c)) for c in cells)),
            HeatmapCell.month
            == sa.any_(sa.bindparam(None, list(months), type_=ARRAY(sa.SmallInteger()))),
        )
        .group_by(HeatmapCell.species_id)
    )
    return {species_id: int(total) for species_id, total in rows if total}


async def discoverable(
    session: AsyncSession,
    *,
    near_cell: str,
    month: int,
    limit: int,
    guard: SensitiveLocationGuard,
    settings: MapSettings,
) -> DiscoverableResult:
    """Species likely to be found around ``near_cell`` in ``month``, best first.

    Score = verified observations at resolution 5 in the k-ring
    (``discoverable_ring``) of the cell's resolution-5 ancestor over
    ``month +- discoverable_month_window``, plus ``max(1, M)`` (M = the
    largest nearby count among the candidates) when the species' habitat
    covers the ANCESTOR's centre and ``month`` is active. Location-sensitive
    species never get the habitat bonus (``in_habitat`` is ``None``): they
    only appear through their aggregated counts. Retired species are left
    out. Ties: rarity (descending), then scientific name.
    """
    ancestor = near_ancestor(near_cell)
    ring = list(h3.grid_disk(ancestor, settings.discoverable_ring))
    counts = await _nearby_counts(
        session, ring, month_window(month, settings.discoverable_month_window)
    )
    latitude, longitude = h3.cell_to_latlng(ancestor)
    habitat = set(
        await species_service.species_in_habitat(
            session, latitude=float(latitude), longitude=float(longitude), month=month
        )
    )
    briefs = await species_service.get_species_briefs(session, set(counts) | habitat)
    candidates = {
        species_id: brief
        for species_id, brief in briefs.items()
        if brief.is_active and (species_id in counts or species_id in habitat)
    }
    largest = max((counts.get(species_id, 0) for species_id in candidates), default=0)
    bonus = float(max(1, largest))
    items: list[DiscoverableSpecies] = []
    for species_id, brief in candidates.items():
        in_habitat = guard.habitat_flag(brief, in_habitat=species_id in habitat)
        nearby = counts.get(species_id, 0)
        if nearby == 0 and not in_habitat:
            continue
        score = float(nearby) + (bonus if in_habitat else 0.0)
        items.append(DiscoverableSpecies(brief, score, nearby, in_habitat))
    items.sort(key=lambda item: (-item.score, -_rarity(item.species), item.species.scientific_name))
    return DiscoverableResult(month=month, items=items[:limit])


def _rarity(brief: species_service.SpeciesBrief) -> float:
    return species_service.rarity_of(
        species_service.RarityFacts(
            species_id=brief.id,
            category_code=brief.category_code,
            is_endemic=brief.is_endemic,
            is_protected=brief.is_protected,
            rarity_score=brief.rarity_score,
        )
    )


# --- Recent nearby ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecentObservation:
    """A recent nearby observation card, hydrated for one viewer."""

    card: observations_service.ObservationCard
    species: species_service.SpeciesBrief
    user: auth_service.UserBrief | None
    photo: PublicPhoto | None


def recent_cache_key(security: SecuritySettings, near_cell: str, limit: int) -> str:
    """The cache key of a recent-nearby answer: a keyed digest of ``(near, limit)``.

    The key derives from the JWT secret with a fixed context, so a Redis
    dump does not reveal which places were asked about.
    """
    secret = security.jwt_secret.get_secret_value().encode()
    key = hmac.new(secret, RECENT_CACHE_KEY_CONTEXT, hashlib.sha256).digest()
    digest = hmac.new(key, f"{near_cell}:{limit}".encode(), hashlib.sha256).hexdigest()
    return digest[:_RECENT_DIGEST_HEX_CHARS]


def _encode_card(card: observations_service.ObservationCard) -> dict[str, Any]:
    location = card.location
    return {
        "id": str(card.observation_id),
        "user_id": str(card.user_id),
        "species_id": str(card.species_id),
        "category_code": card.category_code,
        "observed_at": card.observed_at.isoformat(),
        "verified_at": card.verified_at.isoformat() if card.verified_at else None,
        "media_id": str(card.media_id),
        "location": {
            "visibility": location.visibility.value,
            "latitude": location.latitude,
            "longitude": location.longitude,
            # The public altitude (exact locations only), under a key that does
            # not resemble the raw ``altitude_m`` column (Redis privacy sweep).
            "elevation": location.public_altitude_m,
            "cell": location.cell,
            "cell_resolution": location.cell_resolution,
        },
    }


def _decode_card(value: Mapping[str, Any]) -> observations_service.ObservationCard:
    location = value["location"]
    verified_at = value.get("verified_at")
    return observations_service.ObservationCard(
        observation_id=uuid.UUID(value["id"]),
        user_id=uuid.UUID(value["user_id"]),
        species_id=uuid.UUID(value["species_id"]),
        category_code=value["category_code"],
        observed_at=datetime.fromisoformat(value["observed_at"]),
        verified_at=datetime.fromisoformat(verified_at) if verified_at else None,
        visibility=ContentVisibility.PUBLIC,
        location=observations_service.PublicLocation(
            visibility=LocationVisibility(location["visibility"]),
            latitude=location["latitude"],
            longitude=location["longitude"],
            public_altitude_m=location["elevation"],
            cell=location["cell"],
            cell_resolution=location["cell_resolution"],
        ),
        media_id=uuid.UUID(value["media_id"]),
        is_deleted=False,
        status=ObservationStatus.VERIFIED,
    )


async def _recent_cards(
    session: AsyncSession, *, centre: PublicPoint, limit: int, settings: MapSettings
) -> list[dict[str, Any]]:
    rows = await observations_service.recent_public_near(
        session,
        latitude=centre.latitude,
        longitude=centre.longitude,
        radius_km=settings.recent_radius_km,
        since=datetime.now(UTC) - timedelta(days=settings.recent_days),
        limit=limit,
    )
    cards = await observations_service.observation_cards(
        session, [row.observation_id for row in rows]
    )
    shown = []
    for row in rows:
        card = cards.get(row.observation_id)
        if (
            card is not None
            and card.species_id is not None
            and card.status is ObservationStatus.VERIFIED
            and not card.is_deleted
            and card.visibility is ContentVisibility.PUBLIC
            and card.location.latitude is not None
        ):
            shown.append(_encode_card(card))
    return shown


async def recent_nearby(
    session: AsyncSession,
    cache: JsonCache,
    *,
    near_cell: str,
    centre: PublicPoint,
    limit: int,
    viewer_id: uuid.UUID | None,
    guard: SensitiveLocationGuard,
    settings: MapSettings,
    security: SecuritySettings,
) -> list[RecentObservation]:
    """Recently verified, public, non-sensitive observations within
    ``recent_radius_km`` of ``centre`` (the centre of the ``near`` cell),
    verified in the last ``recent_days`` days, newest first.

    The cards are cached per ``(near, limit)``; species, photos and users are
    hydrated per request: a card whose observation is no longer verified,
    live and public (:func:`still_public`) or whose species is (now)
    location-sensitive is dropped, photos are public-bucket URLs only
    (:func:`public_photos`), and the user object is ``None`` unless the
    viewer may view the user's profile (an active account, no block relation
    with the viewer, a public profile or one the viewer follows).
    """

    async def load() -> list[dict[str, Any]]:
        return await _recent_cards(session, centre=centre, limit=limit, settings=settings)

    key = recent_cache_key(security, near_cell, limit)
    raw = await cache.get_or_set(key, load, ttl_seconds=settings.points_cache_seconds)
    try:
        cards = [_decode_card(item) for item in raw]
    except (KeyError, TypeError, ValueError):
        # A malformed (e.g. outdated) entry is a miss: reload and replace it.
        fresh = await load()
        await cache.set(key, fresh, ttl_seconds=settings.points_cache_seconds)
        cards = [_decode_card(item) for item in fresh]
    cards = await still_public(session, cards, len(cards), observation_id=_card_observation_id)
    briefs = await species_service.get_species_briefs(
        session, {card.species_id for card in cards if card.species_id is not None}
    )
    shown: list[tuple[observations_service.ObservationCard, species_service.SpeciesBrief]] = []
    for card in cards:
        brief = briefs.get(card.species_id) if card.species_id is not None else None
        if brief is not None and guard.may_show_point(brief):
            shown.append((card, brief))
    users = await auth_service.get_user_briefs(session, {card.user_id for card, _ in shown})
    viewer = await social_service.load_viewer(session, viewer_id)
    restricted = await settings_service.restricted_profile_ids(
        session, {user_id for user_id, user in users.items() if user.is_active}
    )
    photos = await public_photos(session, [card.media_id for card, _ in shown])
    result = []
    for card, brief in shown:
        user = users.get(card.user_id)
        # The can_view_profile rule per viewer, after the shared cache: a private
        # profile's username never sits next to its public observations.
        viewable = viewer.is_self(card.user_id) or (
            not viewer.blocks(card.user_id)
            and (card.user_id not in restricted or viewer.follows(card.user_id))
        )
        visible_user = user if user is not None and user.is_active and viewable else None
        result.append(
            RecentObservation(
                card=card, species=brief, user=visible_user, photo=photos.get(card.media_id)
            )
        )
    return result


def _card_observation_id(card: observations_service.ObservationCard) -> uuid.UUID:
    return card.observation_id
