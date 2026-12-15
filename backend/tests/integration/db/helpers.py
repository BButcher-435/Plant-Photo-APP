"""Alembic helpers for the database tests.

``alembic/env.py`` runs every command through ``asyncio.run``, which cannot be
nested in the running test event loop, so commands are executed in a worker
thread.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from app.model_registry import metadata

BACKEND_DIR = Path(__file__).resolve().parents[3]


def alembic_config(*x_arguments: str) -> Config:
    """The project's alembic.ini, keeping pytest's logging configuration intact.

    ``x_arguments`` are passed like ``alembic -x key=value`` on the command line.
    """
    config = Config(BACKEND_DIR / "alembic.ini")
    config.attributes["configure_logger"] = False
    if x_arguments:
        config.cmd_opts = argparse.Namespace(x=list(x_arguments))
    return config


async def run_alembic(command: Callable[..., Any], *args: Any) -> None:
    """Run an ``alembic.command`` function, e.g. ``run_alembic(command.upgrade, "head")``."""
    await asyncio.to_thread(command, alembic_config(), *args)


def _autogenerate_diffs() -> list[Any]:
    config = alembic_config()
    script = ScriptDirectory.from_config(config)
    diffs: list[Any] = []

    # env.py configures the migration context (include_object, compare_type,
    # compare_server_default, ...) and then calls this instead of migrating.
    def compare(revision: Any, context: MigrationContext) -> list[Any]:
        diffs.extend(compare_metadata(context, metadata))
        return []

    with EnvironmentContext(config, script, fn=compare):
        script.run_env()
    return diffs


async def autogenerate_diffs() -> list[Any]:
    """Differences autogenerate finds between the models and the database."""
    return await asyncio.to_thread(_autogenerate_diffs)


def _migration_session_settings(names: tuple[str, ...], x_arguments: tuple[str, ...]) -> list[str]:
    config = alembic_config(*x_arguments)
    script = ScriptDirectory.from_config(config)
    values: list[str] = []

    # Runs on the connection env.py opened for migrating, instead of migrating.
    def show(revision: Any, context: MigrationContext) -> list[Any]:
        connection = context.connection
        assert connection is not None
        values.extend(str(connection.scalar(sa.text(f"SHOW {name}"))) for name in names)
        return []

    with EnvironmentContext(config, script, fn=show):
        script.run_env()
    return values


async def migration_session_settings(*names: str, x_arguments: tuple[str, ...] = ()) -> list[str]:
    """Values of PostgreSQL settings (``SHOW name``) on a migration connection."""
    return await asyncio.to_thread(_migration_session_settings, names, x_arguments)
