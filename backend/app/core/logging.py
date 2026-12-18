"""Structured logging for every process type (API, Celery worker/beat, CLI).

Everything is funnelled through the standard library root logger with a single
structlog ``ProcessorFormatter`` handler, so records emitted by structlog
loggers and by third-party libraries (uvicorn, Celery, SQLAlchemy, botocore)
share one format: JSON lines in deployed environments (``log_json``) or a
readable console format in development.

Request scoped values (``request_id``) live in structlog's contextvars and are
merged into every record logged while the request is being handled, including
records emitted by third-party libraries.

Exceptions are rendered to text by the formatter and every string of the
record (message, exception text, other values) is passed through
``redact_sensitive_text``: database error text can carry bound parameters and
the failing row, i.e. raw GPS points, EXIF data and personal data (FOG-6,
KVKK). The database engine already keeps them out of its exceptions
(``app.core.db``); this is the second line of defence for every logger,
including uvicorn's and Celery's.
"""

from __future__ import annotations

import logging
import re
import sys
import time
import uuid
from typing import Any

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.typing import EventDict, Processor

from app.core import jsoncodec
from app.core.config import Settings

REQUEST_ID_HEADER = "X-Request-ID"
REQUEST_ID_CONTEXT_KEY = "request_id"

# Client supplied ids are echoed into logs and headers: restrict them to a
# conservative alphabet so they cannot inject log lines or header values.
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_HANDLER_NAME = "circuif"
_HEALTH_PATH_PREFIX = "/health/"
# Libraries whose INFO/DEBUG output is noise (or may contain signed request
# details) in production logs.
_NOISY_LOGGERS = ("botocore", "aiobotocore", "urllib3", "httpcore", "httpx")

REDACTED = "<redacted>"
# SQLAlchemy renders the bound parameters of a failed statement on one line:
# "[parameters: (...)]" (the repr escapes newlines inside values).
_SQL_PARAMETERS = re.compile(r"\[parameters: [^\n]*")
# PostgreSQL DETAIL / HINT as appended by asyncpg ("\nDETAIL:  ..."): DETAIL
# echoes the failing row or key values, HINT can quote rejected input. A row
# may contain newlines, so the field ends only where the next field, the next
# exception of a chained traceback, or the text ends; anything in between is
# redacted (erring on the side of removing too much).
_PG_MESSAGE_FIELD = re.compile(
    r"(DETAIL|HINT):  .*?(?="
    r"\n(?:DETAIL|HINT):  "
    r"|\n\nThe above exception was the direct cause of the following exception:"
    r"|\n\nDuring handling of the above exception, another exception occurred:"
    r"|\Z)",
    re.DOTALL,
)
# asyncpg's client-side encoding error quotes the start of the offending value.
_QUERY_ARGUMENT = re.compile(r"(invalid input for query argument \$\d+:)[^\n]*")
_REDACTION_MARKERS = ("[parameters: ", "DETAIL:  ", "HINT:  ", "invalid input for query argument")

logger = structlog.get_logger(__name__)


def _json_dumps(value: Any, **kwargs: Any) -> str:
    return jsoncodec.dumps_text(value, default=kwargs.get("default"))


def redact_sensitive_text(text: str) -> str:
    """Remove bound parameters and data-bearing PostgreSQL error fields from ``text``.

    Use it for any exception text that leaves the process or is persisted
    (logs, ``last_error`` columns, task results).
    """
    if not any(marker in text for marker in _REDACTION_MARKERS):
        return text
    text = _SQL_PARAMETERS.sub(f"[parameters: {REDACTED}]", text)
    text = _PG_MESSAGE_FIELD.sub(lambda match: f"{match.group(1)}:  {REDACTED}", text)
    return _QUERY_ARGUMENT.sub(rf"\1 {REDACTED}", text)


def _redact_event_values(_: Any, __: str, event_dict: EventDict) -> EventDict:
    """Processor: redact every string value and every exception value of the record.

    Runs after the exception has been rendered to text, right before the
    renderer, for structlog and foreign (stdlib) records alike.
    """
    for key, value in event_dict.items():
        if isinstance(value, str):
            event_dict[key] = redact_sensitive_text(value)
        elif isinstance(value, BaseException):
            # The renderers would fall back to repr(); do it here so the text
            # goes through the redaction too.
            event_dict[key] = redact_sensitive_text(repr(value))
    return event_dict


class _DropServerDuplicateErrors(logging.Filter):
    """uvicorn re-logs exceptions that the application's 500 handler has
    already logged with request context; keep only the application's record."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("Exception in ASGI application")


def configure_logging(settings: Settings) -> None:
    """Configure structlog and the stdlib logging tree. Safe to call repeatedly."""
    level = logging.getLevelNamesMapping()[settings.log_level]

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]
    renderer: Processor
    if settings.log_json:
        renderer = structlog.processors.JSONRenderer(serializer=_json_dumps)
    else:
        # format_exc_info (below) turns exc_info into plain text before this
        # renderer runs, so it never produces a rich traceback, which would
        # print local variables (raw coordinates included).
        renderer = structlog.dev.ConsoleRenderer(
            colors=sys.stdout.isatty(), exception_formatter=structlog.dev.plain_traceback
        )
    renderers: list[Processor] = [
        # exc_info -> "exception" text, so that it can be redacted.
        structlog.processors.format_exc_info,
        _redact_event_values,
        renderer,
    ]

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared_processors,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, *renderers],
        )
    )

    root = logging.getLogger()
    # Only replace our own handler: test runners and embedding processes may
    # have attached handlers of their own that must keep working.
    for existing in list(root.handlers):
        if existing.get_name() == _HANDLER_NAME:
            root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    # uvicorn installs its own handlers; route its records through the root
    # handler instead. Access lines are produced by RequestContextMiddleware
    # (with request id and latency), so uvicorn's access logger is muted.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    server_error_logger = logging.getLogger("uvicorn.error")
    if not any(isinstance(f, _DropServerDuplicateErrors) for f in server_error_logger.filters):
        server_error_logger.addFilter(_DropServerDuplicateErrors())
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False

    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(max(level, logging.WARNING))
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.database.echo else logging.WARNING
    )
    logging.captureWarnings(True)


def get_request_id() -> str | None:
    """Request id bound to the current context, if any."""
    value = structlog.contextvars.get_contextvars().get(REQUEST_ID_CONTEXT_KEY)
    return value if isinstance(value, str) else None


def _resolve_request_id(scope: Scope) -> str:
    incoming = Headers(scope=scope).get(REQUEST_ID_HEADER)
    if incoming is not None and _REQUEST_ID_PATTERN.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex


class RequestContextMiddleware:
    """Assign a request id, expose it as ``X-Request-ID`` and log one access line.

    Pure ASGI (not ``BaseHTTPMiddleware``) so the contextvars it binds are set
    in the very task that runs the endpoint and the exception handlers.
    The context is cleared at the *start* of each request rather than at the
    end, so the 500 handler (which runs after the exception left this
    middleware) still sees the request id.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _resolve_request_id(scope)
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(**{REQUEST_ID_CONTEXT_KEY: request_id})

        status_code = 500
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            path: str = scope["path"]
            # Probes hit /health/* every few seconds; keep them out of INFO logs.
            log_level = logging.DEBUG if path.startswith(_HEALTH_PATH_PREFIX) else logging.INFO
            logger.log(
                log_level,
                "http_request",
                method=scope["method"],
                path=path,
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
