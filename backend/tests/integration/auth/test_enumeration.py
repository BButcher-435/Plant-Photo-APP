"""Login does not reveal which e-mail addresses are registered.

Unknown addresses and wrong passwords get byte-identical answers (apart from
the request id), cost exactly one Argon2 verification with the configured
parameters, and take the same time under the production parameters.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Iterator
from typing import Any

import argon2
import httpx
import pytest

from app.core.config import SecuritySettings
from app.modules.auth.enums import UserStatus
from tests.integration.auth.conftest import MakeUser
from tests.integration.auth.helpers import login

WRONG = "Wrong-Password-2026"
PRODUCTION_ARGON2 = {
    "argon2_time_cost": SecuritySettings().argon2_time_cost,
    "argon2_memory_cost_kib": SecuritySettings().argon2_memory_cost_kib,
    "argon2_parallelism": SecuritySettings().argon2_parallelism,
}
_TIMING_ROUNDS = 9


@pytest.fixture
def argon2_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[str]]]:
    """The hashes verified and the passwords hashed with Argon2, by operation."""
    calls: dict[str, list[str]] = {"verify": [], "hash": []}
    verify, hash_ = argon2.PasswordHasher.verify, argon2.PasswordHasher.hash

    def spy_verify(self: argon2.PasswordHasher, hash: str | bytes, password: str | bytes) -> bool:
        calls["verify"].append(hash if isinstance(hash, str) else hash.decode())
        return verify(self, hash, password)

    def spy_hash(self: argon2.PasswordHasher, password: str | bytes, **kwargs: Any) -> str:
        calls["hash"].append("<hashed>")
        return hash_(self, password, **kwargs)

    monkeypatch.setattr(argon2.PasswordHasher, "verify", spy_verify)
    monkeypatch.setattr(argon2.PasswordHasher, "hash", spy_hash)
    yield calls


def _comparable(response: httpx.Response) -> tuple[int, dict[str, str], dict[str, Any]]:
    body = response.json()
    body.pop("request_id")
    headers = {
        name: value
        for name, value in response.headers.items()
        if name not in {"x-request-id", "content-length"}
    }
    return response.status_code, headers, body


async def test_unknown_addresses_and_wrong_passwords_get_identical_answers(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    user = await make_user()
    banned = await make_user(status=UserStatus.BANNED)
    assert user.email is not None
    assert banned.email is not None

    answers = [
        await login(client, user.email, WRONG),
        await login(client, "nobody-here@example.org", WRONG),
        await login(client, "not an address", WRONG),
        # A banned account with a wrong password looks like any other failure.
        await login(client, banned.email, WRONG),
    ]

    first = _comparable(answers[0])
    assert first[0] == 401
    assert first[2]["code"] == "invalid_credentials"
    for answer in answers[1:]:
        assert _comparable(answer) == first


async def test_every_failed_login_costs_one_verification_with_the_configured_parameters(
    client: httpx.AsyncClient,
    make_user: MakeUser,
    security: SecuritySettings,
    argon2_calls: dict[str, list[str]],
) -> None:
    user = await make_user()
    assert user.email is not None
    # The first request builds the toolkit, which computes the dummy hash once.
    await login(client, "warm-up@example.org", WRONG)

    for email in (user.email, "nobody-here@example.org", "not an address"):
        argon2_calls["verify"].clear()
        argon2_calls["hash"].clear()

        await login(client, email, WRONG)

        (verified,) = argon2_calls["verify"]
        parameters = argon2.extract_parameters(verified)
        assert (parameters.time_cost, parameters.memory_cost, parameters.parallelism) == (
            security.argon2_time_cost,
            security.argon2_memory_cost_kib,
            security.argon2_parallelism,
        )
        assert argon2_calls["hash"] == []


@pytest.mark.parametrize(
    "security_overrides", [{**PRODUCTION_ARGON2, "login_attempts_per_window": 100}]
)
async def test_unknown_addresses_take_as_long_as_wrong_passwords(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    user = await make_user()
    assert user.email is not None
    await login(client, "warm-up@example.org", WRONG)
    known: list[float] = []
    ratios: list[float] = []

    # Each round times both paths back to back, so a load change on the
    # machine affects both sides of a ratio alike.
    for _ in range(_TIMING_ROUNDS):
        round_durations: dict[str, float] = {}
        for kind, email in (("known", user.email), ("unknown", "nobody-here@example.org")):
            started = time.perf_counter()
            response = await login(client, email, WRONG)
            round_durations[kind] = time.perf_counter() - started
            assert response.status_code == 401
        known.append(round_durations["known"])
        ratios.append(round_durations["unknown"] / round_durations["known"])

    # Both are dominated by one production-cost Argon2 verification ...
    assert statistics.median(known) > 0.02
    # ... and differ by far less than one verification would.
    assert 0.6 < statistics.median(ratios) < 1.6, ratios
