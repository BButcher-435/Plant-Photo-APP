"""Authentication use cases and the auth module's public interface.

Transactions: these functions receive an :class:`AsyncSession` and never
commit; the router (or the CLI) owns every transaction boundary. Password
hashing is CPU and memory bound (Argon2id), so it never runs inside a
transaction: callers verify or hash first (:func:`check_password`,
:func:`hash_password`), then open the short transaction that writes. A
request waiting for a hashing slot therefore never holds a database
connection.

Lock order: every use case that changes a user and its refresh tokens locks
the ``users`` row first, then refresh token rows. ``logout-all``, role and
status changes ``UPDATE users`` (row lock) and then revoke refresh tokens in
the same transaction; a refresh takes ``FOR SHARE`` on the user, then
``FOR UPDATE`` on the presented token. The two therefore serialise on the
user row and can never deadlock, and whichever commits second sees the first
one's rows: a refresh that loses the race finds its token revoked, a
``logout-all`` that loses it revokes the successor the refresh issued.

Refresh tokens rotate strictly (no grace window): every refresh revokes the
presented token (``rotated``) and issues its successor in the same family.
Presenting a rotated token again is treated as theft: the whole family is
revoked (``reuse_detected``). The documented trade-off: a client that loses
the refresh response must log in again.

Auth-state cache: every authenticated request checks the user's
``{role, status, token_version}`` (:class:`AuthState`) through Redis
(``auth:state:<user_id>``, :class:`AuthStateCache`), filled from the
database on a miss with ``SET ... NX``. Any change of these three values
calls :func:`invalidate_auth_state` after its commit, which writes a
tombstone instead of deleting the key: a reader that loaded the old values
before the commit can then no longer cache them, because its ``SET NX``
fails on the tombstone; readers that see the tombstone load from the
database without caching until it expires.

Public interface for other modules: :func:`get_public_profiles`,
:func:`get_user_briefs`, :func:`active_user_ids`, :func:`is_active_user`,
:func:`get_expert_specialties`,
:func:`invalidate_auth_state`.
"""

from __future__ import annotations

import asyncio
import hashlib
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, TypeVar

import anyio
import orjson
import sqlalchemy as sa
import structlog
from email_validator import EmailNotValidError, validate_email
from redis.asyncio import Redis
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import SecuritySettings, get_settings
from app.core.db import violated_constraint
from app.core.enums import UserRole
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationError,
)
from app.core.orm import uuid7, uuid_array_param
from app.core.redis import SlidingWindowRateLimiter, build_key, redis_manager
from app.core.security import (
    AccessTokenCodec,
    PasswordHasher,
    PasswordIssue,
    RefreshTokenHasher,
    check_password_policy,
    generate_refresh_token,
)
from app.core.storage import KeySpace, object_storage
from app.modules.auth.enums import RefreshTokenRevokeReason, UserStatus
from app.modules.auth.models import ExpertSpecialty, RefreshToken, User, UserProfile

logger = structlog.get_logger(__name__)

R = TypeVar("R")

# Constraints whose violation is an expected outcome (race-safe uniqueness).
EMAIL_UNIQUE_CONSTRAINT: Final = "uq_users_email"
USERNAME_UNIQUE_CONSTRAINT: Final = "uq_user_profiles_username"
SPECIALTY_CATEGORY_FOREIGN_KEY: Final = "fk_expert_specialties_category_code_taxon_categories"

# Argon2id runs at most this many hashes at once per event loop: each one
# takes ``argon2_memory_cost_kib`` of memory (64 MiB by default) and a CPU
# core, so a login burst queues instead of exhausting memory.
PASSWORD_HASHING_CONCURRENCY: Final = 4

# Refresh tokens are deleted this long after they expire (daily maintenance).
REFRESH_TOKEN_RETENTION: Final = timedelta(days=30)
DEFAULT_PURGE_BATCH_SIZE: Final = 1000
DEFAULT_PURGE_MAX_BATCHES: Final = 1000

# Value of an invalidated ``auth:state:<user_id>`` entry.
AUTH_STATE_TOMBSTONE: Final = b"invalidated"

# Rate limiter names (Redis keys ``<prefix>:ratelimit:<name>:<identifier>``).
LOGIN_LIMITER: Final = "login"
LOGIN_IP_LIMITER: Final = "login-ip"
LOGIN_ACCOUNT_LIMITER: Final = "login-account"
REGISTRATION_LIMITER: Final = "register"
REFRESH_LIMITER: Final = "refresh"

# Revocation reason per status a user is moved to (logins and refreshes
# of a non-active account are refused anyway; this records why).
_STATUS_REVOKE_REASONS: Final = {
    UserStatus.FROZEN: RefreshTokenRevokeReason.ACCOUNT_FROZEN,
    UserStatus.BANNED: RefreshTokenRevokeReason.ADMIN,
    UserStatus.DELETED: RefreshTokenRevokeReason.ADMIN,
}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class InvalidEmailError(ValidationError):
    default_code = "invalid_email"
    default_detail = "The e-mail address is not valid."


class WeakPasswordError(ValidationError):
    """The password violates the policy; ``issues`` lists the reasons (codes)."""

    default_code = "weak_password"
    default_detail = "The password does not meet the password policy."

    def __init__(self, issues: Sequence[PasswordIssue]) -> None:
        self.issues = tuple(issues)
        super().__init__(extensions={"issues": [issue.value for issue in self.issues]})


class EmailTakenError(ConflictError):
    default_code = "email_taken"
    default_detail = "An account with this e-mail address already exists."


class UsernameTakenError(ConflictError):
    default_code = "username_taken"
    default_detail = "This username is already taken."


class InvalidCredentialsError(AuthenticationError):
    default_code = "invalid_credentials"
    default_detail = "The e-mail address or the password is incorrect."


class AccountBannedError(PermissionDeniedError):
    default_code = "account_banned"
    default_detail = "This account has been banned."


class AccountFrozenError(PermissionDeniedError):
    default_code = "account_frozen"
    default_detail = "This account is frozen."


class InvalidRefreshTokenError(AuthenticationError):
    default_code = "invalid_refresh_token"
    default_detail = "The refresh token is invalid or has expired. Please log in again."


class RefreshTokenReusedError(AuthenticationError):
    default_code = "refresh_token_reused"
    default_detail = (
        "The refresh token was already used. Every session it belonged to has been "
        "ended; please log in again."
    )


class TokenRevokedError(AuthenticationError):
    default_code = "token_revoked"
    default_detail = "The access token has been revoked. Please refresh it or log in again."
    www_authenticate = 'Bearer error="invalid_token"'


class UnknownCategoryError(NotFoundError):
    default_code = "category_not_found"
    default_detail = "The taxon category does not exist."


# ---------------------------------------------------------------------------
# Security primitives and password work
# ---------------------------------------------------------------------------


class AuthToolkit:
    """The security primitives of one configuration (built once per application).

    Holding one :class:`PasswordHasher` keeps its dummy hash (used for unknown
    e-mail addresses) computed once per process.
    """

    def __init__(self, settings: SecuritySettings) -> None:
        self.settings = settings
        self.passwords = PasswordHasher(settings)
        self.access_tokens = AccessTokenCodec(settings)
        self.refresh_tokens = RefreshTokenHasher(settings)

    async def warm_up(self) -> None:
        """Compute the dummy hash now, so the first login for an unknown
        e-mail address takes as long as any other failed login."""
        await _password_work(self.passwords.dummy_verify, "")


@dataclass(slots=True)
class _LoopLimiter:
    loop: asyncio.AbstractEventLoop
    limiter: anyio.CapacityLimiter


_hashing_slots: _LoopLimiter | None = None


def _hashing_limiter() -> anyio.CapacityLimiter:
    """The password hashing limiter of the running event loop."""
    global _hashing_slots  # noqa: PLW0603 - per event loop singleton
    loop = asyncio.get_running_loop()
    if _hashing_slots is None or _hashing_slots.loop is not loop:
        _hashing_slots = _LoopLimiter(loop, anyio.CapacityLimiter(PASSWORD_HASHING_CONCURRENCY))
    return _hashing_slots.limiter


async def _password_work(function: Callable[[str], R], password: str) -> R:
    return await anyio.to_thread.run_sync(function, password, limiter=_hashing_limiter())


async def hash_password(toolkit: AuthToolkit, password: str) -> str:
    """Argon2id hash of ``password``, computed in a worker thread."""
    return await _password_work(toolkit.passwords.hash, password)


# ---------------------------------------------------------------------------
# E-mail addresses and login identity
# ---------------------------------------------------------------------------


def _nfkc_stripped(raw: str) -> str:
    return unicodedata.normalize("NFKC", raw).strip()


def normalize_email(raw: str) -> str:
    """The form an e-mail address is stored and looked up in.

    NFKC normalised and stripped, then syntax checked by ``email-validator``
    without DNS queries; its normalisation lowercases the domain and decodes
    IDNA. The column is ``CITEXT``, so the case of the local part never
    matters for uniqueness or lookup. Raises :class:`InvalidEmailError`.
    """
    try:
        return validate_email(_nfkc_stripped(raw), check_deliverability=False).normalized
    except EmailNotValidError:
        raise InvalidEmailError from None


def account_key(email: str) -> str:
    """Rate limiting identifier of an account: SHA-256 (hex) of the folded
    e-mail address, so Redis never holds the address itself."""
    return hashlib.sha256(email.casefold().encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class LoginIdentity:
    """Who a login attempt claims to be."""

    # Normalised address to look up; None when the input is not an address
    # (such a login fails exactly like one for an unknown address).
    email: str | None = field(repr=False)
    account_key: str


def login_identity(raw_email: str) -> LoginIdentity:
    """Normalise a login e-mail the way registration does (never raises)."""
    stripped = _nfkc_stripped(raw_email)
    try:
        email: str | None = validate_email(stripped, check_deliverability=False).normalized
    except EmailNotValidError:
        email = None
    return LoginIdentity(email=email, account_key=account_key(email or stripped))


# ---------------------------------------------------------------------------
# Rate limits
# ---------------------------------------------------------------------------


def _login_identifier(client: str, account: str) -> str:
    return f"{client}|{account}"


class AuthRateLimits:
    """The sliding-window rate limits of the authentication endpoints.

    ``client`` is the caller's rate limiting identifier
    (:func:`app.modules.auth.dependencies.client_rate_limit_key`): the client
    IP, for IPv6 its /64 network. Login is admitted only if three limiters
    agree, checked in this order and before any password work: client +
    account (``login``), client (``login-ip``) and account
    (``login-account``, which also stops one account being sprayed from many
    addresses). Registration and refresh are limited per client. A limiter
    counts every attempt it admits, whatever the outcome (also when a later
    limiter rejects it), and none it rejects. A successful login clears its
    client + account window only, never the client or account windows.
    """

    def __init__(self, redis: Redis, *, key_prefix: str, settings: SecuritySettings) -> None:
        self._redis = redis
        self._key_prefix = key_prefix
        self._settings = settings

    @classmethod
    def from_redis_manager(cls, settings: SecuritySettings) -> AuthRateLimits:
        return cls(redis_manager.client, key_prefix=redis_manager.key_prefix, settings=settings)

    def _limiter(self, name: str, limit: int, window_seconds: int) -> SlidingWindowRateLimiter:
        return SlidingWindowRateLimiter(
            self._redis,
            key_prefix=self._key_prefix,
            name=name,
            limit=limit,
            window_seconds=window_seconds,
        )

    def _login_limiter(self) -> SlidingWindowRateLimiter:
        return self._limiter(
            LOGIN_LIMITER,
            self._settings.login_attempts_per_window,
            self._settings.login_window_seconds,
        )

    @staticmethod
    async def _admit(limiter: SlidingWindowRateLimiter, name: str, identifier: str) -> None:
        result = await limiter.hit(identifier)
        if not result.allowed:
            logger.info("auth_rate_limited", limiter=name)
            raise RateLimitedError(result.retry_after_seconds)

    async def admit_login(self, *, client: str, account: str) -> None:
        settings = self._settings
        await self._admit(self._login_limiter(), LOGIN_LIMITER, _login_identifier(client, account))
        await self._admit(
            self._limiter(
                LOGIN_IP_LIMITER,
                settings.login_ip_attempts_per_window,
                settings.login_window_seconds,
            ),
            LOGIN_IP_LIMITER,
            client,
        )
        await self._admit(
            self._limiter(
                LOGIN_ACCOUNT_LIMITER,
                settings.login_account_attempts_per_window,
                settings.login_account_window_seconds,
            ),
            LOGIN_ACCOUNT_LIMITER,
            account,
        )

    async def login_succeeded(self, *, client: str, account: str) -> None:
        await self._login_limiter().reset(_login_identifier(client, account))

    async def admit_registration(self, *, client: str) -> None:
        limiter = self._limiter(
            REGISTRATION_LIMITER,
            self._settings.registrations_per_window,
            self._settings.registration_window_seconds,
        )
        await self._admit(limiter, REGISTRATION_LIMITER, client)

    async def admit_refresh(self, *, client: str) -> None:
        limiter = self._limiter(
            REFRESH_LIMITER,
            self._settings.refresh_attempts_per_window,
            self._settings.refresh_window_seconds,
        )
        await self._admit(limiter, REFRESH_LIMITER, client)


# ---------------------------------------------------------------------------
# Auth state and its cache
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AuthState:
    """What every authenticated request checks against its access token."""

    role: UserRole
    status: UserStatus
    token_version: int

    def to_json(self) -> bytes:
        return orjson.dumps(
            {
                "role": self.role.value,
                "status": self.status.value,
                "token_version": self.token_version,
            }
        )

    @classmethod
    def from_json(cls, raw: bytes | str) -> AuthState | None:
        """The decoded state, or ``None`` for anything else (tombstone, garbage)."""
        try:
            data = orjson.loads(raw)
            version = data["token_version"]
            if not isinstance(version, int) or isinstance(version, bool) or version < 0:
                return None
            return cls(UserRole(data["role"]), UserStatus(data["status"]), version)
        except (orjson.JSONDecodeError, KeyError, TypeError, ValueError):
            return None


async def load_auth_state(session: AsyncSession, user_id: uuid.UUID) -> AuthState | None:
    """The user's current auth state from the database (``None``: no such user)."""
    row = (
        await session.execute(
            sa.select(User.role, User.status, User.token_version).where(User.id == user_id)
        )
    ).one_or_none()
    if row is None:
        return None
    return AuthState(row.role, row.status, row.token_version)


class _NotRead:
    """Marker type: the caller did not read the cached value (see ``resolve``)."""


NOT_READ: Final = _NotRead()


class AuthStateCache:
    """Cache-aside of :class:`AuthState` in Redis with tombstone invalidation."""

    def __init__(self, redis: Redis, *, key_prefix: str, ttl_seconds: int) -> None:
        self._redis = redis
        self._key_prefix = key_prefix
        self._ttl_seconds = ttl_seconds

    @classmethod
    def from_redis_manager(cls, settings: SecuritySettings) -> AuthStateCache:
        """The cache on the process-wide Redis client."""
        return cls(
            redis_manager.client,
            key_prefix=redis_manager.key_prefix,
            ttl_seconds=settings.auth_state_cache_seconds,
        )

    def key(self, user_id: uuid.UUID) -> str:
        return build_key(self._key_prefix, "auth", "state", user_id)

    async def resolve(
        self,
        user_id: uuid.UUID,
        loader: Callable[[], Awaitable[AuthState | None]],
        *,
        cached: bytes | str | _NotRead | None = NOT_READ,
    ) -> AuthState | None:
        """The cached state, or ``loader()``'s, cached only if no tombstone was seen.

        ``SET NX`` never overwrites a tombstone written after the miss, so a
        state loaded before a concurrent change cannot outlive that change.
        ``cached`` is the value of :meth:`key` when the caller already read it
        (in one round trip with other keys); by default it is read here.
        """
        key = self.key(user_id)
        raw = await self._redis.get(key) if isinstance(cached, _NotRead) else cached
        if raw is not None:
            found = AuthState.from_json(raw)
            if found is not None:
                return found
        state = await loader()
        if raw is None and state is not None:
            await self._redis.set(key, state.to_json(), ex=self._ttl_seconds, nx=True)
        return state

    async def invalidate(self, user_id: uuid.UUID) -> None:
        """Write the tombstone (call after the commit of the change)."""
        await self._redis.set(self.key(user_id), AUTH_STATE_TOMBSTONE, ex=self._ttl_seconds)


async def invalidate_auth_state(
    user_id: uuid.UUID, *, settings: SecuritySettings | None = None
) -> None:
    """Invalidate the cached auth state of ``user_id`` on the process-wide Redis.

    Every change of a user's ``role``, ``status`` or ``token_version`` calls
    this after its commit, otherwise the change takes effect only when the
    cached entry expires (``auth_state_cache_seconds``).
    """
    cache = AuthStateCache.from_redis_manager(settings or get_settings().security)
    await cache.invalidate(user_id)


# ---------------------------------------------------------------------------
# Sessions: token issuance and the account view
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TokenGrant:
    """A freshly issued access token and refresh token."""

    access_token: str = field(repr=False)
    expires_in: int
    refresh_token: str = field(repr=False)
    refresh_expires_in: int
    family_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class AccountView:
    """The caller's own account (``GET /auth/me``)."""

    id: uuid.UUID
    email: str = field(repr=False)
    role: UserRole
    status: UserStatus
    username: str
    display_name: str | None
    specialties: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IssuedSession:
    account: AccountView
    tokens: TokenGrant


async def _database_now(session: AsyncSession) -> datetime:
    """The transaction timestamp: one clock for issuing and expiring tokens."""
    now: datetime = (await session.execute(sa.select(sa.func.now()))).scalar_one()
    return now


async def _issue_tokens(
    session: AsyncSession,
    toolkit: AuthToolkit,
    *,
    user_id: uuid.UUID,
    role: UserRole,
    token_version: int,
    family_id: uuid.UUID,
    now: datetime,
) -> tuple[TokenGrant, RefreshToken]:
    """Add a refresh token row of ``family_id`` and issue an access token.

    Only the keyed hash of the refresh token is stored. ``ip_address`` and
    ``user_agent`` stay NULL (KVKK data minimisation).
    """
    raw = generate_refresh_token()
    ttl = toolkit.settings.refresh_token_ttl_seconds
    row = RefreshToken(
        id=uuid7(),
        user_id=user_id,
        family_id=family_id,
        token_hash=toolkit.refresh_tokens.hash(raw),
        issued_at=now,
        expires_at=now + timedelta(seconds=ttl),
    )
    session.add(row)
    await session.flush()
    access = toolkit.access_tokens.issue(user_id=user_id, role=role, token_version=token_version)
    grant = TokenGrant(
        access_token=access.token,
        expires_in=access.expires_in,
        refresh_token=raw,
        refresh_expires_in=ttl,
        family_id=family_id,
    )
    return grant, row


async def get_expert_specialties(session: AsyncSession, user_id: uuid.UUID) -> frozenset[str]:
    """Category codes ``user_id`` may review as an expert (empty if none)."""
    codes = await session.scalars(
        sa.select(ExpertSpecialty.category_code).where(ExpertSpecialty.user_id == user_id)
    )
    return frozenset(codes)


async def get_account(session: AsyncSession, user_id: uuid.UUID) -> AccountView | None:
    """The account of ``user_id`` with its profile, or ``None`` (deleted/unknown)."""
    row = (
        await session.execute(
            sa.select(
                User.email,
                User.role,
                User.status,
                UserProfile.username,
                UserProfile.display_name,
            )
            .join(UserProfile, UserProfile.user_id == User.id)
            .where(User.id == user_id)
        )
    ).one_or_none()
    if row is None or row.email is None:
        return None
    specialties = await get_expert_specialties(session, user_id)
    return AccountView(
        id=user_id,
        email=row.email,
        role=row.role,
        status=row.status,
        username=row.username,
        display_name=row.display_name,
        specialties=tuple(sorted(specialties)),
    )


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NewAccount:
    """Validated registration input (the password is hashed separately)."""

    email: str = field(repr=False)
    username: str
    display_name: str | None


def prepare_registration(
    toolkit: AuthToolkit,
    *,
    email: str,
    password: str,
    username: str,
    display_name: str | None,
) -> NewAccount:
    """Validate e-mail and password; raises :class:`InvalidEmailError` or
    :class:`WeakPasswordError` (with the policy issue codes)."""
    normalized = normalize_email(email)
    issues = check_password_policy(
        password, min_length=toolkit.settings.password_min_length, email=normalized
    )
    if issues:
        raise WeakPasswordError(issues)
    return NewAccount(email=normalized, username=username, display_name=display_name)


async def create_account(
    session: AsyncSession, toolkit: AuthToolkit, account: NewAccount, *, password_hash: str
) -> IssuedSession:
    """Insert the user (role ``user``, status ``active``) and its profile, and
    start a session (new token family).

    ``user_settings`` is not created (a missing row means defaults).
    Duplicates are detected by the unique constraints, so concurrent
    registrations of one address or username are safe: the loser gets
    :class:`EmailTakenError` / :class:`UsernameTakenError` and its
    transaction must be rolled back.
    """
    now = await _database_now(session)
    user = User(
        id=uuid7(),
        email=account.email,
        password_hash=password_hash,
        role=UserRole.USER,
        status=UserStatus.ACTIVE,
        token_version=0,
        last_login_at=now,
    )
    session.add(user)
    session.add(
        UserProfile(user_id=user.id, username=account.username, display_name=account.display_name)
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        constraint = violated_constraint(exc)
        if constraint == EMAIL_UNIQUE_CONSTRAINT:
            raise EmailTakenError from None
        if constraint == USERNAME_UNIQUE_CONSTRAINT:
            raise UsernameTakenError from None
        raise
    tokens, _ = await _issue_tokens(
        session,
        toolkit,
        user_id=user.id,
        role=UserRole.USER,
        token_version=0,
        family_id=uuid7(),
        now=now,
    )
    logger.info("account_registered", user_id=str(user.id))
    view = AccountView(
        id=user.id,
        email=account.email,
        role=UserRole.USER,
        status=UserStatus.ACTIVE,
        username=account.username,
        display_name=account.display_name,
        specialties=(),
    )
    return IssuedSession(account=view, tokens=tokens)


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LoginCandidate:
    """The account a login e-mail belongs to, as read before verification."""

    user_id: uuid.UUID
    password_hash: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class PasswordCheck:
    valid: bool
    # Set when the stored hash used outdated Argon2 parameters.
    new_hash: str | None = field(default=None, repr=False)


async def find_login_candidate(
    session: AsyncSession, identity: LoginIdentity
) -> LoginCandidate | None:
    """The account of ``identity`` whatever its status (status is only
    revealed once the password has been verified)."""
    if identity.email is None:
        return None
    row = (
        await session.execute(
            sa.select(User.id, User.password_hash).where(User.email == identity.email)
        )
    ).one_or_none()
    if row is None or row.password_hash is None:
        return None
    return LoginCandidate(user_id=row.id, password_hash=row.password_hash)


async def check_password(
    toolkit: AuthToolkit, candidate: LoginCandidate | None, password: str
) -> PasswordCheck:
    """Verify ``password`` (worker thread, bounded concurrency).

    For an unknown account the same Argon2 verification runs against a dummy
    hash with the configured parameters, so the response time does not tell
    whether an address is registered. A valid password stored with outdated
    parameters is rehashed here, outside any transaction.
    """
    passwords = toolkit.passwords
    if candidate is None:
        await _password_work(passwords.dummy_verify, password)
        return PasswordCheck(valid=False)
    stored = candidate.password_hash

    def verify(plain: str) -> PasswordCheck:
        if not passwords.verify(stored, plain):
            return PasswordCheck(valid=False)
        if passwords.needs_rehash(stored):
            return PasswordCheck(valid=True, new_hash=passwords.hash(plain))
        return PasswordCheck(valid=True)

    return await _password_work(verify, password)


async def open_session(
    session: AsyncSession,
    toolkit: AuthToolkit,
    candidate: LoginCandidate,
    *,
    new_password_hash: str | None = None,
) -> IssuedSession:
    """Finish a login whose password was verified: status check, ``last_login_at``,
    optional rehash, new token family.

    Locks the user row, so a concurrent ``logout-all``, role or status change
    either sees this session's refresh token or happens before it. Banned and
    frozen accounts get 403; a password changed (or account deleted) since the
    verification gets 401.
    """
    row = (
        await session.execute(
            sa.select(User.role, User.status, User.token_version, User.password_hash)
            .where(User.id == candidate.user_id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE
        )
    ).one_or_none()
    if row is None or row.password_hash != candidate.password_hash:
        raise InvalidCredentialsError
    if row.status is UserStatus.BANNED:
        logger.info("login_rejected", reason="account_banned", user_id=str(candidate.user_id))
        raise AccountBannedError
    if row.status is UserStatus.FROZEN:
        logger.info("login_rejected", reason="account_frozen", user_id=str(candidate.user_id))
        raise AccountFrozenError
    if row.status is not UserStatus.ACTIVE:
        raise InvalidCredentialsError
    now = await _database_now(session)
    values: dict[str, Any] = {"last_login_at": now}
    if new_password_hash is not None:
        values["password_hash"] = new_password_hash
    await session.execute(sa.update(User).where(User.id == candidate.user_id).values(**values))
    tokens, _ = await _issue_tokens(
        session,
        toolkit,
        user_id=candidate.user_id,
        role=row.role,
        token_version=row.token_version,
        family_id=uuid7(),
        now=now,
    )
    logger.info(
        "login_succeeded",
        user_id=str(candidate.user_id),
        password_rehashed=new_password_hash is not None,
    )
    account = await get_account(session, candidate.user_id)
    if account is None:
        raise InvalidCredentialsError
    return IssuedSession(account=account, tokens=tokens)


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RefreshDenied:
    """A refused refresh. Its database effects (a revoked family) must be
    committed before ``error`` is raised."""

    error: AuthenticationError


async def _revoke_family(
    session: AsyncSession,
    family_id: uuid.UUID,
    reason: RefreshTokenRevokeReason,
    now: datetime,
) -> int:
    result = await session.execute(
        sa.update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason)
        .returning(RefreshToken.id)
        .execution_options(synchronize_session=False)
    )
    return len(result.all())


async def _revoke_user_tokens(
    session: AsyncSession, user_id: uuid.UUID, reason: RefreshTokenRevokeReason
) -> int:
    now = await _database_now(session)
    result = await session.execute(
        sa.update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason)
        .returning(RefreshToken.id)
        .execution_options(synchronize_session=False)
    )
    return len(result.all())


async def _lock_presented_token(
    session: AsyncSession, token_hash: str
) -> tuple[AuthState, RefreshToken] | None:
    """Lock the owner (``FOR SHARE``), then the token row (``FOR UPDATE``), in lock order."""
    owner_id = await session.scalar(
        sa.select(RefreshToken.user_id).where(RefreshToken.token_hash == token_hash)
    )
    if owner_id is None:
        return None
    owner = (
        await session.execute(
            sa.select(User.role, User.status, User.token_version)
            .where(User.id == owner_id)
            .with_for_update(read=True)
        )
    ).one_or_none()
    token = await session.scalar(
        sa.select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if owner is None or token is None or token.user_id != owner_id:
        return None
    return AuthState(owner.role, owner.status, owner.token_version), token


async def _refusal(
    session: AsyncSession, owner: AuthState, token: RefreshToken, now: datetime
) -> RefreshDenied | None:
    """Why the locked ``token`` of ``owner`` cannot be rotated (``None``: it can)."""
    if owner.status is not UserStatus.ACTIVE:
        reason = _STATUS_REVOKE_REASONS.get(owner.status, RefreshTokenRevokeReason.ADMIN)
        await _revoke_family(session, token.family_id, reason, now)
        return RefreshDenied(InvalidRefreshTokenError())
    if token.revoked_reason is RefreshTokenRevokeReason.ROTATED:
        revoked = await _revoke_family(
            session, token.family_id, RefreshTokenRevokeReason.REUSE_DETECTED, now
        )
        logger.warning(
            "refresh_token_reuse_detected",
            user_id=str(token.user_id),
            family_id=str(token.family_id),
            revoked=revoked,
        )
        return RefreshDenied(RefreshTokenReusedError())
    if token.revoked_at is not None or token.expires_at <= now:
        return RefreshDenied(InvalidRefreshTokenError())
    return None


async def rotate_refresh_token(
    session: AsyncSession, toolkit: AuthToolkit, refresh_token: str
) -> TokenGrant | RefreshDenied:
    """Exchange ``refresh_token`` for a new access token and its successor.

    One transaction, in lock order: the token's owner is read without a lock,
    the owner's ``role, status, token_version`` are read ``FOR SHARE``, then
    the token row is locked ``FOR UPDATE`` and re-read. Then:

    * owner not active: its family is revoked (``account_frozen`` for frozen,
      ``admin`` otherwise) -> ``invalid_refresh_token``;
    * token revoked as ``rotated`` (reuse): every live token of the family is
      revoked (``reuse_detected``), a security warning is logged (user and
      family ids only) -> ``refresh_token_reused``;
    * token revoked otherwise, expired or unknown -> ``invalid_refresh_token``;
    * else the token is revoked (``rotated``, ``replaced_by_id``) and its
      successor issued in the same family; the access token carries the role
      and token version just read.
    """
    locked = await _lock_presented_token(session, toolkit.refresh_tokens.hash(refresh_token))
    if locked is None:
        return RefreshDenied(InvalidRefreshTokenError())
    owner, token = locked
    now = await _database_now(session)
    refusal = await _refusal(session, owner, token, now)
    if refusal is not None:
        return refusal
    grant, successor = await _issue_tokens(
        session,
        toolkit,
        user_id=token.user_id,
        role=owner.role,
        token_version=owner.token_version,
        family_id=token.family_id,
        now=now,
    )
    # The successor row exists (flushed) before it is referenced.
    token.revoked_at = now
    token.revoked_reason = RefreshTokenRevokeReason.ROTATED
    token.replaced_by_id = successor.id
    token.last_used_at = now
    await session.flush()
    return grant


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


async def revoke_token_family(
    session: AsyncSession, toolkit: AuthToolkit, *, user_id: uuid.UUID, refresh_token: str
) -> bool:
    """Revoke (``logout``) the family of ``refresh_token`` if it belongs to ``user_id``.

    Returns whether it did; the caller answers the same either way, so a
    logout never reveals anything about another user's token. The presented
    token row is locked first, so a refresh of it that is in flight finishes
    before the family is read, and its successor is revoked too.
    """
    token_hash = toolkit.refresh_tokens.hash(refresh_token)
    family_id = await session.scalar(
        sa.select(RefreshToken.family_id)
        .where(RefreshToken.token_hash == token_hash, RefreshToken.user_id == user_id)
        .with_for_update()
    )
    if family_id is None:
        return False
    now = await _database_now(session)
    await _revoke_family(session, family_id, RefreshTokenRevokeReason.LOGOUT, now)
    return True


async def end_all_sessions(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Logout-all: ``token_version += 1`` (row lock), then revoke every live
    refresh token (``logout``). Returns the number of tokens revoked.

    Call :func:`invalidate_auth_state` after the commit.
    """
    await session.execute(
        sa.update(User)
        .where(User.id == user_id)
        .values(token_version=User.token_version + 1)
        .execution_options(synchronize_session=False)
    )
    revoked = await _revoke_user_tokens(session, user_id, RefreshTokenRevokeReason.LOGOUT)
    logger.info("all_sessions_ended", user_id=str(user_id), revoked=revoked)
    return revoked


# ---------------------------------------------------------------------------
# Administration (CLI and future account management)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UserSummary:
    id: uuid.UUID
    role: UserRole
    status: UserStatus


async def find_user_by_email(session: AsyncSession, email: str) -> UserSummary | None:
    """The live account registered with ``email`` (normalised like registration)."""
    try:
        normalized = normalize_email(email)
    except InvalidEmailError:
        return None
    row = (
        await session.execute(
            sa.select(User.id, User.role, User.status).where(User.email == normalized)
        )
    ).one_or_none()
    return None if row is None else UserSummary(row.id, row.role, row.status)


async def set_role(session: AsyncSession, user_id: uuid.UUID, role: UserRole) -> bool:
    """Give ``user_id`` the role ``role``; returns whether anything changed.

    A change bumps ``token_version`` and revokes every live refresh token
    (``admin``) in the same transaction, after locking the user row; the
    user has to log in again. Granting the current role changes nothing.
    Call :func:`invalidate_auth_state` after the commit.
    """
    changed = await session.scalar(
        sa.update(User)
        .where(User.id == user_id, User.role != role, User.status != UserStatus.DELETED)
        .values(role=role, token_version=User.token_version + 1)
        .returning(User.id)
        .execution_options(synchronize_session=False)
    )
    if changed is None:
        return False
    revoked = await _revoke_user_tokens(session, user_id, RefreshTokenRevokeReason.ADMIN)
    logger.info("account_role_changed", user_id=str(user_id), role=role.value, revoked=revoked)
    return True


async def set_account_status(session: AsyncSession, user_id: uuid.UUID, status: UserStatus) -> bool:
    """Move ``user_id`` to ``status`` (active, frozen or banned); returns whether it changed.

    A change bumps ``token_version`` (row lock first); freezing and banning
    also revoke every live refresh token (``account_frozen`` / ``admin``) in
    the same transaction. Deleting an account is its anonymisation (account
    management) and is refused here. Call :func:`invalidate_auth_state` after
    the commit.
    """
    if status is UserStatus.DELETED:
        msg = "accounts are deleted by anonymisation, not by a status change"
        raise ValueError(msg)
    frozen_at: Any = sa.func.now() if status is UserStatus.FROZEN else None
    changed = await session.scalar(
        sa.update(User)
        .where(User.id == user_id, User.status != status, User.status != UserStatus.DELETED)
        .values(status=status, frozen_at=frozen_at, token_version=User.token_version + 1)
        .returning(User.id)
        .execution_options(synchronize_session=False)
    )
    if changed is None:
        return False
    reason = _STATUS_REVOKE_REASONS.get(status)
    revoked = 0 if reason is None else await _revoke_user_tokens(session, user_id, reason)
    logger.info(
        "account_status_changed", user_id=str(user_id), status=status.value, revoked=revoked
    )
    return True


async def grant_specialty(
    session: AsyncSession,
    user_id: uuid.UUID,
    category_code: str,
    *,
    granted_by_id: uuid.UUID | None = None,
) -> bool:
    """Let ``user_id`` review ``category_code``; returns whether it was new.

    An unknown category raises :class:`UnknownCategoryError` (the foreign key
    decides, inside a savepoint, so the transaction stays usable).
    """
    try:
        async with session.begin_nested():
            inserted = await session.scalar(
                pg_insert(ExpertSpecialty)
                .values(user_id=user_id, category_code=category_code, granted_by_id=granted_by_id)
                .on_conflict_do_nothing()
                .returning(ExpertSpecialty.user_id)
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == SPECIALTY_CATEGORY_FOREIGN_KEY:
            raise UnknownCategoryError from None
        raise
    return inserted is not None


async def revoke_specialty(session: AsyncSession, user_id: uuid.UUID, category_code: str) -> bool:
    """Remove a specialty; returns whether ``user_id`` had it."""
    removed = await session.scalar(
        sa.delete(ExpertSpecialty)
        .where(ExpertSpecialty.user_id == user_id, ExpertSpecialty.category_code == category_code)
        .returning(ExpertSpecialty.user_id)
        .execution_options(synchronize_session=False)
    )
    return removed is not None


# ---------------------------------------------------------------------------
# Public interface for other modules
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PublicProfile:
    """What other users may see of an account."""

    user_id: uuid.UUID
    username: str
    display_name: str | None


async def get_public_profiles(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PublicProfile]:
    """Public profiles by user id. Ids without a profile (anonymised accounts,
    unknown ids) are absent: clients show them as a deleted user."""
    ids = set(user_ids)
    if not ids:
        return {}
    rows = await session.execute(
        sa.select(UserProfile.user_id, UserProfile.username, UserProfile.display_name).where(
            UserProfile.user_id.in_(ids)
        )
    )
    return {row.user_id: PublicProfile(row.user_id, row.username, row.display_name) for row in rows}


# Avatar keys that may never be served: client-writable uploads and ingested originals.
_UNSERVABLE_KEY_PREFIXES: Final = (f"{KeySpace.UPLOADS}/", f"{KeySpace.INGESTED}/")


@dataclass(frozen=True, slots=True)
class UserBrief:
    """A user as other modules render them.

    ``is_active`` is False for frozen, banned and anonymised (deleted)
    accounts; their brief then carries no profile data at all (fail closed:
    a caller that forgets to check ``is_active`` still shows nothing).
    ``avatar_url`` is the public URL of the avatar derivative.
    """

    id: uuid.UUID
    username: str | None
    display_name: str | None
    avatar_url: str | None
    is_active: bool


def _avatar_url(avatar_key: str | None) -> str | None:
    if not avatar_key or avatar_key.startswith(_UNSERVABLE_KEY_PREFIXES):
        return None
    return object_storage.public_url(avatar_key)


# Built once: feed pages and map cards ask for the briefs of their authors.
_USER_BRIEFS: Final = (
    sa.select(
        User.id,
        User.status,
        UserProfile.username,
        UserProfile.display_name,
        UserProfile.avatar_key,
    )
    .outerjoin(UserProfile, UserProfile.user_id == User.id)
    .where(User.id == sa.any_(uuid_array_param("user_ids")))
)


async def get_user_briefs(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, UserBrief]:
    """:class:`UserBrief` of every existing user among ``ids`` (unknown ids are absent).

    Reading an avatar URL needs the initialised ``object_storage`` (API and
    worker processes); users without an avatar need nothing.
    """
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(_USER_BRIEFS, {"user_ids": wanted})
    briefs: dict[uuid.UUID, UserBrief] = {}
    for row in rows:
        active = row.status == UserStatus.ACTIVE and row.username is not None
        briefs[row.id] = (
            UserBrief(
                id=row.id,
                username=row.username,
                display_name=row.display_name,
                avatar_url=_avatar_url(row.avatar_key),
                is_active=True,
            )
            if active
            else UserBrief(
                id=row.id, username=None, display_name=None, avatar_url=None, is_active=False
            )
        )
    return briefs


_ACTIVE_USER_IDS: Final = (
    sa.select(User.id)
    .join(UserProfile, UserProfile.user_id == User.id)
    .where(User.id == sa.any_(uuid_array_param("user_ids")), User.status == UserStatus.ACTIVE)
)


async def active_user_ids(session: AsyncSession, ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The ids among ``ids`` whose :class:`UserBrief` is active (an active account
    with a profile), without building the briefs: for callers that need only the
    decision for many users (ranking a feed's candidates)."""
    wanted = list(set(ids))
    if not wanted:
        return set()
    return set(await session.scalars(_ACTIVE_USER_IDS, {"user_ids": wanted}))


async def is_active_user(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Whether the account exists and is ``active`` (not frozen, banned or anonymised)."""
    found = await session.scalar(
        sa.select(sa.literal(True)).where(User.id == user_id, User.status == UserStatus.ACTIVE)
    )
    return bool(found)


# ---------------------------------------------------------------------------
# Maintenance
# ---------------------------------------------------------------------------


async def purge_expired_refresh_tokens(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    older_than: timedelta = REFRESH_TOKEN_RETENTION,
    batch_size: int = DEFAULT_PURGE_BATCH_SIZE,
    max_batches: int = DEFAULT_PURGE_MAX_BATCHES,
) -> int:
    """Delete refresh tokens that expired more than ``older_than`` ago.

    Revoked or not: past expiry a token can never be used, and after the
    retention it no longer helps to diagnose a reuse. Bounded batches, each
    its own short transaction (``SKIP LOCKED``: rows a refresh holds are left
    for the next run). Returns the number of rows deleted.
    """
    victims = (
        sa.select(RefreshToken.id)
        .where(RefreshToken.expires_at < sa.func.now() - older_than)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    statement = (
        sa.delete(RefreshToken)
        .where(RefreshToken.id.in_(victims.scalar_subquery()))
        .returning(RefreshToken.id)
        .execution_options(synchronize_session=False)
    )
    deleted = 0
    for _ in range(max_batches):
        async with session_factory() as session, session.begin():
            count = len((await session.execute(statement)).all())
        deleted += count
        if count < batch_size:
            break
    return deleted
