"""Routes whose every answer carries ``Cache-Control: no-store``.

Responses under ``/account``, ``/settings``, ``/me``, ``/messages``,
``/admin``, ``/support`` and ``/auth/reactivate`` hold one user's or a
moderator's data and must never be kept by a browser or a proxy (contract
section 2). A router built with ``APIRouter(route_class=NoStoreRoute)`` adds
the header to every answer of its routes: successful ones, the problem
documents of :class:`~app.core.errors.AppError` (401, 403, 404, 409, 422,
429, ...) and those of request validation.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, ClassVar, Final

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from app.core.errors import AppError

__all__ = ["NO_STORE", "NoStoreRoute"]

NO_STORE: Final = "no-store"


class NoStoreRoute(APIRoute):
    """Adds ``Cache-Control: no-store`` to every answer of the route, the problem
    documents of :class:`AppError` and of request validation included.

    A subclass may send a stricter value that still holds the ``no-store``
    directive through :attr:`cache_control` (the messages API sends
    ``private, no-store``). A ``Response`` dependency would not do: FastAPI
    drops the headers of that temporary response when the handler raises.
    """

    cache_control: ClassVar[str] = NO_STORE

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        cache_control = self.cache_control

        async def no_store_handler(request: Request) -> Response:
            try:
                response = await handler(request)
            except AppError as error:
                error.headers.setdefault("Cache-Control", cache_control)
                raise
            except RequestValidationError as error:
                # The application's own problem+json handler renders it.
                render = request.app.exception_handlers[RequestValidationError]
                response = await render(request, error)
            response.headers["Cache-Control"] = cache_control
            return response

        return no_store_handler
