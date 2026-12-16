"""Rate limits of the auth endpoints (login x3, register, refresh)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import argon2
import httpx
import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.modules.auth.service import account_key
from tests.factories.auth import DEFAULT_PASSWORD, unique_email, unique_username
from tests.integration.auth.conftest import ClientFrom, MakeUser
from tests.integration.auth.helpers import AUTH, login, problem, refresh

WRONG = "Wrong-Password-2026"


@pytest.fixture
def argon2_verifications(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Every Argon2 verification performed (the hashes verified against)."""
    calls: list[str] = []
    original = argon2.PasswordHasher.verify

    def spy(self: argon2.PasswordHasher, hash: str | bytes, password: str | bytes) -> bool:
        calls.append(hash if isinstance(hash, str) else hash.decode())
        return original(self, hash, password)

    monkeypatch.setattr(argon2.PasswordHasher, "verify", spy)
    yield calls


def _assert_limited(response: httpx.Response) -> None:
    assert problem(response) == (429, "rate_limited")
    retry_after = int(response.headers["retry-after"])
    assert retry_after >= 1
    assert response.json()["retry_after"] == retry_after


@pytest.mark.parametrize("security_overrides", [{"login_attempts_per_window": 3}])
async def test_login_is_limited_per_address_and_account(
    client: httpx.AsyncClient,
    client_from: ClientFrom,
    make_user: MakeUser,
    argon2_verifications: list[str],
) -> None:
    user = await make_user()
    other = await make_user()
    assert user.email is not None
    assert other.email is not None
    for _ in range(3):
        assert problem(await login(client, user.email, WRONG)) == (401, "invalid_credentials")
    verified = len(argon2_verifications)

    # Limited before any password work, even with the right password.
    _assert_limited(await login(client, user.email))
    _assert_limited(await login(client, user.email.upper()))
    assert len(argon2_verifications) == verified
    # Another account from this address, and this account from elsewhere, pass.
    assert (await login(client, other.email)).status_code == 200
    async with client_from("192.0.2.10") as elsewhere:
        assert (await login(elsewhere, user.email)).status_code == 200


@pytest.mark.parametrize("security_overrides", [{"login_attempts_per_window": 3}])
async def test_a_successful_login_clears_its_address_and_account_window(
    client: httpx.AsyncClient, make_user: MakeUser
) -> None:
    user = await make_user()
    assert user.email is not None
    for _ in range(2):
        await login(client, user.email, WRONG)
    assert (await login(client, user.email)).status_code == 200

    for _ in range(3):
        assert problem(await login(client, user.email, WRONG)) == (401, "invalid_credentials")
    _assert_limited(await login(client, user.email, WRONG))


@pytest.mark.parametrize(
    "security_overrides",
    [{"login_ip_attempts_per_window": 4, "login_account_attempts_per_window": 100}],
)
async def test_login_is_limited_per_address_across_accounts(
    client: httpx.AsyncClient, client_from: ClientFrom, make_user: MakeUser
) -> None:
    for _ in range(4):
        assert problem(await login(client, unique_email(), WRONG)) == (401, "invalid_credentials")

    user = await make_user()
    assert user.email is not None
    _assert_limited(await login(client, user.email))
    async with client_from("192.0.2.20") as elsewhere:
        assert (await login(elsewhere, user.email)).status_code == 200


@pytest.mark.parametrize("security_overrides", [{"login_account_attempts_per_window": 3}])
async def test_spraying_one_account_from_many_addresses_is_limited(
    client_from: ClientFrom,
    make_user: MakeUser,
    api_settings: Settings,
    argon2_verifications: list[str],
) -> None:
    victim = await make_user()
    bystander = await make_user()
    assert victim.email is not None
    assert bystander.email is not None
    for number, address in enumerate(("198.51.100.1", "198.51.100.2", "198.51.100.3")):
        async with client_from(address) as attacker:
            email = victim.email.upper() if number % 2 else victim.email
            assert problem(await login(attacker, email, WRONG)) == (401, "invalid_credentials")
    verified = len(argon2_verifications)

    async with client_from("198.51.100.4") as attacker:
        _assert_limited(await login(attacker, f"  {victim.email.upper()}", WRONG))
        # Other accounts are not affected by the victim's window.
        assert (await login(attacker, bystander.email)).status_code == 200
    assert len(argon2_verifications) == verified + 1

    # Redis only ever holds a hash of the address.
    redis = Redis.from_url(api_settings.redis.url)
    try:
        keys = [
            key.decode()
            async for key in redis.scan_iter(match=f"{api_settings.redis.key_prefix}:ratelimit:*")
        ]
    finally:
        await redis.aclose()
    assert any(account_key(victim.email) in key for key in keys)
    assert not any(victim.email.split("@")[0].lower() in key.lower() for key in keys)


@pytest.mark.parametrize("security_overrides", [{"registrations_per_window": 2}])
async def test_registration_is_limited_per_address(
    client: httpx.AsyncClient, client_from: ClientFrom
) -> None:
    def body() -> dict[str, Any]:
        return {
            "email": unique_email(),
            "password": DEFAULT_PASSWORD,
            "username": unique_username(),
        }

    assert (await client.post(f"{AUTH}/register", json=body())).status_code == 201
    # Failed attempts count as well.
    weak = {**body(), "password": "short"}
    assert problem(await client.post(f"{AUTH}/register", json=weak)) == (422, "weak_password")

    _assert_limited(await client.post(f"{AUTH}/register", json=body()))
    async with client_from("192.0.2.30") as elsewhere:
        assert (await elsewhere.post(f"{AUTH}/register", json=body())).status_code == 201


@pytest.mark.parametrize("security_overrides", [{"refresh_attempts_per_window": 2}])
async def test_refresh_is_limited_per_address(
    client: httpx.AsyncClient, client_from: ClientFrom, make_user: MakeUser
) -> None:
    user = await make_user()
    assert user.email is not None
    async with client_from("192.0.2.40") as device:
        tokens = (await login(device, user.email)).json()["tokens"]
    for _ in range(2):
        assert problem(await refresh(client, "guessed-token")) == (401, "invalid_refresh_token")

    _assert_limited(await refresh(client, tokens["refresh_token"]))
    async with client_from("192.0.2.40") as device:
        assert (await refresh(device, tokens["refresh_token"])).status_code == 200


@pytest.mark.parametrize("security_overrides", [{"registrations_per_window": 2}])
async def test_registration_counts_an_ipv6_client_per_64_network(
    client_from: ClientFrom,
) -> None:
    def body() -> dict[str, Any]:
        return {
            "email": unique_email(),
            "password": DEFAULT_PASSWORD,
            "username": unique_username(),
        }

    for address in ("2001:db8:1:2::1", "2001:db8:1:2::2"):
        async with client_from(address) as rotating:
            assert (await rotating.post(f"{AUTH}/register", json=body())).status_code == 201
    # A fresh address of the same /64 does not get a fresh window.
    for address in ("2001:db8:1:2::3", "2001:db8:1:2:ffff:ffff:ffff:ffff"):
        async with client_from(address) as rotating:
            _assert_limited(await rotating.post(f"{AUTH}/register", json=body()))
    # Another /64 is another client.
    async with client_from("2001:db8:1:3::1") as neighbour:
        assert (await neighbour.post(f"{AUTH}/register", json=body())).status_code == 201


@pytest.mark.parametrize(
    "security_overrides",
    [{"login_ip_attempts_per_window": 2, "login_account_attempts_per_window": 100}],
)
async def test_login_counts_an_ipv6_client_per_64_network(
    client_from: ClientFrom, make_user: MakeUser
) -> None:
    for address in ("2001:db8:5:6::1", "2001:db8:5:6::2"):
        async with client_from(address) as rotating:
            response = await login(rotating, unique_email(), WRONG)
            assert problem(response) == (401, "invalid_credentials")

    user = await make_user()
    assert user.email is not None
    async with client_from("2001:db8:5:6::abcd") as rotating:
        _assert_limited(await login(rotating, user.email))
    async with client_from("2001:db8:5:7::1") as neighbour:
        assert (await login(neighbour, user.email)).status_code == 200


@pytest.mark.parametrize("security_overrides", [{"registrations_per_window": 1}])
async def test_an_ipv4_mapped_address_is_the_same_client_as_its_ipv4_address(
    client_from: ClientFrom,
) -> None:
    def body() -> dict[str, Any]:
        return {
            "email": unique_email(),
            "password": DEFAULT_PASSWORD,
            "username": unique_username(),
        }

    async with client_from("198.51.100.77") as ipv4:
        assert (await ipv4.post(f"{AUTH}/register", json=body())).status_code == 201
    async with client_from("::ffff:198.51.100.77") as mapped:
        _assert_limited(await mapped.post(f"{AUTH}/register", json=body()))
