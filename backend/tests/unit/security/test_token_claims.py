"""Access-token claims the existing token tests leave open.

``tests/unit/test_security.py`` covers ``alg=none``, other HMAC algorithms,
tampering, expiry, ``nbf``, issuer, audience, key and missing claims. Pinned
here: an ``iat`` in the future (with an otherwise valid ``nbf``), an
audience list that merely contains ours, and a token whose header names a
key id or embeds a key.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from app.core.config import SecuritySettings
from app.core.security import AccessTokenCodec, InvalidTokenError


@pytest.fixture
def settings() -> SecuritySettings:
    return SecuritySettings()


def _claims(settings: SecuritySettings, **overrides: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": str(uuid.uuid4()),
        "role": "user",
        "ver": 0,
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()) - 5,
        "exp": int((now + timedelta(minutes=10)).timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "typ": "access",
    }
    claims.update(overrides)
    return claims


def _sign(settings: SecuritySettings, claims: dict[str, Any], **headers: Any) -> str:
    return jwt.encode(
        claims,
        settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        headers=headers or None,
    )


def test_control_token_is_accepted(settings: SecuritySettings) -> None:
    claims = AccessTokenCodec(settings).decode(_sign(settings, _claims(settings)))
    assert claims.token_version == 0


def test_issued_in_the_future_is_rejected(settings: SecuritySettings) -> None:
    future = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    token = _sign(settings, _claims(settings, iat=future))
    with pytest.raises(InvalidTokenError):
        AccessTokenCodec(settings).decode(token)


def test_audience_list_is_rejected(settings: SecuritySettings) -> None:
    token = _sign(settings, _claims(settings, aud=[settings.jwt_audience, "another-service"]))
    with pytest.raises(InvalidTokenError):
        AccessTokenCodec(settings).decode(token)


@pytest.mark.parametrize(
    "header",
    [{"kid": "../../etc/passwd"}, {"jku": "https://attacker.example/keys.json"}],
    ids=["kid", "jku"],
)
def test_key_hints_in_the_header_are_ignored(
    settings: SecuritySettings, header: dict[str, str]
) -> None:
    # The verifier always uses its own key: a header hint can neither select
    # another key nor make a token signed with the right key fail.
    token = _sign(settings, _claims(settings), **header)
    assert AccessTokenCodec(settings).decode(token).role.value == "user"
    forged = jwt.encode(_claims(settings), "attacker-chosen-key-0123456789abcdef", headers=header)
    with pytest.raises(InvalidTokenError):
        AccessTokenCodec(settings).decode(forged)
