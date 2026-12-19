"""Phase 3 projections: heatmap ledger, journal visibility, leaderboard order, badges.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-17 09:00:00.000000+00:00

* ``heatmap_contributions`` (map module): one row per observation that feeds
  the heatmap, with its cell at resolutions 4, 5 and 6 (finer columns NULL
  when the stored cell is coarser), so ``heatmap_cells`` counts are exact and
  recomputable.
* ``journal_entries.visibility``: the observation's content visibility when
  it was verified (other users' journal views filter on it), with
  ``ix_journal_entries_user_visibility_observed_at``. Existing entries are
  backfilled from their observation before the column becomes NOT NULL.
* ``contest_participants.last_scored_at`` and the leaderboard index
  ``ix_contest_participants_leaderboard`` (score DESC, then whoever reached
  it first), replacing ``ix_contest_participants_contest_id_score``.
* ``ix_observations_user_verified``: a user's verified, non-deleted
  observations by species (badges, contest backfills).
* ``user_badges.revoked_at`` / ``revoked_by_id``: moderator revocation keeps
  the award row, so its unique constraint keeps blocking a re-award.
* The default badge catalogue: a frozen copy of
  ``app.modules.badges.catalogue.DEFAULT_BADGES`` (a unit test keeps them
  equal), inserted with ``ON CONFLICT (code) DO NOTHING``. The downgrade
  deletes the awards of those codes, then the badges.

Locking: ``observations`` is a large, live table, so its index is built with
``CREATE INDEX CONCURRENTLY`` outside the migration transaction (see 0003),
first: if the transactional part fails afterwards, a rerun drops and rebuilds
the index and repeats the rest. The other tables are Phase 3 projections that
no Phase 2 code writes (empty or small), and the new columns are nullable
without defaults (catalog-only changes); the foreign keys of the new table
and of ``user_badges.revoked_by_id`` validate only rows that cannot reference
anything yet. ``env.py``'s lock timeout applies to everything but the
concurrent build.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OBSERVATIONS_INDEX = "ix_observations_user_verified"
OLD_LEADERBOARD_INDEX = "ix_contest_participants_contest_id_score"
LEADERBOARD_INDEX = "ix_contest_participants_leaderboard"
JOURNAL_INDEX = "ix_journal_entries_user_visibility_observed_at"

# Frozen copy of app.modules.badges.catalogue.DEFAULT_BADGES (as_row(), id as text).
DEFAULT_BADGE_ROWS: tuple[dict[str, Any], ...] = (
    {
        "id": "01a27e57-ee30-7e3e-b49a-f680dbcbaa9f",
        "code": "first_discovery",
        "name_tr": "İlk Keşif",
        "name_en": "First Discovery",
        "description_tr": "İlk doğrulanmış türünü keşfettin.",
        "description_en": "You discovered your first verified species.",
        "icon_key": None,
        "tier": "bronze",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 1},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 10,
    },
    {
        "id": "01a27e57-ee30-7f78-8c88-c8474dd06554",
        "code": "curious_explorer",
        "name_tr": "Meraklı Kâşif",
        "name_en": "Curious Explorer",
        "description_tr": "10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species.",
        "icon_key": None,
        "tier": "silver",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 20,
    },
    {
        "id": "01a27e57-ee30-7fc3-a401-e6d4b8873a97",
        "code": "naturalist",
        "name_tr": "Doğa Bilgini",
        "name_en": "Naturalist",
        "description_tr": "50 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 50 different verified species.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 50},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 30,
    },
    {
        "id": "01a27e57-ee30-7fee-b5e7-5cc8b2487f6e",
        "code": "endemic_hunter",
        "name_tr": "Endemik Avcısı",
        "name_en": "Endemic Hunter",
        "description_tr": "İlk endemik türünü keşfettin.",
        "description_en": "You discovered your first endemic species.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "endemic_species_count",
        "rule_params": {"threshold": 1},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 40,
    },
    {
        "id": "01a27e57-ee31-7012-b6e1-d7b9bcaa764f",
        "code": "endemic_guardian",
        "name_tr": "Endemik Koruyucusu",
        "name_en": "Endemic Guardian",
        "description_tr": "10 farklı endemik tür keşfettin.",
        "description_en": "You discovered 10 different endemic species.",
        "icon_key": None,
        "tier": "platinum",
        "rule_type": "endemic_species_count",
        "rule_params": {"threshold": 10},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 50,
    },
    {
        "id": "01a27e57-ee31-703b-8b01-e6e9bb271d39",
        "code": "expert_plant",
        "name_tr": "Bitki Uzmanı",
        "name_en": "Plant Expert",
        "description_tr": "Bitki kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Plant category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "plant"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 60,
    },
    {
        "id": "01a27e57-ee31-705d-b8c6-a6a32dcf0f64",
        "code": "expert_flower",
        "name_tr": "Çiçek Uzmanı",
        "name_en": "Flower Expert",
        "description_tr": "Çiçek kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Flower category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "flower"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 61,
    },
    {
        "id": "01a27e57-ee31-707b-aeff-faf8db7fdc8d",
        "code": "expert_tree",
        "name_tr": "Ağaç Uzmanı",
        "name_en": "Tree Expert",
        "description_tr": "Ağaç kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Tree category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "tree"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 62,
    },
    {
        "id": "01a27e57-ee31-709a-b32a-876a0d6e7eab",
        "code": "expert_animal",
        "name_tr": "Hayvan Uzmanı",
        "name_en": "Animal Expert",
        "description_tr": "Hayvan kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Animal category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "animal"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 63,
    },
    {
        "id": "01a27e57-ee31-70b9-a966-968f91cff99a",
        "code": "expert_insect",
        "name_tr": "Böcek Uzmanı",
        "name_en": "Insect Expert",
        "description_tr": "Böcek kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Insect category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "insect"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 64,
    },
    {
        "id": "01a27e57-ee31-70d5-a31e-5b5ab9adc547",
        "code": "expert_rock",
        "name_tr": "Taş ve Kayaç Uzmanı",
        "name_en": "Stone and Rock Expert",
        "description_tr": "Taş ve Kayaç kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": (
            "You discovered 10 different verified species in the Stone and Rock category."
        ),
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "rock"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 65,
    },
    {
        "id": "01a27e57-ee31-70f3-99c7-7a8b5e38adcc",
        "code": "expert_mountain",
        "name_tr": "Dağ Uzmanı",
        "name_en": "Mountain Expert",
        "description_tr": "Dağ kategorisinde 10 farklı doğrulanmış tür keşfettin.",
        "description_en": "You discovered 10 different verified species in the Mountain category.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "unique_species_count",
        "rule_params": {"threshold": 10, "category_code": "mountain"},
        "is_repeatable": False,
        "is_active": True,
        "sort_order": 66,
    },
    {
        "id": "01a27e57-ee31-7115-b28c-8b18444b62df",
        "code": "contest_champion",
        "name_tr": "Yarışma Şampiyonu",
        "name_en": "Contest Champion",
        "description_tr": "Bir yarışmayı birinci sırada tamamladın.",
        "description_en": "You finished a contest in first place.",
        "icon_key": None,
        "tier": "special",
        "rule_type": "contest_winner",
        "rule_params": {"max_rank": 1},
        "is_repeatable": True,
        "is_active": True,
        "sort_order": 100,
    },
    {
        "id": "01a27e57-ee31-7133-9423-da5193f56c88",
        "code": "contest_podium",
        "name_tr": "Yarışma Kürsüsü",
        "name_en": "Contest Podium",
        "description_tr": "Bir yarışmayı ilk üç arasında tamamladın.",
        "description_en": "You finished a contest in the top three.",
        "icon_key": None,
        "tier": "gold",
        "rule_type": "contest_winner",
        "rule_params": {"max_rank": 3},
        "is_repeatable": True,
        "is_active": True,
        "sort_order": 110,
    },
)
DEFAULT_BADGE_CODES = tuple(row["code"] for row in DEFAULT_BADGE_ROWS)

_badges = sa.table(
    "badges",
    sa.column("id", sa.UUID()),
    sa.column("code", sa.String()),
    sa.column("name_tr", sa.String()),
    sa.column("name_en", sa.String()),
    sa.column("description_tr", sa.Text()),
    sa.column("description_en", sa.Text()),
    sa.column("icon_key", sa.String()),
    sa.column("tier", sa.String()),
    sa.column("rule_type", sa.String()),
    sa.column("rule_params", postgresql.JSONB()),
    sa.column("is_repeatable", sa.Boolean()),
    sa.column("is_active", sa.Boolean()),
    sa.column("sort_order", sa.SmallInteger()),
)


@contextmanager
def _concurrent_ddl() -> Iterator[None]:
    """Run outside the migration transaction, without the lock timeout."""
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = 0")
        try:
            yield
        finally:
            op.execute("RESET lock_timeout")


def _h3_check(column: str, resolution: int) -> str:
    return f"(({column} >> 52) & 15) = {resolution} AND (({column} >> 59) & 15) = 1"


def upgrade() -> None:
    with _concurrent_ddl():
        op.drop_index(
            OBSERVATIONS_INDEX,
            table_name="observations",
            if_exists=True,
            postgresql_concurrently=True,
        )
        op.create_index(
            OBSERVATIONS_INDEX,
            "observations",
            ["user_id", "species_id"],
            unique=False,
            postgresql_where=sa.text("status = 'verified' AND deleted_at IS NULL"),
            postgresql_concurrently=True,
        )

    # map: the heatmap contribution ledger
    op.create_table(
        "heatmap_contributions",
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("species_id", sa.UUID(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("month", sa.SmallInteger(), nullable=False),
        sa.Column("cell_r4", sa.BigInteger(), nullable=False),
        sa.Column("cell_r5", sa.BigInteger(), nullable=True),
        sa.Column("cell_r6", sa.BigInteger(), nullable=True),
        sa.Column("is_sensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _h3_check("cell_r4", 4), name=op.f("ck_heatmap_contributions_cell_r4_resolution")
        ),
        sa.CheckConstraint(
            _h3_check("cell_r5", 5), name=op.f("ck_heatmap_contributions_cell_r5_resolution")
        ),
        sa.CheckConstraint(
            _h3_check("cell_r6", 6), name=op.f("ck_heatmap_contributions_cell_r6_resolution")
        ),
        sa.CheckConstraint(
            "cell_r6 IS NULL OR cell_r5 IS NOT NULL",
            name=op.f("ck_heatmap_contributions_cells_nested"),
        ),
        sa.CheckConstraint(
            "month BETWEEN 1 AND 12", name=op.f("ck_heatmap_contributions_month_range")
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_heatmap_contributions_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_heatmap_contributions_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_heatmap_contributions_species_id_species_encyclopedia"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("observation_id", name=op.f("pk_heatmap_contributions")),
    )
    op.create_index(
        op.f("ix_heatmap_contributions_category_code"),
        "heatmap_contributions",
        ["category_code"],
        unique=False,
    )
    for resolution in (4, 5, 6):
        op.create_index(
            f"ix_heatmap_contributions_species_id_month_cell_r{resolution}",
            "heatmap_contributions",
            ["species_id", "month", f"cell_r{resolution}"],
            unique=False,
        )

    # agenda: the content visibility of each journal entry
    op.add_column("journal_entries", sa.Column("visibility", sa.String(length=32), nullable=True))
    op.execute(
        "UPDATE journal_entries AS entry SET visibility = observation.visibility "
        "FROM observations AS observation WHERE observation.id = entry.observation_id"
    )
    op.alter_column("journal_entries", "visibility", nullable=False)
    op.create_check_constraint(
        op.f("ck_journal_entries_visibility"),
        "journal_entries",
        "visibility IN ('public', 'followers', 'private')",
    )
    op.create_index(
        JOURNAL_INDEX,
        "journal_entries",
        ["user_id", "visibility", sa.text("observed_at DESC"), sa.text("id DESC")],
        unique=False,
    )

    # contests: the leaderboard tie-break
    op.add_column(
        "contest_participants",
        sa.Column("last_scored_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_index(OLD_LEADERBOARD_INDEX, table_name="contest_participants")
    op.create_index(
        LEADERBOARD_INDEX,
        "contest_participants",
        ["contest_id", sa.text("score DESC"), sa.text("last_scored_at NULLS LAST"), "user_id"],
        unique=False,
    )

    # badges: moderator revocation and the default catalogue
    op.add_column("user_badges", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("user_badges", sa.Column("revoked_by_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_user_badges_revoked_by_id_users"),
        "user_badges",
        "users",
        ["revoked_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_user_badges_revoked_by_id"), "user_badges", ["revoked_by_id"], unique=False
    )
    op.create_check_constraint(
        op.f("ck_user_badges_revoker_has_revocation"),
        "user_badges",
        "revoked_by_id IS NULL OR revoked_at IS NOT NULL",
    )
    # JSON text cast to jsonb, so that offline mode (``alembic upgrade --sql``) renders it too.
    rows = [
        {
            **row,
            "rule_params": sa.cast(sa.literal(json.dumps(row["rule_params"])), postgresql.JSONB),
        }
        for row in DEFAULT_BADGE_ROWS
    ]
    op.execute(
        postgresql.insert(_badges).values(rows).on_conflict_do_nothing(index_elements=["code"])
    )


def downgrade() -> None:
    with _concurrent_ddl():
        op.drop_index(
            OBSERVATIONS_INDEX,
            table_name="observations",
            if_exists=True,
            postgresql_concurrently=True,
        )

    codes = sa.bindparam(
        "codes", value=list(DEFAULT_BADGE_CODES), type_=postgresql.ARRAY(sa.String())
    )
    op.execute(
        sa.text(
            "DELETE FROM user_badges WHERE badge_id IN "
            "(SELECT id FROM badges WHERE code = ANY (:codes))"
        ).bindparams(codes)
    )
    op.execute(sa.text("DELETE FROM badges WHERE code = ANY (:codes)").bindparams(codes))
    op.drop_constraint(op.f("ck_user_badges_revoker_has_revocation"), "user_badges", type_="check")
    op.drop_index(op.f("ix_user_badges_revoked_by_id"), table_name="user_badges")
    op.drop_constraint(
        op.f("fk_user_badges_revoked_by_id_users"), "user_badges", type_="foreignkey"
    )
    op.drop_column("user_badges", "revoked_by_id")
    op.drop_column("user_badges", "revoked_at")

    op.drop_index(LEADERBOARD_INDEX, table_name="contest_participants")
    op.create_index(
        OLD_LEADERBOARD_INDEX, "contest_participants", ["contest_id", "score"], unique=False
    )
    op.drop_column("contest_participants", "last_scored_at")

    op.drop_index(JOURNAL_INDEX, table_name="journal_entries")
    op.drop_constraint(op.f("ck_journal_entries_visibility"), "journal_entries", type_="check")
    op.drop_column("journal_entries", "visibility")

    op.drop_table("heatmap_contributions")
