"""The seed runner without I/O: its settings copy, its refusals and the CLI command."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import BaseModel

from app import cli
from app.core.config import Environment, RateLimitRule, Settings
from app.core.security import check_password_policy
from app.seed import runner
from app.seed.runner import (
    DEFAULT_SEED_PASSWORD,
    SEED_LIMIT,
    SeedRefusedError,
    SeedReport,
    SeedVerificationError,
    run_seed,
    seed_settings,
)


def _limits(settings: Settings) -> dict[str, object]:
    """Every limiter value of ``settings`` by ``section.field``."""
    found: dict[str, object] = {}
    for section_name in type(settings).model_fields:
        section = getattr(settings, section_name)
        if not isinstance(section, BaseModel):
            continue
        for name in type(section).model_fields:
            value = getattr(section, name)
            if isinstance(value, RateLimitRule) or name.endswith("_per_window"):
                found[f"{section_name}.{name}"] = value
    return found


def test_seed_settings_raise_every_limiter_and_use_inline_mock_adapters(
    settings: Settings,
) -> None:
    original = settings.model_copy(deep=True)
    config = seed_settings(settings)
    limits = _limits(config)
    # Phase 2 to 4 limiters: login, registration, refresh, uploads, public reads and
    # every per-user write limiter of social, messages, account, support, observations.
    assert {"security.login_attempts_per_window", "media.uploads_per_window"} <= set(limits)
    assert "map.requests_per_window" in limits
    assert {"social.post_limit", "messages.send_limit", "support.ticket_limit"} <= set(limits)
    assert {"account.profile_limit", "observations.write_limit"} <= set(limits)
    for name, value in limits.items():
        if isinstance(value, RateLimitRule):
            before = _limits(settings)[name]
            assert isinstance(before, RateLimitRule)
            assert value == RateLimitRule(limit=SEED_LIMIT, window_seconds=before.window_seconds)
        else:
            assert value == SEED_LIMIT, name
    assert config.verification.classifier == config.verification.external_reference == "mock"
    assert config.outbox.kick_on_commit is False
    assert config.database == settings.database
    assert config.storage == settings.storage
    assert settings == original


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
async def test_the_seed_refuses_production_like_settings_before_any_io(
    settings: Settings, environment: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_app(_settings: Settings) -> None:
        pytest.fail("the application must not be created")

    monkeypatch.setattr(runner, "create_app", no_app)
    production_like = settings.model_copy(update={"environment": environment})
    with pytest.raises(SeedRefusedError, match=environment.value):
        await run_seed(production_like)


async def test_the_seed_refuses_a_password_the_policy_rejects(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "create_app", lambda _settings: pytest.fail("no app"))
    with pytest.raises(SeedRefusedError, match="password policy"):
        await run_seed(settings, password="password")


def _fake_run(outcome: Exception | None, calls: list[dict[str, Any]]) -> Callable[..., Any]:
    async def fake(settings: Settings, **options: Any) -> SeedReport:
        calls.append(options)
        if outcome is not None:
            raise outcome
        return SeedReport(created={}, existing={}, contest_states={}, seconds=0.0)

    return fake


@pytest.mark.parametrize(
    ("outcome", "exit_code"),
    [
        (None, cli.EXIT_OK),
        (SeedRefusedError("a Celery worker is processing events"), cli.EXIT_REFUSED),
        (SeedVerificationError("the seeded world differs"), cli.EXIT_FAILURE),
    ],
)
def test_the_cli_command_maps_outcomes_to_exit_codes(
    outcome: Exception | None,
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(runner, "run_seed", _fake_run(outcome, calls))
    assert cli.main(["seed"]) == exit_code
    assert calls == [{"password": DEFAULT_SEED_PASSWORD}]
    if outcome is not None:
        assert str(outcome) in capsys.readouterr().err


def test_the_cli_command_passes_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(runner, "run_seed", _fake_run(None, calls))
    assert cli.main(["seed", "--password", "Kazdagi-Goknari-2027"]) == cli.EXIT_OK
    assert calls == [{"password": "Kazdagi-Goknari-2027"}]


def test_the_default_password_passes_the_policy(settings: Settings) -> None:
    assert not check_password_policy(
        DEFAULT_SEED_PASSWORD, min_length=settings.security.password_min_length
    )
