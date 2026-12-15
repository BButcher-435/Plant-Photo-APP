"""Shared test configuration.

The environment is prepared at import time, before any application module
creates (and caches) the settings object. Service locations default to the
local development services and can be overridden for other topologies, e.g.
inside docker compose::

    CIRCUIF_TEST_DATABASE_URL=postgresql+asyncpg://circuif:circuif@postgres:5432/circuif_test
    CIRCUIF_TEST_REDIS_URL=redis://redis:6379/15
    CIRCUIF_TEST_BROKER_URL=amqp://circuif:circuif@rabbitmq:5672/circuif_test

The test database URL is applied unconditionally (never inherited from
``CIRCUIF_DATABASE__URL``) so the suite cannot touch a development database.
Likewise the broker defaults to the ``circuif_test`` vhost, never the
development one: a running development worker would otherwise consume the
tasks the tests publish (and the test workers the development ones). The vhost
has to exist, with permissions for the broker user (``make test`` creates it).

Everything under ``tests/integration`` is marked ``integration``; run only
the unit tests with ``pytest -m "not integration"``. Tests that start a worker
subprocess are also marked ``slow`` (``pytest -m "not slow"`` skips them).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from kombu import Connection

_TEST_DATABASE_URL = os.environ.get(
    "CIRCUIF_TEST_DATABASE_URL",
    "postgresql+asyncpg://circuif:circuif@localhost:5432/circuif_test",
)
_TEST_REDIS_URL = os.environ.get("CIRCUIF_TEST_REDIS_URL", "redis://localhost:6379/15")
_TEST_BROKER_URL = os.environ.get(
    "CIRCUIF_TEST_BROKER_URL", "amqp://circuif:circuif@localhost:5672/circuif_test"
)

os.environ.update(
    {
        "CIRCUIF_ENVIRONMENT": "test",
        "CIRCUIF_DATABASE__URL": _TEST_DATABASE_URL,
        "CIRCUIF_REDIS__URL": _TEST_REDIS_URL,
        "CIRCUIF_REDIS__KEY_PREFIX": "circuif-test",
        "CIRCUIF_BROKER__URL": _TEST_BROKER_URL,
        "CIRCUIF_BROKER__RESULT_BACKEND": _TEST_REDIS_URL,
    }
)

from app.core.config import Settings, get_settings  # noqa: E402 - after the env is prepared

get_settings.cache_clear()

_INTEGRATION_DIR = Path(__file__).parent / "integration"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "slow: runs a real worker subprocess (prefork pool), seconds per test"
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.path.is_relative_to(_INTEGRATION_DIR):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def settings() -> Settings:
    """The process settings as configured for the test environment."""
    return get_settings()


@pytest.fixture(scope="session")
def test_broker_url(settings: Settings) -> str:
    """The broker URL for tests that run workers, guarded to a ``*_test`` vhost.

    A test worker consumes every task queue of its vhost, so pointing it at a
    development or production vhost would execute (or dead-letter) real tasks.
    """
    vhost = Connection(settings.broker.url).virtual_host
    if not vhost.endswith("_test"):
        pytest.fail(f"refusing to run workers on vhost {vhost!r}: its name must end in _test")
    return settings.broker.url
