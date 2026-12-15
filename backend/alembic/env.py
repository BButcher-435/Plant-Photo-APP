"""Alembic migration environment (async SQLAlchemy, PostgreSQL + PostGIS + pgvector).

The database URL is the application's own setting (``CIRCUIF_DATABASE__URL``)
and can be overridden for one invocation with ``-x dburl=postgresql+asyncpg://...``.

Migrations run without a statement timeout (index builds on large tables are
legitimately slow) but with a lock timeout of ``DEFAULT_LOCK_TIMEOUT_MS``
(override: ``-x lock_timeout_ms=<ms>``, 0 disables it). DDL needs strong
locks; queued behind a long-running transaction, it would block every later
query on the table for as long as that transaction lives. With the timeout
the migration fails fast instead (the init container exits non-zero and the
services depending on it do not start); rerun it, e.g. ``make migrate``,
once the blocking transaction is gone. Indexes on large, live tables are
built with ``CREATE INDEX CONCURRENTLY`` inside
``op.get_context().autocommit_block()``, which blocks neither reads nor
writes. It does wait for transactions older than itself, and that wait is
subject to the lock timeout too, so such a block may lift it for its own
statement (``SET lock_timeout = 0`` ... ``RESET lock_timeout``). A failed
concurrent build leaves an INVALID index behind: the migration drops it
(``DROP INDEX CONCURRENTLY IF EXISTS``) before building, so a rerun works.

Migrations run on asyncpg through ``AsyncConnection.run_sync`` inside
``asyncio.run``. Programmatic callers that already run an event loop (the
test-suite) must therefore invoke alembic commands from a worker thread, e.g.
``await asyncio.to_thread(command.upgrade, config, "head")``; they can keep
their own logging setup with ``config.attributes["configure_logger"] = False``.
"""

from __future__ import annotations

import asyncio
import logging
from logging.config import fileConfig
from typing import Any, Literal

from alembic import context
from alembic.autogenerate.api import AutogenContext
from alembic.operations.ops import MigrationScript
from alembic.runtime.migration import MigrationContext
from geoalchemy2 import alembic_helpers
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.engine import Connection

from app.core.config import get_settings
from app.core.db import create_engine
from app.model_registry import metadata as target_metadata

config = context.config
logger = logging.getLogger("alembic.env")

DEFAULT_LOCK_TIMEOUT_MS = 5_000

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def database_url() -> str:
    return context.get_x_argument(as_dictionary=True).get("dburl", get_settings().database.url)


def lock_timeout_ms() -> int:
    raw = context.get_x_argument(as_dictionary=True).get(
        "lock_timeout_ms", str(DEFAULT_LOCK_TIMEOUT_MS)
    )
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        msg = f"-x lock_timeout_ms must be a non-negative integer (milliseconds), got {raw!r}"
        raise ValueError(msg)
    return value


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    """Keep autogenerate to the tables declared by the application models.

    Extensions install their own tables into the same schema (PostGIS:
    ``spatial_ref_sys``), so a table that exists only in the database is
    ignored instead of being proposed for dropping. Consequently, dropping a
    model's table has to be written into a migration by hand.
    """
    return not (type_ == "table" and reflected and compare_to is None)


def render_item(type_: str, obj: Any, autogen_context: AutogenContext) -> str | Literal[False]:
    """Render PostGIS and pgvector column types together with their imports."""
    if type_ == "type" and isinstance(obj, VECTOR):
        autogen_context.imports.add("from pgvector.sqlalchemy import Vector")
        return f"Vector({obj.dim})" if obj.dim is not None else "Vector()"
    # geoalchemy2 ships this helper without annotations.
    rendered: str | Literal[False] = alembic_helpers.render_item(  # type: ignore[no-untyped-call]
        type_, obj, autogen_context
    )
    return rendered


def process_revision_directives(
    migration_context: MigrationContext,
    revision: Any,
    directives: list[MigrationScript],
) -> None:
    """Do not write a revision file when ``revision --autogenerate`` found no change."""
    if not getattr(config.cmd_opts, "autogenerate", False):
        return
    script = directives[0]
    if script.upgrade_ops is not None and script.upgrade_ops.is_empty():
        directives[:] = []
        logger.info("No schema changes detected; no revision file generated.")


CONFIGURE_OPTIONS: dict[str, Any] = {
    "target_metadata": target_metadata,
    "include_object": include_object,
    "render_item": render_item,
    "process_revision_directives": process_revision_directives,
    "compare_type": True,
    "compare_server_default": True,
    # A failing revision rolls back alone; the revisions before it stay applied.
    "transaction_per_migration": True,
}


def run_migrations_offline() -> None:
    """Render the migrations as SQL (``alembic upgrade --sql``) without a connection."""
    context.configure(
        url=database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **CONFIGURE_OPTIONS,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, **CONFIGURE_OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    # See the module docstring for both timeouts.
    database_settings = get_settings().database.model_copy(
        update={
            "url": database_url(),
            "statement_timeout_ms": 0,
            "lock_timeout_ms": lock_timeout_ms(),
        }
    )
    engine = create_engine(database_settings, application_name="circuif-alembic", null_pool=True)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
