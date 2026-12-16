"""Index observations by their last change.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16 18:00:00.000000+00:00

The verification reconcile task (``circuif.verification.reconcile``, every
five minutes) pages observations in change order: the recent pass of the
photo visibility repair reads ``(updated_at, id)`` keyset pages newest first,
and the stuck observation lease reads the oldest unchanged ones. Without an
index on ``updated_at`` every page was a sequential scan and a sort of the
whole table. ``ix_observations_updated_at_id`` on ``(updated_at, id)``
serves both orders and the keyset condition.

Locking: ``observations`` is a large, live table, so the index is built with
``CREATE INDEX CONCURRENTLY`` (outside a transaction, through
``autocommit_block``), which blocks neither reads nor writes. A concurrent
build waits for every older transaction; that wait must not fail on
``env.py``'s lock timeout, so the block lifts the timeout for its own
statements only (the lock it holds, SHARE UPDATE EXCLUSIVE, does not conflict
with application reads and writes). A failed concurrent build leaves an
INVALID index behind, so the upgrade first drops any index of that name; a
rerun therefore works.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "observations"
INDEX = "ix_observations_updated_at_id"


@contextmanager
def _concurrent_ddl() -> Iterator[None]:
    """Run outside the migration transaction, without the lock timeout."""
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = 0")
        try:
            yield
        finally:
            op.execute("RESET lock_timeout")


def upgrade() -> None:
    with _concurrent_ddl():
        op.drop_index(INDEX, table_name=TABLE, if_exists=True, postgresql_concurrently=True)
        op.create_index(INDEX, TABLE, ["updated_at", "id"], postgresql_concurrently=True)


def downgrade() -> None:
    with _concurrent_ddl():
        op.drop_index(INDEX, table_name=TABLE, if_exists=True, postgresql_concurrently=True)
