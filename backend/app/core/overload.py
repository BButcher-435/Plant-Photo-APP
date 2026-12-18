"""Load shedding of one API process: a cap on the requests it handles at once.

Under overload, queueing every request makes all of them slow (each waits
for the CPU slices and database connections of all the others) until
clients time out and the database pool runs dry. :class:`InFlightLimitMiddleware`
admits at most ``http.max_in_flight_requests`` requests per process; the
next one is answered at once with 503 ``overloaded`` and ``Retry-After``
(``http.retry_after_seconds``), so the admitted requests keep their latency
and clients back off instead of piling up. Health probes (``/health/...``)
are never refused: a busy process is alive. A cap of 0 admits everything.

The counter is per process and per event loop (each uvicorn worker sheds
its own load); requests that end in an exception or are cancelled (the
client went away) are released too.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Final

import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import problem_response

logger = structlog.get_logger(__name__)

OVERLOADED_CODE: Final = "overloaded"
OVERLOADED_DETAIL: Final = "The service is handling too many requests. Please retry later."
_EXEMPT_PATH_PREFIX: Final = "/health"


class InFlightLimitMiddleware:
    """Pure ASGI middleware admitting at most ``max_in_flight`` HTTP requests at once."""

    def __init__(self, app: ASGIApp, *, max_in_flight: int, retry_after_seconds: int) -> None:
        self.app = app
        self.max_in_flight = max_in_flight
        self.retry_after_seconds = max(1, retry_after_seconds)
        self.in_flight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or self.max_in_flight <= 0
            or str(scope["path"]).startswith(_EXEMPT_PATH_PREFIX)
        ):
            await self.app(scope, receive, send)
            return
        if self.in_flight >= self.max_in_flight:
            logger.warning("request_shed", path=scope["path"], in_flight=self.in_flight)
            response = problem_response(
                status_code=HTTPStatus.SERVICE_UNAVAILABLE,
                code=OVERLOADED_CODE,
                detail=OVERLOADED_DETAIL,
                instance=str(scope["path"]),
                headers={"Retry-After": str(self.retry_after_seconds)},
                extensions={"retry_after": self.retry_after_seconds},
            )
            await response(scope, receive, send)
            return
        self.in_flight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight -= 1
