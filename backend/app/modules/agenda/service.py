"""Agenda (personal discovery journal) use cases.

The journal is a projection of verified observations (``journal_entries``),
written by the ``agenda`` event consumer (:mod:`app.modules.agenda.consumers`)
and read by the journal endpoints. Services receive an
:class:`~sqlalchemy.ext.asyncio.AsyncSession` and never commit; the consumer
or the router owns the transaction. Other modules are used only through
their service interfaces (observations, species, social, settings).

Writing (consumer)
------------------
:func:`record_verified` inserts the entry of a verified observation
(``ON CONFLICT (observation_id) DO NOTHING``: a redelivered event adds
nothing) and :func:`remove_observation` deletes it. Both then re-elect the
first sighting of the (user, species) pair (:func:`reelect_first_sighting`):
the entry with the smallest ``(observed_at, observation_id)`` carries
``is_first_of_species``. Every write to the entries of one (user, species)
pair happens under the same transaction-scoped advisory lock
(:func:`lock_species_journal`), taken before the first row is touched, so
concurrent verifications and deletions of one species serialise and can
neither deadlock nor elect two first sightings (the partial unique index
``uq_journal_entries_first_species`` is the last guard). An earlier
observation verified later takes the flag over; deleting the first sighting
passes it on to the next one.

Reading (endpoints)
-------------------
:func:`journal_scope` decides what a viewer may see of a user's journal:
the owner sees every entry; anyone else needs
:func:`app.modules.social.service.can_view_profile` and the owner's
``show_journal_publicly`` (else 404 ``user_not_found``, never revealing
that the user exists) and then sees ``public`` entries, plus
``followers`` entries when they are an accepted follower; ``private``
entries never. The visibility filter is part of the SQL query, before
keyset pagination (:func:`list_entries`, cursor scope
:data:`JOURNAL_CURSOR_SCOPE`, key ``observed_at DESC, id DESC``).
:func:`present_entries` drops entries whose observation is no longer
verified and live (a deletion whose event the consumer has not processed
yet) or whose current content visibility the viewer may not see.
:func:`summarize` is the taxonomic inventory: totals and per-category
species tallies over the visible entries.

"First sighting" is relative to what the viewer sees. The stored
``is_first_of_species`` flag is elected over ALL of the owner's entries,
private and followers-only ones included, so only the owner sees it. For
anyone else the first sighting of a species is the earliest
``(observed_at, observation_id)`` entry among the VISIBLE ones
(:func:`_first_visible_sql`, computed in SQL): a hidden earlier sighting
neither clears the flag of the earliest visible one nor lowers the
summary's ``first_sightings``, so neither reveals that it exists.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.enums import ContentVisibility
from app.core.errors import NotFoundError
from app.core.orm import uuid7
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.modules.agenda.models import JournalEntry
from app.modules.observations import service as observations_service
from app.modules.observations.enums import ObservationStatus
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

# Cursor scope of the journal listings (sort key: observed_at, id; both descending).
JOURNAL_CURSOR_SCOPE: Final = "journal"
# At most this many species per category in a journal summary.
SUMMARY_SPECIES_PER_CATEGORY_MAX: Final = 500
# Prefix of the advisory lock key of a (user, species) journal.
_LOCK_KEY_PREFIX: Final = "journal"
# What the owner sees of their own journal.
OWNER_VISIBILITIES: Final = frozenset(ContentVisibility)


class UserNotFoundError(NotFoundError):
    """The user does not exist, is not active, or hides this resource from the viewer."""

    default_code = "user_not_found"
    default_detail = "The user was not found."


# --- Values ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class JournalEntryRow:
    """One journal entry (``visibility``: the content visibility when it was verified)."""

    id: uuid.UUID
    user_id: uuid.UUID
    observation_id: uuid.UUID
    species_id: uuid.UUID
    category_code: str
    observed_at: datetime
    visibility: ContentVisibility
    is_first_of_species: bool


@dataclass(frozen=True, slots=True)
class JournalKey:
    """The (user, species) journal an entry belongs to."""

    user_id: uuid.UUID
    species_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class JournalScope:
    """What a viewer may see of ``owner_id``'s journal."""

    owner_id: uuid.UUID
    is_owner: bool
    visibilities: frozenset[ContentVisibility]


@dataclass(frozen=True, slots=True)
class JournalItem:
    """A visible entry with the current public view of its observation."""

    entry: JournalEntryRow
    card: observations_service.ObservationCard


@dataclass(frozen=True, slots=True)
class SpeciesTally:
    """How often a species appears in the (visible) journal and since when."""

    species: species_service.SpeciesBrief
    observations: int
    first_observed_at: datetime


@dataclass(frozen=True, slots=True)
class CategoryTally:
    """One category of the inventory; ``species`` holds at most
    :data:`SUMMARY_SPECIES_PER_CATEGORY_MAX` entries, earliest first.

    ``name_tr``/``name_en`` are ``None`` for a category that is no longer
    active (its entries stay in the journal)."""

    category_code: str
    name_tr: str | None
    name_en: str | None
    observations: int
    unique_species: int
    species: list[SpeciesTally]


@dataclass(frozen=True, slots=True)
class JournalTotals:
    observations: int
    unique_species: int
    first_sightings: int
    endemic_species: int


@dataclass(frozen=True, slots=True)
class JournalSummary:
    totals: JournalTotals
    categories: list[CategoryTally]


# --- Writing (consumer) ---------------------------------------------------------------------


def species_lock_key(user_id: uuid.UUID, species_id: uuid.UUID) -> str:
    """The text hashed into the advisory lock of a (user, species) journal."""
    return f"{_LOCK_KEY_PREFIX}:{user_id}:{species_id}"


async def lock_species_journal(
    session: AsyncSession, user_id: uuid.UUID, species_id: uuid.UUID
) -> None:
    """Take the transaction-scoped advisory lock of the (user, species) journal.

    ``pg_advisory_xact_lock(hashtextextended('journal:<user>:<species>', 0))``;
    released when the caller's transaction ends.
    """
    key = sa.func.hashtextextended(
        sa.bindparam("journal_lock_key", species_lock_key(user_id, species_id), type_=sa.Text()),
        0,
    )
    await session.execute(sa.select(sa.func.pg_advisory_xact_lock(key)))


async def reelect_first_sighting(
    session: AsyncSession, user_id: uuid.UUID, species_id: uuid.UUID
) -> uuid.UUID | None:
    """Mark exactly the earliest entry of the (user, species) pair as the first sighting.

    The earliest entry F is the one with the smallest ``(observed_at,
    observation_id)``. First every other flagged entry is cleared, then F is
    flagged, in this order (never one statement that moves the flag, which
    could transiently violate ``uq_journal_entries_first_species``). The
    caller holds :func:`lock_species_journal`. Returns F's id, or ``None``
    when the pair has no entry left.
    """
    first_id: uuid.UUID | None = await session.scalar(
        sa.select(JournalEntry.id)
        .where(JournalEntry.user_id == user_id, JournalEntry.species_id == species_id)
        .order_by(JournalEntry.observed_at, JournalEntry.observation_id)
        .limit(1)
    )
    if first_id is None:
        return None
    await session.execute(
        sa.update(JournalEntry)
        .where(
            JournalEntry.user_id == user_id,
            JournalEntry.species_id == species_id,
            JournalEntry.is_first_of_species,
            JournalEntry.id != first_id,
        )
        .values(is_first_of_species=False)
        .execution_options(synchronize_session=False)
    )
    await session.execute(
        sa.update(JournalEntry)
        .where(JournalEntry.id == first_id, JournalEntry.is_first_of_species.is_(False))
        .values(is_first_of_species=True)
        .execution_options(synchronize_session=False)
    )
    return first_id


def is_journal_worthy(facts: observations_service.ProjectionFacts | None) -> bool:
    """Whether the observation belongs in its owner's journal now: it exists, is
    verified, not deleted, and its species (with the species' category) is known."""
    return (
        facts is not None
        and facts.status is ObservationStatus.VERIFIED
        and not facts.is_deleted
        and facts.species_id is not None
        and facts.category_code is not None
    )


async def record_verified(
    session: AsyncSession, facts: observations_service.ProjectionFacts
) -> bool:
    """Add the journal entry of a verified observation and re-elect the first sighting.

    ``facts`` come from :func:`~app.modules.observations.service.lock_projection_facts`
    in the caller's transaction and must pass :func:`is_journal_worthy`.
    The entry stores the verified species' category, the observation time
    and the content visibility at verification time. Returns whether this
    call inserted the entry (``False``: it already existed).
    """
    if not is_journal_worthy(facts) or facts.species_id is None or facts.category_code is None:
        msg = "only verified, live observations with a known species enter the journal"
        raise ValueError(msg)
    await lock_species_journal(session, facts.user_id, facts.species_id)
    inserted = await session.scalar(
        pg_insert(JournalEntry)
        .values(
            id=uuid7(),
            user_id=facts.user_id,
            observation_id=facts.observation_id,
            species_id=facts.species_id,
            category_code=facts.category_code,
            observed_at=facts.observed_at,
            visibility=facts.visibility,
            is_first_of_species=False,
        )
        .on_conflict_do_nothing(index_elements=[JournalEntry.observation_id])
        .returning(JournalEntry.id)
    )
    await reelect_first_sighting(session, facts.user_id, facts.species_id)
    return inserted is not None


async def remove_observation(session: AsyncSession, observation_id: uuid.UUID) -> JournalKey | None:
    """Delete the observation's journal entry (if any) and re-elect the first sighting.

    The (user, species) pair of an entry never changes, so it is read
    without a lock; the advisory lock is taken before the row is deleted.
    Returns the pair whose journal changed, or ``None`` when there was no
    entry (a missing entry is fine: order-tolerant removal).
    """
    row = (
        await session.execute(
            sa.select(JournalEntry.user_id, JournalEntry.species_id).where(
                JournalEntry.observation_id == observation_id
            )
        )
    ).first()
    if row is None:
        return None
    key = JournalKey(user_id=row.user_id, species_id=row.species_id)
    await lock_species_journal(session, key.user_id, key.species_id)
    deleted = await session.scalar(
        sa.delete(JournalEntry)
        .where(JournalEntry.observation_id == observation_id)
        .returning(JournalEntry.id)
        .execution_options(synchronize_session=False)
    )
    if deleted is None:
        # A concurrent removal deleted it while this one waited for the lock.
        return None
    await reelect_first_sighting(session, key.user_id, key.species_id)
    return key


async def sync_entry_visibility(
    session: AsyncSession, facts: observations_service.ProjectionFacts
) -> bool:
    """Make the journal entry's visibility the observation's current content visibility.

    ``UPDATE journal_entries SET visibility = :v WHERE observation_id = :id
    AND visibility <> :v``; a missing entry is fine (the verified handler
    inserts it with the visibility current then). ``facts`` come from
    :func:`~app.modules.observations.service.lock_projection_facts` in the
    caller's transaction. Returns whether the entry changed.
    """
    changed = await session.scalar(
        sa.update(JournalEntry)
        .where(
            JournalEntry.observation_id == facts.observation_id,
            JournalEntry.visibility != facts.visibility,
        )
        .values(visibility=facts.visibility)
        .returning(JournalEntry.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None


async def erase_user_journal(session: AsyncSession, user_id: uuid.UUID, *, limit: int) -> int:
    """Delete at most ``limit`` journal entries of a deleted account; 0 when none is left.

    Every entry of the user goes, so no first sighting needs re-electing.
    """
    victims = (
        sa.select(JournalEntry.id)
        .where(JournalEntry.user_id == user_id)
        .order_by(JournalEntry.id)
        .limit(limit)
        .scalar_subquery()
    )
    deleted = await session.execute(
        sa.delete(JournalEntry)
        .where(JournalEntry.id.in_(victims))
        .returning(JournalEntry.id)
        .execution_options(synchronize_session=False)
    )
    return len(deleted.all())


# --- Reading (endpoints) --------------------------------------------------------------------


async def journal_scope(
    session: AsyncSession, *, viewer_id: uuid.UUID | None, owner_id: uuid.UUID
) -> JournalScope:
    """What ``viewer_id`` (``None``: anonymous) may see of ``owner_id``'s journal.

    Raises :class:`UserNotFoundError` when the viewer may not see it at all
    (see the module docstring).
    """
    if viewer_id is not None and viewer_id == owner_id:
        return JournalScope(owner_id=owner_id, is_owner=True, visibilities=OWNER_VISIBILITIES)
    if not await social_service.can_view_profile(session, viewer_id, owner_id):
        raise UserNotFoundError
    preferences = (await settings_service.privacy_preferences(session, [owner_id]))[owner_id]
    if not preferences.show_journal_publicly:
        raise UserNotFoundError
    visibilities = {ContentVisibility.PUBLIC}
    if viewer_id is not None and await social_service.is_accepted_follower(
        session, viewer_id, owner_id
    ):
        visibilities.add(ContentVisibility.FOLLOWERS)
    return JournalScope(owner_id=owner_id, is_owner=False, visibilities=frozenset(visibilities))


def _scope_filter(scope: JournalScope) -> list[sa.ColumnElement[bool]]:
    clauses: list[sa.ColumnElement[bool]] = [JournalEntry.user_id == scope.owner_id]
    if scope.visibilities != OWNER_VISIBILITIES:
        clauses.append(JournalEntry.visibility.in_(sorted(scope.visibilities)))
    return clauses


def _first_visible_sql(scope: JournalScope) -> sa.ColumnElement[bool]:
    """Whether the outer journal entry is the first sighting of its species among
    the entries ``scope`` may see: no visible entry of the same user and species
    is earlier in ``(observed_at, observation_id)``.

    One index probe per row (``ix_journal_entries_user_id_species_id``); only
    used for other viewers (the owner sees the stored flag).
    """
    earlier = aliased(JournalEntry)
    return ~sa.exists().where(
        earlier.user_id == JournalEntry.user_id,
        earlier.species_id == JournalEntry.species_id,
        earlier.visibility.in_(sorted(scope.visibilities)),
        sa.tuple_(earlier.observed_at, earlier.observation_id)
        < sa.tuple_(JournalEntry.observed_at, JournalEntry.observation_id),
    )


def _first_of_species_column(scope: JournalScope) -> sa.ColumnElement[bool]:
    """The ``is_first_of_species`` the scope's viewer is shown (see the module docstring)."""
    if scope.is_owner:
        return JournalEntry.is_first_of_species.expression
    return _first_visible_sql(scope).label("is_first_of_species")


def _entry_row(row: Any) -> JournalEntryRow:
    return JournalEntryRow(
        id=row.id,
        user_id=row.user_id,
        observation_id=row.observation_id,
        species_id=row.species_id,
        category_code=row.category_code,
        observed_at=row.observed_at,
        visibility=ContentVisibility(row.visibility),
        is_first_of_species=row.is_first_of_species,
    )


async def list_entries(
    session: AsyncSession,
    scope: JournalScope,
    *,
    category_code: str | None,
    species_id: uuid.UUID | None,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[JournalEntryRow], str | None]:
    """The scope's entries, newest observation first (``observed_at DESC, id DESC``).

    The visibility filter of the scope and the optional category/species
    filters are applied in SQL before keyset pagination. For other viewers
    ``is_first_of_species`` is the first sighting among the visible entries
    (module docstring). A tampered or foreign cursor is 422 ``invalid_cursor``.
    """
    after = codec.decode_optional(cursor, scope=JOURNAL_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = sa.select(
        JournalEntry.id,
        JournalEntry.user_id,
        JournalEntry.observation_id,
        JournalEntry.species_id,
        JournalEntry.category_code,
        JournalEntry.observed_at,
        JournalEntry.visibility,
        _first_of_species_column(scope),
    ).where(*_scope_filter(scope))
    if category_code is not None:
        query = query.where(JournalEntry.category_code == category_code)
    if species_id is not None:
        query = query.where(JournalEntry.species_id == species_id)
    if after is not None:
        query = query.where(
            keyset_condition(
                (JournalEntry.observed_at.expression, JournalEntry.id.expression),
                after,
                descending=True,
            )
        )
    query = query.order_by(JournalEntry.observed_at.desc(), JournalEntry.id.desc()).limit(limit + 1)
    rows = [_entry_row(row) for row in await session.execute(query)]
    return paginate(
        rows,
        limit=limit,
        codec=codec,
        scope=JOURNAL_CURSOR_SCOPE,
        key=lambda entry: (entry.observed_at, entry.id),
    )


async def present_entries(
    session: AsyncSession, scope: JournalScope, entries: Sequence[JournalEntryRow]
) -> list[JournalItem]:
    """``entries`` with their observation cards, minus those no longer shown.

    Dropped: entries whose observation is missing, deleted or no longer
    verified (its removal event is still on its way) and, for other viewers,
    entries whose observation's current content visibility is outside the
    scope. Order is kept.
    """
    cards = await observations_service.observation_cards(
        session, [entry.observation_id for entry in entries]
    )
    items: list[JournalItem] = []
    for entry in entries:
        card = cards.get(entry.observation_id)
        if card is None or card.is_deleted or card.status is not ObservationStatus.VERIFIED:
            continue
        if not scope.is_owner and card.visibility not in scope.visibilities:
            continue
        items.append(JournalItem(entry=entry, card=card))
    return items


async def _category_names(
    session: AsyncSession,
) -> tuple[list[str], dict[str, tuple[str | None, str | None]]]:
    """Active category codes in display order and their names."""
    categories = await species_service.cached_categories(session)
    order = [category.code for category in categories]
    names: dict[str, tuple[str | None, str | None]] = {
        category.code: (category.name_tr, category.name_en) for category in categories
    }
    return order, names


def _ordered_codes(present: Iterable[str], display_order: Sequence[str]) -> list[str]:
    """Codes in ``present``: active categories in display order, then the rest by code."""
    remaining = set(present)
    ordered = [code for code in display_order if code in remaining]
    ordered.extend(sorted(remaining.difference(ordered)))
    return ordered


async def summarize(session: AsyncSession, scope: JournalScope) -> JournalSummary:
    """The taxonomic inventory of the entries in ``scope`` (spec 3.5).

    Totals: entries, distinct species, first sightings and distinct endemic
    species. The owner's first sightings are the stored flags; another
    viewer's are the first visible sighting of every visible species (one
    per species, module docstring), so a hidden earlier sighting is not
    revealed by the count. Per category (``taxon_categories.sort_order``; categories no
    longer active follow by code): entries, distinct species and at most
    :data:`SUMMARY_SPECIES_PER_CATEGORY_MAX` species with their entry count
    and first observation time, earliest first. A user's distinct species
    are bounded by the encyclopedia, so the per-species aggregate is read
    whole and the totals are exact.
    """
    rows = (
        await session.execute(
            sa.select(
                JournalEntry.category_code,
                JournalEntry.species_id,
                sa.func.count().label("observations"),
                sa.func.min(JournalEntry.observed_at).label("first_observed_at"),
                sa.func.count().filter(JournalEntry.is_first_of_species).label("first_sightings"),
            )
            .where(*_scope_filter(scope))
            .group_by(JournalEntry.category_code, JournalEntry.species_id)
        )
    ).all()
    per_category: dict[str, list[tuple[uuid.UUID, int, datetime]]] = defaultdict(list)
    species_ids: set[uuid.UUID] = set()
    observations = first_sightings = 0
    for row in rows:
        per_category[row.category_code].append(
            (row.species_id, int(row.observations), row.first_observed_at)
        )
        species_ids.add(row.species_id)
        observations += int(row.observations)
        first_sightings += int(row.first_sightings)
    if not scope.is_owner:
        # Every visible species has exactly one first visible sighting.
        first_sightings = len(species_ids)

    facts = await species_service.rarity_facts(session, species_ids)
    endemic = sum(1 for species_id in species_ids if (f := facts.get(species_id)) and f.is_endemic)
    shown: dict[str, list[tuple[uuid.UUID, int, datetime]]] = {
        code: sorted(tallies, key=lambda tally: (tally[2], tally[0]))[
            :SUMMARY_SPECIES_PER_CATEGORY_MAX
        ]
        for code, tallies in per_category.items()
    }
    briefs = await species_service.get_species_briefs(
        session, {tally[0] for tallies in shown.values() for tally in tallies}
    )
    display_order, names = await _category_names(session) if per_category else ([], {})
    categories: list[CategoryTally] = []
    for code in _ordered_codes(per_category, display_order):
        name_tr, name_en = names.get(code, (None, None))
        tallies = per_category[code]
        categories.append(
            CategoryTally(
                category_code=code,
                name_tr=name_tr,
                name_en=name_en,
                observations=sum(tally[1] for tally in tallies),
                unique_species=len(tallies),
                species=[
                    SpeciesTally(
                        species=briefs[species_id],
                        observations=count,
                        first_observed_at=first_observed_at,
                    )
                    for species_id, count, first_observed_at in shown[code]
                    if species_id in briefs
                ],
            )
        )
    return JournalSummary(
        totals=JournalTotals(
            observations=observations,
            unique_species=len(species_ids),
            first_sightings=first_sightings,
            endemic_species=endemic,
        ),
        categories=categories,
    )
