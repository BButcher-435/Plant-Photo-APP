"""ASGI application factory (``uvicorn app.main:app``)."""

from __future__ import annotations

import functools
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from importlib.metadata import PackageNotFoundError, version

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from sqlalchemy.orm import configure_mappers

from app.api.health import build_readiness_cache
from app.api.health import router as health_router
from app.api.openapi import build_openapi
from app.api.router import api_router
from app.core.body_limit import RequestBodyLimitMiddleware
from app.core.config import Environment, Settings, get_settings
from app.core.db import db
from app.core.errors import register_exception_handlers
from app.core.gc_tuning import gc_thresholds
from app.core.logging import REQUEST_ID_HEADER, RequestContextMiddleware, configure_logging
from app.core.moderation import build_moderation_pipeline, warn_if_mock_image_adapter
from app.core.overload import InFlightLimitMiddleware
from app.core.redis import redis_manager
from app.core.security_headers import SecurityHeadersMiddleware, security_headers
from app.core.storage import object_storage
from app.modules.messages.realtime import DeliveryHub

logger = structlog.get_logger(__name__)


def _app_version() -> str:
    try:
        return version("circuif-backend")
    except PackageNotFoundError:
        return "0.0.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    # Register every mapped table, then resolve all string based relationships
    # now, so a broken mapping fails at startup rather than on first query.
    from app import model_registry  # noqa: F401, PLC0415

    configure_mappers()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings)
        # Built once per process; a misconfigured rule or adapter fails start-up.
        application.state.moderation_pipeline = build_moderation_pipeline(settings)
        warn_if_mock_image_adapter(settings)
        async with AsyncExitStack() as resources:
            resources.enter_context(gc_thresholds(settings.http.gc_thresholds))
            db.init(settings.database, application_name="circuif-api")
            resources.push_async_callback(db.dispose)
            redis_manager.init(settings.redis)
            resources.push_async_callback(redis_manager.close)
            await object_storage.init(settings.storage)
            resources.push_async_callback(object_storage.close)
            # Direct-message delivery: one pub/sub reader per process. Stopped first
            # (its WebSockets close with 1001 while storage, Redis and the database
            # are still available).
            dm_hub = DeliveryHub(settings)
            await dm_hub.start()
            application.state.dm_hub = dm_hub
            resources.push_async_callback(dm_hub.stop)
            logger.info("api_started", environment=settings.environment.value)
            yield
            logger.info("api_stopping")

    expose_docs = settings.environment is not Environment.PRODUCTION
    # ``debug`` is deliberately not forwarded: Starlette's debug mode answers
    # with HTML tracebacks and bypasses the problem+json 500 handler (which is
    # also where unhandled exceptions are logged).
    app = FastAPI(
        title=settings.app_name,
        version=_app_version(),
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    app.state.settings = settings
    app.state.readiness = build_readiness_cache(settings)
    # Also read by the 500 handler, which answers outside the middleware stack.
    app.state.security_headers = security_headers(settings)
    # The document describes the real API: problem+json errors, optional and
    # required bearer authentication, settings.public_base_url (contract 16.1).
    app.openapi = functools.partial(build_openapi, app)  # type: ignore[method-assign]

    register_exception_handlers(app)

    # Starlette wraps middleware in reverse order of registration: the request
    # context is outermost so its access log and request id cover everything.
    # zlib's fast deflate (level 3): Starlette's default (9) costs three times the CPU
    # per feed page for bodies about 9% smaller.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=3)
    # Inside the load shedder, so an overloaded process answers 503 before it
    # reads any of a chunked body, and inside CORS (browsers can read the 413).
    app.add_middleware(
        RequestBodyLimitMiddleware, max_body_bytes=settings.http.max_request_body_bytes
    )
    # Inside the request context (shed requests get a request id and an access log
    # line) and CORS (browsers can read the 503), outside everything else.
    app.add_middleware(
        InFlightLimitMiddleware,
        max_in_flight=settings.http.max_in_flight_requests,
        retry_after_seconds=settings.http.retry_after_seconds,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Accept-Language", REQUEST_ID_HEADER],
            expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
        )
    # Outside CORS, overload and body limit, so their answers carry the headers
    # too; the documentation pages (outside production) keep their CDN scripts.
    app.add_middleware(
        SecurityHeadersMiddleware,
        headers=app.state.security_headers,
        html_paths=[
            path
            for path in (app.docs_url, app.redoc_url, app.swagger_ui_oauth2_redirect_url)
            if path and expose_docs
        ],
    )
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_prefix)
    return app


app = create_app()
