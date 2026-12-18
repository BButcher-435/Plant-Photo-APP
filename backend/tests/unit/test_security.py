"""Password hashing/policy, access tokens, refresh token hashing and RBAC."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import string
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from pydantic import SecretStr

from app.core.config import SecuritySettings
from app.core.enums import UserRole
from app.core.errors import AuthenticationError
from app.core.security import (
    ACCESS_TOKEN_TYPE,
    JWT_LEEWAY_SECONDS,
    PASSWORD_MAX_LENGTH,
    ROLE_PERMISSIONS,
    AccessTokenCodec,
    InvalidTokenError,
    PasswordHasher,
    PasswordIssue,
    Permission,
    RefreshTokenHasher,
    check_password_policy,
    common_passwords,
    generate_refresh_token,
    has_permission,
)

# Cheap Argon2 parameters: the tests exercise behaviour, not cost.
FAST_ARGON2 = {"argon2_time_cost": 1, "argon2_memory_cost_kib": 8 * 1024, "argon2_parallelism": 1}


@pytest.fixture
def security_settings() -> SecuritySettings:
    return SecuritySettings(**FAST_ARGON2)


@pytest.fixture
def hasher(security_settings: SecuritySettings) -> PasswordHasher:
    return PasswordHasher(security_settings)


@pytest.fixture
def codec(security_settings: SecuritySettings) -> AccessTokenCodec:
    return AccessTokenCodec(security_settings)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(security_settings: SecuritySettings, **overrides: Any) -> dict[str, Any]:
    now = int(datetime.now(UTC).timestamp())
    claims: dict[str, Any] = {
        "sub": str(uuid.uuid4()),
        "role": "user",
        "ver": 0,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + 300,
        "iss": security_settings.jwt_issuer,
        "aud": security_settings.jwt_audience,
        "typ": ACCESS_TOKEN_TYPE,
    }
    claims.update(overrides)
    return claims


def _sign(security_settings: SecuritySettings, claims: dict[str, Any]) -> str:
    return jwt.encode(claims, security_settings.jwt_secret.get_secret_value(), algorithm="HS256")


# --- password hashing -------------------------------------------------------


def test_hash_is_argon2id_with_configured_parameters(hasher: PasswordHasher) -> None:
    password_hash = hasher.hash("correct horse battery staple")

    assert password_hash.startswith("$argon2id$v=19$m=8192,t=1,p=1$")
    assert hasher.verify(password_hash, "correct horse battery staple")


def test_hash_is_salted(hasher: PasswordHasher) -> None:
    assert hasher.hash("same password") != hasher.hash("same password")


def test_verify_rejects_wrong_password(hasher: PasswordHasher) -> None:
    assert not hasher.verify(hasher.hash("correct horse"), "wrong horse")


@pytest.mark.parametrize("bad_hash", ["", "not-a-hash", "$argon2id$v=19$m=8192,t=1,p=1$broken"])
def test_verify_never_raises_on_invalid_hash(hasher: PasswordHasher, bad_hash: str) -> None:
    assert hasher.verify(bad_hash, "whatever") is False


def test_verify_normalises_unicode(hasher: PasswordHasher) -> None:
    composed = "\u00e7i\u00e7ek-bah\u00e7esi"  # precomposed c-cedilla
    decomposed = "c\u0327i\u00e7ek-bah\u00e7esi"  # c + combining cedilla

    assert hasher.verify(hasher.hash(composed), decomposed)


def test_needs_rehash_detects_parameter_changes(
    hasher: PasswordHasher, security_settings: SecuritySettings
) -> None:
    password_hash = hasher.hash("correct horse battery staple")
    stronger = PasswordHasher(security_settings.model_copy(update={"argon2_time_cost": 2}))

    assert not hasher.needs_rehash(password_hash)
    assert stronger.needs_rehash(password_hash)


def test_dummy_verify_completes_without_error(hasher: PasswordHasher) -> None:
    hasher.dummy_verify("any password at all")


# --- password policy ----------------------------------------------------------


@pytest.mark.parametrize(
    "password",
    [
        "kizilcam ormani 1907",
        "correct horse battery staple",
        "benim ad\u0131m deniz",
        "mavi-kus-ucar-42",
        "Tr7#kq92!mLz",
        "kizilcam789x",
    ],
)
def test_policy_accepts_reasonable_passwords(password: str) -> None:
    assert check_password_policy(password, min_length=10) == []


def test_policy_rejects_short_and_long_passwords() -> None:
    assert check_password_policy("kisa", min_length=10) == [PasswordIssue.TOO_SHORT]
    too_long = "x" * (PASSWORD_MAX_LENGTH + 1)
    # Oversized input is rejected before any content check runs.
    assert check_password_policy(too_long, min_length=10) == [PasswordIssue.TOO_LONG]


def test_policy_counts_code_points_not_bytes() -> None:
    assert check_password_policy("ğüşıöçĞÜŞİ", min_length=10) == []


@pytest.mark.parametrize(
    "password",
    [
        "password123",
        "Password123",
        "QWERTYUIOP",
        "circuif123",
        "sunshine",
        "iloveyou12",
        "1q2w3e4r5t",
        "trustno1",
    ],
)
def test_policy_rejects_common_passwords(password: str) -> None:
    assert PasswordIssue.TOO_COMMON in check_password_policy(password, min_length=8)


@pytest.mark.parametrize(
    "password",
    ["Password1!", "!!sunshine2026", "P@ssw0rd2024", "p@$$w0rd", "1L0VEYOU!"],
)
def test_policy_sees_through_decorations_and_substitutions(password: str) -> None:
    assert PasswordIssue.TOO_COMMON in check_password_policy(password, min_length=8)


@pytest.mark.parametrize(
    "password",
    [
        "\u015eifre12345",
        "\u015e\u0130FRE12345",
        "sifre12345",
        "Galatasaray1905!",
        "fenerbah\u00e7e",
    ],
)
def test_policy_rejects_turkish_words_in_any_spelling(password: str) -> None:
    assert PasswordIssue.TOO_COMMON in check_password_policy(password, min_length=8)


@pytest.mark.parametrize("password", ["circuifRocks!", "my-Circuif-account"])
def test_policy_rejects_the_service_name_anywhere(password: str) -> None:
    assert PasswordIssue.TOO_COMMON in check_password_policy(password, min_length=8)


def test_policy_normalises_before_blocklist_lookup() -> None:
    fullwidth = "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44"  # "password" in fullwidth
    assert PasswordIssue.TOO_COMMON in check_password_policy(fullwidth, min_length=8)


@pytest.mark.parametrize(
    "password", ["aaaaaaaaaa", "111111111111", "1212121212", "a1b2a1b2a1b2", "xyzxyzxyzxyz"]
)
def test_policy_rejects_repetitive_passwords(password: str) -> None:
    assert PasswordIssue.REPETITIVE in check_password_policy(password, min_length=10)


@pytest.mark.parametrize(
    "password",
    [
        "1234567891",
        "12345678910",
        "abcdefghij",
        "qwerty12345",
        "123456789a",
        "qwertyuiop1",
        "0987654321",
        "zyxwvutsrq",
        "ytrewq54321",
        "asdfghjkl;",
        "fg\u011f\u0131odrnhp",  # Turkish F keyboard home row
    ],
)
def test_policy_rejects_sequential_passwords(password: str) -> None:
    assert PasswordIssue.SEQUENTIAL in check_password_policy(password, min_length=10)


# Passwords found to pass the previous 67-entry blocklist (security review).
@pytest.mark.parametrize(
    "password",
    [
        "aaaaaaaaaa",
        "111111111111",
        "1234567891",
        "12345678910",
        "abcdefghij",
        "qwerty12345",
        "Password1!",
        "iloveyou12",
        "123456789a",
        "qwertyuiop1",
    ],
)
def test_policy_rejects_review_probe_passwords(password: str) -> None:
    assert check_password_policy(password, min_length=10) != []


def test_blocklist_is_the_folded_seclists_corpus() -> None:
    blocklist = common_passwords()

    assert len(blocklist) > 38_000
    assert {"password", "12345678", "iloveyou", "qwertyuiop", "galatasaray"} <= blocklist
    # Context words are folded too: Turkish letters and case do not matter.
    assert {"sifre", "fenerbahce", "circuif"} <= blocklist
    assert all(entry == entry.strip() and entry == entry.casefold() for entry in blocklist)
    assert common_passwords() is blocklist


def test_policy_rejects_password_containing_email_local_part() -> None:
    issues = check_password_policy(
        "Ahmet.Yilmaz-2026!", min_length=10, email="ahmet.yilmaz@example.com"
    )
    assert issues == [PasswordIssue.CONTAINS_EMAIL]


def test_policy_email_match_ignores_turkish_spelling() -> None:
    issues = check_password_policy(
        "\u00c7i\u00e7ek\u00c7i 2026 bah\u00e7e", min_length=10, email="cicekci@example.com"
    )
    assert issues == [PasswordIssue.CONTAINS_EMAIL]


def test_policy_rejects_password_equal_to_short_local_part() -> None:
    issues = check_password_policy("ab", min_length=10, email="ab@example.com")
    assert PasswordIssue.CONTAINS_EMAIL in issues


def test_policy_ignores_short_local_part_substrings() -> None:
    assert check_password_policy("kabak tatlisi 42", min_length=10, email="ab@example.com") == []


def test_policy_reports_only_length_for_empty_input() -> None:
    assert check_password_policy("", min_length=10) == [PasswordIssue.TOO_SHORT]


# --- access tokens ------------------------------------------------------------


def test_access_token_round_trip(codec: AccessTokenCodec) -> None:
    user_id = uuid.uuid4()
    issued = codec.issue(user_id=user_id, role=UserRole.EXPERT, token_version=3)

    claims = codec.decode(issued.token)

    assert claims.user_id == user_id
    assert claims.role is UserRole.EXPERT
    assert claims.token_version == 3
    assert claims.jti == issued.jti
    assert claims.expires_at == issued.expires_at
    assert claims.expires_at - claims.issued_at == timedelta(seconds=issued.expires_in)


def test_access_token_contains_required_claims(
    codec: AccessTokenCodec, security_settings: SecuritySettings
) -> None:
    issued = codec.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0)

    header = jwt.get_unverified_header(issued.token)
    payload = jwt.decode(issued.token, options={"verify_signature": False})

    assert header["alg"] == security_settings.jwt_algorithm
    assert set(payload) == {"sub", "role", "ver", "jti", "iat", "nbf", "exp", "iss", "aud", "typ"}
    assert payload["typ"] == ACCESS_TOKEN_TYPE
    assert payload["iss"] == security_settings.jwt_issuer
    assert payload["aud"] == security_settings.jwt_audience
    assert payload["exp"] - payload["iat"] == security_settings.access_token_ttl_seconds


def test_tampered_payload_is_rejected(codec: AccessTokenCodec) -> None:
    token = codec.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token
    header, _, signature = token.split(".")
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["role"] = UserRole.MODERATOR.value
    forged_payload = _b64url(json.dumps(claims).encode())

    with pytest.raises(InvalidTokenError):
        codec.decode(f"{header}.{forged_payload}.{signature}")


def test_tampered_signature_is_rejected(codec: AccessTokenCodec) -> None:
    token = codec.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token
    header, payload, signature = token.split(".")
    forged_signature = ("A" if signature[0] != "A" else "B") + signature[1:]

    with pytest.raises(InvalidTokenError):
        codec.decode(f"{header}.{payload}.{forged_signature}")


def test_expired_token_is_rejected(security_settings: SecuritySettings) -> None:
    past = datetime.now(UTC) - timedelta(
        seconds=security_settings.access_token_ttl_seconds + JWT_LEEWAY_SECONDS + 5
    )
    issuer = AccessTokenCodec(security_settings, clock=lambda: past)
    token = issuer.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token

    with pytest.raises(InvalidTokenError):
        AccessTokenCodec(security_settings).decode(token)


def test_token_within_leeway_after_expiry_is_accepted(security_settings: SecuritySettings) -> None:
    past = datetime.now(UTC) - timedelta(
        seconds=security_settings.access_token_ttl_seconds + JWT_LEEWAY_SECONDS // 2
    )
    issuer = AccessTokenCodec(security_settings, clock=lambda: past)
    token = issuer.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token

    assert AccessTokenCodec(security_settings).decode(token).role is UserRole.USER


def test_not_yet_valid_token_is_rejected(security_settings: SecuritySettings) -> None:
    future = datetime.now(UTC) + timedelta(minutes=5)
    issuer = AccessTokenCodec(security_settings, clock=lambda: future)
    token = issuer.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token

    with pytest.raises(InvalidTokenError):
        AccessTokenCodec(security_settings).decode(token)


@pytest.mark.parametrize(
    "override",
    [
        {"jwt_audience": "another-audience"},
        {"jwt_issuer": "another-issuer"},
        {"jwt_secret": SecretStr("a-different-secret-that-is-long-enough-0123456789")},
    ],
    ids=["wrong-audience", "wrong-issuer", "wrong-key"],
)
def test_foreign_tokens_are_rejected(
    codec: AccessTokenCodec, security_settings: SecuritySettings, override: dict[str, Any]
) -> None:
    foreign = AccessTokenCodec(security_settings.model_copy(update=override))
    token = foreign.issue(user_id=uuid.uuid4(), role=UserRole.USER, token_version=0).token

    with pytest.raises(InvalidTokenError):
        codec.decode(token)


def test_alg_none_token_is_rejected(
    codec: AccessTokenCodec, security_settings: SecuritySettings
) -> None:
    header = _b64url(b'{"alg":"none","typ":"JWT"}')
    payload = _b64url(json.dumps(_claims(security_settings)).encode())

    for token in (f"{header}.{payload}.", f"{header}.{payload}"):
        with pytest.raises(InvalidTokenError):
            codec.decode(token)


def test_other_hmac_algorithm_is_rejected(
    codec: AccessTokenCodec, security_settings: SecuritySettings
) -> None:
    long_secret = security_settings.jwt_secret.get_secret_value() * 2
    token = jwt.encode(_claims(security_settings), long_secret, algorithm="HS512")

    with pytest.raises(InvalidTokenError):
        codec.decode(token)


@pytest.mark.parametrize(
    "claims_override",
    [
        {"typ": "refresh"},
        {"ver": -1},
        {"ver": True},
        {"ver": "1"},
        {"sub": "not-a-uuid"},
        {"jti": "not-a-uuid"},
        {"role": "superuser"},
        {"aud": ["circuif-clients", "another-audience"]},
    ],
)
def test_malformed_claims_are_rejected(
    codec: AccessTokenCodec, security_settings: SecuritySettings, claims_override: dict[str, Any]
) -> None:
    token = _sign(security_settings, _claims(security_settings, **claims_override))

    with pytest.raises(InvalidTokenError):
        codec.decode(token)


@pytest.mark.parametrize("missing", ["sub", "role", "ver", "jti", "iat", "nbf", "exp", "typ"])
def test_missing_claims_are_rejected(
    codec: AccessTokenCodec, security_settings: SecuritySettings, missing: str
) -> None:
    claims = _claims(security_settings)
    del claims[missing]

    with pytest.raises(InvalidTokenError):
        codec.decode(_sign(security_settings, claims))


@pytest.mark.parametrize("token", ["", "garbage", "a.b.c", "ü.ü.ü"])
def test_garbage_is_rejected(codec: AccessTokenCodec, token: str) -> None:
    with pytest.raises(InvalidTokenError):
        codec.decode(token)


def test_invalid_token_error_is_a_401_with_bearer_challenge() -> None:
    error = InvalidTokenError()

    assert isinstance(error, AuthenticationError)
    assert error.status_code == 401
    assert error.code == "invalid_token"
    assert error.headers["WWW-Authenticate"] == 'Bearer error="invalid_token"'


def test_codec_rejects_key_too_short_for_algorithm(security_settings: SecuritySettings) -> None:
    hs512 = security_settings.model_copy(update={"jwt_algorithm": "HS512"})

    with pytest.raises(ValueError, match="HS512"):
        AccessTokenCodec(hs512)


# --- refresh tokens -----------------------------------------------------------


def test_refresh_tokens_are_random_and_url_safe() -> None:
    tokens = {generate_refresh_token() for _ in range(200)}

    assert len(tokens) == 200
    alphabet = set(string.ascii_letters + string.digits + "-_")
    assert all(len(token) == 64 and set(token) <= alphabet for token in tokens)


def test_refresh_token_hash_is_peppered_hmac_sha256(security_settings: SecuritySettings) -> None:
    hasher = RefreshTokenHasher(security_settings)
    token = generate_refresh_token()
    pepper = security_settings.refresh_token_pepper.get_secret_value().encode()

    token_hash = hasher.hash(token)

    assert token_hash == hmac.new(pepper, token.encode(), hashlib.sha256).hexdigest()
    assert len(token_hash) == 64
    assert hasher.hash(token) == token_hash


def test_refresh_token_hash_depends_on_pepper(security_settings: SecuritySettings) -> None:
    token = generate_refresh_token()
    other = security_settings.model_copy(
        update={"refresh_token_pepper": SecretStr("another-pepper-that-is-long-enough-012345")}
    )

    assert RefreshTokenHasher(security_settings).hash(token) != RefreshTokenHasher(other).hash(
        token
    )


def test_refresh_token_verify(security_settings: SecuritySettings) -> None:
    hasher = RefreshTokenHasher(security_settings)
    token = generate_refresh_token()

    assert hasher.verify(token, hasher.hash(token))
    assert not hasher.verify(generate_refresh_token(), hasher.hash(token))
    assert not hasher.verify(token, "0" * 64)


# --- RBAC ---------------------------------------------------------------------

_EXPECTED_MATRIX: dict[UserRole, set[Permission]] = {
    UserRole.USER: {Permission.OBSERVATION_SUBMIT},
    UserRole.EXPERT: {Permission.OBSERVATION_SUBMIT, Permission.OBSERVATION_REVIEW},
    UserRole.MODERATOR: {
        Permission.OBSERVATION_SUBMIT,
        Permission.CONTENT_MODERATE,
        Permission.REPORT_HANDLE,
        Permission.CONTEST_MANAGE,
        Permission.ANNOUNCEMENT_MANAGE,
        Permission.EVENT_MANAGE,
        Permission.BADGE_MANAGE,
        Permission.SUPPORT_HANDLE,
    },
}


@pytest.mark.parametrize("role", list(UserRole))
@pytest.mark.parametrize("permission", list(Permission))
def test_rbac_matrix(role: UserRole, permission: Permission) -> None:
    assert has_permission(role, permission) is (permission in _EXPECTED_MATRIX[role])


def test_every_role_has_a_permission_set() -> None:
    assert set(ROLE_PERMISSIONS) == set(UserRole)


def test_species_verification_and_moderation_are_separated() -> None:
    expert = ROLE_PERMISSIONS[UserRole.EXPERT]
    moderator = ROLE_PERMISSIONS[UserRole.MODERATOR]

    assert Permission.OBSERVATION_REVIEW not in moderator
    assert Permission.CONTENT_MODERATE not in expert
    assert expert & moderator == ROLE_PERMISSIONS[UserRole.USER]


def test_permission_values_are_stable() -> None:
    assert {permission.value for permission in Permission} == {
        "observation:submit",
        "observation:review",
        "content:moderate",
        "report:handle",
        "contest:manage",
        "announcement:manage",
        "event:manage",
        "badge:manage",
        "support:handle",
    }
