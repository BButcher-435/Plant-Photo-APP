"""Build the demo world through the real HTTP API, in process (decision D61).

:func:`run_seed` creates the application with a copy of the settings
(:func:`seed_settings`: mock verification adapters, no relay kicks, every
write and read limiter raised), runs its lifespan (database, Redis, object
storage) and drives the API with an ``httpx.AsyncClient`` over
``ASGITransport``. Service functions are used only where the API cannot
express a step: encyclopedia entries, roles and specialties (the CLI's
service functions), publishing a contest at a replayed moment and the
contest lifecycle at the real time.

Events are delivered inline after every step that records some
(:func:`settle_outbox`: the real outbox relay with the real consumers,
:func:`app.workers.inline.drain_outbox`), so verification, journals, feed
timelines, the heatmap, contest entries, badges and notifications are built
by the production code paths. The seed refuses to run next to a live Celery
worker (``make seed`` stops worker and beat while it runs), on a
production-like environment, without the buckets or on a database that is
not at the head revision; nothing is written then.

Idempotency: every item has a natural key and is looked up read-only first
(:mod:`app.seed.lookup`); only missing items are created, and a user logs in
only when one of their steps still has to write. A second run writes
nothing (except contest transitions that became due) and records no event.
The run ends with a self-verification of the world (section 11.6 of the
design); :class:`SeedVerificationError` names what differs.
"""

# Turkish texts: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import contextlib
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import anyio
import httpx
import sqlalchemy as sa
import structlog
from alembic.script import ScriptDirectory
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import RateLimitRule, Settings
from app.core.db import db
from app.core.enums import UserRole
from app.core.redis import redis_manager
from app.core.security import check_password_policy
from app.core.storage import Bucket, object_storage
from app.main import create_app
from app.modules.auth import service as auth_service
from app.modules.contests import lifecycle as contest_lifecycle
from app.modules.contests import service as contests_service
from app.modules.settings import service as settings_service
from app.modules.species import service as species_service
from app.modules.species.schemas import SpeciesCreate
from app.seed import data, lookup
from app.seed.clock import anchor_of, implied_contest_state, resolve
from app.seed.data import (
    TURKEY_TIME,
    SeedContest,
    SeedObservation,
    SeedPhoto,
    SeedUser,
    When,
)
from app.seed.images import nature_photo
from app.workers.heartbeat import heartbeat_key, parse_heartbeats
from app.workers.inline import Handler, OutboxNotDrainedError, consumer_handlers, drain_outbox

__all__ = [
    "DEFAULT_SEED_PASSWORD",
    "SEED_LIMIT",
    "SeedRefusedError",
    "SeedReport",
    "SeedVerificationError",
    "run_seed",
    "seed_settings",
    "settle_outbox",
]

logger = structlog.get_logger(__name__)

# The shared, documented development password of every demo account (it passes
# the password policy); the seed refuses staging and production.
DEFAULT_SEED_PASSWORD: Final = "Spil-Dagi-Lalesi-2026"  # noqa: S105
# Every rate limiter of the API is raised to this while seeding (one in-process
# client writes hundreds of items for a few users within seconds).
SEED_LIMIT: Final = 1_000_000
# How long one step may wait for its events to be published and claimed.
SETTLE_TIMEOUT_SECONDS: Final = 120.0
SETTLE_POLL_SECONDS: Final = 0.2
# Namespace of the client message ids of seeded direct messages (UUIDv5 of the key).
MESSAGE_NAMESPACE: Final = uuid.UUID("2f6b1c1e-6a0f-5b8e-9f0a-3f1c9d7a5e21")
# A worker that beat within this many heartbeat intervals may still be running.
HEARTBEAT_LIVE_FACTOR: Final = 2.0
HEARTBEAT_RECHECK_FACTOR: Final = 1.5
_ALEMBIC_DIR: Final = Path(__file__).resolve().parents[2] / "alembic"
_EXPLORE_PAGE_LIMIT: Final = 50
_EXPLORE_MAX_PAGES: Final = 20
_REVIEW_COMMENT: Final = (
    "Fotoğraf ve konum tür için tutarlı; bilinen yayılışın batısında yeni bir kayıt."
)


class SeedRefusedError(Exception):
    """The seed refuses to run here (production-like settings, missing buckets, a
    database not at the head revision, a live worker); nothing was written."""


class SeedVerificationError(Exception):
    """The world differs from the design (section 11.6), or a step failed."""


@dataclass(frozen=True, slots=True)
class SeedReport:
    """What a run did: items created and found per kind, contest states, duration."""

    created: Mapping[str, int]
    existing: Mapping[str, int]
    contest_states: Mapping[str, str]
    seconds: float


# --- Settings ---------------------------------------------------------------------------------


def _raised_limits(section: BaseModel) -> BaseModel:
    updates: dict[str, Any] = {}
    for name in type(section).model_fields:
        value = getattr(section, name)
        if isinstance(value, RateLimitRule):
            updates[name] = value.model_copy(update={"limit": SEED_LIMIT})
        elif (
            name.endswith("_per_window") and isinstance(value, int) and not isinstance(value, bool)
        ):
            updates[name] = SEED_LIMIT
    return section.model_copy(update=updates) if updates else section


def seed_settings(settings: Settings) -> Settings:
    """The settings the seed runs the API with (a copy; ``settings`` is unchanged).

    * ``verification.classifier`` and ``external_reference`` are ``mock``: no
      model and no network (the mock classifier confirms the suggested species).
    * ``outbox.kick_on_commit`` is off: events are delivered inline, never
      through the broker.
    * Every limiter is raised to :data:`SEED_LIMIT` (a :class:`RateLimitRule`
      field of any section and every ``*_per_window`` count): the seed is one
      client writing a whole community's content within seconds.
    """
    updates: dict[str, Any] = {}
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, BaseModel):
            raised = _raised_limits(value)
            if raised is not value:
                updates[name] = raised
    updates["verification"] = settings.verification.model_copy(
        update={"classifier": "mock", "external_reference": "mock"}
    )
    updates["outbox"] = settings.outbox.model_copy(update={"kick_on_commit": False})
    return settings.model_copy(update=updates)


# --- Preconditions ----------------------------------------------------------------------------


async def _check_buckets() -> None:
    for bucket in Bucket:
        try:
            await object_storage.client.head_bucket(Bucket=object_storage.bucket_name(bucket))
        except (ClientError, BotoCoreError) as exc:
            msg = "the object storage buckets are missing or unreachable: run make up"
            raise SeedRefusedError(msg) from exc


async def _check_migrations(session_factory: async_sessionmaker[AsyncSession]) -> None:
    heads = set(ScriptDirectory(str(_ALEMBIC_DIR)).get_heads())
    try:
        async with session_factory() as session:
            current = set(await session.scalars(sa.text("SELECT version_num FROM alembic_version")))
    except DBAPIError as exc:
        msg = "the database is not migrated: run make migrate"
        raise SeedRefusedError(msg) from exc
    if current != heads:
        msg = "the database is not at the head revision: run make migrate"
        raise SeedRefusedError(msg)


async def _newest_heartbeat(settings: Settings) -> datetime | None:
    raw = await redis_manager.client.hgetall(heartbeat_key(settings.redis.key_prefix))
    beats = parse_heartbeats(raw)
    return max(beats.values()) if beats else None


async def guard_workers(settings: Settings, *, echo: Callable[[str], None]) -> None:
    """Refuse to seed while a Celery worker is alive (decision D82).

    The newest worker heartbeat ``T0`` older than two heartbeat intervals (or
    none) means no worker runs. A fresh one may come from a worker that was
    just stopped: wait until ``T0`` plus 1.5 intervals and read again; a newer
    beat means a worker is still processing events.
    """
    interval = settings.broker.heartbeat_interval_seconds
    newest = await _newest_heartbeat(settings)
    now = datetime.now(UTC)
    if newest is None or now - newest > timedelta(seconds=HEARTBEAT_LIVE_FACTOR * interval):
        return
    echo("waiting for the heartbeat of a stopped worker to expire")
    wake = newest + timedelta(seconds=HEARTBEAT_RECHECK_FACTOR * interval)
    await anyio.sleep(max(0.0, (wake - datetime.now(UTC)).total_seconds()))
    latest = await _newest_heartbeat(settings)
    if latest is not None and latest > newest:
        msg = "a Celery worker is processing events: stop worker and beat (make seed does it)"
        raise SeedRefusedError(msg)


# --- Inline event delivery --------------------------------------------------------------------


async def database_now(session_factory: async_sessionmaker[AsyncSession]) -> datetime:
    """The database clock (the clock ``outbox_events.occurred_at`` uses)."""
    async with session_factory() as session:
        moment = await session.scalar(sa.text("SELECT clock_timestamp()"))
    assert isinstance(moment, datetime)
    return moment


async def settle_outbox(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    handlers: Mapping[str, Handler],
    since: datetime,
    timeout_seconds: float = SETTLE_TIMEOUT_SECONDS,
    poll_seconds: float = SETTLE_POLL_SECONDS,
) -> None:
    """Deliver pending events inline, then wait until every outbox row recorded at or
    after ``since`` is published and claimed by every subscribed consumer.

    A row another relay holds (or one backing off after a failed delivery) is
    waited for and relayed again on the next round. A dead row, or anything
    still unfinished after ``timeout_seconds``, raises
    :class:`SeedVerificationError` naming the event types.
    """
    deadline = time.monotonic() + timeout_seconds
    while True:
        # OutboxNotDrainedError: rows still pending (held by another relay or
        # backing off) or dead anywhere in the outbox; only the rows of this
        # step matter, and they are checked below.
        with contextlib.suppress(OutboxNotDrainedError):
            await drain_outbox(session_factory, settings=settings, handlers=handlers)
        async with session_factory() as session:
            progress = await lookup.outbox_progress(session, since=since)
        if progress.dead:
            msg = f"outbox events went dead: {', '.join(progress.dead)}"
            raise SeedVerificationError(msg)
        if progress.settled:
            return
        if time.monotonic() >= deadline:
            msg = (
                f"events were not published and claimed within {timeout_seconds:.0f} s: "
                f"{', '.join(progress.unfinished)}"
            )
            raise SeedVerificationError(msg)
        await anyio.sleep(poll_seconds)


# --- The world --------------------------------------------------------------------------------


@dataclass(slots=True)
class _Actor:
    user: SeedUser
    id: uuid.UUID
    status: str
    created_at: datetime
    token: str | None = None

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass(slots=True)
class _World:
    settings: Settings
    http: httpx.AsyncClient
    password: str
    now: datetime
    handlers: Mapping[str, Handler]
    created: Counter[str] = field(default_factory=Counter)
    existing: Counter[str] = field(default_factory=Counter)
    actors: dict[str, _Actor] = field(default_factory=dict)
    species_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    observation_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    post_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    comment_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    contest_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    event_ids: dict[str, uuid.UUID] = field(default_factory=dict)
    contest_states: dict[str, str] = field(default_factory=dict)
    anchor: datetime | None = None

    # -- infrastructure ------------------------------------------------------------------------

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        return db.sessionmaker

    def _count(self, kind: str, *, created: bool) -> None:
        (self.created if created else self.existing)[kind] += 1

    def at(self, when: When) -> datetime:
        assert self.anchor is not None
        return resolve(when, anchor=self.anchor)

    async def settle(self, since: datetime) -> None:
        await settle_outbox(
            self.sessions, settings=self.settings, handlers=self.handlers, since=since
        )

    async def mark(self) -> datetime:
        return await database_now(self.sessions)

    async def _login(self, actor: _Actor) -> str:
        body = await self._send(
            "POST", "/auth/login", None, json={"email": actor.user.email, "password": self.password}
        )
        token = str(body["tokens"]["access_token"])
        actor.token = token
        return token

    async def _send(
        self,
        method: str,
        path: str,
        token: str | None,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        response = await self.http.request(
            method,
            f"{self.settings.api_prefix}{path}",
            json=json,
            params=dict(params) if params else None,
            headers={"Authorization": f"Bearer {token}"} if token else None,
        )
        if response.status_code == 401 and token is not None:
            raise _UnauthorizedError
        if response.is_error:
            code = response.json().get("code", "unknown") if response.content else "unknown"
            msg = f"{method} {path} answered {response.status_code} {code}"
            raise SeedVerificationError(msg)
        return response.json() if response.content else None

    async def call(
        self,
        method: str,
        path: str,
        *,
        as_user: str | None = None,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        """``method path`` as the user ``as_user`` (logged in lazily), else anonymously."""
        if as_user is None:
            return await self._send(method, path, None, json=json, params=params)
        actor = self.actors[as_user]
        token = actor.token or await self._login(actor)
        try:
            return await self._send(method, path, token, json=json, params=params)
        except _UnauthorizedError:
            # Expired, or ended by a role change: log in again once.
            token = await self._login(actor)
            try:
                return await self._send(method, path, token, json=json, params=params)
            except _UnauthorizedError:
                msg = f"{method} {path} answered 401 for {actor.user.username}"
                raise SeedVerificationError(msg) from None

    async def upload(self, owner: str, purpose: str, photo: bytes) -> uuid.UUID:
        """Register an upload through the API and write the bytes to its key server side."""
        ticket = await self.call(
            "POST",
            "/media/uploads",
            as_user=owner,
            json={"purpose": purpose, "content_type": "image/jpeg", "byte_size": len(photo)},
        )
        await object_storage.put_object(
            Bucket.ORIGINALS, ticket["upload"]["fields"]["key"], photo, content_type="image/jpeg"
        )
        return uuid.UUID(ticket["media_id"])

    def photo(self, seed_photo: SeedPhoto) -> bytes:
        source = data.observation(seed_photo.gps_of)
        return nature_photo(
            seed_photo.key,
            category_code=seed_photo.category_code,
            gps=source.point,
            captured_at=self.at(source.observed).astimezone(TURKEY_TIME),
        )

    def observation_photo(self, item: SeedObservation) -> bytes:
        source = data.observation(item.photo_of) if item.photo_of else item
        return nature_photo(
            source.key,
            category_code=data.species(source.species).category_code,
            gps=source.point,
            captured_at=self.at(source.observed).astimezone(TURKEY_TIME),
        )

    def writable(self, *keys: str) -> bool:
        """Whether every user of a step is active (a frozen user's steps are all done)."""
        return all(self.actors[key].active for key in keys)

    # -- steps ---------------------------------------------------------------------------------

    async def build(self) -> None:
        await self.species()
        await self.users()
        await self.roles()
        await self.preferences()
        await self.graph()
        await self.prize_badges()
        await self.contests()
        await self.observations()
        await self.expert_decisions()
        await self.visibility_changes()
        await self.posts()
        await self.comments()
        await self.reactions()
        await self.messages()
        await self.reports()
        await self.tickets()
        await self.finalise_contests()
        await self.announcements()
        await self.freezes()
        since = await self.mark()
        await contest_lifecycle.run_lifecycle(self.sessions, settings=self.settings, now=self.now)
        await self.settle(since)

    async def species(self) -> None:
        names = [item.scientific_name for item in data.SPECIES]
        async with self.sessions() as session:
            found = await species_service.find_species_by_scientific_names(
                session, names, active_only=False
            )
            for item in data.SPECIES:
                brief = found.get(item.scientific_name)
                if brief is None:
                    brief = await species_service.create_species(
                        session,
                        SpeciesCreate(
                            scientific_name=item.scientific_name,
                            common_name_tr=item.common_name_tr,
                            common_name_en=item.common_name_en,
                            category_code=item.category_code,
                            description=item.description,
                            is_endemic=item.is_endemic,
                            is_protected=item.is_protected,
                            endemic_region=item.endemic_region,
                            habitat_wkt=item.habitat_wkt,
                            active_months=list(item.active_months) if item.active_months else None,
                            rarity_score=item.rarity,
                            external_refs=dict(item.external_refs),
                        ),
                    )
                self._count("species", created=item.scientific_name not in found)
                self.species_ids[item.scientific_name] = brief.id
            await session.commit()

    async def users(self) -> None:
        for item in data.USERS:
            async with self.sessions() as session:
                row = await lookup.account(session, item.email)
            token: str | None = None
            if row is None:
                body = await self.call(
                    "POST",
                    "/auth/register",
                    json={
                        "email": item.email,
                        "password": self.password,
                        "username": item.username,
                        "display_name": item.display_name,
                    },
                )
                token = str(body["tokens"]["access_token"])
                async with self.sessions() as session:
                    row = await lookup.account(session, item.email)
                assert row is not None
            self._count("users", created=token is not None)
            self.actors[item.key] = _Actor(item, row.id, row.status, row.created_at, token)
        self.anchor = anchor_of(self.actors[data.ANCHOR_USER].created_at)

    async def roles(self) -> None:
        for item in data.USERS:
            actor = self.actors[item.key]
            async with self.sessions() as session:
                row = await lookup.account(session, item.email)
                held = await lookup.specialties(session, actor.id)
                assert row is not None
                role_changed = False
                if row.role != item.role:
                    role_changed = await auth_service.set_role(
                        session, actor.id, UserRole(item.role)
                    )
                for code in item.specialties:
                    if code not in held:
                        await auth_service.grant_specialty(session, actor.id, code)
                        self._count("specialties", created=True)
                await session.commit()
            if role_changed:
                await auth_service.AuthStateCache.from_redis_manager(
                    self.settings.security
                ).invalidate(actor.id)
                # The role change ended the account's sessions.
                actor.token = None
            if item.role != "user":
                self._count("roles", created=role_changed)

    async def preferences(self) -> None:
        defaults = settings_service.DEFAULT_SETTINGS
        for item in data.USERS:
            actor = self.actors[item.key]
            async with self.sessions() as session:
                stored = await lookup.settings_row(session, actor.id)
                profile = await lookup.account(session, item.email)
            assert profile is not None
            current = stored or {
                key: getattr(defaults, key).value
                if hasattr(getattr(defaults, key), "value")
                else getattr(defaults, key)
                for key in item.settings
            }
            changes = {
                key: value for key, value in item.settings.items() if current.get(key) != value
            }
            if changes and actor.active:
                await self.call("PATCH", "/settings", as_user=item.key, json=changes)
            self._count("settings", created=bool(changes))
            profile_changes = {
                key: value
                for key, value in (("bio", item.bio), ("location_label", item.location_label))
                if getattr(profile, key) != value
            }
            if profile_changes and actor.active:
                await self.call("PATCH", "/account/profile", as_user=item.key, json=profile_changes)
            self._count("profiles", created=bool(profile_changes))

    async def graph(self) -> None:
        since = await self.mark()
        accepted = set(data.FOLLOWS)
        for follower, followee in (*data.FOLLOWS, *data.PENDING_FOLLOWS):
            a, b = self.actors[follower], self.actors[followee]
            async with self.sessions() as session:
                status = await lookup.follow_status(session, a.id, b.id)
            self._count("follows", created=status is None)
            if status is None and self.writable(follower, followee):
                body = await self.call("PUT", f"/users/{b.id}/follow", as_user=follower)
                status = str(body["status"])
            if (follower, followee) in accepted and status == "pending" and self.writable(followee):
                await self.call("POST", f"/me/follow-requests/{a.id}/accept", as_user=followee)
                self._count("follow_requests_accepted", created=True)
        for blocker, blocked in data.BLOCKS:
            a, b = self.actors[blocker], self.actors[blocked]
            async with self.sessions() as session:
                exists = await lookup.block_exists(session, a.id, b.id)
            self._count("blocks", created=not exists)
            if not exists and self.writable(blocker):
                await self.call("PUT", f"/users/{b.id}/block", as_user=blocker)
        await self.settle(since)

    async def prize_badges(self) -> None:
        for badge in data.PRIZE_BADGES:
            async with self.sessions() as session:
                found = await lookup.prize_badge_id(session, badge.code)
            self._count("prize_badges", created=found is None)
            if found is None:
                await self.call(
                    "POST",
                    "/admin/badges",
                    as_user="deniz",
                    json={
                        "code": badge.code,
                        "name_tr": badge.name_tr,
                        "name_en": badge.name_en,
                        "description_tr": badge.description_tr,
                        "description_en": badge.description_en,
                        "tier": "special",
                        "rule_type": "contest_prize",
                        "rule_params": {},
                        "is_repeatable": False,
                        "is_active": False,
                    },
                )

    async def _create_contest(self, contest: SeedContest) -> uuid.UUID:
        prize: uuid.UUID | None = None
        if contest.prize_badge is not None:
            async with self.sessions() as session:
                prize = await lookup.prize_badge_id(session, contest.prize_badge)
        body = await self.call(
            "POST",
            "/admin/contests",
            as_user="deniz",
            json={
                "slug": contest.slug,
                "title": contest.title,
                "description": contest.description,
                "rules_text": contest.rules_text,
                "scoring_rule": contest.scoring_rule,
                "starts_at": self.at(contest.starts).isoformat(),
                "ends_at": self.at(contest.ends).isoformat(),
                "categories": list(contest.categories),
                "region_name": contest.region_name,
                "region": contest.region_geojson,
                "endemic_only": contest.endemic_only,
                "prize_badge_id": str(prize) if prize is not None else None,
            },
        )
        return uuid.UUID(body["id"])

    async def contests(self) -> None:
        for contest in data.CONTESTS:
            async with self.sessions() as session:
                row = await lookup.contest(session, contest.slug)
            self._count("contests", created=row is None)
            if row is None:
                contest_id, status = await self._create_contest(contest), "draft"
            else:
                contest_id, status = row[0], row[1]
            self.contest_ids[contest.slug] = contest_id
            if contest.target != "draft" and status == "draft":
                starts, ends = self.at(contest.starts), self.at(contest.ends)
                if ends > datetime.now(UTC):
                    await self.call(
                        "POST", f"/admin/contests/{contest_id}/publish", as_user="deniz"
                    )
                else:
                    # A contest that already ended can only be published at a
                    # replayed moment (one day before its start).
                    async with self.sessions() as session:
                        await contests_service.publish_contest(
                            session, contest_id, now=starts - timedelta(days=1)
                        )
                        await session.commit()
            for participant in contest.participants:
                async with self.sessions() as session:
                    joined = await lookup.participant_exists(
                        session, contest_id, self.actors[participant].id
                    )
                self._count("contest_participants", created=not joined)
                if not joined and self.writable(participant):
                    await self.call("POST", f"/contests/{contest.slug}/join", as_user=participant)
        await self.events()
        async with self.sessions() as session:
            await contest_lifecycle.apply_time_transitions(session, now=self.now)
            await session.commit()

    async def events(self) -> None:
        for item in data.EVENTS:
            async with self.sessions() as session:
                row = await lookup.event(session, item.slug)
            self._count("events", created=row is None)
            if row is None:
                body = await self.call(
                    "POST",
                    "/admin/events",
                    as_user="deniz",
                    json={
                        "slug": item.slug,
                        "title": item.title,
                        "description": item.description,
                        "kind": item.kind,
                        "starts_at": self.at(item.starts).isoformat(),
                        "ends_at": self.at(item.ends).isoformat(),
                        "location_name": item.location_name,
                        "meeting_point": (
                            {"latitude": item.meeting_point[0], "longitude": item.meeting_point[1]}
                            if item.meeting_point is not None
                            else None
                        ),
                        "contest_id": (
                            str(self.contest_ids[item.contest]) if item.contest else None
                        ),
                    },
                )
                event_id, status = uuid.UUID(body["id"]), "draft"
            else:
                event_id, status = row
            self.event_ids[item.slug] = event_id
            if status == "draft":
                action = "cancel" if item.target == "cancelled" else "publish"
                await self.call("POST", f"/admin/events/{event_id}/{action}", as_user="deniz")

    async def observations(self) -> None:
        for item in data.OBSERVATIONS:
            owner = self.actors[item.owner]
            observed_at = self.at(item.observed)
            async with self.sessions() as session:
                row = await lookup.observation(session, owner.id, observed_at)
            self._count("observations", created=row is None)
            if row is not None:
                self.observation_ids[item.key] = row.id
                continue
            if not owner.active:
                continue
            since = await self.mark()
            media_id = await self.upload(item.owner, "observation", self.observation_photo(item))
            seed_species = data.species(item.species)
            body: dict[str, Any] = {
                "media_id": str(media_id),
                "latitude": item.latitude,
                "longitude": item.longitude,
                "location_source": "exif",
                "observed_at": observed_at.astimezone(TURKEY_TIME).isoformat(),
                "category_code": seed_species.category_code,
                "suggested_species_id": str(self.species_ids[item.species]),
                "visibility": item.visibility,
            }
            if item.location_visibility is not None:
                body["location_visibility"] = item.location_visibility
            if item.note is not None:
                body["note"] = item.note
            created = await self.call("POST", "/observations", as_user=item.owner, json=body)
            self.observation_ids[item.key] = uuid.UUID(created["id"])
            # Delivered one by one: the duplicate check must see the earlier photos.
            await self.settle(since)

    async def expert_decisions(self) -> None:
        for item in data.OBSERVATIONS:
            if item.approved_by is None or item.key not in self.observation_ids:
                continue
            observation_id = self.observation_ids[item.key]
            async with self.sessions() as session:
                row = await lookup.observation(
                    session, self.actors[item.owner].id, self.at(item.observed)
                )
            assert row is not None
            self._count("expert_decisions", created=row.status == "expert_review")
            if row.status != "expert_review" or not self.writable(item.approved_by):
                continue
            since = await self.mark()
            detail = await self.call(
                "GET", f"/review/observations/{observation_id}", as_user=item.approved_by
            )
            await self.call(
                "POST",
                f"/review/observations/{observation_id}/decision",
                as_user=item.approved_by,
                json={
                    "action": "approve",
                    "version_id": detail["version_id"],
                    "comment": _REVIEW_COMMENT,
                },
            )
            await self.settle(since)

    async def visibility_changes(self) -> None:
        for key, visibility in data.VISIBILITY_CHANGES:
            item = data.observation(key)
            async with self.sessions() as session:
                row = await lookup.observation(
                    session, self.actors[item.owner].id, self.at(item.observed)
                )
            if row is None:
                msg = f"observation {key} is missing"
                raise SeedVerificationError(msg)
            changed = row.visibility != visibility
            self._count("visibility_changes", created=changed)
            if changed and self.writable(item.owner):
                since = await self.mark()
                await self.call(
                    "PATCH",
                    f"/observations/{row.id}",
                    as_user=item.owner,
                    json={"visibility": visibility},
                )
                await self.settle(since)

    async def target_post(self, target: str) -> uuid.UUID:
        """The post id of a ``share:<observation>`` or ``post:<post>`` reference."""
        kind, key = target.split(":", 1)
        if kind == "post":
            if key not in self.post_ids:
                post = next(item for item in data.POSTS if item.key == key)
                async with self.sessions() as session:
                    found = await lookup.post_id(session, self.actors[post.author].id, post.body)
                if found is None:
                    msg = f"post {key} is missing"
                    raise SeedVerificationError(msg)
                self.post_ids[key] = found
            return self.post_ids[key]
        async with self.sessions() as session:
            share = await lookup.share_post(session, self.observation_ids[key])
        if share is None:
            msg = f"the share post of observation {key} is missing"
            raise SeedVerificationError(msg)
        return share[0]

    async def posts(self) -> None:
        for post in data.POSTS:
            author = self.actors[post.author]
            async with self.sessions() as session:
                found = await lookup.post_id(session, author.id, post.body)
            self._count("posts", created=found is None)
            if found is not None:
                self.post_ids[post.key] = found
                continue
            if not author.active:
                continue
            since = await self.mark()
            media_ids = [
                str(await self.upload(post.author, "post", self.photo(photo)))
                for photo in post.photos
            ]
            card = await self.call(
                "POST",
                "/posts",
                as_user=post.author,
                json={
                    "kind": post.kind,
                    "body": post.body,
                    "visibility": post.visibility,
                    "media_ids": media_ids,
                },
            )
            self.post_ids[post.key] = uuid.UUID(card["post"]["id"])
            await self.settle(since)
        for key, caption in data.CAPTIONS:
            owner = data.observation(key).owner
            async with self.sessions() as session:
                share = await lookup.share_post(session, self.observation_ids[key])
            if share is None:
                msg = f"the share post of observation {key} is missing"
                raise SeedVerificationError(msg)
            changed = share[1] != caption
            self._count("captions", created=changed)
            if changed and self.writable(owner):
                since = await self.mark()
                await self.call(
                    "PATCH", f"/posts/{share[0]}", as_user=owner, json={"body": caption}
                )
                await self.settle(since)

    async def comments(self) -> None:
        for comment in data.COMMENTS:
            post = await self.target_post(comment.target)
            author = self.actors[comment.author]
            async with self.sessions() as session:
                found = await lookup.comment_id(session, author.id, post, comment.body)
            self._count("comments", created=found is None)
            if found is not None:
                self.comment_ids[comment.key] = found
                continue
            if not author.active:
                continue
            since = await self.mark()
            body: dict[str, Any] = {"body": comment.body}
            if comment.parent is not None:
                body["parent_id"] = str(self.comment_ids[comment.parent])
            created = await self.call(
                "POST", f"/posts/{post}/comments", as_user=comment.author, json=body
            )
            self.comment_ids[comment.key] = uuid.UUID(created["id"])
            await self.settle(since)

    async def reactions(self) -> None:
        since = await self.mark()
        for user_key, target in data.LIKES:
            post = await self.target_post(target)
            async with self.sessions() as session:
                liked = await lookup.like_exists(session, self.actors[user_key].id, post)
            self._count("likes", created=not liked)
            if not liked and self.writable(user_key):
                await self.call("PUT", f"/posts/{post}/like", as_user=user_key)
        for user_key, target in data.BOOKMARKS:
            post = await self.target_post(target)
            async with self.sessions() as session:
                saved = await lookup.bookmark_exists(session, self.actors[user_key].id, post)
            self._count("bookmarks", created=not saved)
            if not saved and self.writable(user_key):
                await self.call("PUT", f"/posts/{post}/bookmark", as_user=user_key)
        for user_key, name in data.SPECIES_BOOKMARKS:
            species_id = self.species_ids[name]
            async with self.sessions() as session:
                saved = await lookup.species_bookmark_exists(
                    session, self.actors[user_key].id, species_id
                )
            self._count("species_bookmarks", created=not saved)
            if not saved and self.writable(user_key):
                await self.call("PUT", f"/species/{species_id}/bookmark", as_user=user_key)
        await self.settle(since)

    async def messages(self) -> None:
        for conversation in data.CONVERSATIONS:
            opener, other = self.actors[conversation.opener], self.actors[conversation.other]
            since = await self.mark()
            async with self.sessions() as session:
                row = await lookup.conversation(session, opener.id, other.id)
            self._count("conversations", created=row is None)
            if row is None:
                if not self.writable(conversation.opener, conversation.other):
                    continue
                body = await self.call(
                    "POST",
                    "/messages/conversations",
                    as_user=conversation.opener,
                    json={"user_id": str(other.id)},
                )
                conversation_id = uuid.UUID(body["id"])
            else:
                conversation_id = row.id
            for message in conversation.messages:
                sender = self.actors[message.sender]
                client_id = uuid.uuid5(MESSAGE_NAMESPACE, message.key)
                async with self.sessions() as session:
                    found = await lookup.message_id(session, sender.id, client_id)
                self._count("messages", created=found is None)
                if found is not None or not sender.active:
                    continue
                # Like the app, a reply is written with the conversation open:
                # what the other side sent before has been read.
                await self._read_all(conversation_id, message.sender, opener.id, other.id)
                payload: dict[str, Any] = {
                    "client_message_id": str(client_id),
                    "kind": message.kind,
                }
                if message.body is not None:
                    payload["body"] = message.body
                if message.observation is not None:
                    payload["observation_id"] = str(self.observation_ids[message.observation])
                if message.photo is not None:
                    payload["media_id"] = str(
                        await self.upload(message.sender, "message", self.photo(message.photo))
                    )
                await self.call(
                    "POST",
                    f"/messages/conversations/{conversation_id}/messages",
                    as_user=message.sender,
                    json=payload,
                )
            for reader in conversation.readers:
                await self._read_all(conversation_id, reader, opener.id, other.id)
            await self.settle(since)

    async def _read_all(
        self, conversation_id: uuid.UUID, reader: str, a: uuid.UUID, b: uuid.UUID
    ) -> None:
        """``reader`` reads the whole conversation (only a marker that moves is written)."""
        async with self.sessions() as session:
            state = await lookup.participant_read_state(
                session, conversation_id, self.actors[reader].id
            )
            current = await lookup.conversation(session, a, b)
        assert state is not None and current is not None
        behind = state[0] < current.last_seq
        self._count("read_markers", created=behind)
        if behind and self.writable(reader):
            await self.call(
                "POST",
                f"/messages/conversations/{conversation_id}/read",
                as_user=reader,
                json={"up_to_seq": current.last_seq},
            )

    async def reports(self) -> None:
        since = await self.mark()
        for report in data.REPORTS:
            reporter = self.actors[report.reporter]
            target = self.comment_ids[report.comment]
            async with self.sessions() as session:
                exists = await lookup.report_exists(session, reporter.id, target)
            self._count("reports", created=not exists)
            if not exists and reporter.active:
                await self.call(
                    "POST",
                    "/reports",
                    as_user=report.reporter,
                    json={
                        "target_type": "comment",
                        "target_id": str(target),
                        "reason": report.reason,
                        "details": report.details,
                    },
                )
        await self.settle(since)

    async def tickets(self) -> None:
        for item in data.TICKETS:
            owner = self.actors[item.user]
            async with self.sessions() as session:
                row = await lookup.ticket(session, owner.id, item.subject)
            self._count("tickets", created=row is None)
            if row is None:
                if not owner.active:
                    continue
                body = await self.call(
                    "POST",
                    "/support/tickets",
                    as_user=item.user,
                    json={"category": item.category, "subject": item.subject, "body": item.body},
                )
                ticket_id, response = uuid.UUID(body["id"]), None
            else:
                ticket_id, response = row[0], row[2]
            if (
                item.answered_by is not None
                and response is None
                and self.writable(item.answered_by)
            ):
                since = await self.mark()
                await self.call(
                    "PATCH",
                    f"/admin/support/tickets/{ticket_id}",
                    as_user=item.answered_by,
                    json={"status": item.final_status, "response": item.response},
                )
                self._count("ticket_answers", created=True)
                await self.settle(since)

    async def finalise_contests(self) -> None:
        since = await self.mark()
        await contest_lifecycle.run_lifecycle(self.sessions, settings=self.settings, now=self.now)
        await self.settle(since)
        for contest in data.CONTESTS:
            if contest.target != "archived":
                continue
            async with self.sessions() as session:
                found = await lookup.contest(session, contest.slug)
            assert found is not None
            contest_id, status, finalized_at = found
            if status == "finished" and finalized_at is not None:
                await self.call("POST", f"/admin/contests/{contest_id}/archive", as_user="deniz")
                self._count("archives", created=True)
        for item in data.EVENTS:
            event_id = self.event_ids[item.slug]
            if item.target == "completed":
                async with self.sessions() as session:
                    stored = await lookup.event(session, item.slug)
                if stored is not None and stored[1] == "published":
                    await self.call("POST", f"/admin/events/{event_id}/complete", as_user="deniz")
            for position, key in enumerate(item.gallery):
                async with self.sessions() as session:
                    media_id = await lookup.observation_media(session, self.observation_ids[key])
                    gallery = await lookup.event_gallery_media(session, event_id)
                self._count("gallery_photos", created=media_id not in gallery)
                if media_id not in gallery:
                    await self.call(
                        "POST",
                        f"/admin/events/{event_id}/gallery",
                        as_user="deniz",
                        json={
                            "observation_id": str(self.observation_ids[key]),
                            "position": position,
                        },
                    )

    async def announcements(self) -> None:
        for item in data.ANNOUNCEMENTS:
            async with self.sessions() as session:
                row = await lookup.announcement(session, item.title)
            self._count("announcements", created=row is None)
            if row is None:
                body = await self.call(
                    "POST",
                    "/admin/announcements",
                    as_user="deniz",
                    json={
                        "title": item.title,
                        "body": item.body,
                        "kind": item.kind,
                        "is_pinned": item.is_pinned,
                        "contest_id": str(self.contest_ids[item.contest]) if item.contest else None,
                        "event_id": str(self.event_ids[item.event]) if item.event else None,
                    },
                )
                announcement_id, published_at = uuid.UUID(body["id"]), None
            else:
                announcement_id, published_at = row
            if item.published and published_at is None:
                await self.call(
                    "POST", f"/admin/announcements/{announcement_id}/publish", as_user="deniz"
                )

    async def freezes(self) -> None:
        for item in data.USERS:
            actor = self.actors[item.key]
            if not item.frozen:
                continue
            self._count("freezes", created=actor.active)
            if actor.active:
                await self.call(
                    "POST", "/account/freeze", as_user=item.key, json={"password": self.password}
                )
                actor.status = "frozen"
                actor.token = None

    # -- self-verification (section 11.6) ------------------------------------------------------

    async def verify(self) -> None:
        problems: list[str] = []
        problems.extend(await self._verify_contests())
        problems.extend(await self._verify_observations())
        problems.extend(await self._verify_badges())
        problems.extend(await self._verify_outbox())
        problems.extend(await self._verify_messages())
        problems.extend(await self._verify_moderation())
        problems.extend(await self._verify_frozen())
        if problems:
            raise SeedVerificationError("the seeded world differs:\n- " + "\n- ".join(problems))

    async def _verify_contests(self) -> list[str]:
        problems: list[str] = []
        grace = self.settings.contests.finalize_grace_hours
        for contest in data.CONTESTS:
            async with self.sessions() as session:
                row = await lookup.contest(session, contest.slug)
            if row is None:
                problems.append(f"contest {contest.slug} is missing")
                continue
            _, status, finalized_at = row
            self.contest_states[contest.slug] = (
                f"{status} (finalized)" if finalized_at is not None else status
            )
            if contest.target == "draft" or contest.is_historical:
                expected = contest.target
            else:
                expected = implied_contest_state(
                    self.at(contest.starts), self.at(contest.ends), now=self.now, grace_hours=grace
                )
            if expected in {"finalized", "archived"}:
                matches = finalized_at is not None and (
                    status == "archived"
                    if expected == "archived"
                    else status in {"finished", "archived"}
                )
            else:
                matches = status == expected and finalized_at is None
            if not matches:
                state = self.contest_states[contest.slug]
                problems.append(f"contest {contest.slug} is {state}, expected {expected}")
        return problems

    async def _verify_observations(self) -> list[str]:
        problems: list[str] = []
        for item in data.OBSERVATIONS:
            async with self.sessions() as session:
                row = await lookup.observation(
                    session, self.actors[item.owner].id, self.at(item.observed)
                )
            if row is None:
                problems.append(f"observation {item.key} is missing")
            elif row.status != item.expected:
                problems.append(f"observation {item.key} is {row.status}, expected {item.expected}")
        return problems

    async def _verify_badges(self) -> list[str]:
        problems: list[str] = []
        ayse, mehmet = self.actors["ayse"].id, self.actors["mehmet"].id
        expected_ayse = (
            "first_discovery",
            "curious_explorer",
            "endemic_hunter",
            "contest_champion",
            *(badge.code for badge in data.PRIZE_BADGES),
        )
        async with self.sessions() as session:
            for code in expected_ayse:
                if ayse not in await lookup.badge_code_holders(session, code):
                    problems.append(f"ayse.doga does not hold {code}")
            biyoblitz = self.contest_ids["bahar-biyoblitz-2025"]
            awards = await lookup.contest_award_codes(session, mehmet, biyoblitz)
            missing = {"contest_champion", "contest_podium"} - awards
            if missing:
                problems.append(f"mehmet.kus lacks the BiyoBlitz awards {sorted(missing)}")
            unannounced = await lookup.unannounced_badges(
                session,
                [actor.id for actor in self.actors.values()],
                awarded_since=self.now
                - timedelta(days=self.settings.outbox.published_retention_days),
            )
            if unannounced:
                problems.append(f"{unannounced} awarded badges have no badge.awarded event")
        return problems

    async def _verify_outbox(self) -> list[str]:
        assert self.anchor is not None
        async with self.sessions() as session:
            progress = await lookup.outbox_progress(session, since=self.anchor)
        if progress.settled:
            return []
        return [f"outbox events not delivered: {', '.join((*progress.dead, *progress.unfinished))}"]

    async def _verify_messages(self) -> list[str]:
        problems: list[str] = []
        for conversation in data.CONVERSATIONS:
            opener, other = self.actors[conversation.opener], self.actors[conversation.other]
            async with self.sessions() as session:
                row = await lookup.conversation(session, opener.id, other.id)
                if row is None:
                    pair = f"{opener.user.username} and {other.user.username}"
                    return [f"the conversation of {pair} is missing"]
                for message in conversation.messages:
                    client_id = uuid.uuid5(MESSAGE_NAMESPACE, message.key)
                    if (
                        await lookup.message_id(session, self.actors[message.sender].id, client_id)
                        is None
                    ):
                        problems.append(f"message {message.key} is missing")
                for actor in (opener, other):
                    state = await lookup.participant_read_state(session, row.id, actor.id)
                    if state is None:
                        problems.append(f"{actor.user.username} left the conversation")
                        continue
                    read_all = actor.user.key in conversation.readers
                    if read_all and state[0] != row.last_seq:
                        problems.append(f"{actor.user.username} has not read every message")
                    if not read_all and state[1] != 1:
                        problems.append(
                            f"{actor.user.username} has {state[1]} unread messages, expected 1"
                        )
        return problems

    async def _verify_moderation(self) -> list[str]:
        held = next(post for post in data.POSTS if post.key == data.HELD_NOTE_KEY)
        async with self.sessions() as session:
            post = await lookup.post_id(session, self.actors[held.author].id, held.body)
            if post is None:
                return [f"post {held.key} is missing"]
            status = await lookup.post_status(session, post)
            reported = await lookup.open_system_report(session, post)
        problems = []
        if status != "held":
            problems.append(f"post {held.key} is {status}, expected held")
        if not reported:
            problems.append(f"post {held.key} has no open system report")
        return problems

    async def _verify_frozen(self) -> list[str]:
        problems: list[str] = []
        frozen = [item for item in data.USERS if item.frozen]
        explore_ids = await self._explore_post_ids()
        for item in frozen:
            post_ids: set[uuid.UUID] = set()
            async with self.sessions() as session:
                row = await lookup.account(session, item.email)
                for observation in data.OBSERVATIONS:
                    if observation.owner != item.key or observation.key not in self.observation_ids:
                        continue
                    share = await lookup.share_post(session, self.observation_ids[observation.key])
                    if share is not None:
                        post_ids.add(share[0])
            if row is None or row.status != "frozen":
                problems.append(f"{item.username} is not frozen")
            if explore_ids & post_ids:
                problems.append(f"posts of {item.username} are in the anonymous explore feed")
        return problems

    async def _explore_post_ids(self) -> set[uuid.UUID]:
        ids: set[uuid.UUID] = set()
        cursor: str | None = None
        for _ in range(_EXPLORE_MAX_PAGES):
            params: dict[str, Any] = {"limit": _EXPLORE_PAGE_LIMIT}
            if cursor is not None:
                params["cursor"] = cursor
            page = await self.call("GET", "/feed/explore", params=params)
            ids.update(uuid.UUID(item["post"]["id"]) for item in page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return ids

    def report(self, seconds: float) -> SeedReport:
        return SeedReport(
            created=MappingProxyType(dict(sorted(self.created.items()))),
            existing=MappingProxyType(dict(sorted(self.existing.items()))),
            contest_states=MappingProxyType(dict(self.contest_states)),
            seconds=seconds,
        )


class _UnauthorizedError(Exception):
    """A 401 answer to an authenticated call (log in again)."""


def _summary(report: SeedReport, password: str) -> Sequence[str]:
    kinds = sorted({*report.created, *report.existing})
    lines = [f"Circuif seed finished in {report.seconds:.1f} s."]
    lines.extend(
        f"  {kind}: {report.created.get(kind, 0)} created, {report.existing.get(kind, 0)} existing"
        for kind in kinds
    )
    lines.append("Contests:")
    lines.extend(f"  {slug}: {state}" for slug, state in report.contest_states.items())
    lines.append(f"Demo accounts (shared development password: {password}):")
    lines.extend(
        f"  {item.email}  {item.username}  ({item.role}{', frozen' if item.frozen else ''})"
        for item in data.USERS
    )
    return lines


async def run_seed(
    settings: Settings,
    *,
    password: str = DEFAULT_SEED_PASSWORD,
    now: datetime | None = None,
    echo: Callable[[str], None] = print,
) -> SeedReport:
    """Build (or complete) the demo world and verify it; see the module docstring.

    ``now`` is the real time the contest lifecycle and the verification use
    (default: the current time). Raises :class:`SeedRefusedError` before
    writing anything, and :class:`SeedVerificationError` when a step fails or
    the world differs from the design.
    """
    if settings.is_production_like:
        msg = f"the seed never runs in {settings.environment.value}: it creates demo accounts"
        raise SeedRefusedError(msg)
    if check_password_policy(password, min_length=settings.security.password_min_length):
        msg = "the seed password does not meet the password policy"
        raise SeedRefusedError(msg)
    started = time.monotonic()
    config = seed_settings(settings)
    application = create_app(config)
    async with application.router.lifespan_context(application):
        await _check_buckets()
        await _check_migrations(db.sessionmaker)
        await guard_workers(config, echo=echo)
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://seed.local") as http:
            world = _World(
                settings=config,
                http=http,
                password=password,
                now=now or datetime.now(UTC),
                handlers=consumer_handlers(config),
            )
            await world.build()
            await world.verify()
    report = world.report(time.monotonic() - started)
    for line in _summary(report, password):
        echo(line)
    logger.info(
        "seed_completed", created=sum(report.created.values()), seconds=round(report.seconds, 1)
    )
    return report
