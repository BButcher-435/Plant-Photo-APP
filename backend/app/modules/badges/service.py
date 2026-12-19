"""Badges module: the catalogue, awards, awarding and the module's public interface.

Public interface for other modules (they never import
``app.modules.badges.models``):

* :func:`get_badge_briefs` -> :class:`BadgeBrief`: badges referenced by other
  modules' rows (a contest's prize badge), active or not;
* :func:`badge_exists`: validation of a badge reference (contest admin).

The rest serves this module's router and consumer: the active catalogue,
award listings (newest first, revoked awards excluded, contest awards of
users hidden from leaderboards shown to the owner only), the facts the rule
engine evaluates (:func:`discovery_stats`), the idempotent award insert that
records ``badge.awarded`` in the caller's transaction (:func:`grant_awards`)
and the moderator operations (create, update, revoke).

Awards are achievements: nothing here deletes one. A moderator's revocation
sets ``revoked_at``/``revoked_by_id`` and keeps the row, so the unique
``(user_id, badge_id, context_key)`` keeps blocking a re-award; listings
skip revoked rows.

Icon URLs are built with ``object_storage.public_url`` (the public bucket)
and need the initialised ``object_storage`` (API and worker processes); keys
under ``uploads/`` or ``ingested/`` are refused on write and never served.

Services receive an :class:`~sqlalchemy.ext.asyncio.AsyncSession` and never
commit; the caller owns the transaction.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import violated_constraint
from app.core.enums import ContentVisibility
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.pagination import CursorCodec, keyset_condition, paginate
from app.core.storage import KeySpace, object_storage
from app.events.events import BadgeAwarded
from app.events.outbox import record_event
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.badges.enums import BadgeTier
from app.modules.badges.models import Badge, UserBadge
from app.modules.badges.rules import (
    CONTEST_FINALIZED,
    BadgeRuleRegistry,
    CandidateBadge,
    DiscoveryStats,
    EarnedBadge,
    RuleDefinitionError,
)
from app.modules.badges.schemas import BadgeCreateIn, BadgeUpdateIn
from app.modules.contests import service as contests_service
from app.modules.observations import service as observations_service
from app.modules.settings import service as settings_service
from app.modules.social import service as social_service
from app.modules.species import service as species_service

AWARDS_CURSOR_SCOPE: Final = "badges.awards"
_CODE_CONSTRAINT: Final = "uq_badges_code"
_UNSERVABLE_KEY_PREFIXES: Final = ("/", f"{KeySpace.UPLOADS}/", f"{KeySpace.INGESTED}/")
_UNSERVABLE_KEY_SEGMENTS: Final = frozenset({"", ".", ".."})
_ICON_KEY_MAX_LENGTH: Final = 512


# --- Errors ----------------------------------------------------------------------------------


class UserNotFoundError(NotFoundError):
    """The user does not exist, is not active, or hides this resource from the viewer."""

    default_code = "user_not_found"
    default_detail = "The user was not found."


class BadgeNotFoundError(NotFoundError):
    default_code = "badge_not_found"
    default_detail = "The badge was not found."


class AwardNotFoundError(NotFoundError):
    default_code = "award_not_found"
    default_detail = "The user has no such badge award."


class BadgeCodeTakenError(ConflictError):
    default_code = "badge_code_taken"
    default_detail = "A badge with this code already exists."


class InvalidBadgeRuleError(ValidationError):
    """The rule type is not registered or the parameters do not fit it.

    ``errors`` (problem extension) lists ``"<field>: <error type>"`` entries,
    never the submitted values.
    """

    default_code = "invalid_badge_rule"
    default_detail = "The badge rule type is unknown or its parameters are invalid."

    @classmethod
    def from_definition_error(cls, error: RuleDefinitionError) -> InvalidBadgeRuleError:
        return cls(str(error), extensions={"errors": list(error.problems)})


class InvalidIconKeyError(ValidationError):
    default_code = "invalid_icon_key"
    default_detail = (
        "icon_key must be the key of an object in the public bucket, never an upload "
        "or an ingested original, without surrounding whitespace."
    )


# --- Values ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BadgeBrief:
    """What other modules (and award listings) show of a badge."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    tier: BadgeTier
    icon_url: str | None
    is_active: bool


@dataclass(frozen=True, slots=True)
class BadgeView:
    """A whole catalogue entry (catalogue endpoint and moderators)."""

    id: uuid.UUID
    code: str
    name_tr: str
    name_en: str
    description_tr: str | None
    description_en: str | None
    tier: BadgeTier
    icon_key: str | None
    icon_url: str | None
    rule_type: str
    rule_params: Mapping[str, Any]
    is_repeatable: bool
    is_active: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class AwardRow:
    """A live (not revoked) award with its badge."""

    id: uuid.UUID
    user_id: uuid.UUID
    badge: BadgeBrief
    context_key: str
    contest_id: uuid.UUID | None
    awarded_at: datetime


@dataclass(frozen=True, slots=True)
class AwardScope:
    """Whose awards a viewer reads, and which (see :func:`award_scope`).

    ``non_contest_rule_types`` is ``None`` when every live award is listed.
    Otherwise only awards earned outside contests are: without a
    ``contest_id`` and of a badge whose rule type is among these (registered
    rules that no contest result triggers).
    """

    owner_id: uuid.UUID
    is_owner: bool
    non_contest_rule_types: frozenset[str] | None

    @property
    def shows_contest_awards(self) -> bool:
        return self.non_contest_rule_types is None


@dataclass(frozen=True, slots=True)
class PendingAward:
    """An award to insert for ``user_id`` (see :func:`grant_awards`)."""

    user_id: uuid.UUID
    badge_id: uuid.UUID
    badge_code: str
    context_key: str
    contest_id: uuid.UUID | None

    @classmethod
    def of(cls, user_id: uuid.UUID, earned: EarnedBadge) -> PendingAward:
        return cls(
            user_id=user_id,
            badge_id=earned.badge_id,
            badge_code=earned.badge_code,
            context_key=earned.context_key,
            contest_id=earned.contest_id,
        )


@dataclass(frozen=True, slots=True)
class NewAward:
    """An award inserted by :func:`grant_awards` (its ``badge.awarded`` is recorded)."""

    user_badge_id: uuid.UUID
    user_id: uuid.UUID
    badge_id: uuid.UUID
    badge_code: str
    context_key: str
    contest_id: uuid.UUID | None
    awarded_at: datetime


# --- Icons -----------------------------------------------------------------------------------


def is_servable_icon_key(key: str) -> bool:
    """Whether ``key`` may name a badge icon: not an upload, not an ingested original,
    not absolute, no surrounding whitespace, at most 512 characters.

    Every ``/``-separated segment must be a plain name: an empty, ``.`` or
    ``..`` segment or a backslash would let the public URL resolve outside the
    public bucket once a client normalises it (``<public>/../<other bucket>/...``)
    and would slip past the prefix check (``./ingested/...``).
    """
    return (
        bool(key)
        and len(key) <= _ICON_KEY_MAX_LENGTH
        and key == key.strip()
        and "\\" not in key
        and not any(segment in _UNSERVABLE_KEY_SEGMENTS for segment in key.split("/"))
        and not key.startswith(_UNSERVABLE_KEY_PREFIXES)
    )


def icon_url(icon_key: str | None) -> str | None:
    """Public URL of a badge icon (``None`` without one, or for a key never to serve)."""
    if icon_key is None or not is_servable_icon_key(icon_key):
        return None
    return object_storage.public_url(icon_key)


def _checked_icon_key(icon_key: str | None) -> str | None:
    if icon_key is not None and not is_servable_icon_key(icon_key):
        raise InvalidIconKeyError
    return icon_key


# --- Catalogue -------------------------------------------------------------------------------


def _brief(badge: Badge) -> BadgeBrief:
    return BadgeBrief(
        id=badge.id,
        code=badge.code,
        name_tr=badge.name_tr,
        name_en=badge.name_en,
        tier=BadgeTier(badge.tier),
        icon_url=icon_url(badge.icon_key),
        is_active=badge.is_active,
    )


def _view(badge: Badge) -> BadgeView:
    return BadgeView(
        id=badge.id,
        code=badge.code,
        name_tr=badge.name_tr,
        name_en=badge.name_en,
        description_tr=badge.description_tr,
        description_en=badge.description_en,
        tier=BadgeTier(badge.tier),
        icon_key=badge.icon_key,
        icon_url=icon_url(badge.icon_key),
        rule_type=badge.rule_type,
        rule_params=MappingProxyType(dict(badge.rule_params or {})),
        is_repeatable=badge.is_repeatable,
        is_active=badge.is_active,
        sort_order=badge.sort_order,
        created_at=badge.created_at,
        updated_at=badge.updated_at,
    )


_CATALOGUE_ORDER: Final = (Badge.sort_order, Badge.code)


async def get_badge_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, BadgeBrief]:
    """:class:`BadgeBrief` of every existing badge among ``ids`` (active or not)."""
    wanted = set(ids)
    if not wanted:
        return {}
    badges = await session.scalars(sa.select(Badge).where(Badge.id.in_(wanted)))
    return {badge.id: _brief(badge) for badge in badges}


async def badge_exists(session: AsyncSession, badge_id: uuid.UUID) -> bool:
    """Whether a badge with this id exists (active or not)."""
    found = await session.scalar(sa.select(sa.literal(True)).where(Badge.id == badge_id))
    return bool(found)


async def list_catalogue(session: AsyncSession) -> list[BadgeView]:
    """The active badges, by ``sort_order`` then ``code``."""
    badges = await session.scalars(
        sa.select(Badge).where(Badge.is_active).order_by(*_CATALOGUE_ORDER)
    )
    return [_view(badge) for badge in badges]


async def list_badges(session: AsyncSession) -> list[BadgeView]:
    """Every badge, active or not, by ``sort_order`` then ``code`` (moderators)."""
    badges = await session.scalars(sa.select(Badge).order_by(*_CATALOGUE_ORDER))
    return [_view(badge) for badge in badges]


def _candidate(row: Any) -> CandidateBadge:
    return CandidateBadge(
        id=row.id,
        code=row.code,
        rule_type=row.rule_type,
        rule_params=MappingProxyType(dict(row.rule_params or {})),
        is_repeatable=row.is_repeatable,
    )


_CANDIDATE_COLUMNS: Final = (
    Badge.id,
    Badge.code,
    Badge.rule_type,
    Badge.rule_params,
    Badge.is_repeatable,
)


async def active_candidates(session: AsyncSession) -> list[CandidateBadge]:
    """The active badges as rule-engine candidates, in catalogue order."""
    rows = await session.execute(
        sa.select(*_CANDIDATE_COLUMNS).where(Badge.is_active).order_by(*_CATALOGUE_ORDER)
    )
    return [_candidate(row) for row in rows]


async def get_candidate(session: AsyncSession, badge_id: uuid.UUID) -> CandidateBadge | None:
    """The badge ``badge_id`` as a candidate, active or not (contest prizes)."""
    row = (
        await session.execute(sa.select(*_CANDIDATE_COLUMNS).where(Badge.id == badge_id))
    ).one_or_none()
    return _candidate(row) if row is not None else None


# --- Awards ----------------------------------------------------------------------------------


async def award_scope(
    session: AsyncSession,
    *,
    viewer_id: uuid.UUID | None,
    owner_id: uuid.UUID,
    registry: BadgeRuleRegistry,
) -> AwardScope:
    """What ``viewer_id`` (``None``: anonymous) may see of ``owner_id``'s awards.

    Raises :class:`UserNotFoundError` unless the viewer is the owner or
    ``social.can_view_profile`` allows it. When the owner hides from
    leaderboards, other viewers get no award earned in a contest: a contest
    award (a prize names its contest, and ``awarded_at`` follows the
    contest's public ``finalized_at``) would point at the leaderboard row
    that gives the hidden user's rank and score. Left out are awards with a
    ``contest_id`` (prizes, ``contest_winner``) and awards of badges whose
    rule a contest result can trigger (``contest_wins_count``, plugins) or
    whose rule type is not registered (fail closed).
    """
    if viewer_id is not None and viewer_id == owner_id:
        return AwardScope(owner_id=owner_id, is_owner=True, non_contest_rule_types=None)
    if not await social_service.can_view_profile(session, viewer_id, owner_id):
        raise UserNotFoundError
    preferences = (await settings_service.privacy_preferences(session, [owner_id]))[owner_id]
    return AwardScope(
        owner_id=owner_id,
        is_owner=False,
        non_contest_rule_types=(
            None
            if preferences.show_in_leaderboards
            else registry.rule_types_not_triggered_by(CONTEST_FINALIZED)
        ),
    )


async def list_awards(
    session: AsyncSession,
    scope: AwardScope,
    *,
    limit: int,
    codec: CursorCodec,
    cursor: str | None = None,
) -> tuple[list[AwardRow], str | None]:
    """The live awards ``scope`` lists, newest first (``awarded_at DESC, id DESC``),
    keyset paginated (the scope's filter applies before the keyset)."""
    after = codec.decode_optional(cursor, scope=AWARDS_CURSOR_SCOPE, types=(datetime, uuid.UUID))
    query = (
        sa.select(UserBadge, Badge)
        .join(Badge, Badge.id == UserBadge.badge_id)
        .where(UserBadge.user_id == scope.owner_id, UserBadge.revoked_at.is_(None))
    )
    if scope.non_contest_rule_types is not None:
        query = query.where(
            UserBadge.contest_id.is_(None),
            Badge.rule_type.in_(sorted(scope.non_contest_rule_types)),
        )
    if after is not None:
        query = query.where(
            keyset_condition(
                (UserBadge.awarded_at.expression, UserBadge.id.expression), after, descending=True
            )
        )
    rows = (
        await session.execute(
            query.order_by(UserBadge.awarded_at.desc(), UserBadge.id.desc()).limit(limit + 1)
        )
    ).all()
    awards = [
        AwardRow(
            id=award.id,
            user_id=award.user_id,
            badge=_brief(badge),
            context_key=award.context_key,
            contest_id=award.contest_id,
            awarded_at=award.awarded_at,
        )
        for award, badge in rows
    ]
    return paginate(
        awards,
        limit=limit,
        codec=codec,
        scope=AWARDS_CURSOR_SCOPE,
        key=lambda award: (award.awarded_at, award.id),
    )


async def contest_briefs(
    session: AsyncSession, scope: AwardScope, awards: Iterable[AwardRow]
) -> dict[uuid.UUID, contests_service.ContestBrief]:
    """Briefs of the (non-draft) contests of ``awards``; none when the scope hides them."""
    if not scope.shows_contest_awards:
        return {}
    return await contests_service.get_contest_briefs(
        session, {award.contest_id for award in awards if award.contest_id is not None}
    )


# --- Awarding (consumer) ---------------------------------------------------------------------


async def counts_as_discovery(session: AsyncSession, observation_id: uuid.UUID) -> bool:
    """Whether the observation counts towards badges: verified, not deleted and
    content public (see :func:`discovery_stats`)."""
    return observation_id in await observations_service.public_observation_ids(
        session, [observation_id]
    )


async def discovery_stats(session: AsyncSession, user_id: uuid.UUID) -> DiscoveryStats:
    """The user's verified, non-deleted, content-public discoveries: distinct species
    overall, per category (of the verified species) and endemic, and the observation
    count.

    Awards are public (the profile showcase, with ``awarded_at``), so private and
    followers-only observations never count: an award they earned would reveal
    their species, category or endemism and when they were verified (like
    contest entries, the heatmap and "discoverable here", which count public
    observations only).
    """
    per_species = await observations_service.verified_species_of_user(
        session, user_id, visibility=ContentVisibility.PUBLIC
    )
    facts = await species_service.rarity_facts(session, [species for species, _ in per_species])
    known = [species for species, _ in per_species if species in facts]
    by_category = Counter(facts[species].category_code for species in known)
    return DiscoveryStats(
        unique_species=len(per_species),
        unique_species_by_category=MappingProxyType(dict(by_category)),
        endemic_species=sum(1 for species in known if facts[species].is_endemic),
        verified_observations=sum(count for _, count in per_species),
    )


# Accounts that still earn badges and prizes: freezing must not cost earned
# results (visible again after reactivation); banned and deleted accounts get none.
ELIGIBLE_RECIPIENT_STATUSES: Final = frozenset({UserStatus.ACTIVE, UserStatus.FROZEN})


async def is_eligible_recipient(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether badges may be awarded to the user: an active or frozen account
    (never a banned or anonymised one)."""
    return await auth_service.account_status(session, user_id) in ELIGIBLE_RECIPIENT_STATUSES


async def erase_user_badges(session: AsyncSession, user_id: uuid.UUID, *, limit: int) -> int:
    """Delete at most ``limit`` awards of a deleted account; 0 when none is left.

    Awards this user revoked as a moderator (``revoked_by_id``) stay: that is
    an audit column of another user's award.
    """
    victims = (
        sa.select(UserBadge.id)
        .where(UserBadge.user_id == user_id)
        .order_by(UserBadge.id)
        .limit(limit)
        .scalar_subquery()
    )
    deleted = await session.execute(
        sa.delete(UserBadge)
        .where(UserBadge.id.in_(victims))
        .returning(UserBadge.id)
        .execution_options(synchronize_session=False)
    )
    return len(deleted.all())


async def grant_awards(
    session: AsyncSession,
    awards: Iterable[PendingAward],
    *,
    source_event_id: uuid.UUID,
    correlation_id: str | None,
) -> list[NewAward]:
    """Insert the awards idempotently and record ``badge.awarded`` for each new row.

    ``INSERT ... ON CONFLICT (user_id, badge_id, context_key) DO NOTHING
    RETURNING``: an award that exists (also a revoked one) is skipped, so
    redeliveries and concurrent consumers award once. Rows are inserted in
    ``(user_id, badge_id, context_key)`` order, so concurrent transactions
    wait for each other instead of deadlocking. Each event names the
    triggering event as its causation. Nothing is committed here.
    """
    unique = {(award.user_id, award.badge_id, award.context_key): award for award in awards}
    created: list[NewAward] = []
    for key in sorted(unique):
        award = unique[key]
        statement = (
            insert(UserBadge)
            .values(
                user_id=award.user_id,
                badge_id=award.badge_id,
                context_key=award.context_key,
                contest_id=award.contest_id,
                source_event_id=source_event_id,
            )
            .on_conflict_do_nothing(
                index_elements=[UserBadge.user_id, UserBadge.badge_id, UserBadge.context_key]
            )
            .returning(UserBadge.id, UserBadge.awarded_at)
        )
        row = (await session.execute(statement)).one_or_none()
        if row is None:
            continue
        new = NewAward(
            user_badge_id=row.id,
            user_id=award.user_id,
            badge_id=award.badge_id,
            badge_code=award.badge_code,
            context_key=award.context_key,
            contest_id=award.contest_id,
            awarded_at=row.awarded_at,
        )
        record_event(
            session,
            BadgeAwarded(
                user_badge_id=new.user_badge_id,
                user_id=new.user_id,
                badge_id=new.badge_id,
                badge_code=new.badge_code,
                context_key=new.context_key,
                contest_id=new.contest_id,
                awarded_at=new.awarded_at,
            ),
            correlation_id=correlation_id,
            causation_id=source_event_id,
        )
        created.append(new)
    return created


# --- Moderation ------------------------------------------------------------------------------


def _checked_params(
    registry: BadgeRuleRegistry, rule_type: str, raw: Mapping[str, Any], *, repeatable: bool
) -> dict[str, Any]:
    """The parameters as stored: validated, then dumped with the keys that were given."""
    try:
        params = registry.validate_definition(rule_type, raw, repeatable=repeatable)
    except RuleDefinitionError as exc:
        raise InvalidBadgeRuleError.from_definition_error(exc) from None
    stored: dict[str, Any] = params.model_dump(mode="json", exclude_unset=True)
    return stored


async def create_badge(
    session: AsyncSession, data: BadgeCreateIn, *, registry: BadgeRuleRegistry
) -> BadgeView:
    """Insert a catalogue entry. Flushes, never commits.

    Raises :class:`InvalidBadgeRuleError` (unknown rule type, invalid
    parameters, a one-off badge of a repeatable-only rule),
    :class:`InvalidIconKeyError` and :class:`BadgeCodeTakenError`.
    """
    params = _checked_params(
        registry, data.rule_type, data.rule_params, repeatable=data.is_repeatable
    )
    badge = Badge(
        code=data.code,
        name_tr=data.name_tr,
        name_en=data.name_en,
        description_tr=data.description_tr,
        description_en=data.description_en,
        icon_key=_checked_icon_key(data.icon_key),
        tier=data.tier,
        rule_type=data.rule_type,
        rule_params=params,
        is_repeatable=data.is_repeatable,
        is_active=data.is_active,
        sort_order=data.sort_order,
    )
    try:
        async with session.begin_nested():
            session.add(badge)
            await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == _CODE_CONSTRAINT:
            raise BadgeCodeTakenError from None
        raise
    await session.refresh(badge)
    return _view(badge)


async def update_badge(
    session: AsyncSession,
    badge_id: uuid.UUID,
    data: BadgeUpdateIn,
    *,
    registry: BadgeRuleRegistry,
) -> BadgeView:
    """Apply the fields sent in ``data`` to the badge (row locked). Flushes, never commits.

    New ``rule_params`` are validated against the badge's rule type. Raises
    :class:`BadgeNotFoundError`, :class:`InvalidBadgeRuleError` and
    :class:`InvalidIconKeyError`.
    """
    badge = await session.scalar(
        sa.select(Badge)
        .where(Badge.id == badge_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if badge is None:
        raise BadgeNotFoundError
    changes = data.model_dump(exclude_unset=True)
    if "rule_params" in changes:
        changes["rule_params"] = _checked_params(
            registry, badge.rule_type, changes["rule_params"], repeatable=badge.is_repeatable
        )
    if "icon_key" in changes:
        changes["icon_key"] = _checked_icon_key(changes["icon_key"])
    for name, value in changes.items():
        setattr(badge, name, value)
    await session.flush()
    await session.refresh(badge)
    return _view(badge)


async def revoke_award(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_badge_id: uuid.UUID,
    revoked_by_id: uuid.UUID,
) -> bool:
    """Revoke the user's award (keeps the row). Flushes, never commits.

    Returns True if this call revoked it, False if it was already revoked
    (idempotent: the first revocation's time and moderator stay). Raises
    :class:`AwardNotFoundError` if the user has no award with this id.
    """
    revoked = await session.scalar(
        sa.update(UserBadge)
        .where(
            UserBadge.id == user_badge_id,
            UserBadge.user_id == user_id,
            UserBadge.revoked_at.is_(None),
        )
        .values(revoked_at=sa.func.now(), revoked_by_id=revoked_by_id)
        .returning(UserBadge.id)
        .execution_options(synchronize_session=False)
    )
    if revoked is not None:
        return True
    exists = await session.scalar(
        sa.select(sa.literal(True)).where(
            UserBadge.id == user_badge_id, UserBadge.user_id == user_id
        )
    )
    if not exists:
        raise AwardNotFoundError
    return False
