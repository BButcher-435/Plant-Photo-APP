"""Alembic helpers for the database tests.

``alembic/env.py`` runs every command through ``asyncio.run``, which cannot be
nested in the running test event loop, so commands are executed in a worker
thread. :func:`migrated_and_declared_catalogs` compares the migrated schema
with the one ``metadata.create_all`` builds.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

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


Catalog = dict[str, set[tuple[Any, ...]]]

# Columns are compared by their position among the table's live columns, not
# by attnum: a dropped column keeps its attnum slot, so a downgrade that drops
# a column and the upgrade that re-adds it leave the same column order with
# different attnums.
_CATALOG_QUERIES = {
    "columns": """
        SELECT tbl.relname,
               row_number() OVER (PARTITION BY att.attrelid ORDER BY att.attnum),
               att.attname,
               format_type(att.atttypid, att.atttypmod), att.attnotnull,
               att.attgenerated, pg_get_expr(def.adbin, def.adrelid)
        FROM pg_attribute AS att
        JOIN pg_class AS tbl ON tbl.oid = att.attrelid
        JOIN pg_namespace AS nsp ON nsp.oid = tbl.relnamespace
        LEFT JOIN pg_attrdef AS def ON def.adrelid = att.attrelid AND def.adnum = att.attnum
        WHERE nsp.nspname = :schema AND tbl.relname = ANY (:tables)
          AND att.attnum > 0 AND NOT att.attisdropped
    """,
    "constraints": """
        SELECT tbl.relname, con.conname, pg_get_constraintdef(con.oid)
        FROM pg_constraint AS con
        JOIN pg_class AS tbl ON tbl.oid = con.conrelid
        JOIN pg_namespace AS nsp ON nsp.oid = tbl.relnamespace
        WHERE nsp.nspname = :schema AND tbl.relname = ANY (:tables)
    """,
    "indexes": """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE schemaname = :schema AND tablename = ANY (:tables)
    """,
}


async def schema_catalog(connection: AsyncConnection, schema: str) -> Catalog:
    """Columns, constraints and indexes of the application tables in ``schema``,
    with schema qualifiers stripped so that two schemas can be compared."""
    params = {"schema": schema, "tables": sorted(table.name for table in metadata.sorted_tables)}
    snapshot: Catalog = {}
    for kind, query in _CATALOG_QUERIES.items():
        rows = await connection.execute(sa.text(query), params)
        snapshot[kind] = {
            tuple(
                value.replace(f"{schema}.", "").replace("public.", "")
                if isinstance(value, str)
                else value
                for value in row
            )
            for row in rows
        }
    return snapshot


async def migrated_and_declared_catalogs(engine: AsyncEngine) -> tuple[Catalog, Catalog]:
    """``(migrated, declared)``: the catalog of the migrated ``public`` schema and of
    the tables ``metadata.create_all`` builds in a scratch schema (rolled back)."""
    schema = f"ddl_{uuid.uuid4().hex[:12]}"
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
            await connection.execute(sa.text(f'SET LOCAL search_path TO "{schema}", public'))
            await connection.run_sync(metadata.create_all, checkfirst=False)
            migrated = await schema_catalog(connection, "public")
            declared = await schema_catalog(connection, schema)
        finally:
            # DDL is transactional: the scratch schema disappears with the rollback.
            await transaction.rollback()
    return migrated, declared
