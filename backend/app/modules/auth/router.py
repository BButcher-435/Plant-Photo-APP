"""Authentication API (``/api/v1/auth``): register, login, reactivate, refresh, logout, me.

Each handler owns its transaction boundaries (services never commit).
Password hashing happens between transactions, never inside one. Token
responses are sent with ``Cache-Control: no-store`` (RFC 6749 section 5.1);
``POST /auth/reactivate`` sends it with every answer, problem documents
included.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

import structlog
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db_session
from app.core.moderation import (
    ContentModerationPipeline,
    ContentSurface,
    TextSubject,
    get_moderation_pipeline,
    require_allowed_text,
)
from app.core.no_store import NoStoreRoute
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
    ReactivateRequest,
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

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

# Routes whose every answer is ``no-store`` (included into ``router`` below).
_no_store_router = APIRouter(route_class=NoStoreRoute)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
ToolkitDep = Annotated[AuthToolkit, Depends(get_auth_toolkit)]
PipelineDep = Annotated[ContentModerationPipeline, Depends(get_moderation_pipeline)]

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
    *,
    toolkit: ToolkitDep,
    pipeline: PipelineDep,
) -> AuthResponse:
    """Errors: 422 ``invalid_email`` / ``weak_password`` (with ``issues``),
    422 ``content_rejected`` (username or display name refused by content
    moderation; nothing is stored), 409 ``email_taken`` / ``username_taken``,
    429 ``rate_limited`` (per client IP, IPv6 per /64), 503
    ``moderation_unavailable``."""
    await _rate_limits(request).admit_registration(client=client_rate_limit_key(request))
    identity = [body.username] if body.display_name is None else [body.username, body.display_name]
    # Before hashing and any write: a refused name creates nothing.
    await require_allowed_text(
        pipeline,
        (
            TextSubject(surface=ContentSurface.IDENTITY, author_id=None, text=text)
            for text in identity
        ),
    )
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


@_no_store_router.post("/reactivate", summary="Reactivate a frozen account and start a session")
async def reactivate(
    body: ReactivateRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> AuthResponse:
    """Unfreeze an account with its e-mail and password (decision D47).

    Same limiters, order and timing as login: unknown e-mail and wrong
    password are both 401 ``invalid_credentials``; a banned account is 403
    ``account_banned`` (only a moderator lifts a ban); an active account
    simply logs in. Errors: 429 ``rate_limited``."""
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
        issued = await service.reactivate_account(
            session, toolkit, candidate, new_password_hash=check.new_hash
        )
    await AuthStateCache.from_redis_manager(_settings(request).security).invalidate(
        candidate.user_id
    )
    await limits.login_succeeded(client=client, account=identity.account_key)
    _no_store(response)
    return _auth_response(issued)


router.include_router(_no_store_router)


@router.post("/refresh", summary="Exchange a refresh token for new tokens")
async def refresh(
    body: RefreshRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    toolkit: ToolkitDep,
) -> RefreshResponse:
    """Rotates the refresh token. Errors: 401 ``invalid_refresh_token``,
    401 ``refresh_token_reused`` (the token's whole family is revoked and every
    access token of the account ends), 429 ``rate_limited`` (per client IP,
    IPv6 per /64)."""
    await _rate_limits(request).admit_refresh(client=client_rate_limit_key(request))
    async with session.begin():
        outcome = await service.rotate_refresh_token(session, toolkit, body.refresh_token)
    # Committed first: a denial may have revoked a token family.
    if isinstance(outcome, RefreshDenied):
        if outcome.user_id is not None:
            await _end_access_tokens(session, outcome.user_id, _settings(request))
        raise outcome.error
    _no_store(response)
    return RefreshResponse(tokens=_token_pair(outcome))


async def _end_access_tokens(session: AsyncSession, user_id: uuid.UUID, settings: Settings) -> None:
    """After a refresh-token reuse: bump ``token_version`` in a transaction of its own.

    Separate from the refresh transaction, so the refresh's ``FOR SHARE`` user
    lock is never upgraded (two concurrent reuse detections would deadlock).
    A transient failure is logged (type only); the access-token lifetime
    still bounds the stolen tokens.
    """
    try:
        async with session.begin():
            changed = await service.revoke_access_tokens(session, user_id)
        if changed:
            await AuthStateCache.from_redis_manager(settings.security).invalidate(user_id)
    except Exception as exc:
        logger.warning("refresh_reuse_token_version_bump_failed", error_type=type(exc).__name__)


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
