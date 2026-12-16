"""Bearer header parsing, client address, principals and permission checks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from starlette.requests import Request

from app.core.enums import UserRole
from app.core.errors import PermissionDeniedError
from app.core.security import InvalidTokenError, Permission
from app.modules.auth.dependencies import (
    MAX_ACCESS_TOKEN_LENGTH,
    UNKNOWN_CLIENT,
    Principal,
    _bearer_token,
    client_ip,
    client_rate_limit_key,
    rate_limit_network,
    require_permission,
)


def _request(headers: dict[str, str] | None = None, client: Any = ("10.1.2.3", 4567)) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": client,
    }
    return Request(scope)


def _principal(role: UserRole) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        role=role,
        token_version=0,
        jti=uuid.uuid4(),
        expires_at=datetime.now(UTC),
    )


def test_a_request_without_authorization_has_no_token() -> None:
    assert _bearer_token(_request()) is None


@pytest.mark.parametrize(
    ("header", "token"),
    [("Bearer abc.def.ghi", "abc.def.ghi"), ("bearer  abc ", "abc"), (" BEARER abc", "abc")],
)
def test_bearer_tokens_are_extracted(header: str, token: str) -> None:
    assert _bearer_token(_request({"Authorization": header})) == token


@pytest.mark.parametrize(
    "header",
    [
        "",
        "Bearer",
        "Bearer ",
        "Basic dXNlcjpwYXNz",
        "Token abc",
        "Bearer abc def",
        "abc.def.ghi",
        "Bearer " + "a" * (MAX_ACCESS_TOKEN_LENGTH + 1),
    ],
)
def test_a_present_but_malformed_header_is_an_invalid_token(header: str) -> None:
    # Never treated as "no credentials": an optional principal would turn
    # such a request into an anonymous one.
    with pytest.raises(InvalidTokenError):
        _bearer_token(_request({"Authorization": header}))


def test_client_ip_is_the_peer_address_and_forwarding_headers_are_ignored() -> None:
    forwarded = {"X-Forwarded-For": "203.0.113.9", "Forwarded": "for=203.0.113.9"}

    assert client_ip(_request(forwarded)) == "10.1.2.3"
    assert client_ip(_request(client=None)) == UNKNOWN_CLIENT


@pytest.mark.parametrize(
    ("host", "identifier"),
    [
        ("203.0.113.9", "203.0.113.9"),
        # Every address of one /64 is one client.
        ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
        ("2001:DB8:1:2:0:0:0:7", "2001:db8:1:2::/64"),
        ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
        ("fe80::1%eth0", "fe80::/64"),
        ("::1", "::/64"),
        # A dual-stack listener reports IPv4 clients as mapped addresses.
        ("::ffff:203.0.113.9", "203.0.113.9"),
        (UNKNOWN_CLIENT, UNKNOWN_CLIENT),
        ("testclient", "testclient"),
    ],
)
def test_rate_limits_count_ipv6_clients_per_64_network(host: str, identifier: str) -> None:
    assert rate_limit_network(host) == identifier


def test_the_rate_limit_key_is_derived_from_the_peer_address_only() -> None:
    forwarded = {"X-Forwarded-For": "2001:db8:9::1"}

    assert client_rate_limit_key(_request(forwarded, client=("2001:db8:1:2::5", 1))) == (
        "2001:db8:1:2::/64"
    )
    assert client_rate_limit_key(_request(forwarded)) == "10.1.2.3"
    assert client_rate_limit_key(_request(client=None)) == UNKNOWN_CLIENT


@pytest.mark.parametrize(
    ("role", "permission", "allowed"),
    [
        (UserRole.USER, Permission.OBSERVATION_SUBMIT, True),
        (UserRole.USER, Permission.OBSERVATION_REVIEW, False),
        (UserRole.EXPERT, Permission.OBSERVATION_REVIEW, True),
        (UserRole.MODERATOR, Permission.OBSERVATION_REVIEW, False),
        (UserRole.MODERATOR, Permission.CONTENT_MODERATE, True),
        (UserRole.EXPERT, Permission.CONTENT_MODERATE, False),
    ],
)
async def test_require_permission_follows_the_role_mapping(
    role: UserRole, permission: Permission, allowed: bool
) -> None:
    dependency = require_permission(permission)
    principal = _principal(role)

    assert principal.has_permission(permission) is allowed
    if allowed:
        assert await dependency(principal) is principal
    else:
        with pytest.raises(PermissionDeniedError) as error:
            await dependency(principal)
        assert error.value.code == "permission_denied"
        assert error.value.status_code == 403


def test_permission_dependencies_have_distinct_names() -> None:
    # FastAPI's OpenAPI and error messages show dependency names.
    review = require_permission(Permission.OBSERVATION_REVIEW)
    submit = require_permission(Permission.OBSERVATION_SUBMIT)

    assert getattr(review, "__name__", "") == "require_observation_review"
    assert getattr(submit, "__name__", "") == "require_observation_submit"
