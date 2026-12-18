"""Every error answer has the documented problem shape (contract 16.1).

One 401, 403, 404, 409, 422 (domain and request validation, a password
policy refusal, a moderation refusal) and 429 answer is validated against a
copy of :class:`~app.core.errors.ProblemOut` that forbids unknown members: a
member a handler emits but the document does not list fails here.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PROBLEM_CONTENT_TYPE, ProblemFieldError, ProblemOut
from app.modules.contests.enums import ContestStatus
from tests.factories.auth import unique_email, unique_username
from tests.factories.contests import create_contest
from tests.integration.api4.helpers import API, AccountFactory
from tests.integration.map.helpers import MANISA_BBOX, with_map_settings


class StrictFieldError(ProblemFieldError):
    model_config = ConfigDict(extra="forbid")


class StrictProblem(ProblemOut):
    model_config = ConfigDict(extra="forbid")

    errors: list[StrictFieldError | str] | None = None


def _problem(response: httpx.Response, status: int, code: str) -> StrictProblem:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == PROBLEM_CONTENT_TYPE
    problem = StrictProblem.model_validate(response.json())
    assert (problem.status, problem.code) == (status, code)
    assert problem.type == f"urn:circuif:problem:{code}"
    assert problem.instance == response.request.url.path
    return problem


def _registration(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "email": unique_email("problem"),
        "password": "Kizilcam-Orman-2026",
        "username": unique_username("prob"),
    }
    body.update(overrides)
    return body


async def test_401_403_404_and_409_answers_are_problems(
    client: httpx.AsyncClient, account: AccountFactory, session: AsyncSession
) -> None:
    user = await account()
    contest = await create_contest(session, status=ContestStatus.FINISHED)

    _problem(await client.get(f"{API}/notifications"), 401, "authentication_required")
    _problem(
        await client.get(f"{API}/admin/contests", headers=user.headers), 403, "permission_denied"
    )
    _problem(await client.get(f"{API}/observations/{uuid.uuid4()}"), 404, "observation_not_found")
    _problem(
        await client.post(f"{API}/contests/{contest.slug}/join", headers=user.headers),
        409,
        "contest_closed",
    )


async def test_422_answers_are_problems_with_their_extensions(client: httpx.AsyncClient) -> None:
    invalid_bbox = await client.get(f"{API}/map/heatmap", params={"bbox": "1,2", "zoom": 8})
    _problem(invalid_bbox, 422, "invalid_bbox")

    malformed = _problem(
        await client.get(f"{API}/map/heatmap", params={"bbox": MANISA_BBOX, "zoom": 99}),
        422,
        "request_validation_failed",
    )
    assert malformed.errors is not None
    (error,) = malformed.errors
    assert isinstance(error, StrictFieldError)
    assert (error.loc, error.type) == (["query", "zoom"], "less_than_equal")

    weak = _problem(
        await client.post(f"{API}/auth/register", json=_registration(password="kisa")),
        422,
        "weak_password",
    )
    assert weak.issues

    rejected = _problem(
        await client.post(f"{API}/auth/register", json=_registration(username="circuif_destek")),
        422,
        "content_rejected",
    )
    assert (rejected.rule, rejected.finding_code) == ("reserved_names", "reserved_name")


async def test_429_answers_are_problems_with_retry_after(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.state.settings = with_map_settings(app.state.settings, requests_per_window=1)
    params = {"bbox": MANISA_BBOX, "zoom": 8}

    assert (await client.get(f"{API}/map/heatmap", params=params)).status_code == 200
    limited = await client.get(f"{API}/map/heatmap", params=params)

    problem = _problem(limited, 429, "rate_limited")
    assert problem.retry_after == int(limited.headers["Retry-After"]) >= 1
