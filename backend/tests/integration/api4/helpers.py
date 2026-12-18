"""Helpers of the client API addition tests (contract 16)."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa

from app.core.db import db
from app.modules.auth.models import User

API: Final = "/api/v1"


@dataclass(frozen=True, slots=True)
class Account:
    """A user and the bearer header of its access token."""

    user: User
    headers: dict[str, str]

    @property
    def id(self) -> uuid.UUID:
        return self.user.id


AccountFactory = Callable[..., Awaitable[Account]]


@contextlib.contextmanager
def counted_statements() -> Iterator[list[str]]:
    """The SQL statements the process-wide engine runs inside the block."""
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    engine = db.engine.sync_engine
    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)
