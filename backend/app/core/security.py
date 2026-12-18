"""Security primitives: password hashing, password policy, tokens and RBAC.

* Passwords: Argon2id (RFC 9106) with parameters from ``SecuritySettings``,
  and a NIST SP 800-63B policy (length range, no composition rules, rejection
  of common, repetitive, sequential and context-specific values).
* Access tokens: short-lived JWTs (HMAC) carrying the user id, role and the
  account's ``token_version``; bumping ``users.token_version`` invalidates
  every outstanding token of that user, and single tokens can be revoked
  through :class:`AccessTokenDenylist` (by ``jti``).
* Refresh tokens: opaque random strings; only their HMAC-SHA256 (keyed with a
  server-side pepper) is persisted, so a database leak does not yield usable
  tokens.
* RBAC: static role -> permission mapping. Experts verify species, moderators
  moderate content; neither role implies the other (FOG-6).

FastAPI dependencies and endpoints that use these primitives belong to the
auth module.

The password blocklist ships as package data in ``app/core/data``:
``common_passwords.txt.gz`` is derived from SecLists
(https://github.com/danielmiessler/SecLists, MIT licence, Copyright (c) 2018
Daniel Miessler; see ``SECLISTS_LICENSE.txt`` next to it) and
``context_passwords.txt`` holds hand-picked Turkish and service words.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import secrets
import unicodedata
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import cache, cached_property
from importlib import resources
from types import MappingProxyType
from typing import Any, Final

import argon2
import jwt
from redis.asyncio import Redis

from app.core.config import HMAC_MIN_KEY_BYTES, SecuritySettings
from app.core.enums import UserRole
from app.core.errors import AuthenticationError
from app.core.redis import build_key

# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------

PASSWORD_MAX_LENGTH: Final = 256
# Shorter e-mail local parts ("ab") would reject too many unrelated passwords.
_EMAIL_LOCAL_PART_MIN_MATCH = 3
# "aaaaaaaaaa", "1212121212": at most this many distinct characters.
_REPETITIVE_MAX_DISTINCT = 2
# "a1b2a1b2a1b2", "abcabcabc": a block of at most this length repeated.
_MAX_REPEATED_BLOCK = 4
# Shortest run of neighbouring characters that counts as a sequence ("abc").
_MIN_SEQUENCE_RUN = 3
# A password is sequential when at least this share of it consists of runs:
# "1234567891", "qwerty12345" and "123456789a" are, "kizilcam789" is not.
_SEQUENTIAL_SHARE = 0.75
# Words a password must not contain at all, wherever they appear.
_SERVICE_NAMES: Final = ("circuif",)

# Alphabets and keyboard rows whose neighbouring characters form sequential
# strings. Compared against the case-folded password (diacritics kept, so the
# Turkish rows keep their own letters); runs are counted in both directions.
_SEQUENCE_ROWS: Final = (
    "0123456789",
    "1234567890",  # number row: "7890" is as guessable as "0123"
    "abcdefghijklmnopqrstuvwxyz",
    "abc\u00e7defg\u011fh\u0131ijklmno\u00f6prs\u015ftu\u00fcvyz",  # Turkish alphabet
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "qwertyu\u0131op\u011f\u00fc",  # Turkish Q keyboard
    "asdfghjkl\u015fi",
    "zxcvbnm\u00f6\u00e7",
    "fg\u011f\u0131odrnhpqw",  # Turkish F keyboard
    "uiea\u00fctkmly\u015fx",
    "j\u00f6vc\u00e7zsb",
)
_SEQUENCE_INDEXES: Final = tuple(
    MappingProxyType({char: position for position, char in enumerate(row)})
    for row in _SEQUENCE_ROWS
)

# Common substitutions undone before the blocklist lookup ("p@ssw0rd").
# "1" stands for both "i" and "l", hence two tables.
_LEET_BASE: Final = {"@": "a", "4": "a", "3": "e", "0": "o", "$": "s", "5": "s", "7": "t"}
_LEET_TABLES: Final = (
    str.maketrans({**_LEET_BASE, "1": "i"}),
    str.maketrans({**_LEET_BASE, "1": "l"}),
)

_DATA_FILES: Final = resources.files("app.core") / "data"
# SecLists "xato-net-10-million-passwords-100000.txt" (the 100 000 most common
# passwords of the 10 million passwords corpus; MIT licence, see
# data/SECLISTS_LICENSE.txt), reduced to entries of at least 8 characters
# (shorter ones can never equal an acceptable password), folded with
# _fold_for_comparison and deduplicated: 38 451 entries, one per line.
_COMMON_PASSWORDS_FILE: Final = "common_passwords.txt.gz"
# Turkish and service specific words (plain text, maintained by hand).
_CONTEXT_PASSWORDS_FILE: Final = "context_passwords.txt"


class PasswordIssue(StrEnum):
    """Machine readable reasons a candidate password is rejected."""

    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    TOO_COMMON = "too_common"
    REPETITIVE = "repetitive"
    SEQUENTIAL = "sequential"
    CONTAINS_EMAIL = "contains_email"


def _normalize_password(password: str) -> str:
    # NIST SP 800-63B: normalise Unicode so that visually identical input
    # typed on different keyboards/platforms hashes identically.
    return unicodedata.normalize("NFKC", password)


def _casefold(text: str) -> str:
    # Python folds the Turkish capital dotted I to "i" + U+0307; map it to a
    # plain "i" first so it behaves like every other letter.
    return _normalize_password(text).replace("\u0130", "i").casefold()


def _fold_for_comparison(text: str) -> str:
    """Form under which passwords and blocklist entries are compared.

    Case folded, diacritics removed and the dotless i (U+0131) mapped to "i":
    Turkish users type the same word with or without Turkish letters
    ("Şifre", "SIFRE", "sifre"), and all spellings are equally guessable.
    Only used for policy checks; hashing keeps the NFKC form.
    """
    decomposed = unicodedata.normalize("NFKD", _casefold(text))
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return stripped.replace("\u0131", "i")


def _read_context_passwords() -> set[str]:
    text = (_DATA_FILES / _CONTEXT_PASSWORDS_FILE).read_text(encoding="utf-8")
    return {
        _fold_for_comparison(line.strip())
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


@cache
def common_passwords() -> frozenset[str]:
    """The password blocklist (folded entries), loaded once per process.

    Loaded lazily (a few MB of memory) so processes that never check a
    password, such as Celery workers, do not pay for it.
    """
    packed = (_DATA_FILES / _COMMON_PASSWORDS_FILE).read_bytes()
    entries = set(gzip.decompress(packed).decode("utf-8").splitlines())
    entries.discard("")
    return frozenset(entries | _read_context_passwords())


def _strip_affixes(folded: str) -> str:
    """``folded`` without leading/trailing digits, punctuation and spaces.

    "Password1!" and "2024galatasaray!" are the blocklisted word with the
    decorations people add to satisfy composition rules.
    """
    start, end = 0, len(folded)
    while start < end and not folded[start].isalpha():
        start += 1
    while end > start and not folded[end - 1].isalpha():
        end -= 1
    return folded[start:end]


def _is_common(folded: str) -> bool:
    if any(name in folded for name in _SERVICE_NAMES):
        return True
    core = _strip_affixes(folded)
    candidates = {folded, core}
    for table in _LEET_TABLES:
        # Both orders matter: "p@ssw0rd2024" needs the digits stripped first,
        # "1l0veyou!" needs its leading "1" read as a letter first.
        candidates.add(core.translate(table))
        candidates.add(_strip_affixes(folded.translate(table)))
    candidates.discard("")
    return not candidates.isdisjoint(common_passwords())


def _is_repetitive(folded: str) -> bool:
    if len(set(folded)) <= _REPETITIVE_MAX_DISTINCT:
        return True
    length = len(folded)
    return any(
        folded[period:] == folded[:-period]
        for period in range(1, min(_MAX_REPEATED_BLOCK, length // 2) + 1)
    )


def _sequential_characters(text: str) -> int:
    """How many characters of ``text`` belong to a sequence run.

    A run is at least ``_MIN_SEQUENCE_RUN`` characters that are neighbours,
    in one direction, in one of ``_SEQUENCE_ROWS``.
    """
    covered = [False] * len(text)
    for index in _SEQUENCE_INDEXES:
        positions = [index.get(char) for char in text]
        for step in (1, -1):
            run_start = 0
            for position in range(1, len(text) + 1):
                previous = positions[position - 1]
                current = positions[position] if position < len(text) else None
                if previous is not None and current is not None and current - previous == step:
                    continue
                if position - run_start >= _MIN_SEQUENCE_RUN:
                    covered[run_start:position] = [True] * (position - run_start)
                run_start = position
    return sum(covered)


def _is_sequential(text: str) -> bool:
    return _sequential_characters(text) >= _SEQUENTIAL_SHARE * len(text)


def check_password_policy(
    password: str, *, min_length: int, email: str | None = None
) -> list[PasswordIssue]:
    """Return every policy violation of ``password`` (empty list = acceptable).

    NIST SP 800-63B section 3.1.1.2: a length range, no composition rules,
    and rejection of values that are commonly used, expected or compromised:
    blocklisted passwords (also with decorating digits/punctuation or common
    character substitutions), the service name, repetitive or sequential
    strings and the user's e-mail address. Length counts Unicode code points.
    A password over the maximum length is rejected without further checks,
    so oversized input costs no more work.
    """
    normalized = _normalize_password(password)
    if len(normalized) > PASSWORD_MAX_LENGTH:
        return [PasswordIssue.TOO_LONG]
    issues: list[PasswordIssue] = []
    if len(normalized) < min_length:
        issues.append(PasswordIssue.TOO_SHORT)
    if not normalized:
        return issues
    folded = _fold_for_comparison(normalized)
    if _is_common(folded):
        issues.append(PasswordIssue.TOO_COMMON)
    if _is_repetitive(folded):
        issues.append(PasswordIssue.REPETITIVE)
    if _is_sequential(_casefold(normalized)):
        issues.append(PasswordIssue.SEQUENTIAL)
    if email:
        local_part = _fold_for_comparison(email.rsplit("@", 1)[0])
        if local_part and (
            folded == local_part
            or (len(local_part) >= _EMAIL_LOCAL_PART_MIN_MATCH and local_part in folded)
        ):
            issues.append(PasswordIssue.CONTAINS_EMAIL)
    return issues


class PasswordHasher:
    """Argon2id hashing.

    Hashing and verification are CPU and memory bound (tens of milliseconds by
    design): call them through ``anyio.to_thread.run_sync`` from async code so
    the event loop is not blocked.
    """

    def __init__(self, settings: SecuritySettings) -> None:
        self._hasher = argon2.PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost_kib,
            parallelism=settings.argon2_parallelism,
            hash_len=32,
            salt_len=16,
            type=argon2.Type.ID,
        )

    def hash(self, password: str) -> str:
        return self._hasher.hash(_normalize_password(password))

    def verify(self, password_hash: str, password: str) -> bool:
        """``True`` iff ``password`` matches; never raises for bad input."""
        try:
            return self._hasher.verify(password_hash, _normalize_password(password))
        except (argon2.exceptions.VerificationError, argon2.exceptions.InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """Whether a (verified) hash was produced with outdated parameters."""
        return self._hasher.check_needs_rehash(password_hash)

    @cached_property
    def _dummy_hash(self) -> str:
        return self._hasher.hash(secrets.token_urlsafe(32))

    def dummy_verify(self, password: str) -> None:
        """Spend the same time as a real verification.

        Called when the account does not exist so that response timing does
        not reveal which e-mail addresses are registered.
        """
        self.verify(self._dummy_hash, password)


# ---------------------------------------------------------------------------
# Access tokens (JWT)
# ---------------------------------------------------------------------------

ACCESS_TOKEN_TYPE: Final = "access"  # noqa: S105 - token type claim, not a secret
# Tolerated clock skew between token issuer and verifier.
JWT_LEEWAY_SECONDS: Final = 10

_REQUIRED_CLAIMS: Final = ["sub", "role", "ver", "jti", "iat", "nbf", "exp", "iss", "aud", "typ"]


class InvalidTokenError(AuthenticationError):
    """Any access-token failure (bad signature, expired, malformed, wrong
    audience, ...). Deliberately a single type: clients only need to know the
    token is unusable and must be refreshed."""

    default_code = "invalid_token"
    default_detail = "The access token is invalid or has expired."
    www_authenticate = 'Bearer error="invalid_token"'


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    role: UserRole
    token_version: int
    jti: uuid.UUID
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedAccessToken:
    token: str
    jti: uuid.UUID
    expires_at: datetime
    # Lifetime in seconds (OAuth 2 ``expires_in``).
    expires_in: int


def _utcnow() -> datetime:
    return datetime.now(UTC)


class AccessTokenCodec:
    """Issue and verify access tokens.

    Verification pins the algorithm to the configured one (``alg: none`` and
    algorithm confusion are rejected), requires every claim and checks issuer,
    audience, expiry and not-before.
    """

    def __init__(
        self, settings: SecuritySettings, *, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        # SecuritySettings validates this too; checked again because settings
        # objects built with model_copy(update=...) skip validation.
        key = settings.jwt_secret.get_secret_value()
        required = HMAC_MIN_KEY_BYTES[settings.jwt_algorithm]
        if len(key.encode()) < required:
            msg = (
                f"jwt_secret is too short for {settings.jwt_algorithm}: "
                f"use at least {required} bytes"
            )
            raise ValueError(msg)
        self._key = key
        self._algorithm = settings.jwt_algorithm
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience
        self._ttl = timedelta(seconds=settings.access_token_ttl_seconds)
        self._clock = clock
        self._jwt = jwt.PyJWT(options={"require": _REQUIRED_CLAIMS, "strict_aud": True})

    def issue(self, *, user_id: uuid.UUID, role: UserRole, token_version: int) -> IssuedAccessToken:
        issued_at = self._clock().replace(microsecond=0)
        expires_at = issued_at + self._ttl
        jti = uuid.uuid4()
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "role": role.value,
            "ver": token_version,
            "jti": str(jti),
            "iat": int(issued_at.timestamp()),
            "nbf": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
            "iss": self._issuer,
            "aud": self._audience,
            "typ": ACCESS_TOKEN_TYPE,
        }
        token = self._jwt.encode(payload, self._key, algorithm=self._algorithm)
        return IssuedAccessToken(
            token=token,
            jti=jti,
            expires_at=expires_at,
            expires_in=int(self._ttl.total_seconds()),
        )

    def decode(self, token: str) -> AccessTokenClaims:
        """Verify ``token`` and return its claims; raises :class:`InvalidTokenError`."""
        try:
            payload = self._jwt.decode(
                token,
                self._key,
                algorithms=[self._algorithm],
                audience=self._audience,
                issuer=self._issuer,
                leeway=JWT_LEEWAY_SECONDS,
            )
        except jwt.InvalidTokenError as exc:
            raise InvalidTokenError from exc

        version = payload["ver"]
        if (
            payload["typ"] != ACCESS_TOKEN_TYPE
            or not isinstance(version, int)
            or isinstance(version, bool)
            or version < 0
        ):
            raise InvalidTokenError
        try:
            return AccessTokenClaims(
                user_id=uuid.UUID(payload["sub"]),
                role=UserRole(payload["role"]),
                token_version=version,
                jti=uuid.UUID(payload["jti"]),
                issued_at=datetime.fromtimestamp(payload["iat"], UTC),
                expires_at=datetime.fromtimestamp(payload["exp"], UTC),
            )
        except (TypeError, ValueError) as exc:
            raise InvalidTokenError from exc


class AccessTokenDenylist:
    """Revoked access-token ids (``jti``) in Redis, kept only until expiry.

    Lets a single session be logged out before its short-lived token expires
    without a database lookup on every request.
    """

    def __init__(self, redis: Redis, *, key_prefix: str) -> None:
        self._redis = redis
        self._key_prefix = key_prefix

    def key(self, jti: uuid.UUID) -> str:
        """The Redis key that marks ``jti`` as revoked (read it with :meth:`is_revoked`,
        or in a batch with other keys: any value means revoked)."""
        return build_key(self._key_prefix, "auth", "revoked-jti", jti)

    async def revoke(self, jti: uuid.UUID, expires_at: datetime) -> None:
        # Outlive the token by the verification leeway: a token is still
        # accepted for that long after ``exp``.
        ttl = int((expires_at - datetime.now(UTC)).total_seconds()) + JWT_LEEWAY_SECONDS + 1
        if ttl > 0:
            await self._redis.set(self.key(jti), b"1", ex=ttl)

    async def is_revoked(self, jti: uuid.UUID) -> bool:
        return bool(await self._redis.exists(self.key(jti)))


# ---------------------------------------------------------------------------
# Refresh tokens (opaque)
# ---------------------------------------------------------------------------


def generate_refresh_token() -> str:
    """384 bits of CSPRNG entropy, URL safe (64 characters)."""
    return secrets.token_urlsafe(48)


class RefreshTokenHasher:
    """Keyed hash (HMAC-SHA256, hex) under which refresh tokens are stored.

    A plain hash would suffice against guessing (the token has 384 bits of
    entropy); the pepper additionally makes leaked hashes unverifiable without
    the application secret.
    """

    def __init__(self, settings: SecuritySettings) -> None:
        self._pepper = settings.refresh_token_pepper.get_secret_value().encode()

    def hash(self, token: str) -> str:
        return hmac.new(self._pepper, token.encode(), hashlib.sha256).hexdigest()

    def verify(self, token: str, token_hash: str) -> bool:
        return hmac.compare_digest(self.hash(token), token_hash)


# ---------------------------------------------------------------------------
# Role based access control
# ---------------------------------------------------------------------------


class Permission(StrEnum):
    OBSERVATION_SUBMIT = "observation:submit"
    OBSERVATION_REVIEW = "observation:review"
    CONTENT_MODERATE = "content:moderate"
    REPORT_HANDLE = "report:handle"
    CONTEST_MANAGE = "contest:manage"
    ANNOUNCEMENT_MANAGE = "announcement:manage"
    EVENT_MANAGE = "event:manage"
    BADGE_MANAGE = "badge:manage"
    SUPPORT_HANDLE = "support:handle"


_USER_PERMISSIONS: Final = frozenset({Permission.OBSERVATION_SUBMIT})

# Experts decide species identity; moderators run the community. Keeping the
# two permission sets disjoint (beyond the base user set) is the separation
# of duties required by FOG-6.
ROLE_PERMISSIONS: Final[Mapping[UserRole, frozenset[Permission]]] = MappingProxyType(
    {
        UserRole.USER: _USER_PERMISSIONS,
        UserRole.EXPERT: _USER_PERMISSIONS | {Permission.OBSERVATION_REVIEW},
        UserRole.MODERATOR: _USER_PERMISSIONS
        | {
            Permission.CONTENT_MODERATE,
            Permission.REPORT_HANDLE,
            Permission.CONTEST_MANAGE,
            Permission.ANNOUNCEMENT_MANAGE,
            Permission.EVENT_MANAGE,
            Permission.BADGE_MANAGE,
            Permission.SUPPORT_HANDLE,
        },
    }
)


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())
