"""Security headers on every HTTP response.

The API answers JSON to mobile and browser clients: nothing it serves needs
to be framed, to load sub-resources, to be content-sniffed or to send its URL
on in a ``Referer``. :class:`SecurityHeadersMiddleware` adds to every HTTP
response (errors, 413, 503 and CORS preflights included):

* ``X-Content-Type-Options: nosniff``: a browser never sniffs a JSON or
  problem document into HTML or script;
* ``Referrer-Policy: no-referrer``;
* ``X-Frame-Options: DENY`` and ``Content-Security-Policy: default-src
  'none'; frame-ancestors 'none'``: a response a browser renders can load
  nothing and be framed by no one. The interactive documentation pages
  (``/docs``, ``/redoc`` and the Swagger UI OAuth2 redirect, served outside
  production only) load their scripts from a CDN and run inline code, so
  only those HTML pages go without the CSP;
* ``Strict-Transport-Security: max-age=<http.hsts_max_age_seconds>`` when the
  deployment is served over https (``public_base_url`` is an https URL, which
  staging and production require) and the max-age is positive.

Starlette renders the 500 answer to an unhandled exception outside every
middleware (``ServerErrorMiddleware``), so that handler adds the same headers
from ``app.state.security_headers`` (``app.core.errors``).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings

CONTENT_SECURITY_POLICY_HEADER: Final = "Content-Security-Policy"
CONTENT_SECURITY_POLICY: Final = "default-src 'none'; frame-ancestors 'none'"
HSTS_HEADER: Final = "Strict-Transport-Security"


def serves_https(settings: Settings) -> bool:
    """Whether clients reach the API over https (``public_base_url``)."""
    return settings.public_base_url.scheme == "https"


def security_headers(settings: Settings) -> dict[str, str]:
    """The headers every response of an application with ``settings`` carries."""
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        CONTENT_SECURITY_POLICY_HEADER: CONTENT_SECURITY_POLICY,
    }
    max_age = settings.http.hsts_max_age_seconds
    if max_age > 0 and serves_https(settings):
        headers[HSTS_HEADER] = f"max-age={max_age}"
    return headers


class SecurityHeadersMiddleware:
    """Pure ASGI middleware setting ``headers`` on every HTTP response.

    Responses to ``html_paths`` (the documentation pages) get every header
    except the Content-Security-Policy.
    """

    def __init__(
        self, app: ASGIApp, *, headers: Mapping[str, str], html_paths: Collection[str] = ()
    ) -> None:
        self.app = app
        self.headers = dict(headers)
        self.html_headers = {
            name: value
            for name, value in self.headers.items()
            if name != CONTENT_SECURITY_POLICY_HEADER
        }
        self.html_paths = frozenset(html_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        added = self.html_headers if scope["path"] in self.html_paths else self.headers

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name, value in added.items():
                    response_headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)
