"""Authentication API (``/api/v1/auth``): register, login, refresh, logout, me.

Each handler owns its transaction boundaries (services never commit).
Password hashing happens between transactions, never inside one. Token
responses are sent with ``Cache-Control: no-store`` (RFC 6749 section 5.1).
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.redis import redis_manager
from app.core.security import AccessTokenDenylist
from app.modules.auth import service
from app.modules.auth.dependencies import (
    CurrentPrincipal,
    client_rate_limit_key,
    get_auth_toolkit,
)
from app.modules.auth.schemas import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RefreshResponse,
    RegisterRequest,
    TokenPair,
    UserMe,
)
from app.modules.auth.service import (
    AuthRateLimits,
    AuthStateCache,
    AuthToolkit,
    InvalidCredentialsError,
    IssuedSession,
    RefreshDenied,
    TokenGrant,
    TokenRevokedError,
)

router = APIRouter(prefix="/auth", tags=["auth"])

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ToolkitDep = Annotated[AuthToolkit, Depends(get_auth_toolkit)]

_NO_STORE_HEADERS: Final = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _rate_limits(request: Request) -> AuthRateLimits:
    return AuthRateLimits.from_redis_manager(_settings(request).security)


def _no_store(response: Response) -> None:
    response.headers.update(_NO_STORE_HEADERS)


def _token_pair(grant: TokenGrant) -> TokenPair:
    return TokenPair(
        access_token=grant.access_token,
        expires_in=grant.expires_in,
        refresh_token=grant.refresh_token,
        refresh_expires_in=grant.refresh_expires_in,
    )


def _auth_response(issued: IssuedSession) -> AuthResponse:
    return AuthResponse(
        user=UserMe.model_validate(issued.account), tokens=_token_pair(issued.tokens)
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Create an account and start a session",
)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> AuthResponse:
    """Errors: 422 ``invalid_email`` / ``weak_password`` (with ``issues``),
    409 ``email_taken`` / ``username_taken``, 429 ``rate_limited`` (per client IP, IPv6 per /64)."""
    await _rate_limits(request).admit_registration(client=client_rate_limit_key(request))
    account = service.prepare_registration(
        toolkit,
        email=body.email,
        password=body.password,
        username=body.username,
        display_name=body.display_name,
    )
    password_hash = await service.hash_password(toolkit, body.password)
    async with session.begin():
        issued = await service.create_account(
            session, toolkit, account, password_hash=password_hash
        )
    _no_store(response)
    return _auth_response(issued)


@router.post("/login", summary="Start a session with e-mail and password")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> AuthResponse:
    """Errors: 401 ``invalid_credentials`` (unknown e-mail and wrong password
    alike), 403 ``account_banned`` / ``account_frozen`` (only with the right
    password), 429 ``rate_limited``."""
    identity = service.login_identity(body.email)
    limits = _rate_limits(request)
    client = client_rate_limit_key(request)
    await limits.admit_login(client=client, account=identity.account_key)
    async with session.begin():
        candidate = await service.find_login_candidate(session, identity)
    check = await service.check_password(toolkit, candidate, body.password)
    if candidate is None or not check.valid:
        raise InvalidCredentialsError
    async with session.begin():
        issued = await service.open_session(
            session, toolkit, candidate, new_password_hash=check.new_hash
        )
    await limits.login_succeeded(client=client, account=identity.account_key)
    _no_store(response)
    return _auth_response(issued)


@router.post("/refresh", summary="Exchange a refresh token for new tokens")
async def refresh(
    body: RefreshRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> RefreshResponse:
    """Rotates the refresh token. Errors: 401 ``invalid_refresh_token``,
    401 ``refresh_token_reused`` (the token's whole family is revoked),
    429 ``rate_limited`` (per client IP, IPv6 per /64)."""
    await _rate_limits(request).admit_refresh(client=client_rate_limit_key(request))
    async with session.begin():
        outcome = await service.rotate_refresh_token(session, toolkit, body.refresh_token)
    # Committed first: a denial may have revoked a token family.
    if isinstance(outcome, RefreshDenied):
        raise outcome.error
    _no_store(response)
    return RefreshResponse(tokens=_token_pair(outcome))


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="End this session",
)
async def logout(
    body: LogoutRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> None:
    """Revokes the refresh token's family (if it is the caller's; the answer
    is the same otherwise) and the access token used for this call."""
    async with session.begin():
        await service.revoke_token_family(
            session, toolkit, user_id=principal.user_id, refresh_token=body.refresh_token
        )
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    await denylist.revoke(principal.jti, principal.expires_at)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="End every session of the caller",
)
async def logout_all(request: Request, principal: CurrentPrincipal, session: SessionDep) -> None:
    """Invalidates every access token (``token_version``) and revokes every
    refresh token of the caller."""
    async with session.begin():
        await service.end_all_sessions(session, principal.user_id)
    security = _settings(request).security
    await AuthStateCache.from_redis_manager(security).invalidate(principal.user_id)
    denylist = AccessTokenDenylist(redis_manager.client, key_prefix=redis_manager.key_prefix)
    await denylist.revoke(principal.jti, principal.expires_at)


@router.get("/me", summary="The caller's account")
async def me(principal: CurrentPrincipal, response: Response, session: SessionDep) -> UserMe:
    account = await service.get_account(session, principal.user_id)
    if account is None:
        raise TokenRevokedError
    _no_store(response)
    return UserMe.model_validate(account)
