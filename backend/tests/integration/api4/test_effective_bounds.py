"""The schema bounds are the enforced bounds (contract 16.2; decision D86).

For each bounded request field a value at the bound passes request
validation (the answer is never a ``request_validation_failed`` naming the
field) and one character beyond answers 422 ``request_validation_failed``
with the field in ``errors[].loc``. Path ids are random where the target does
not matter: the request then fails later, after validation, with a 404.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import pytest

from app.core.enums import UserRole
from tests.factories.auth import unique_email, unique_username
from tests.factories.observations import submission_body
from tests.integration.api4.helpers import API, AccountFactory

PASSWORD: Final = "Kizilcam-Orman-2026"
SENTENCE: Final = "Spil Dagi yamacinda acan anemonlari sabah isiginda izledik. "
RANDOM: Final = "00000000-0000-7000-8000-000000000000"


def text(length: int) -> str:
    """Ordinary prose of exactly ``length`` characters (no edge whitespace)."""
    repeated = (SENTENCE * (length // len(SENTENCE) + 1))[:length]
    return repeated[:-1] + "x" if repeated.endswith(" ") else repeated


def name(length: int) -> str:
    """A username of exactly ``length`` allowed characters."""
    return (unique_username("b").replace("-", "_") + "x" * length)[:length]


@dataclass(frozen=True, slots=True)
class Case:
    """One bounded field of one endpoint."""

    id: str
    method: str
    path: str
    field: str
    body: dict[str, Any] = field(default_factory=dict)
    role: UserRole | None = UserRole.USER
    max_length: int | None = None
    min_length: int | None = None
    value: Any = text


CASES: Final = [
    Case(
        "observation-note",
        "POST",
        "/observations",
        "note",
        submission_body(uuid.UUID(RANDOM)),
        max_length=2000,
    ),
    Case(
        "review-comment",
        "POST",
        f"/review/observations/{RANDOM}/decision",
        "comment",
        {"version_id": 1, "action": "approve"},
        role=UserRole.EXPERT,
        max_length=1000,
    ),
    Case(
        "register-username",
        "POST",
        "/auth/register",
        "username",
        {"password": PASSWORD},
        role=None,
        max_length=30,
        min_length=3,
        value=name,
    ),
    Case(
        "register-display-name",
        "POST",
        "/auth/register",
        "display_name",
        {"password": PASSWORD},
        role=None,
        max_length=80,
    ),
    Case(
        "profile-username",
        "PATCH",
        "/account/profile",
        "username",
        max_length=30,
        min_length=3,
        value=name,
    ),
    Case("profile-display-name", "PATCH", "/account/profile", "display_name", max_length=80),
    Case("profile-bio", "PATCH", "/account/profile", "bio", max_length=500),
    Case("profile-location-label", "PATCH", "/account/profile", "location_label", max_length=120),
    Case("post-body", "POST", "/posts", "body", {"kind": "note"}, max_length=5000),
    Case("post-update-body", "PATCH", f"/posts/{RANDOM}", "body", max_length=5000),
    Case(
        "comment-body",
        "POST",
        f"/posts/{RANDOM}/comments",
        "body",
        max_length=2000,
        min_length=1,
    ),
    Case(
        "message-body",
        "POST",
        f"/messages/conversations/{RANDOM}/messages",
        "body",
        {"kind": "text"},
        max_length=4000,
    ),
    Case(
        "report-details",
        "POST",
        "/reports",
        "details",
        {"target_type": "post", "target_id": RANDOM, "reason": "spam"},
        max_length=2000,
    ),
    Case(
        "report-resolution-note",
        "POST",
        f"/admin/reports/{RANDOM}/resolve",
        "note",
        {"action": "dismiss"},
        role=UserRole.MODERATOR,
        max_length=2000,
    ),
    Case(
        "moderation-note",
        "POST",
        f"/admin/posts/{RANDOM}/remove",
        "note",
        role=UserRole.MODERATOR,
        max_length=2000,
    ),
    Case(
        "ticket-subject",
        "POST",
        "/support/tickets",
        "subject",
        {"category": "bug", "body": text(40)},
        max_length=200,
        min_length=3,
    ),
    Case(
        "ticket-body",
        "POST",
        "/support/tickets",
        "body",
        {"category": "bug", "subject": "Harita yuklenmiyor"},
        max_length=5000,
        min_length=10,
    ),
    Case(
        "ticket-response",
        "PATCH",
        f"/admin/support/tickets/{RANDOM}",
        "response",
        role=UserRole.MODERATOR,
        max_length=5000,
        min_length=1,
    ),
]


def _named_locations(response: httpx.Response, field_name: str) -> list[list[str | int]]:
    """The ``errors[].loc`` of a request validation answer that name ``field_name``."""
    if response.status_code != 422:
        return []
    problem = response.json()
    if problem["code"] != "request_validation_failed":
        return []
    return [error["loc"] for error in problem["errors"] if field_name in error["loc"]]


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
async def test_a_value_at_the_bound_passes_and_one_beyond_is_refused(
    client: httpx.AsyncClient, account: AccountFactory, case: Case
) -> None:
    headers: dict[str, str] = {}
    if case.role is not None:
        headers = (await account(role=case.role, specialties=("flower",))).headers

    async def send(value: str) -> httpx.Response:
        body = {**case.body, case.field: value}
        if case.path == "/auth/register":
            body.setdefault("email", unique_email("bound"))
            body.setdefault("username", name(12))
        if case.path.endswith("/messages"):
            body["client_message_id"] = str(uuid.uuid4())
        return await client.request(case.method, f"{API}{case.path}", json=body, headers=headers)

    bounds = [bound for bound in (case.max_length, case.min_length) if bound is not None]
    for bound in bounds:
        accepted = await send(case.value(bound))
        assert accepted.status_code < 500, accepted.text
        assert _named_locations(accepted, case.field) == [], accepted.text

    if case.max_length is not None:
        refused = await send(case.value(case.max_length + 1))
        assert refused.status_code == 422, refused.text
        assert _named_locations(refused, case.field), refused.text
    if case.min_length is not None and case.min_length > 1:
        refused = await send(case.value(case.min_length - 1))
        assert refused.status_code == 422, refused.text
        assert _named_locations(refused, case.field), refused.text


@pytest.mark.parametrize("username", ["ali veli", "çiçekçi", "ali-veli", "a@b"])
async def test_a_username_outside_the_pattern_is_refused(
    client: httpx.AsyncClient, username: str
) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={"email": unique_email("pattern"), "password": PASSWORD, "username": username},
    )

    assert _named_locations(response, "username"), response.text


@pytest.mark.parametrize(
    ("path", "body", "role"),
    [
        (f"/posts/{RANDOM}/comments", {}, UserRole.USER),
        (f"/admin/support/tickets/{RANDOM}", {}, UserRole.MODERATOR),
    ],
)
async def test_a_blank_required_text_is_refused(
    client: httpx.AsyncClient,
    account: AccountFactory,
    path: str,
    body: dict[str, Any],
    role: UserRole,
) -> None:
    headers = (await account(role=role)).headers
    field_name = "body" if path.endswith("/comments") else "response"
    method = "POST" if path.endswith("/comments") else "PATCH"

    response = await client.request(
        method, f"{API}{path}", json={**body, field_name: "   "}, headers=headers
    )

    assert _named_locations(response, field_name), response.text
