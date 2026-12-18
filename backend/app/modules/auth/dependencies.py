"""FastAPI dependencies that authenticate requests (infrastructure for every router).

The API layer of any module may depend on this module (contract exception to
the module boundaries). No other code decodes access tokens.

* :data:`CurrentPrincipal` (``get_current_principal``): a valid bearer token
  is required, else 401.
* :data:`OptionalPrincipal` (``get_optional_principal``): no
  ``Authorization`` header means anonymous (``None``); a header that is
  present but malformed, invalid, revoked or belongs to a non-active account
  is the same 401 as above, never silently anonymous.
* :func:`require_permission` builds a dependency answering 403
  ``permission_denied`` when the caller's role lacks a permission.

A token is accepted when its signature and claims are valid
(:class:`~app.core.security.AccessTokenCodec`), its ``jti`` is not on the
denylist (single-session logout), and the account's current
``{role, status, token_version}`` (cached in Redis, see
:class:`~app.modules.auth.service.AuthStateCache`) is ``active`` with the
token's ``ver`` and ``role``; otherwise the answer is 401 ``invalid_token``
(unusable token) or ``token_revoked``. Both carry
``WWW-Authenticate: Bearer error="invalid_token"``. Redis being unavailable
fails the request (500): a token can never be accepted unchecked.
"""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.requests import HTTPConnection

from app.core.config import Settings
from app.core.db import db
from app.core.enums import UserRole
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.redis import redis_manager
from app.core.security import (
    AccessTokenCodec,
    AccessTokenDenylist,
    InvalidTokenError,
    Permission,
    has_permission,
)
from app.modules.auth.enums import UserStatus
from app.modules.auth.service import (
    AuthState,
    AuthStateCache,
    AuthToolkit,
    TokenRevokedError,
    invalidate_auth_state,
    load_auth_state,
)

__all__ = [
    "CurrentPrincipal",
    "OptionalPrincipal",
    "Principal",
    "authenticate_token",
    "client_ip",
    "client_rate_limit_key",
    "get_access_token_codec",
    "get_auth_toolkit",
    "get_current_principal",
    "get_optional_principal",
    "invalidate_auth_state",
    "require_permission",
]

BEARER_SCHEME: Final = "bearer"
# A JWT of this service is a few hundred bytes; longer values are not tokens.
MAX_ACCESS_TOKEN_LENGTH: Final = 4096
# Rate limiting identifier of requests whose peer address is unknown.
UNKNOWN_CLIENT: Final = "unknown"
# An IPv6 end user is normally assigned a whole /64 (2^64 addresses) and can
# pick a new source address for every request, so per-address limits count
# IPv6 clients per /64 network.
IPV6_RATE_LIMIT_PREFIX: Final = 64

# Declares the scheme in the OpenAPI document (``/docs``). The header itself is
# parsed by :func:`_bearer_token`: HTTPBearer(auto_error=False) would treat a
# malformed or non-bearer header as absent, i.e. as an anonymous request.
_bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="BearerToken",
    description="Access token from /auth/login, /auth/register or /auth/refresh.",
)
_BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)]


class MissingCredentialsError(AuthenticationError):
    default_code = "authentication_required"
    default_detail = "Authentication is required: send an access token as a Bearer token."


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller."""

    user_id: uuid.UUID
    role: UserRole
    token_version: int
    jti: uuid.UUID
    expires_at: datetime

    def has_permission(self, permission: Permission) -> bool:
        return has_permission(self.role, permission)


def _settings(connection: HTTPConnection) -> Settings:
    settings: Settings = connection.app.state.settings
    return settings


def client_ip(connection: HTTPConnection) -> str:
    """The peer address as the ASGI server reports it.

    uvicorn rewrites it from ``X-Forwarded-For`` only for proxies listed in
    ``FORWARDED_ALLOW_IPS``; application code never parses forwarding headers.
    """
    client = connection.client
    return client.host if client and client.host else UNKNOWN_CLIENT


def rate_limit_network(host: str) -> str:
    """The rate limiting identifier of the peer address ``host``.

    An IPv4 address is its own identifier, as is an IPv4-mapped IPv6 address
    (``::ffff:192.0.2.1`` is ``192.0.2.1``, so a dual-stack listener cannot
    double a client's budget). Any other IPv6 address stands for its /64
    network (``2001:db8:1:2::/64``): every address an end user can rotate
    through shares one window. A host that is no IP address (``unknown``, a
    test transport's name) is used as it is.
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    # Built from the integer, so a zone index (fe80::1%eth0) is dropped too.
    return str(ipaddress.IPv6Network((int(address), IPV6_RATE_LIMIT_PREFIX), strict=False))


def client_rate_limit_key(connection: HTTPConnection) -> str:
    """The identifier every per-client rate limit counts the request under.

    :func:`rate_limit_network` of :func:`client_ip`; used only for limiter
    keys, never as the client's address. Works for HTTP requests and
    WebSocket connections alike.
    """
    return rate_limit_network(client_ip(connection))


def get_access_token_codec(connection: HTTPConnection) -> AccessTokenCodec:
    """The application's access token codec (created once per application)."""
    codec: AccessTokenCodec | None = getattr(connection.app.state, "access_token_codec", None)
    if codec is None:
        codec = AccessTokenCodec(_settings(connection).security)
        connection.app.state.access_token_codec = codec
    return codec


async def get_auth_toolkit(request: Request) -> AuthToolkit:
    """The application's :class:`AuthToolkit`, created (and warmed up) on first use."""
    toolkit: AuthToolkit | None = getattr(request.app.state, "auth_toolkit", None)
    if toolkit is None:
        toolkit = AuthToolkit(_settings(request).security)
        await toolkit.warm_up()
        request.app.state.auth_toolkit = toolkit
    return toolkit


def _bearer_token(request: Request) -> str | None:
    """The bearer token of the request; ``None`` without an ``Authorization`` header.

    A header that is present but not ``Bearer <token>`` raises
    :class:`InvalidTokenError`.
    """
    header = request.headers.get("Authorization")
    if header is None:
        return None
    scheme, _, token = header.strip().partition(" ")
    token = token.strip()
    if (
        scheme.lower() != BEARER_SCHEME
        or not token
        or " " in token
        or len(token) > MAX_ACCESS_TOKEN_LENGTH
    ):
        raise InvalidTokenError
    return token


async def _load_state_from_database(user_id: uuid.UUID) -> AuthState | None:
    # A short session of its own: the request's unit-of-work session stays
    # untouched, so routers keep owning its transaction boundary.
    async with db.session() as session:
        return await load_auth_state(session, user_id)


async def authenticate_token(connection: HTTPConnection, token: str) -> Principal:
    """Authenticate an access token exactly like a bearer header (HTTP or WebSocket).

    Signature and claims, the denylist, the cached auth state, an active
    account with the token's ``ver`` and ``role``; otherwise 401
    ``invalid_token`` / ``token_revoked``.
    """
    claims = get_access_token_codec(connection).decode(token)
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    cache = AuthStateCache.from_redis_manager(_settings(connection).security)
    # One round trip for both checks of every authenticated request.
    revoked, cached = await redis_manager.client.mget(
        [denylist.key(claims.jti), cache.key(claims.user_id)]
    )
    if revoked is not None:
        raise TokenRevokedError
    state = await cache.resolve(
        claims.user_id, lambda: _load_state_from_database(claims.user_id), cached=cached
    )
    if (
        state is None
        or state.status is not UserStatus.ACTIVE
        or state.token_version != claims.token_version
        or state.role is not claims.role
    ):
        raise TokenRevokedError
    return Principal(
        user_id=claims.user_id,
        role=state.role,
        token_version=state.token_version,
        jti=claims.jti,
        expires_at=claims.expires_at,
    )


async def get_optional_principal(request: Request, _: _BearerCredentials) -> Principal | None:
    """The caller, or ``None`` for a request without an ``Authorization`` header.

    A present header is authenticated exactly like :func:`get_current_principal`.
    """
    token = _bearer_token(request)
    if token is None:
        return None
    return await authenticate_token(request, token)


OptionalPrincipal = Annotated[Principal | None, Depends(get_optional_principal)]


async def get_current_principal(principal: OptionalPrincipal) -> Principal:
    """The authenticated caller; 401 without a valid bearer token.

    Built on :func:`get_optional_principal`, so a request whose dependencies
    ask for both (a route needing a caller behind the public read limit)
    authenticates once: FastAPI caches a dependency's result per request.
    """
    if principal is None:
        raise MissingCredentialsError
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]


def require_permission(permission: Permission) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: the authenticated caller, 403 ``permission_denied``
    when their role lacks ``permission``.

    Usage: ``principal: Annotated[Principal, Depends(require_permission(Permission.X))]``.
    """

    async def dependency(principal: CurrentPrincipal) -> Principal:
        if not principal.has_permission(permission):
            raise PermissionDeniedError
        return principal

    dependency.__name__ = f"require_{permission.name.lower()}"
    return dependency
