"""Database configuration and session management.

PostgreSQL 16 + PostGIS (+ pgvector) accessed through SQLAlchemy 2 async and
asyncpg. This module owns:

* ``Base`` - the declarative base every module model inherits from, with a
  deterministic constraint naming convention (stable Alembic diffs).
* ``Database`` - lazily initialised engine / session factory, one per process.
* ``get_db_session`` - FastAPI dependency yielding a unit-of-work session;
  ``get_read_db_session`` - the same for read-only use cases, in autocommit
  mode (no BEGIN/ROLLBACK round trips around a request's reads), whose pooled
  connection a read path gives back before waiting for something other than
  its own statements (``release_read_connection``).
* ``violated_constraint`` - the constraint an ``IntegrityError`` reports, for
  race-safe uniqueness checks (catch the violation, map it by name).

Transaction policy: a session never auto-commits. Services call
``await session.commit()`` explicitly at the end of a use case; any exception
escaping the session scope rolls the transaction back.

Server-generated values: every mapper uses ``eager_defaults=True``, so values
computed by the database (``updated_at`` on UPDATE, generated columns such as
``species_encyclopedia.is_location_sensitive``, server defaults on INSERT)
are fetched with ``RETURNING`` during the flush. Without it the ORM expires
them after an UPDATE, and reading one afterwards would need implicit I/O,
which ``AsyncSession`` forbids (``MissingGreenlet``).

Mutable column values (JSONB, ARRAY) are treated as immutable: change one by
assigning a new value, e.g. ``media.variants = {**media.variants, "thumb_256":
key}`` or ``species.active_months = [*species.active_months, 5]``. JSONB
columns declared as ``dict[str, Any]`` are additionally wrapped in
``MutableDict``, which records in-place changes of *top-level* keys
(``media.variants["thumb_256"] = key``) as a safety net. Changes nested
deeper (``prefs["post_liked"]["push"] = True``) and in-place changes of
ARRAY values are NOT detected and would be silently lost on commit: build a
new value and assign it, or call
``sqlalchemy.orm.attributes.flag_modified(obj, "column")`` after the edit.

Error privacy (FOG-6, KVKK): bound parameters can contain raw GPS points,
EXIF data or personal data, and PostgreSQL error details echo whole rows
(``DETAIL:  Failing row contains (...)``) or key values. The engine therefore
never renders parameters into exception messages (``hide_parameters``) and
strips the server's DETAIL/HINT from driver errors before they propagate, so
neither reaches logs, Celery results or stored error columns. The constraint,
table and column names stay available on the driver error for diagnostics.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Final

import asyncpg
import orjson
from sqlalchemy import DateTime, MetaData, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine.interfaces import ExceptionContext
from sqlalchemy.exc import EmulatedDBAPIException, IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncAttrs,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool, Pool

from app.core.config import DatabaseSettings
from app.core.fair_pool import FairAsyncAdaptedQueuePool
from app.core.logging import redact_sensitive_text

# Deterministic names for every constraint/index (PostgreSQL limit: 63 bytes).
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

POSTGRES_IDENTIFIER_MAX_LENGTH = 63

# One shared type instance: ``MutableDict.as_mutable`` associates change
# tracking with columns whose type *is* this object, and the annotation map
# hands the same instance to every ``Mapped[dict[str, Any]]`` column.
JSONB_DICT = MutableDict.as_mutable(JSONB())

# Fields of a PostgreSQL error that echo data: DETAIL carries failing rows and
# key values, HINT can quote the rejected input (e.g. PostGIS parse errors
# repeat the geometry text).
_DATA_BEARING_ERROR_FIELDS = ("detail", "hint")


class Base(AsyncAttrs, DeclarativeBase):
    """Declarative base for all ORM models.

    A model that declares its own ``__mapper_args__`` must merge these in
    (``{**Base.__mapper_args__, ...}``), because a class attribute replaces
    the inherited dict instead of extending it.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map = {
        datetime: DateTime(timezone=True),
        uuid.UUID: PG_UUID(as_uuid=True),
        dict[str, Any]: JSONB_DICT,
    }

    __mapper_args__: Any = {"eager_defaults": True}


def _json_dumps(value: Any) -> str:
    return orjson.dumps(value, option=orjson.OPT_NON_STR_KEYS).decode()


def _exception_chain(root: BaseException) -> Iterator[BaseException]:
    """Every exception reachable from ``root`` through causes, contexts and
    SQLAlchemy's ``orig`` links, each exactly once."""
    seen: set[int] = set()
    pending: list[BaseException] = [root]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        linked = (current.__cause__, current.__context__, getattr(current, "orig", None))
        pending.extend(item for item in linked if isinstance(item, BaseException))


def _strip_driver_error_details(context: ExceptionContext) -> None:
    """``handle_error`` hook: drop data-bearing text from database errors.

    asyncpg's ``PostgresError.__str__`` appends DETAIL and HINT, and
    tracebacks render the whole exception chain, so ``hide_parameters`` alone
    would still let ``Failing row contains (...)`` (raw point included) reach
    the logs. SQLAlchemy's emulated DBAPI error keeps its own copy of DETAIL.
    Messages that quote a value themselves (asyncpg's client-side "invalid
    input for query argument $n: <value>") are redacted in place, including
    the already formatted message of the SQLAlchemy exception about to be
    raised.
    """
    roots = (context.sqlalchemy_exception, context.original_exception)
    for root in (root for root in roots if root is not None):
        for error in _exception_chain(root):
            if isinstance(error, asyncpg.PostgresError | EmulatedDBAPIException):
                for field in _DATA_BEARING_ERROR_FIELDS:
                    if getattr(error, field, None) is not None:
                        setattr(error, field, None)
            if error.args and isinstance(error.args[0], str):
                redacted = redact_sensitive_text(error.args[0])
                if redacted != error.args[0]:
                    error.args = (redacted, *error.args[1:])


def violated_constraint(error: IntegrityError) -> str | None:
    """Name of the constraint an integrity error reports (``None`` if unknown).

    The name lives on the driver's error (asyncpg's ``constraint_name``),
    which SQLAlchemy's adapter error carries as ``orig`` and, depending on
    the driver and its version, as the ``__cause__`` or the ``__context__``
    of the error it raises. The chain from ``orig`` is searched breadth
    first, causes before contexts, each exception once (a cyclic chain
    terminates), so the nearest error that names a constraint wins. The name
    is a schema identifier, never data.
    """
    start: BaseException = error.orig if isinstance(error.orig, BaseException) else error
    pending: deque[BaseException] = deque([start])
    seen: set[int] = set()
    while pending:
        current = pending.popleft()
        if id(current) in seen:
            continue
        seen.add(id(current))
        name = getattr(current, "constraint_name", None)
        if isinstance(name, str) and name:
            return name
        pending.extend(
            link for link in (current.__cause__, current.__context__) if link is not None
        )
    return None


def _ping_outside_a_transaction(dbapi_connection: Any) -> bool:
    """The pool pre-ping of every engine: one round trip per checkout.

    SQLAlchemy's asyncpg adapter wraps its ping in BEGIN and ROLLBACK (for
    pgbouncer's transaction mode, which this deployment does not use): three
    round trips on EVERY pool checkout, i.e. on every API request that reads
    the database. A pooled connection between transactions answers a bare
    ``;`` just as well: the adapter's autocommit switch makes its ping skip the
    transaction, and is restored right after. A failure is handled exactly
    like SQLAlchemy's own pre-ping (a disconnect invalidates the connection
    and the checkout retries with a new one).
    """
    autocommit = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        dbapi_connection.ping()
    finally:
        dbapi_connection.autocommit = autocommit
    return True


def create_engine(
    settings: DatabaseSettings,
    *,
    application_name: str = "circuif",
    null_pool: bool = False,
) -> AsyncEngine:
    """Create an async engine.

    ``null_pool=True`` is meant for Celery workers that run each task in a fresh
    event loop (asyncpg connections are bound to the loop that created them).
    """
    connect_args: dict[str, Any] = {
        "server_settings": {
            "application_name": application_name,
            "timezone": "UTC",
            "statement_timeout": str(settings.statement_timeout_ms),
            # Session-level, so it also applies to statements outside an
            # explicit transaction and survives transaction_per_migration.
            "lock_timeout": str(settings.lock_timeout_ms),
        }
    }
    kwargs: dict[str, Any] = {
        "echo": settings.echo,
        # Unconditional: parameters are rendered neither into exception
        # messages nor into echo output (see the module docstring).
        "hide_parameters": True,
        "pool_pre_ping": True,
        "json_serializer": _json_dumps,
        "json_deserializer": orjson.loads,
        "connect_args": connect_args,
    }
    if null_pool:
        kwargs["poolclass"] = NullPool
    else:
        kwargs.update(
            # Waiters for a connection are served in arrival order (app.core.fair_pool).
            poolclass=FairAsyncAdaptedQueuePool,
            pool_size=settings.pool_size,
            max_overflow=settings.max_overflow,
            pool_timeout=settings.pool_timeout_seconds,
            pool_recycle=settings.pool_recycle_seconds,
        )
    engine = create_async_engine(settings.url, **kwargs)
    event.listen(engine.sync_engine, "handle_error", _strip_driver_error_details)
    # The dialect object belongs to this engine only (see _ping_outside_a_transaction).
    setattr(engine.sync_engine.dialect, "do_ping", _ping_outside_a_transaction)  # noqa: B010
    return engine


# ``Session.info`` key marking the sessions of ``Database.read_sessionmaker`` (autocommit).
READ_SESSION_INFO_KEY: Final = "circuif_autocommit_reads"


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def release_read_connection(session: AsyncSession) -> None:
    """Give the pooled connection of a read session back to the pool.

    A session keeps the connection it checked out for its first statement
    until it ends, also in autocommit mode, where nothing ties its statements
    together. A read path calls this before it waits for something other than
    its own statements (a per-process rebuild lock, another request's rebuild
    of a shared cache): otherwise every waiter pins a connection it does not
    use, and after a cold start the waiters hold the whole pool while the
    requests behind them time out on the pool (503 ``service_unavailable``).
    The next statement checks a connection out again (one pre-ping round
    trip). Objects already loaded stay usable (``expire_on_commit=False``),
    and so do the results already returned (asyncpg buffers their rows).

    A no-op for any other session (a unit of work, a test's transactional
    session): only autocommit reads have nothing to commit or lose.
    """
    if session.info.get(READ_SESSION_INFO_KEY) and session.in_transaction():
        await session.commit()


class DatabaseNotInitializedError(RuntimeError):
    """Raised when the database is used before ``Database.init`` was called."""


class Database:
    """Per-process holder of the engine and the session factory."""

    def __init__(self) -> None:
        self._engine: AsyncEngine | None = None
        self._sessionmaker: async_sessionmaker[AsyncSession] | None = None
        self._read_sessionmaker: async_sessionmaker[AsyncSession] | None = None
        # Engines inherited across fork(), and the pools they had (which
        # dispose(close=False) replaces), kept referenced so that no finalizer
        # ever touches connections the parent still uses.
        self._abandoned: list[AsyncEngine] = []
        self._abandoned_pools: list[Pool] = []

    @property
    def is_initialized(self) -> bool:
        return self._engine is not None

    def reset_after_fork(self) -> None:
        """Forget the engine without closing its connections (forked child).

        The pooled connections' sockets are shared with the parent process;
        closing them here would terminate the parent's sessions. The pool is
        replaced without touching them (``dispose(close=False)``) and the
        engine is kept referenced, then :meth:`init` creates a fresh one.

        The replaced pool is kept referenced as well: ``dispose`` drops the
        engine's only reference to it, and if the child's garbage collector
        then finalised its asyncpg connections, their ``terminate()`` would
        unregister the sockets from the epoll instance the child shares with
        the parent, which would then wait forever for its next reply.
        """
        if self._engine is not None:
            self._abandoned_pools.append(self._engine.sync_engine.pool)
            self._engine.sync_engine.dispose(close=False)
            self._abandoned.append(self._engine)
        self._engine = None
        self._sessionmaker = None
        self._read_sessionmaker = None

    def init(
        self,
        settings: DatabaseSettings,
        *,
        application_name: str = "circuif",
        null_pool: bool = False,
    ) -> None:
        if self._engine is not None:
            return
        self._engine = create_engine(
            settings, application_name=application_name, null_pool=null_pool
        )
        self._sessionmaker = create_sessionmaker(self._engine)
        # Same pool; a connection is switched to autocommit for the checkout only
        # (the asyncpg adapter does that in Python, without a round trip).
        self._read_sessionmaker = async_sessionmaker(
            self._engine.execution_options(isolation_level="AUTOCOMMIT"),
            expire_on_commit=False,
            autoflush=False,
            info={READ_SESSION_INFO_KEY: True},
        )

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            msg = "Database.init() has not been called"
            raise DatabaseNotInitializedError(msg)
        return self._engine

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        if self._sessionmaker is None:
            msg = "Database.init() has not been called"
            raise DatabaseNotInitializedError(msg)
        return self._sessionmaker

    @property
    def read_sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        if self._read_sessionmaker is None:
            msg = "Database.init() has not been called"
            raise DatabaseNotInitializedError(msg)
        return self._read_sessionmaker

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
        self._engine = None
        self._sessionmaker = None
        self._read_sessionmaker = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session; roll back if the block raises. Never auto-commits."""
        async with self.sessionmaker() as session:
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise

    @asynccontextmanager
    async def read_session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session for READ-ONLY use cases.

        Its statements run in autocommit mode: each is its own transaction,
        which under PostgreSQL's READ COMMITTED reads exactly what it would
        read inside one (every statement takes a fresh snapshot either way),
        without the BEGIN and ROLLBACK round trips. Never write through it:
        each write would commit on its own.
        """
        async with self.read_sessionmaker() as session:
            yield session

    async def ping(self) -> dict[str, str]:
        """Round-trip to the database and report PostGIS availability."""
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            postgis = await conn.scalar(text("SELECT postgis_lib_version()"))
        return {"postgis": str(postgis)}


db = Database()


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session (unit of work) per request."""
    async with db.session() as session:
        yield session


async def get_read_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency of read-only routes: a :meth:`Database.read_session`."""
    async with db.read_session() as session:
        yield session
