"""Application errors and their RFC 9457 (``application/problem+json``) responses.

Services raise :class:`AppError` subclasses and never build HTTP responses
themselves. The handlers registered by :func:`register_exception_handlers`
translate those errors, framework errors (unknown route, validation) and
unexpected exceptions into problem documents with a stable, machine readable
``code`` so that clients branch on codes instead of parsing messages.
Unexpected exceptions are logged with their traceback and answered with a
generic 500 that reveals nothing about the internals.

Overload is not an internal error: a request that found no free database
connection within ``database.pool_timeout_seconds`` (SQLAlchemy's pool
``TimeoutError``) is answered with 503 ``service_unavailable`` and
``Retry-After`` (``http.retry_after_seconds``), logged as a warning.
"""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, ClassVar, cast

import orjson
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.core.logging import REQUEST_ID_HEADER, get_request_id

PROBLEM_CONTENT_TYPE = "application/problem+json"
# Absolute, non-dereferenceable problem type URIs (RFC 9457 section 3.1.1).
PROBLEM_TYPE_PREFIX = "urn:circuif:problem:"

_INTERNAL_ERROR_DETAIL = "An unexpected error occurred."

# Codes for framework raised HTTP errors; aligned with the AppError codes so a
# client sees the same code whichever layer rejected the request.
_HTTP_ERROR_CODES: Mapping[int, str] = {
    HTTPStatus.BAD_REQUEST: "bad_request",
    HTTPStatus.UNAUTHORIZED: "authentication_required",
    HTTPStatus.FORBIDDEN: "permission_denied",
    HTTPStatus.NOT_FOUND: "not_found",
    HTTPStatus.METHOD_NOT_ALLOWED: "method_not_allowed",
    HTTPStatus.NOT_ACCEPTABLE: "not_acceptable",
    HTTPStatus.CONFLICT: "conflict",
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: "payload_too_large",
    HTTPStatus.UNSUPPORTED_MEDIA_TYPE: "unsupported_media_type",
    HTTPStatus.TOO_MANY_REQUESTS: "rate_limited",
}

logger = structlog.get_logger(__name__)


class AppError(Exception):
    """Base class of every error that maps to a client visible problem."""

    status_code: ClassVar[int] = HTTPStatus.INTERNAL_SERVER_ERROR
    default_code: ClassVar[str] = "internal_error"
    default_detail: ClassVar[str] = _INTERNAL_ERROR_DETAIL

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        extensions: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.detail = detail or self.default_detail
        self.code = code or self.default_code
        self.extensions: dict[str, Any] = dict(extensions or {})
        self.headers: dict[str, str] = dict(headers or {})
        super().__init__(self.detail)


class NotFoundError(AppError):
    status_code = HTTPStatus.NOT_FOUND
    default_code = "not_found"
    default_detail = "The requested resource was not found."


class ConflictError(AppError):
    status_code = HTTPStatus.CONFLICT
    default_code = "conflict"
    default_detail = "The request conflicts with the current state of the resource."


class PermissionDeniedError(AppError):
    status_code = HTTPStatus.FORBIDDEN
    default_code = "permission_denied"
    default_detail = "You are not allowed to perform this action."


class AuthenticationError(AppError):
    status_code = HTTPStatus.UNAUTHORIZED
    default_code = "authentication_required"
    default_detail = "Authentication is required."
    www_authenticate: ClassVar[str] = "Bearer"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        extensions: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        # RFC 9110: a 401 response must carry a WWW-Authenticate challenge.
        merged = {"WWW-Authenticate": self.www_authenticate, **(headers or {})}
        super().__init__(detail, code=code, extensions=extensions, headers=merged)


class ValidationError(AppError):
    """Domain-level validation failure (input is well-formed but not acceptable)."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    default_code = "validation_failed"
    default_detail = "The request could not be processed."


class RateLimitedError(AppError):
    status_code = HTTPStatus.TOO_MANY_REQUESTS
    default_code = "rate_limited"
    default_detail = "Too many requests. Please retry later."

    def __init__(self, retry_after_seconds: int, detail: str | None = None) -> None:
        self.retry_after_seconds = max(1, retry_after_seconds)
        super().__init__(
            detail,
            extensions={"retry_after": self.retry_after_seconds},
            headers={"Retry-After": str(self.retry_after_seconds)},
        )


# Retry-After of a 503 when the application's settings are not at hand.
DEFAULT_RETRY_AFTER_SECONDS = 2


class ServiceUnavailableError(AppError):
    """The process is overloaded: retry after ``retry_after_seconds``."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_code = "service_unavailable"
    default_detail = "The service is busy. Please retry later."

    def __init__(
        self, retry_after_seconds: int, detail: str | None = None, *, code: str | None = None
    ) -> None:
        self.retry_after_seconds = max(1, retry_after_seconds)
        super().__init__(
            detail,
            code=code,
            extensions={"retry_after": self.retry_after_seconds},
            headers={"Retry-After": str(self.retry_after_seconds)},
        )


def retry_after_seconds(request: Request) -> int:
    """The application's ``http.retry_after_seconds``."""
    settings = getattr(request.app.state, "settings", None)
    http = getattr(settings, "http", None)
    value = getattr(http, "retry_after_seconds", DEFAULT_RETRY_AFTER_SECONDS)
    return value if isinstance(value, int) else DEFAULT_RETRY_AFTER_SECONDS


def _status_title(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Error"


def problem_response(
    *,
    status_code: int,
    code: str,
    detail: str | None,
    instance: str | None,
    headers: Mapping[str, str] | None = None,
    extensions: Mapping[str, Any] | None = None,
) -> Response:
    """Render an RFC 9457 problem document (standard members win over extensions)."""
    request_id = get_request_id()
    body: dict[str, Any] = dict(extensions or {})
    body.update(
        {
            "type": f"{PROBLEM_TYPE_PREFIX}{code}",
            "title": _status_title(status_code),
            "status": int(status_code),
            "detail": detail,
            "instance": instance,
            "code": code,
            "request_id": request_id,
        }
    )
    response_headers = dict(headers or {})
    if request_id is not None:
        response_headers[REQUEST_ID_HEADER] = request_id
    return Response(
        content=orjson.dumps({key: value for key, value in body.items() if value is not None}),
        status_code=status_code,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=response_headers,
    )


async def _handle_app_error(request: Request, exc: Exception) -> Response:
    error = cast(AppError, exc)
    return problem_response(
        status_code=error.status_code,
        code=error.code,
        detail=error.detail,
        instance=request.url.path,
        headers=error.headers,
        extensions=error.extensions,
    )


def _code_for_status(status_code: int) -> str:
    return _HTTP_ERROR_CODES.get(status_code, f"http_{status_code}")


async def _handle_http_exception(request: Request, exc: Exception) -> Response:
    error = cast(StarletteHTTPException, exc)
    return problem_response(
        status_code=error.status_code,
        code=_code_for_status(error.status_code),
        detail=str(error.detail) if error.detail else None,
        instance=request.url.path,
        headers=error.headers,
    )


async def _handle_request_validation(request: Request, exc: Exception) -> Response:
    error = cast(RequestValidationError, exc)
    # Only location, message and type are returned: pydantic's ``input`` and
    # ``ctx`` would echo submitted values (e.g. passwords) back to the client.
    errors = [
        {"loc": list(item.get("loc", ())), "message": item.get("msg"), "type": item.get("type")}
        for item in error.errors()
    ]
    return problem_response(
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        code="request_validation_failed",
        detail="The request is invalid.",
        instance=request.url.path,
        extensions={"errors": errors},
    )


async def _handle_pool_timeout(request: Request, exc: Exception) -> Response:
    # No free database connection in time: the process is overloaded, not broken.
    logger.warning("database_pool_exhausted", method=request.method, path=request.url.path)
    return await _handle_app_error(request, ServiceUnavailableError(retry_after_seconds(request)))


async def _handle_unexpected(request: Request, exc: Exception) -> Response:
    logger.error(
        "unhandled_exception",
        method=request.method,
        path=request.url.path,
        exc_info=exc,
    )
    return problem_response(
        status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        code=AppError.default_code,
        detail=_INTERNAL_ERROR_DETAIL,
        instance=request.url.path,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Install the problem+json handlers on ``app``."""
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_request_validation)
    app.add_exception_handler(PoolTimeoutError, _handle_pool_timeout)
    app.add_exception_handler(Exception, _handle_unexpected)
