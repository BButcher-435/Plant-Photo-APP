"""Contests: entries, scoring, participation, public reads and administration.

Public interface for other modules
----------------------------------
Other modules read contest data only through these functions, never
``app.modules.contests.models``:

* :func:`count_wins`: contests a user won (badge rules);
* :func:`participants_of` -> :class:`ParticipantRow`: every participant of a
  contest in user id order (contest result notifications);
* :func:`get_contest_briefs` -> :class:`ContestBrief`: contests referenced by
  other modules' rows (badge awards); drafts are never exposed.

Entries (the ``contests`` consumer and the join backfill)
---------------------------------------------------------
Participation is explicit (``POST /contests/{slug}/join``); entries are
automatic. A participant's verified observation is an entry of every contest
they joined with ``status IN ('scheduled', 'active', 'finished') AND
finalized_at IS NULL AND starts_at <= observed_at < ends_at`` when it
qualifies (:func:`qualifies`): content visibility ``public`` (leaderboards
are public: private and followers-only observations never enter), a known
species, the species' category among the contest's categories (no
categories: any), an endemic species for ``endemic_only`` contests, and for
region contests a shown location whose PUBLIC representation lies in the
region (``observations.service.observation_in_region``; the raw point is
never used).

Locking: every write to entries or scores first locks the affected contests
``FOR SHARE`` in id order and proceeds for a contest only while its
``finalized_at`` is NULL (a finalisation commits first and is seen, or waits
for this transaction), then locks the participant ``FOR UPDATE``, writes the
entries (``ON CONFLICT (contest_id, observation_id) DO NOTHING``) and
recomputes the participant from all their entries
(:func:`recompute_participant`, :mod:`app.modules.contests.scoring`). A
removal locks the participants of every open contest of the observation's
owner before it reads the entries, so an insert in flight is always seen.

Joining is two transactions: the participation is inserted and committed
(:func:`add_participation`), then :func:`backfill_participant` adds the
qualifying entries among the user's verified observations of the contest
window. A verification racing the join is counted exactly once: the
consumer either sees the committed participation (and inserts the entry) or
committed its read before it, in which case the observation was already
verified when the backfill reads.

Media
-----
Covers and gallery photos are served only as public-bucket URLs
(``object_storage.public_url``), never presigned: a media is shown only while
it is the photo of a verified, non-deleted, content-public observation
(``observations.service.public_observation_media_ids``) and all its
derivatives are in the public bucket (:func:`public_media_urls`).

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the router or worker handler owns the transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from geoalchemy2.shape import to_shape
from shapely.geometry import MultiPolygon
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.core.config import ContestSettings
from app.core.db import violated_constraint
from app.core.enums import ContentVisibility
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.orm import uuid7
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.core.storage import Bucket, KeySpace, object_storage
from app.modules.auth import service as auth_service
from app.modules.badges import service as badges_service
from app.modules.contests import scoring
from app.modules.contests.enums import ContestScoring, ContestStatus, EntryStatus
from app.modules.contests.models import (
    Contest,
    ContestCategory,
    ContestEntry,
    ContestParticipant,
)
from app.modules.contests.regions import check_region, region_geojson
from app.modules.contests.schemas import ContestCreateIn, ContestUpdateIn
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.settings import service as settings_service
from app.modules.species import service as species_service

# Contests that accept entries (until finalised).
ENTRY_STATUSES: Final = frozenset(
    {ContestStatus.SCHEDULED, ContestStatus.ACTIVE, ContestStatus.FINISHED}
)
# Contests a user may join.
JOINABLE_STATUSES: Final = frozenset({ContestStatus.SCHEDULED, ContestStatus.ACTIVE})
PAST_STATUSES: Final = frozenset({ContestStatus.FINISHED, ContestStatus.ARCHIVED})
# Verified observations read per backfill query (pages until exhausted).
BACKFILL_PAGE_SIZE: Final = 500
ADMIN_CURSOR_SCOPE: Final = "contests.admin"
ENTRIES_CURSOR_SCOPE: Final = "contests.entries.mine"
SLUG_CONSTRAINT: Final = "uq_contests_slug"
# Request fields that change who enters or how entries score: frozen once an
# observation could be an entry (see update_contest).
RULE_FIELDS: Final = frozenset(
    {
        "starts_at",
        "ends_at",
        "scoring_rule",
        "categories",
        "region",
        "endemic_only",
        "max_entries_per_user",
    }
)


class ListedContests:
    """``GET /contests?status=`` values."""

    ACTIVE: Final = "active"
    UPCOMING: Final = "upcoming"
    PAST: Final = "past"


# --- Errors ------------------------------------------------------------------------------------


class ContestNotFoundError(NotFoundError):
    default_code = "contest_not_found"
    default_detail = "The contest was not found."


class ContestClosedError(ConflictError):
    default_code = "contest_closed"
    default_detail = "The contest does not accept participants any more."


class ContestLockedError(ConflictError):
    default_code = "contest_locked"
    default_detail = "The contest can no longer be changed this way."


class ContestNotDraftError(ConflictError):
    default_code = "contest_not_draft"
    default_detail = "Only a draft contest can be published."


class ContestNotFinalizedError(ConflictError):
    default_code = "contest_not_finalized"
    default_detail = "Only a finished and finalised contest can be archived."


class SlugTakenError(ConflictError):
    default_code = "slug_taken"
    default_detail = "The slug is already in use."


class InvalidScheduleError(ValidationError):
    default_code = "invalid_schedule"
    default_detail = "The end must be after the start."


class UnknownCategoryError(ValidationError):
    default_code = "unknown_category"
    default_detail = "A category does not exist."


class UnknownBadgeError(ValidationError):
    default_code = "unknown_badge"
    default_detail = "The prize badge does not exist."


class ObservationNotEligibleError(ValidationError):
    default_code = "observation_not_eligible"
    default_detail = "Only the photo of a verified, public, non-deleted observation can be used."


# --- Public interface for other modules --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ParticipantRow:
    """A participant's final (or current) standing; ``final_rank`` is set once finalised."""

    user_id: uuid.UUID
    final_rank: int | None
    score: float
    is_winner: bool


@dataclass(frozen=True, slots=True)
class ContestBrief:
    """What other modules show of a contest."""

    id: uuid.UUID
    slug: str
    title: str
    status: ContestStatus
    finalized_at: datetime | None


async def count_wins(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Number of finalised contests the user won (``is_winner``)."""
    count = await session.scalar(
        sa.select(sa.func.count())
        .select_from(ContestParticipant)
        .join(Contest, Contest.id == ContestParticipant.contest_id)
        .where(
            ContestParticipant.user_id == user_id,
            ContestParticipant.is_winner,
            Contest.finalized_at.is_not(None),
        )
    )
    return int(count or 0)


async def participants_of(
    session: AsyncSession, contest_id: uuid.UUID, *, after: uuid.UUID | None, limit: int
) -> list[ParticipantRow]:
    """At most ``limit`` participants of the contest, ordered by user id, after
    ``after`` (keyset; ``None`` starts at the beginning)."""
    if limit < 1:
        msg = "limit must be >= 1"
        raise ValueError(msg)
    query = sa.select(
        ContestParticipant.user_id,
        ContestParticipant.final_rank,
        ContestParticipant.score,
        ContestParticipant.is_winner,
    ).where(ContestParticipant.contest_id == contest_id)
    if after is not None:
        query = query.where(ContestParticipant.user_id > after)
    rows = await session.execute(query.order_by(ContestParticipant.user_id).limit(limit))
    return [
        ParticipantRow(
            user_id=row.user_id,
            final_rank=row.final_rank,
            score=float(row.score),
            is_winner=row.is_winner,
        )
        for row in rows
    ]


async def get_contest_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ContestBrief]:
    """:class:`ContestBrief` of the existing, non-draft contests among ``ids``."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(
            Contest.id, Contest.slug, Contest.title, Contest.status, Contest.finalized_at
        ).where(Contest.id.in_(wanted), Contest.status != ContestStatus.DRAFT)
    )
    return {
        row.id: ContestBrief(
            id=row.id,
            slug=row.slug,
            title=row.title,
            status=ContestStatus(row.status),
            finalized_at=row.finalized_at,
        )
        for row in rows
    }


# --- Entries -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ContestRules:
    """What deciding and scoring an entry needs to know about a contest."""

    id: uuid.UUID
    scoring_rule: ContestScoring
    starts_at: datetime
    ends_at: datetime
    endemic_only: bool
    max_entries_per_user: int | None
    categories: frozenset[str]
    # EWKB of the region (SRID 4326), None for a contest without one.
    region_wkb: bytes | None = field(default=None, repr=False)


def is_contest_worthy(facts: observations_service.ProjectionFacts) -> bool:
    """Whether an observation may enter contests at all: verified, not deleted,
    content public, species known."""
    return (
        facts.status is ObservationStatus.VERIFIED
        and not facts.is_deleted
        and facts.visibility is ContentVisibility.PUBLIC
        and facts.species_id is not None
    )


def _rules_columns() -> tuple[Any, ...]:
    return (
        Contest.id,
        Contest.scoring_rule,
        Contest.starts_at,
        Contest.ends_at,
        Contest.endemic_only,
        Contest.max_entries_per_user,
        Contest.region,
    )


async def _categories_of(
    session: AsyncSession, contest_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str]]:
    wanted = set(contest_ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(ContestCategory.contest_id, ContestCategory.category_code).where(
            ContestCategory.contest_id.in_(wanted)
        )
    )
    found: dict[uuid.UUID, set[str]] = {}
    for contest_id, code in rows:
        found.setdefault(contest_id, set()).add(code)
    return {contest_id: frozenset(found.get(contest_id, ())) for contest_id in wanted}


def _ewkb(element: Any) -> bytes:
    """The (E)WKB bytes of a geometry value read from the database."""
    data = element.data
    return bytes.fromhex(data) if isinstance(data, str) else bytes(data)


async def _rules_from_rows(session: AsyncSession, rows: Sequence[Any]) -> list[ContestRules]:
    categories = await _categories_of(session, [row.id for row in rows])
    return [
        ContestRules(
            id=row.id,
            scoring_rule=ContestScoring(row.scoring_rule),
            starts_at=row.starts_at,
            ends_at=row.ends_at,
            endemic_only=row.endemic_only,
            max_entries_per_user=row.max_entries_per_user,
            categories=categories[row.id],
            region_wkb=_ewkb(row.region) if row.region is not None else None,
        )
        for row in rows
    ]


def _open_for_entries() -> list[sa.ColumnElement[bool]]:
    return [Contest.status.in_(ENTRY_STATUSES), Contest.finalized_at.is_(None)]


async def lock_open_contests_of(
    session: AsyncSession, user_id: uuid.UUID, *, observed_at: datetime | None = None
) -> list[ContestRules]:
    """The open contests (entry statuses, not finalised) the user joined, locked
    ``FOR SHARE`` in id order; with ``observed_at``, only those whose window
    contains it. A concurrent finalisation commits first (and the contest is
    left out) or waits for the caller's transaction."""
    query = (
        sa.select(*_rules_columns())
        .join(ContestParticipant, ContestParticipant.contest_id == Contest.id)
        .where(ContestParticipant.user_id == user_id, *_open_for_entries())
    )
    if observed_at is not None:
        query = query.where(Contest.starts_at <= observed_at, Contest.ends_at > observed_at)
    rows = (
        await session.execute(query.order_by(Contest.id).with_for_update(read=True, of=Contest))
    ).all()
    return await _rules_from_rows(session, rows)


async def lock_contest_for_entries(
    session: AsyncSession, contest_id: uuid.UUID
) -> ContestRules | None:
    """The contest locked ``FOR SHARE`` if it still accepts entries, else ``None``."""
    rows = (
        await session.execute(
            sa.select(*_rules_columns())
            .where(Contest.id == contest_id, *_open_for_entries())
            .with_for_update(read=True)
        )
    ).all()
    rules = await _rules_from_rows(session, rows)
    return rules[0] if rules else None


async def lock_participant(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Lock the participation ``FOR UPDATE``; False if the user has not joined."""
    found = await session.scalar(
        sa.select(sa.literal(True))
        .select_from(ContestParticipant)
        .where(ContestParticipant.contest_id == contest_id, ContestParticipant.user_id == user_id)
        .with_for_update()
    )
    return bool(found)


def _meets_static_rules(
    contest: ContestRules,
    facts: observations_service.ProjectionFacts,
    rarity: species_service.RarityFacts | None,
) -> bool:
    """Every rule but the region: worthiness, window, category, endemism."""
    return (
        is_contest_worthy(facts)
        and contest.starts_at <= facts.observed_at < contest.ends_at
        and (not contest.categories or facts.category_code in contest.categories)
        and (not contest.endemic_only or (rarity is not None and rarity.is_endemic))
    )


async def qualifies(
    session: AsyncSession,
    contest: ContestRules,
    facts: observations_service.ProjectionFacts,
    rarity: species_service.RarityFacts | None,
) -> bool:
    """Whether the observation is an entry of ``contest`` (module docstring)."""
    if not _meets_static_rules(contest, facts, rarity):
        return False
    if contest.region_wkb is None:
        return True
    if facts.public_point is None:
        return False
    return await observations_service.observation_in_region(
        session, facts.observation_id, contest.region_wkb
    )


async def _insert_entries(
    session: AsyncSession,
    contest_id: uuid.UUID,
    user_id: uuid.UUID,
    entries: Sequence[observations_service.ProjectionFacts],
) -> int:
    """Insert entries (``pending`` until scored); returns how many were new."""
    if not entries:
        return 0
    statement = (
        pg_insert(ContestEntry)
        .values(
            [
                {
                    "id": uuid7(),
                    "contest_id": contest_id,
                    "user_id": user_id,
                    "observation_id": facts.observation_id,
                    "species_id": facts.species_id,
                    "status": EntryStatus.PENDING,
                    "points": 0.0,
                }
                for facts in entries
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[ContestEntry.contest_id, ContestEntry.observation_id]
        )
        .returning(ContestEntry.id)
    )
    return len((await session.execute(statement)).all())


async def recompute_participant(
    session: AsyncSession, contest: ContestRules, user_id: uuid.UUID
) -> scoring.ParticipantScore:
    """Rescore all of the participant's entries and store the result (exact,
    independent of the order entries arrived in). The caller holds the
    participant lock."""
    rows = (
        await session.execute(
            sa.select(
                ContestEntry.id,
                ContestEntry.observation_id,
                ContestEntry.species_id,
                ContestEntry.created_at,
                ContestEntry.status,
                ContestEntry.points,
            ).where(ContestEntry.contest_id == contest.id, ContestEntry.user_id == user_id)
        )
    ).all()
    facts = await observations_service.get_projection_facts(
        session, [row.observation_id for row in rows]
    )
    rarities = await species_service.rarity_facts(session, {row.species_id for row in rows})
    inputs: list[scoring.EntryFacts] = []
    for row in rows:
        observation = facts.get(row.observation_id)
        if observation is None:
            continue
        rarity = rarities.get(row.species_id)
        inputs.append(
            scoring.EntryFacts(
                entry_id=row.id,
                observation_id=row.observation_id,
                species_id=row.species_id,
                observed_at=observation.observed_at,
                created_at=row.created_at,
                is_endemic=rarity is not None and rarity.is_endemic,
                rarity=species_service.rarity_of(rarity) if rarity is not None else 0.0,
            )
        )
    result = scoring.score_participant(
        contest.scoring_rule, inputs, max_entries_per_user=contest.max_entries_per_user
    )
    stored = {row.id: (EntryStatus(row.status), float(row.points)) for row in rows}
    changed = [
        {"id": entry.entry_id, "status": entry.status, "points": entry.points}
        for entry in result.entries
        if stored.get(entry.entry_id) != (entry.status, entry.points)
    ]
    if changed:
        await session.execute(sa.update(ContestEntry), changed)
    await session.execute(
        sa.update(ContestParticipant)
        .where(ContestParticipant.contest_id == contest.id, ContestParticipant.user_id == user_id)
        .values(
            score=result.score,
            entry_count=result.entry_count,
            last_scored_at=result.last_scored_at,
        )
    )
    return result


async def record_verified_observation(
    session: AsyncSession, facts: observations_service.ProjectionFacts
) -> list[uuid.UUID]:
    """Enter a verified observation into every open contest it qualifies for
    (module docstring); returns the ids of the contests whose standings changed.

    The caller holds the observation ``FOR SHARE``
    (``observations.service.lock_projection_facts``).
    """
    if not is_contest_worthy(facts) or facts.species_id is None:
        return []
    contests = await lock_open_contests_of(session, facts.user_id, observed_at=facts.observed_at)
    if not contests:
        return []
    rarity = (await species_service.rarity_facts(session, [facts.species_id])).get(facts.species_id)
    changed: list[uuid.UUID] = []
    for contest in contests:
        if not await qualifies(session, contest, facts, rarity):
            continue
        if not await lock_participant(session, contest.id, facts.user_id):
            continue
        if await _insert_entries(session, contest.id, facts.user_id, [facts]):
            await recompute_participant(session, contest, facts.user_id)
            changed.append(contest.id)
    return changed


async def remove_observation_entries(
    session: AsyncSession, observation_id: uuid.UUID, user_id: uuid.UUID
) -> list[uuid.UUID]:
    """Delete the observation's entries in the owner's non-finalised contests and
    recompute those participants; returns the ids of the contests that changed.

    The participants are locked before the entries are read, so an entry
    being inserted concurrently (join backfill) is committed first and then
    removed here.
    """
    changed: list[uuid.UUID] = []
    for contest in await lock_open_contests_of(session, user_id):
        if not await lock_participant(session, contest.id, user_id):
            continue
        deleted = (
            await session.execute(
                sa.delete(ContestEntry)
                .where(
                    ContestEntry.contest_id == contest.id,
                    ContestEntry.user_id == user_id,
                    ContestEntry.observation_id == observation_id,
                )
                .returning(ContestEntry.id)
            )
        ).all()
        if deleted:
            await recompute_participant(session, contest, user_id)
            changed.append(contest.id)
    return changed


async def resync_observation(
    session: AsyncSession,
    *,
    observation_id: uuid.UUID,
    user_id: uuid.UUID,
    facts: observations_service.ProjectionFacts | None,
) -> list[uuid.UUID]:
    """Make the observation's entries match its current state (``observation.visibility_changed``).

    The owner's open contests are locked ``FOR SHARE`` in id order (finalised
    contests never change), then, per contest, the participant ``FOR
    UPDATE``. Where the observation qualifies (``facts`` present,
    :func:`is_contest_worthy` and :func:`qualifies`) a missing entry is
    inserted; where it no longer qualifies its entry is deleted; the
    participant is rescored only when its entries changed. The result equals
    removing every entry and recording the observation again, but an entry
    that stays keeps its id and ``created_at``, so an unchanged standing does
    not move. The caller holds the observation ``FOR SHARE``. Returns the ids
    of the contests whose standings changed.
    """
    contests = await lock_open_contests_of(session, user_id)
    if not contests:
        return []
    candidate = facts if facts is not None and is_contest_worthy(facts) else None
    rarity = None
    if candidate is not None and candidate.species_id is not None:
        rarities = await species_service.rarity_facts(session, [candidate.species_id])
        rarity = rarities.get(candidate.species_id)
    changed: list[uuid.UUID] = []
    for contest in contests:
        entered = candidate is not None and await qualifies(session, contest, candidate, rarity)
        if not await lock_participant(session, contest.id, user_id):
            continue
        if entered and candidate is not None:
            moved = await _insert_entries(session, contest.id, user_id, [candidate]) > 0
        else:
            deleted = await session.execute(
                sa.delete(ContestEntry)
                .where(
                    ContestEntry.contest_id == contest.id,
                    ContestEntry.user_id == user_id,
                    ContestEntry.observation_id == observation_id,
                )
                .returning(ContestEntry.id)
            )
            moved = bool(deleted.all())
        if moved:
            await recompute_participant(session, contest, user_id)
            changed.append(contest.id)
    return changed


async def erase_user_participation(session: AsyncSession, user_id: uuid.UUID, *, limit: int) -> int:
    """Delete at most ``limit`` participations of a deleted account; 0 when none is left.

    Entries cascade. The contests are locked ``FOR SHARE`` in id order first
    (a finalisation, which locks its contest ``FOR UPDATE``, finishes before
    or after), then the participations ``FOR UPDATE``. Finalised contests keep
    the other participants' ``final_rank`` and their ``winners_summary`` ids
    (rendered null); open leaderboards simply no longer list the user.
    """
    contest_ids = list(
        await session.scalars(
            sa.select(Contest.id)
            .join(ContestParticipant, ContestParticipant.contest_id == Contest.id)
            .where(ContestParticipant.user_id == user_id)
            .order_by(Contest.id)
            .limit(limit)
            .with_for_update(read=True, of=Contest)
        )
    )
    if not contest_ids:
        return 0
    await session.execute(
        sa.select(ContestParticipant.contest_id)
        .where(
            ContestParticipant.user_id == user_id,
            ContestParticipant.contest_id.in_(contest_ids),
        )
        .order_by(ContestParticipant.contest_id)
        .with_for_update()
    )
    deleted = await session.execute(
        sa.delete(ContestParticipant)
        .where(
            ContestParticipant.user_id == user_id,
            ContestParticipant.contest_id.in_(contest_ids),
        )
        .returning(ContestParticipant.contest_id)
        .execution_options(synchronize_session=False)
    )
    return len(deleted.all())


async def _verified_observations_of_window(
    session: AsyncSession, user_id: uuid.UUID, start: datetime, end: datetime
) -> list[observations_service.ProjectionFacts]:
    """Every verified observation of the user with ``observed_at`` in [start, end).

    Pages through ``verified_observations_between`` (oldest first); a page
    that brings nothing new doubles the page size, so many observations at
    one instant cannot stall it.
    """
    found: dict[uuid.UUID, observations_service.ProjectionFacts] = {}
    cursor = start
    page_size = BACKFILL_PAGE_SIZE
    while True:
        page = await observations_service.verified_observations_between(
            session, user_id, cursor, end, limit=page_size
        )
        new = [facts for facts in page if facts.observation_id not in found]
        found.update((facts.observation_id, facts) for facts in new)
        if len(page) < page_size:
            return list(found.values())
        if new:
            cursor = page[-1].observed_at
        else:
            page_size *= 2


async def add_participation(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Insert the participation (``ON CONFLICT DO NOTHING``); True if it is new.
    The caller locked a joinable contest (:func:`lock_joinable_contest`)."""
    inserted = await session.execute(
        pg_insert(ContestParticipant)
        .values(contest_id=contest_id, user_id=user_id)
        .on_conflict_do_nothing(
            index_elements=[ContestParticipant.contest_id, ContestParticipant.user_id]
        )
        .returning(ContestParticipant.user_id)
    )
    return inserted.first() is not None


async def backfill_participant(
    session: AsyncSession, contest_id: uuid.UUID, user_id: uuid.UUID
) -> int:
    """The join's second transaction: enter the user's qualifying verified
    observations of the contest window and recompute; returns the new entries.

    Locks the contest ``FOR SHARE`` (nothing happens once it is finalised)
    and the participant ``FOR UPDATE``.
    """
    contest = await lock_contest_for_entries(session, contest_id)
    if contest is None or not await lock_participant(session, contest_id, user_id):
        return 0
    candidates = await _verified_observations_of_window(
        session, user_id, contest.starts_at, contest.ends_at
    )
    rarities = await species_service.rarity_facts(
        session, {facts.species_id for facts in candidates if facts.species_id is not None}
    )
    entries = [
        facts
        for facts in candidates
        if await qualifies(
            session,
            contest,
            facts,
            rarities.get(facts.species_id) if facts.species_id is not None else None,
        )
    ]
    inserted = await _insert_entries(session, contest_id, user_id, entries)
    await recompute_participant(session, contest, user_id)
    return inserted


# --- Reading contests --------------------------------------------------------------------------


def _public_contest_query() -> sa.Select[Contest]:
    """Non-draft contests with their categories; the region polygon is not loaded."""
    return (
        sa.select(Contest)
        .where(Contest.status != ContestStatus.DRAFT)
        .options(selectinload(Contest.categories), defer(Contest.region))
    )


async def get_public_contest(session: AsyncSession, slug: str) -> Contest:
    """The non-draft contest with ``slug``; 404 ``contest_not_found`` otherwise."""
    contest = await session.scalar(_public_contest_query().where(Contest.slug == slug))
    if contest is None:
        raise ContestNotFoundError
    return contest


def _listing_order(listing: str) -> tuple[list[sa.ColumnElement[bool]], bool, Any]:
    """Filter, direction and sort column of a public listing."""
    if listing == ListedContests.ACTIVE:
        return [Contest.status == ContestStatus.ACTIVE], False, Contest.starts_at
    if listing == ListedContests.UPCOMING:
        return [Contest.status == ContestStatus.SCHEDULED], False, Contest.starts_at
    if listing == ListedContests.PAST:
        return [Contest.status.in_(PAST_STATUSES)], True, Contest.ends_at
    msg = f"unknown contest listing {listing!r}"
    raise ValueError(msg)


async def list_contests(
    session: AsyncSession,
    listing: str,
    *,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[Contest], str | None]:
    """``active``/``upcoming`` by ``starts_at`` ascending, ``past`` (finished or
    archived) by ``ends_at`` descending; keyset paginated."""
    filters, descending, sort_column = _listing_order(listing)
    scope = f"contests.{listing}"
    after = codec.decode_optional(cursor, scope=scope, types=(datetime, uuid.UUID))
    query = _public_contest_query().where(*filters)
    if after is not None:
        query = query.where(
            keyset_condition((sort_column, Contest.id.expression), after, descending=descending)
        )
    order = (sort_column.desc(), Contest.id.desc()) if descending else (sort_column, Contest.id)
    rows = (await session.scalars(query.order_by(*order).limit(limit + 1))).all()
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=scope,
        key=lambda contest: (
            contest.ends_at if descending else contest.starts_at,
            contest.id,
        ),
    )


async def participant_counts(
    session: AsyncSession, contest_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Participants per contest (every id present, 0 without participants)."""
    wanted = set(contest_ids)
    if not wanted:
        return {}
    rows = await session.execute(
        sa.select(ContestParticipant.contest_id, sa.func.count())
        .where(ContestParticipant.contest_id.in_(wanted))
        .group_by(ContestParticipant.contest_id)
    )
    counts = {contest_id: int(count) for contest_id, count in rows}
    return {contest_id: counts.get(contest_id, 0) for contest_id in wanted}


@dataclass(frozen=True, slots=True)
class PublicMediaUrls:
    """Public-bucket URLs of a photo's derivatives."""

    thumb_url: str | None
    display_url: str | None


def _public_url(brief: media_service.MediaBrief, name: str) -> str | None:
    location = brief.variants.get(name)
    if (
        location is None
        or location.bucket is not Bucket.PUBLIC
        or not location.key.startswith(f"{KeySpace.DERIVED}/")
    ):
        return None
    return object_storage.public_url(location.key)


async def public_media_urls(
    session: AsyncSession, media_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PublicMediaUrls]:
    """URLs of the media among ``media_ids`` that may be shown publicly (module
    docstring); the others are absent. Never a presigned URL."""
    wanted = {media_id for media_id in media_ids if media_id is not None}
    eligible = await observations_service.public_observation_media_ids(session, wanted)
    briefs = await media_service.get_media_briefs(session, eligible)
    urls: dict[uuid.UUID, PublicMediaUrls] = {}
    for media_id, brief in briefs.items():
        if not brief.variants or brief.variant_buckets != {Bucket.PUBLIC}:
            continue
        urls[media_id] = PublicMediaUrls(
            thumb_url=_public_url(brief, media_service.THUMBNAIL_VARIANT),
            display_url=_public_url(brief, media_service.DISPLAY_VARIANT),
        )
    return urls


@dataclass(frozen=True, slots=True)
class ContestCard:
    """A contest as listings and details show it."""

    contest: Contest
    categories: tuple[str, ...]
    participant_count: int
    cover_url: str | None
    prize_badge: badges_service.BadgeBrief | None


async def contest_cards(session: AsyncSession, contests: Sequence[Contest]) -> list[ContestCard]:
    """Hydrate contests (categories loaded) in a fixed number of queries."""
    counts = await participant_counts(session, [contest.id for contest in contests])
    covers = await public_media_urls(
        session, [contest.cover_media_id for contest in contests if contest.cover_media_id]
    )
    badges = await badges_service.get_badge_briefs(
        session, [contest.prize_badge_id for contest in contests if contest.prize_badge_id]
    )
    cards: list[ContestCard] = []
    for contest in contests:
        cover = covers.get(contest.cover_media_id) if contest.cover_media_id else None
        cards.append(
            ContestCard(
                contest=contest,
                categories=tuple(sorted(category.category_code for category in contest.categories)),
                participant_count=counts.get(contest.id, 0),
                cover_url=cover.display_url if cover is not None else None,
                prize_badge=badges.get(contest.prize_badge_id) if contest.prize_badge_id else None,
            )
        )
    return cards


def seconds_remaining(contest: Contest, *, now: datetime) -> int | None:
    """Seconds to the start of an upcoming contest or to the end of an active
    one (never negative); ``None`` otherwise."""
    if contest.status is ContestStatus.SCHEDULED:
        target = contest.starts_at
    elif contest.status is ContestStatus.ACTIVE:
        target = contest.ends_at
    else:
        return None
    return max(0, int((target - now).total_seconds()))


# --- Standings and leaderboards ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ViewerStanding:
    """The caller's own standing in a contest (``me``)."""

    joined: bool
    score: float
    entry_count: int
    rank: int | None
    is_winner: bool


NOT_JOINED: Final = ViewerStanding(
    joined=False, score=0.0, entry_count=0, rank=None, is_winner=False
)


def _ahead_of(score: float, last_scored_at: datetime | None, user_id: uuid.UUID) -> Any:
    """Participants strictly ahead in the ranking order
    (score DESC, last_scored_at ASC NULLS LAST, user_id)."""
    same_score = ContestParticipant.score == score
    if last_scored_at is None:
        tie = sa.or_(
            ContestParticipant.last_scored_at.is_not(None),
            sa.and_(
                ContestParticipant.last_scored_at.is_(None), ContestParticipant.user_id < user_id
            ),
        )
    else:
        tie = sa.or_(
            ContestParticipant.last_scored_at < last_scored_at,
            sa.and_(
                ContestParticipant.last_scored_at == last_scored_at,
                ContestParticipant.user_id < user_id,
            ),
        )
    return sa.or_(ContestParticipant.score > score, sa.and_(same_score, tie))


async def viewer_standing(
    session: AsyncSession, contest: Contest, user_id: uuid.UUID
) -> ViewerStanding:
    """The user's standing: the final rank once finalised, else 1 + the number
    of participants strictly ahead in the ranking order."""
    row = (
        await session.execute(
            sa.select(
                ContestParticipant.score,
                ContestParticipant.entry_count,
                ContestParticipant.last_scored_at,
                ContestParticipant.final_rank,
                ContestParticipant.is_winner,
            ).where(
                ContestParticipant.contest_id == contest.id, ContestParticipant.user_id == user_id
            )
        )
    ).first()
    if row is None:
        return NOT_JOINED
    if contest.finalized_at is not None and row.final_rank is not None:
        rank = int(row.final_rank)
    else:
        ahead = await session.scalar(
            sa.select(sa.func.count())
            .select_from(ContestParticipant)
            .where(
                ContestParticipant.contest_id == contest.id,
                _ahead_of(float(row.score), row.last_scored_at, user_id),
            )
        )
        rank = 1 + int(ahead or 0)
    return ViewerStanding(
        joined=True,
        score=float(row.score),
        entry_count=int(row.entry_count),
        rank=rank,
        is_winner=bool(row.is_winner) and contest.finalized_at is not None,
    )


def ranking_order() -> tuple[Any, ...]:
    """``ORDER BY`` of the live ranking (``ix_contest_participants_leaderboard``)."""
    return (
        ContestParticipant.score.desc(),
        ContestParticipant.last_scored_at.asc().nulls_last(),
        ContestParticipant.user_id,
    )


def public_user_object(brief: auth_service.UserBrief | None) -> dict[str, Any] | None:
    """The public user object ``{id, username, display_name, avatar_url}`` of an
    active user, else ``None``."""
    if brief is None or not brief.is_active or brief.username is None:
        return None
    return {
        "id": str(brief.id),
        "username": brief.username,
        "display_name": brief.display_name,
        "avatar_url": brief.avatar_url,
    }


async def shown_users(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Public user objects of the users that may appear by name on public
    standings: active and not hiding from leaderboards. Others are absent."""
    wanted = set(user_ids)
    briefs = await auth_service.get_user_briefs(session, wanted)
    preferences = await settings_service.privacy_preferences(session, wanted)
    shown: dict[uuid.UUID, dict[str, Any]] = {}
    for user_id in wanted:
        user = public_user_object(briefs.get(user_id))
        if user is not None and preferences[user_id].show_in_leaderboards:
            shown[user_id] = user
    return shown


async def load_leaderboard(
    session: AsyncSession, contest: Contest, *, limit: int
) -> dict[str, Any]:
    """The shared (cacheable) part of a leaderboard: ``{"items", "finalized"}``.

    Items are the first ``limit`` participants: final ranks once finalised,
    else positions in the live ranking order. ``user`` is the public user
    object, or ``None`` for users who are not active or hide from
    leaderboards (their id is not stored). Viewer-specific rules (blocks,
    ``me``) are applied per request, never here.
    """
    finalized = contest.finalized_at is not None
    order = (
        (ContestParticipant.final_rank.asc().nulls_last(), *ranking_order())
        if finalized
        else ranking_order()
    )
    rows = (
        await session.execute(
            sa.select(
                ContestParticipant.user_id,
                ContestParticipant.score,
                ContestParticipant.entry_count,
                ContestParticipant.final_rank,
                ContestParticipant.is_winner,
            )
            .where(ContestParticipant.contest_id == contest.id)
            .order_by(*order)
            .limit(limit)
        )
    ).all()
    users = await shown_users(session, [row.user_id for row in rows])
    items = [
        {
            "rank": int(row.final_rank) if finalized and row.final_rank else position,
            "user": users.get(row.user_id),
            "score": float(row.score),
            "entry_count": int(row.entry_count),
            "is_winner": bool(row.is_winner) and finalized,
        }
        for position, row in enumerate(rows, start=1)
    ]
    return {"items": items, "finalized": finalized}


# --- Own entries -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OwnEntry:
    """One of the caller's entries with its observation card (if still present)."""

    observation_id: uuid.UUID
    status: EntryStatus
    points: float
    created_at: datetime
    entry_id: uuid.UUID
    card: observations_service.ObservationCard | None


async def list_own_entries(
    session: AsyncSession,
    contest_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[OwnEntry], str | None]:
    """The user's entries in a contest, newest first (keyset on created_at, id)."""
    after = codec.decode_optional(cursor, scope=ENTRIES_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(
        ContestEntry.id,
        ContestEntry.observation_id,
        ContestEntry.status,
        ContestEntry.points,
        ContestEntry.created_at,
    ).where(ContestEntry.contest_id == contest_id, ContestEntry.user_id == user_id)
    if after is not None:
        query = query.where(
            keyset_condition(
                (ContestEntry.created_at.expression, ContestEntry.id.expression),
                after,
                descending=True,
            )
        )
    rows = (
        await session.execute(
            query.order_by(ContestEntry.created_at.desc(), ContestEntry.id.desc()).limit(limit + 1)
        )
    ).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=ENTRIES_CURSOR_SCOPE,
        key=lambda row: (row.created_at, row.id),
    )
    cards = await observations_service.observation_cards(
        session, [row.observation_id for row in page]
    )
    return [
        OwnEntry(
            observation_id=row.observation_id,
            status=EntryStatus(row.status),
            points=float(row.points),
            created_at=row.created_at,
            entry_id=row.id,
            card=cards.get(row.observation_id),
        )
        for row in page
    ], next_cursor


# --- Joining -----------------------------------------------------------------------------------


async def lock_joinable_contest(session: AsyncSession, slug: str) -> Contest:
    """The contest with ``slug`` locked ``FOR SHARE`` (status checked under the
    lock); 404 ``contest_not_found`` for drafts and unknown slugs, 409
    ``contest_closed`` unless it is scheduled or active."""
    contest = await session.scalar(
        sa.select(Contest)
        .where(Contest.slug == slug, Contest.status != ContestStatus.DRAFT)
        .options(defer(Contest.region))
        .with_for_update(read=True)
    )
    if contest is None:
        raise ContestNotFoundError
    if contest.status not in JOINABLE_STATUSES or contest.finalized_at is not None:
        raise ContestClosedError
    return contest


# --- Administration ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AdminContest:
    """A contest as moderators see it (any status, with its region)."""

    contest: Contest
    categories: tuple[str, ...]
    region: dict[str, Any] | None
    participant_count: int
    cover_url: str | None


def _admin_query() -> sa.Select[Contest]:
    return sa.select(Contest).options(selectinload(Contest.categories))


async def _admin_view(session: AsyncSession, contest: Contest) -> AdminContest:
    return (await _admin_views(session, [contest]))[0]


async def _admin_views(session: AsyncSession, contests: Sequence[Contest]) -> list[AdminContest]:
    counts = await participant_counts(session, [contest.id for contest in contests])
    covers = await public_media_urls(
        session, [contest.cover_media_id for contest in contests if contest.cover_media_id]
    )
    views: list[AdminContest] = []
    for contest in contests:
        shape = to_shape(contest.region) if contest.region is not None else None
        cover = covers.get(contest.cover_media_id) if contest.cover_media_id else None
        views.append(
            AdminContest(
                contest=contest,
                categories=tuple(sorted(category.category_code for category in contest.categories)),
                region=region_geojson(shape) if isinstance(shape, MultiPolygon) else None,
                participant_count=counts.get(contest.id, 0),
                cover_url=cover.display_url if cover is not None else None,
            )
        )
    return views


async def list_admin_contests(
    session: AsyncSession, *, limit: int, codec: CursorCodec, cursor: str | None = None
) -> tuple[list[AdminContest], str | None]:
    """Every contest (any status), newest first (keyset on created_at, id)."""
    after = codec.decode_optional(cursor, scope=ADMIN_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = _admin_query()
    if after is not None:
        query = query.where(
            keyset_condition(
                (Contest.created_at.expression, Contest.id.expression), after, descending=True
            )
        )
    rows = (
        await session.scalars(
            query.order_by(Contest.created_at.desc(), Contest.id.desc()).limit(limit + 1)
        )
    ).all()
    page, next_cursor = paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=ADMIN_CURSOR_SCOPE,
        key=lambda contest: (contest.created_at, contest.id),
    )
    return await _admin_views(session, page), next_cursor


async def get_admin_contest(session: AsyncSession, contest_id: uuid.UUID) -> AdminContest:
    contest = await session.scalar(_admin_query().where(Contest.id == contest_id))
    if contest is None:
        raise ContestNotFoundError
    return await _admin_view(session, contest)


async def _lock_admin_contest(session: AsyncSession, contest_id: uuid.UUID) -> Contest:
    contest = await session.scalar(
        _admin_query()
        .where(Contest.id == contest_id)
        .with_for_update(of=Contest)
        .execution_options(populate_existing=True)
    )
    if contest is None:
        raise ContestNotFoundError
    return contest


async def check_categories(session: AsyncSession, codes: Iterable[str]) -> list[str]:
    """``codes`` without duplicates; 422 ``unknown_category`` for an unknown code."""
    unique = list(dict.fromkeys(codes))
    for code in unique:
        if not await species_service.category_exists(session, code):
            raise UnknownCategoryError
    return unique


async def eligible_cover_media(session: AsyncSession, observation_id: uuid.UUID) -> uuid.UUID:
    """The photo (media id) of a verified, public, non-deleted observation; else
    422 ``observation_not_eligible``."""
    facts = (await observations_service.get_projection_facts(session, [observation_id])).get(
        observation_id
    )
    if (
        facts is None
        or facts.is_deleted
        or facts.status is not ObservationStatus.VERIFIED
        or facts.visibility is not ContentVisibility.PUBLIC
    ):
        raise ObservationNotEligibleError
    return facts.media_id


def _check_schedule(starts_at: datetime, ends_at: datetime) -> None:
    if ends_at <= starts_at:
        raise InvalidScheduleError


async def _check_prize(session: AsyncSession, badge_id: uuid.UUID | None) -> None:
    if badge_id is not None and not await badges_service.badge_exists(session, badge_id):
        raise UnknownBadgeError


def _slug_conflict(error: IntegrityError) -> bool:
    return violated_constraint(error) == SLUG_CONSTRAINT


async def _flush_slug(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        if _slug_conflict(exc):
            raise SlugTakenError from None
        raise


async def create_contest(
    session: AsyncSession,
    data: ContestCreateIn,
    *,
    created_by_id: uuid.UUID,
    settings: ContestSettings,
) -> AdminContest:
    """Create a draft contest after validating every field (see the schemas)."""
    _check_schedule(data.starts_at, data.ends_at)
    categories = await check_categories(session, data.categories)
    await _check_prize(session, data.prize_badge_id)
    region = (
        (await check_region(session, data.region, settings=settings)).element
        if data.region is not None
        else None
    )
    cover = (
        await eligible_cover_media(session, data.cover_observation_id)
        if data.cover_observation_id is not None
        else None
    )
    if await session.scalar(sa.select(sa.literal(True)).where(Contest.slug == data.slug)):
        raise SlugTakenError
    contest = Contest(
        slug=data.slug,
        title=data.title,
        description=data.description,
        rules_text=data.rules_text,
        scoring_rule=data.scoring_rule,
        region_name=data.region_name,
        region=region,
        endemic_only=data.endemic_only,
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        status=ContestStatus.DRAFT,
        prize_badge_id=data.prize_badge_id,
        cover_media_id=cover,
        max_entries_per_user=data.max_entries_per_user,
        created_by_id=created_by_id,
        categories=[ContestCategory(category_code=code) for code in categories],
    )
    session.add(contest)
    await _flush_slug(session)
    return await get_admin_contest(session, contest.id)


async def update_contest(
    session: AsyncSession,
    contest_id: uuid.UUID,
    data: ContestUpdateIn,
    *,
    now: datetime,
    settings: ContestSettings,
) -> AdminContest:
    """Change a draft or scheduled contest (only the fields sent; ``null`` clears
    an optional field); 409 ``contest_locked`` otherwise.

    The rule fields (:data:`RULE_FIELDS`) of a scheduled contest may change
    only while neither the current nor the new start can precede an
    observation: both later than ``now`` plus the ``observed_at`` allowance
    for device clocks. Then no observation can be an entry yet, so nothing
    needs rescoring. The contest row is locked ``FOR UPDATE``.
    """
    contest = await _lock_admin_contest(session, contest_id)
    if contest.status not in {ContestStatus.DRAFT, ContestStatus.SCHEDULED}:
        raise ContestLockedError
    sent = data.model_fields_set
    starts_at = data.starts_at if "starts_at" in sent and data.starts_at else contest.starts_at
    ends_at = data.ends_at if "ends_at" in sent and data.ends_at else contest.ends_at
    if sent & RULE_FIELDS and contest.status is ContestStatus.SCHEDULED:
        # No observation can have observed_at at or after this instant yet.
        latest_observation = now + observations_service.OBSERVED_AT_MAX_AHEAD
        if min(contest.starts_at, starts_at) <= latest_observation:
            raise ContestLockedError
    _check_schedule(starts_at, ends_at)
    contest.starts_at, contest.ends_at = starts_at, ends_at
    _apply_plain_fields(contest, data)
    await _apply_checked_fields(session, contest, data, settings=settings)
    await session.flush()
    return await get_admin_contest(session, contest.id)


def _apply_plain_fields(contest: Contest, data: ContestUpdateIn) -> None:
    """The sent fields that need no lookup (non-nullable ones are never null here)."""
    sent = data.model_fields_set
    for name in (
        "title",
        "description",
        "rules_text",
        "region_name",
        "scoring_rule",
        "endemic_only",
        "max_entries_per_user",
    ):
        if name in sent:
            setattr(contest, name, getattr(data, name))


async def _apply_checked_fields(
    session: AsyncSession, contest: Contest, data: ContestUpdateIn, *, settings: ContestSettings
) -> None:
    """The sent fields validated against other data (categories, region, prize, cover)."""
    sent = data.model_fields_set
    if "categories" in sent:
        codes = await check_categories(session, data.categories or [])
        contest.categories = [ContestCategory(category_code=code) for code in codes]
    if "region" in sent:
        contest.region = (
            (await check_region(session, data.region, settings=settings)).element
            if data.region is not None
            else None
        )
    if "prize_badge_id" in sent:
        await _check_prize(session, data.prize_badge_id)
        contest.prize_badge_id = data.prize_badge_id
    if "cover_observation_id" in sent:
        contest.cover_media_id = (
            await eligible_cover_media(session, data.cover_observation_id)
            if data.cover_observation_id is not None
            else None
        )


async def publish_contest(
    session: AsyncSession, contest_id: uuid.UUID, *, now: datetime
) -> AdminContest:
    """Draft -> scheduled (idempotent for a scheduled contest). A start already
    passed is fine (the lifecycle task activates it); an end already passed is
    422 ``invalid_schedule``; any other status is 409 ``contest_not_draft``."""
    contest = await _lock_admin_contest(session, contest_id)
    if contest.status is ContestStatus.SCHEDULED:
        return await _admin_view(session, contest)
    if contest.status is not ContestStatus.DRAFT:
        raise ContestNotDraftError
    if contest.ends_at <= now:
        msg = "The contest has already ended."
        raise InvalidScheduleError(msg)
    contest.status = ContestStatus.SCHEDULED
    await session.flush()
    return await _admin_view(session, contest)


async def archive_contest(session: AsyncSession, contest_id: uuid.UUID) -> AdminContest:
    """Finished and finalised -> archived (idempotent); else 409 ``contest_not_finalized``."""
    contest = await _lock_admin_contest(session, contest_id)
    if contest.status is ContestStatus.ARCHIVED:
        return await _admin_view(session, contest)
    if contest.status is not ContestStatus.FINISHED or contest.finalized_at is None:
        raise ContestNotFinalizedError
    contest.status = ContestStatus.ARCHIVED
    await session.flush()
    return await _admin_view(session, contest)


# --- Winners -----------------------------------------------------------------------------------


async def winners_of(session: AsyncSession, contest_id: uuid.UUID) -> list[scoring.RankedStanding]:
    """The winners of a finalised contest in rank order (empty before finalisation)."""
    rows = await session.execute(
        sa.select(
            ContestParticipant.user_id, ContestParticipant.final_rank, ContestParticipant.score
        )
        .where(
            ContestParticipant.contest_id == contest_id,
            ContestParticipant.is_winner,
            ContestParticipant.final_rank.is_not(None),
        )
        .order_by(ContestParticipant.final_rank)
    )
    return [
        scoring.RankedStanding(
            user_id=row.user_id, rank=int(row.final_rank), score=float(row.score), is_winner=True
        )
        for row in rows
    ]


def winners_summary(
    contest_id: uuid.UUID,
    finalized_at: datetime,
    winners: Sequence[scoring.RankedStanding],
) -> dict[str, Any]:
    """The ``events.winners_summary`` document: ids, ranks and scores, never names."""
    return {
        "contest_id": str(contest_id),
        "finalized_at": finalized_at.isoformat(),
        "winners": [
            {"rank": winner.rank, "user_id": str(winner.user_id), "score": winner.score}
            for winner in winners
        ],
    }


async def summary_for_link(session: AsyncSession, contest_id: uuid.UUID | None) -> dict[str, Any]:
    """The winners summary an event linked to ``contest_id`` carries now: the
    contest's winners once it is finalised, ``{}`` otherwise.

    Locks the contest ``FOR SHARE``, so a finalisation in progress commits
    first and its winners are read.
    """
    if contest_id is None:
        return {}
    row = (
        await session.execute(
            sa.select(Contest.id, Contest.finalized_at)
            .where(Contest.id == contest_id)
            .with_for_update(read=True)
        )
    ).first()
    if row is None or row.finalized_at is None:
        return {}
    return winners_summary(row.id, row.finalized_at, await winners_of(session, row.id))


async def contest_exists(session: AsyncSession, contest_id: uuid.UUID) -> bool:
    found = await session.scalar(sa.select(sa.literal(True)).where(Contest.id == contest_id))
    return bool(found)


def finalize_grace(settings: ContestSettings) -> timedelta:
    """How long after ``ends_at`` a finished contest is finalised."""
    return timedelta(hours=settings.finalize_grace_hours)


def as_mapping(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """A JSON object as a plain dict (``{}`` for anything else)."""
    return dict(value) if isinstance(value, Mapping) else {}
