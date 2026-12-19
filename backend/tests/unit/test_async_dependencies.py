"""Every dependency of every route is a coroutine (regression).

FastAPI runs a plain function dependency in its thread pool: a thread hop
(and a wait for the GIL while the event loop is busy) on every request that
uses it. The cursor codec, the page parameters, the moderation pipeline, the
report target resolvers and the badge rule registry were plain functions and
cost every list, send and report request such a hop.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts

from app.core.config import Settings
from app.main import create_app


@pytest.fixture(scope="module")
def application(settings: Settings) -> FastAPI:
    """An application (never started: its routes are inspected only)."""
    return create_app(settings)


def _dependencies(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for dependency in dependant.dependencies:
        if dependency.call is not None:
            yield dependency.call
        yield from _dependencies(dependency)


def _runs_on_the_event_loop(call: Callable[..., Any]) -> bool:
    if inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call):
        return True
    # Callable instances (security schemes such as HTTPBearer) with an async __call__.
    method = getattr(call, "__call__", None)  # noqa: B004
    return not inspect.isfunction(call) and (
        inspect.iscoroutinefunction(method) or inspect.isasyncgenfunction(method)
    )


def test_no_route_depends_on_a_function_that_runs_in_the_thread_pool(
    application: FastAPI,
) -> None:
    checked = 0
    offenders: set[str] = set()
    for context in iter_route_contexts(application.routes):
        route = context.original_route
        if not isinstance(route, APIRoute | APIWebSocketRoute):
            continue
        for call in _dependencies(context.dependant):
            checked += 1
            if not _runs_on_the_event_loop(call):
                offenders.add(f"{call.__module__}.{getattr(call, '__qualname__', call)}")
    assert checked > 100
    assert not offenders, sorted(offenders)
