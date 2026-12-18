"""Roles over every privileged operation of the OpenAPI document (architecture 8.4).

The documented RBAC table is the expectation: the expert reviews
observations and nothing else, the moderator moderates the community (reports,
content, contests, announcements, events, badges, support) and reviews
nothing; the two roles never include each other. Every operation under
``/admin`` and ``/review`` is mapped to its permission here (a new one fails
until it is mapped), its route declares exactly that ``require_permission``
dependency, and each role gets 403 ``permission_denied`` exactly where its
permission is missing. No other operation asks a plain user for a permission.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

import httpx
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.openapi import Authentication, dependency_calls
from app.core.config import Settings
from app.core.enums import UserRole
from app.core.security import ROLE_PERMISSIONS, Permission
from tests.factories.auth import auth_headers, create_user
from tests.integration.security.matrix import (
    Operation,
    app_operations,
    call,
    problem_mismatch,
    report,
)

PRIVILEGED_PREFIXES: Final = ("/api/v1/admin/", "/api/v1/review/")
# Longest prefix first: /admin/users/{user_id}/badges is badge management,
# /admin/users/{user_id}/ban and /unban handle reports.
PERMISSION_BY_PREFIX: Final[tuple[tuple[str, Permission], ...]] = (
    ("/api/v1/review/", Permission.OBSERVATION_REVIEW),
    ("/api/v1/admin/users/{user_id}/badges/", Permission.BADGE_MANAGE),
    ("/api/v1/admin/users/{user_id}/ban", Permission.REPORT_HANDLE),
    ("/api/v1/admin/users/{user_id}/unban", Permission.REPORT_HANDLE),
    ("/api/v1/admin/badges", Permission.BADGE_MANAGE),
    ("/api/v1/admin/contests", Permission.CONTEST_MANAGE),
    ("/api/v1/admin/announcements", Permission.ANNOUNCEMENT_MANAGE),
    ("/api/v1/admin/events", Permission.EVENT_MANAGE),
    ("/api/v1/admin/reports", Permission.REPORT_HANDLE),
    ("/api/v1/admin/posts/", Permission.CONTENT_MODERATE),
    ("/api/v1/admin/comments/", Permission.CONTENT_MODERATE),
    ("/api/v1/admin/support/", Permission.SUPPORT_HANDLE),
)
# docs/architecture.md 8.4, written out independently of app.core.security.
DOCUMENTED_ROLES: Final[Mapping[UserRole, frozenset[Permission]]] = {
    UserRole.USER: frozenset({Permission.OBSERVATION_SUBMIT}),
    UserRole.EXPERT: frozenset({Permission.OBSERVATION_SUBMIT, Permission.OBSERVATION_REVIEW}),
    UserRole.MODERATOR: frozenset(
        {
            Permission.OBSERVATION_SUBMIT,
            Permission.CONTENT_MODERATE,
            Permission.REPORT_HANDLE,
            Permission.CONTEST_MANAGE,
            Permission.ANNOUNCEMENT_MANAGE,
            Permission.EVENT_MANAGE,
            Permission.BADGE_MANAGE,
            Permission.SUPPORT_HANDLE,
        }
    ),
}
# Operations that end the caller's own session: swept last.
SESSION_ENDING: Final = frozenset({"POST /api/v1/auth/logout", "POST /api/v1/auth/logout-all"})


def _permission_of(path: str) -> Permission | None:
    for prefix, permission in PERMISSION_BY_PREFIX:
        if path.startswith(prefix):
            return permission
    return None


def _required_permissions(dependant: Dependant) -> set[str]:
    """Names of the ``require_permission`` dependencies of a route (``require_<name>``)."""
    return {
        getattr(dependency, "__name__", "")
        for dependency in dependency_calls(dependant)
        if getattr(dependency, "__name__", "").startswith("require_")
    }


def _privileged(app: FastAPI) -> list[Operation]:
    return [item for item in app_operations(app) if item.path.startswith(PRIVILEGED_PREFIXES)]


def test_the_role_table_is_the_documented_one() -> None:
    assert dict(ROLE_PERMISSIONS) == DOCUMENTED_ROLES
    expert = DOCUMENTED_ROLES[UserRole.EXPERT] - DOCUMENTED_ROLES[UserRole.USER]
    moderator = DOCUMENTED_ROLES[UserRole.MODERATOR] - DOCUMENTED_ROLES[UserRole.USER]
    assert expert and moderator
    assert not expert & moderator


def test_every_privileged_route_declares_its_permission_and_no_other_route_one(
    app: FastAPI,
) -> None:
    failures: list[str] = []
    visited: set[str] = set()
    # FastAPI includes routers lazily: app.routes holds the included routers, not
    # their APIRoutes, so the routes are reached through their effective contexts
    # (with the router-level dependencies), as app.api.openapi does.
    for context in iter_route_contexts(app.routes):
        if not isinstance(context.original_route, APIRoute) or not context.include_in_schema:
            continue
        path = context.path_format or ""
        declared = _required_permissions(context.dependant)
        for method in sorted(context.methods or ()):
            label = f"{method} {path}"
            visited.add(label)
            if path.startswith(PRIVILEGED_PREFIXES):
                permission = _permission_of(path)
                if permission is None:
                    failures.append(f"{label}: privileged operation without a mapped permission")
                elif declared != {f"require_{permission.name.lower()}"}:
                    failures.append(f"{label}: declares {sorted(declared)}, expected {permission}")
            elif declared - {"require_observation_submit"}:
                failures.append(f"{label}: unexpected permission dependency {sorted(declared)}")
    # Every operation of the document was checked: the loop cannot go empty again.
    documented = {item.label for item in app_operations(app)}
    assert documented
    assert visited == documented
    report(failures)


async def test_each_role_reaches_exactly_the_operations_of_its_permissions(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    privileged = _privileged(app)
    assert privileged
    failures: list[str] = []
    for role, permissions in DOCUMENTED_ROLES.items():
        headers = auth_headers(api_settings, await create_user(session, role=role))
        for operation in privileged:
            permission = _permission_of(operation.path)
            assert permission is not None, operation.label
            response = await call(client, operation, headers=headers)
            if permission in permissions:
                if response.status_code in {401, 403}:
                    failures.append(
                        f"{role} {operation.label}: refused although permitted: "
                        f"{response.status_code} {response.text[:160]}"
                    )
            else:
                mismatch = problem_mismatch(response, 403, "permission_denied")
                if mismatch is not None:
                    failures.append(f"{role} {operation.label}: {mismatch}")
    report(failures)


async def test_a_plain_user_needs_no_permission_outside_admin_and_review(
    app: FastAPI, client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    headers = auth_headers(api_settings, await create_user(session))
    others = [
        item
        for item in app_operations(app)
        if item.authentication is not Authentication.NONE
        and not item.path.startswith(PRIVILEGED_PREFIXES)
    ]
    # The session-ending operations last: the token stays valid for the others.
    others.sort(key=lambda item: item.label in SESSION_ENDING)
    failures: list[str] = []
    for operation in others:
        response = await call(client, operation, headers=headers)
        if response.status_code == 401 or (
            response.status_code == 403 and response.json().get("code") == "permission_denied"
        ):
            failures.append(f"{operation.label}: {response.status_code} {response.text[:160]}")
    report(failures)
