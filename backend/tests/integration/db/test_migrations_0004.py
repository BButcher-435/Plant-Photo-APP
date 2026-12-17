"""Revision 0004 (Phase 3 projections) against the live database.

The round trips re-add the columns 0004 drops on downgrade, which moves their
attribute numbers; the DDL comparison (``migrated_and_declared_catalogs``)
compares column order, not attribute numbers, so it holds after any of them,
in any test order.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.badges.catalogue import DEFAULT_BADGE_CODES, DEFAULT_BADGES
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import create_user
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.conftest import truncate_application_tables
from tests.integration.db.helpers import (
    alembic_config,
    migrated_and_declared_catalogs,
    run_alembic,
)

pytestmark = pytest.mark.integration

OBSERVATIONS_INDEX = (
    "CREATE INDEX ix_observations_user_verified ON public.observations USING btree "
    "(user_id, species_id) WHERE (((status)::text = 'verified'::text) AND (deleted_at IS NULL))"
)
JOURNAL_INDEX = (
    "CREATE INDEX ix_journal_entries_user_visibility_observed_at ON public.journal_entries "
    "USING btree (user_id, visibility, observed_at DESC, id DESC)"
)
LEADERBOARD_INDEX = (
    "CREATE INDEX ix_contest_participants_leaderboard ON public.contest_participants "
    "USING btree (contest_id, score DESC, last_scored_at, user_id)"
)
OLD_LEADERBOARD_INDEX = (
    "CREATE INDEX ix_contest_participants_contest_id_score ON public.contest_participants "
    "USING btree (contest_id, score)"
)
CONTRIBUTION_COLUMNS = [
    ("observation_id", "uuid", True),
    ("species_id", "uuid", True),
    ("category_code", "character varying(32)", True),
    ("month", "smallint", True),
    ("cell_r4", "bigint", True),
    ("cell_r5", "bigint", False),
    ("cell_r6", "bigint", False),
    ("is_sensitive", "boolean", True),
    ("observed_at", "timestamp with time zone", True),
    ("created_at", "timestamp with time zone", True),
]


def _h3_check(column: str, resolution: int) -> str:
    """``pg_get_constraintdef`` of an H3 cell resolution CHECK."""
    return (
        f"CHECK ((((({column} >> 52) & (15)::bigint) = {resolution}) "
        f"AND ((({column} >> 59) & (15)::bigint) = 1)))"
    )


CONTRIBUTION_CONSTRAINTS = {
    "pk_heatmap_contributions": "PRIMARY KEY (observation_id)",
    "fk_heatmap_contributions_observation_id_observations": (
        "FOREIGN KEY (observation_id) REFERENCES observations(id) ON DELETE CASCADE"
    ),
    "fk_heatmap_contributions_species_id_species_encyclopedia": (
        "FOREIGN KEY (species_id) REFERENCES species_encyclopedia(id) ON DELETE CASCADE"
    ),
    "fk_heatmap_contributions_category_code_taxon_categories": (
        "FOREIGN KEY (category_code) REFERENCES taxon_categories(code) "
        "ON UPDATE CASCADE ON DELETE RESTRICT"
    ),
    "ck_heatmap_contributions_month_range": "CHECK (((month >= 1) AND (month <= 12)))",
    "ck_heatmap_contributions_cell_r4_resolution": _h3_check("cell_r4", 4),
    "ck_heatmap_contributions_cell_r5_resolution": _h3_check("cell_r5", 5),
    "ck_heatmap_contributions_cell_r6_resolution": _h3_check("cell_r6", 6),
    "ck_heatmap_contributions_cells_nested": (
        "CHECK (((cell_r6 IS NULL) OR (cell_r5 IS NOT NULL)))"
    ),
}
CONTRIBUTION_INDEXES = {
    "pk_heatmap_contributions",
    "ix_heatmap_contributions_category_code",
    "ix_heatmap_contributions_species_id_month_cell_r4",
    "ix_heatmap_contributions_species_id_month_cell_r5",
    "ix_heatmap_contributions_species_id_month_cell_r6",
}
USER_BADGE_CONSTRAINTS = {
    "fk_user_badges_revoked_by_id_users": (
        "FOREIGN KEY (revoked_by_id) REFERENCES users(id) ON DELETE SET NULL"
    ),
    "ck_user_badges_revoker_has_revocation": (
        "CHECK (((revoked_by_id IS NULL) OR (revoked_at IS NOT NULL)))"
    ),
}


async def _version(connection: AsyncConnection) -> str | None:
    version: str | None = await connection.scalar(
        sa.text("SELECT version_num FROM alembic_version")
    )
    return version


async def _column(connection: AsyncConnection, table: str, column: str) -> tuple[str, bool] | None:
    row = (
        await connection.execute(
            sa.text(
                "SELECT format_type(atttypid, atttypmod), attnotnull FROM pg_attribute "
                "WHERE attrelid = to_regclass(:table) AND attname = :column AND NOT attisdropped"
            ),
            {"table": f"public.{table}", "column": column},
        )
    ).first()
    return None if row is None else (str(row[0]), bool(row[1]))


async def _constraints(connection: AsyncConnection, table: str, names: list[str]) -> dict[str, str]:
    rows = await connection.execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass(:table) AND conname = ANY (:names)"
        ),
        {"table": f"public.{table}", "names": names},
    )
    return {str(name): str(definition) for name, definition in rows}


async def _index(connection: AsyncConnection, name: str) -> str | None:
    definition: str | None = await connection.scalar(
        sa.text("SELECT pg_get_indexdef(to_regclass(:name))"), {"name": f"public.{name}"}
    )
    return definition


async def _badge_rows(connection: AsyncConnection) -> list[dict[str, Any]]:
    rows = await connection.execute(
        sa.text(
            "SELECT id, code, name_tr, name_en, description_tr, description_en, icon_key, tier, "
            "rule_type, rule_params, is_repeatable, is_active, sort_order FROM badges "
            "WHERE code = ANY (:codes) ORDER BY sort_order, code"
        ),
        {"codes": sorted(DEFAULT_BADGE_CODES)},
    )
    return [dict(row._mapping) for row in rows]


def _catalogue_rows() -> list[dict[str, Any]]:
    return sorted(
        (badge.as_row() for badge in DEFAULT_BADGES),
        key=lambda row: (row["sort_order"], row["code"]),
    )


def test_revision_0004_follows_0003_and_is_the_head() -> None:
    script = ScriptDirectory.from_config(alembic_config())

    assert script.get_current_head() == "0004"
    revision = script.get_revision("0004")
    assert revision is not None
    assert revision.down_revision == "0003"


async def test_revision_0004_adds_the_contribution_ledger(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        columns = (
            await connection.execute(
                sa.text(
                    "SELECT attname, format_type(atttypid, atttypmod), attnotnull "
                    "FROM pg_attribute WHERE attrelid = 'public.heatmap_contributions'::regclass "
                    "AND attnum > 0 AND NOT attisdropped ORDER BY attnum"
                )
            )
        ).all()
        constraints = await _constraints(
            connection, "heatmap_contributions", list(CONTRIBUTION_CONSTRAINTS)
        )
        indexes = set(
            await connection.scalars(
                sa.text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
                    "AND tablename = 'heatmap_contributions'"
                )
            )
        )
        index_r5 = await _index(connection, "ix_heatmap_contributions_species_id_month_cell_r5")

    assert [(name, kind, not_null) for name, kind, not_null in columns] == CONTRIBUTION_COLUMNS
    assert constraints == CONTRIBUTION_CONSTRAINTS
    assert indexes == CONTRIBUTION_INDEXES
    assert index_r5 == (
        "CREATE INDEX ix_heatmap_contributions_species_id_month_cell_r5 ON "
        "public.heatmap_contributions USING btree (species_id, month, cell_r5)"
    )


async def test_revision_0004_changes_journal_contest_badge_and_observation_tables(
    engine: AsyncEngine,
) -> None:
    async with engine.connect() as connection:
        visibility = await _column(connection, "journal_entries", "visibility")
        visibility_check = await _constraints(
            connection, "journal_entries", ["ck_journal_entries_visibility"]
        )
        journal_index = await _index(connection, "ix_journal_entries_user_visibility_observed_at")
        last_scored_at = await _column(connection, "contest_participants", "last_scored_at")
        leaderboard = await _index(connection, "ix_contest_participants_leaderboard")
        old_leaderboard = await _index(connection, "ix_contest_participants_contest_id_score")
        observations_index = await _index(connection, "ix_observations_user_verified")
        revoked_at = await _column(connection, "user_badges", "revoked_at")
        revoked_by = await _column(connection, "user_badges", "revoked_by_id")
        badge_constraints = await _constraints(
            connection, "user_badges", list(USER_BADGE_CONSTRAINTS)
        )
        revoker_index = await _index(connection, "ix_user_badges_revoked_by_id")

    assert visibility == ("character varying(32)", True)
    assert visibility_check == {
        "ck_journal_entries_visibility": (
            "CHECK (((visibility)::text = ANY ((ARRAY['public'::character varying, "
            "'followers'::character varying, 'private'::character varying])::text[])))"
        )
    }
    assert journal_index == JOURNAL_INDEX
    assert last_scored_at == ("timestamp with time zone", False)
    assert leaderboard == LEADERBOARD_INDEX
    assert old_leaderboard is None
    assert observations_index == OBSERVATIONS_INDEX
    assert revoked_at == ("timestamp with time zone", False)
    assert revoked_by == ("uuid", False)
    assert badge_constraints == USER_BADGE_CONSTRAINTS
    assert revoker_index == (
        "CREATE INDEX ix_user_badges_revoked_by_id ON public.user_badges USING btree "
        "(revoked_by_id)"
    )


async def test_revision_0004_seeds_the_default_badge_catalogue(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        rows = await _badge_rows(connection)

    assert rows == _catalogue_rows()
    assert len(rows) == 14


async def _populate_at_0004(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Rows in every table and column that revision 0004 touches."""
    user = await create_user(session)
    moderator = await create_user(session)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=user.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=ContentVisibility.FOLLOWERS,
    )
    ids = {
        "user": user.id,
        "moderator": moderator.id,
        "species": species.id,
        "observation": observation.id,
        "contest": uuid.uuid4(),
        "custom_badge": uuid.uuid4(),
        "default_badge": DEFAULT_BADGES[0].id,
    }
    statements = [
        "INSERT INTO journal_entries (id, user_id, observation_id, species_id, category_code, "
        "observed_at, visibility) VALUES (gen_random_uuid(), :user, :observation, :species, "
        "'flower', now(), 'followers')",
        "INSERT INTO heatmap_contributions (observation_id, species_id, category_code, month, "
        "cell_r4, cell_r5, cell_r6, is_sensitive, observed_at) VALUES (:observation, :species, "
        "'flower', 4, :cell_r4, :cell_r5, :cell_r6, true, now())",
        "INSERT INTO contests (id, slug, title, scoring_rule, starts_at, ends_at, status) VALUES "
        "(:contest, 'migration-0004', 'Migration', 'unique_species', now(), "
        "now() + interval '1 day', 'active')",
        "INSERT INTO contest_participants (contest_id, user_id, score, last_scored_at) VALUES "
        "(:contest, :user, 2, now())",
        "INSERT INTO badges (id, code, name_tr, name_en, tier, rule_type) VALUES "
        "(:custom_badge, 'migration_custom', 'Özel', 'Custom', 'bronze', 'unique_species_count')",
        "INSERT INTO user_badges (id, user_id, badge_id) VALUES (gen_random_uuid(), :user, "
        ":default_badge)",
        "INSERT INTO user_badges (id, user_id, badge_id, revoked_at, revoked_by_id) VALUES "
        "(gen_random_uuid(), :user, :custom_badge, now(), :moderator)",
    ]
    cells = {f"cell_r{resolution}": _cell(resolution) for resolution in (4, 5, 6)}
    for statement in statements:
        await session.execute(sa.text(statement), {**ids, **cells})
    await session.commit()
    return ids


def _cell(resolution: int) -> int:
    import h3  # noqa: PLC0415 - only these helpers need it

    return int(h3.str_to_int(h3.latlng_to_cell(38.6101, 27.4512, resolution)))


async def test_revision_0004_round_trip_keeps_data_and_backfills_visibility(
    engine: AsyncEngine, settings: Settings
) -> None:
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            ids = await _populate_at_0004(session)
        try:
            await run_alembic(command.downgrade, "0003")
            async with engine.begin() as connection:
                version_after_downgrade = await _version(connection)
                ledger_after_downgrade = await connection.scalar(
                    sa.text("SELECT to_regclass('public.heatmap_contributions')")
                )
                columns_after_downgrade = [
                    await _column(connection, "journal_entries", "visibility"),
                    await _column(connection, "contest_participants", "last_scored_at"),
                    await _column(connection, "user_badges", "revoked_at"),
                    await _column(connection, "user_badges", "revoked_by_id"),
                ]
                indexes_after_downgrade = [
                    await _index(connection, "ix_observations_user_verified"),
                    await _index(connection, "ix_contest_participants_leaderboard"),
                    await _index(connection, "ix_contest_participants_contest_id_score"),
                ]
                default_badges_after_downgrade = await _badge_rows(connection)
                awards_after_downgrade = (
                    await connection.execute(
                        sa.text("SELECT badge_id FROM user_badges WHERE user_id = :user"), ids
                    )
                ).all()
                kept_after_downgrade = [
                    await connection.scalar(
                        sa.text("SELECT count(*) FROM journal_entries WHERE user_id = :user"), ids
                    ),
                    await connection.scalar(
                        sa.text("SELECT score FROM contest_participants WHERE user_id = :user"),
                        ids,
                    ),
                ]
                # Written at 0003: no visibility column yet; the upgrade backfills it.
                second = await create_observation_row_at_0003(connection, ids)
        finally:
            await run_alembic(command.upgrade, "head")

        async with engine.connect() as connection:
            version_after_upgrade = await _version(connection)
            visibilities = (
                await connection.execute(
                    sa.text(
                        "SELECT observation_id, visibility FROM journal_entries "
                        "WHERE user_id = :user ORDER BY observation_id"
                    ),
                    ids,
                )
            ).all()
            default_badges_after_upgrade = await _badge_rows(connection)
            leaderboard_after_upgrade = await _index(
                connection, "ix_contest_participants_leaderboard"
            )
            observations_index_after_upgrade = await _index(
                connection, "ix_observations_user_verified"
            )
            ledger_after_upgrade = await connection.scalar(
                sa.text("SELECT count(*) FROM heatmap_contributions")
            )
    finally:
        await truncate_application_tables(settings)

    assert version_after_downgrade == "0003"
    assert ledger_after_downgrade is None
    assert columns_after_downgrade == [None, None, None, None]
    assert indexes_after_downgrade == [None, None, OLD_LEADERBOARD_INDEX]
    assert default_badges_after_downgrade == []
    # The default badge's award went with it; the custom badge's award stayed.
    assert awards_after_downgrade == [(ids["custom_badge"],)]
    assert kept_after_downgrade == [1, 2.0]
    assert version_after_upgrade == "0004"
    assert sorted(visibilities) == sorted([(ids["observation"], "followers"), (second, "public")])
    assert default_badges_after_upgrade == _catalogue_rows()
    assert leaderboard_after_upgrade == LEADERBOARD_INDEX
    assert observations_index_after_upgrade == OBSERVATIONS_INDEX
    assert ledger_after_upgrade == 0


async def test_revision_0004_round_trip_leaves_the_models_ddl(engine: AsyncEngine) -> None:
    """After a downgrade to 0003 and back, the tables still match ``metadata.create_all``:
    the re-added columns come last again, whatever attribute numbers they got."""
    try:
        await run_alembic(command.downgrade, "0003")
    finally:
        await run_alembic(command.upgrade, "head")

    migrated, declared = await migrated_and_declared_catalogs(engine)

    assert all(migrated.values())
    assert declared == migrated


async def create_observation_row_at_0003(
    connection: AsyncConnection, ids: dict[str, uuid.UUID]
) -> uuid.UUID:
    """A second (public) verified observation and its journal entry, in 0003's schema."""
    media_id, observation_id = uuid.uuid4(), uuid.uuid4()
    params = {
        **ids,
        "media": media_id,
        "second": observation_id,
        "cell": _cell(6),
        "observed_at": datetime(2026, 4, 12, tzinfo=UTC),
    }
    await connection.execute(
        sa.text(
            "INSERT INTO media_assets (id, owner_id, purpose, status, bucket, object_key, "
            "content_type) VALUES (:media, :user, 'observation', 'processed', 'originals', "
            "'ingested/observation/test/second.jpg', 'image/jpeg')"
        ),
        params,
    )
    await connection.execute(
        sa.text(
            "INSERT INTO observations (id, user_id, media_id, species_id, status, raw_location, "
            "location_source, is_location_sensitive, requested_location_visibility, "
            "location_visibility, generalized_grid_id, grid_resolution, public_location, "
            "observed_at, visibility, verification_method, verified_at) VALUES (:second, :user, "
            ":media, :species, 'verified', ST_SetSRID(ST_MakePoint(27.4512, 38.6101), 4326), "
            "'device_gps', true, 'generalized', 'hidden', :cell, 6, NULL, :observed_at, "
            "'public', 'automatic', now())"
        ),
        params,
    )
    await connection.execute(
        sa.text(
            "INSERT INTO journal_entries (id, user_id, observation_id, species_id, "
            "category_code, observed_at) VALUES (gen_random_uuid(), :user, :second, :species, "
            "'flower', :observed_at)"
        ),
        params,
    )
    return observation_id


async def test_revision_0004_upgrade_skips_badge_codes_that_already_exist(
    engine: AsyncEngine, settings: Settings
) -> None:
    """A database that already holds a badge with a default code keeps it unchanged."""
    try:
        await run_alembic(command.downgrade, "0003")
        async with engine.begin() as connection:
            await connection.execute(
                sa.text(
                    "INSERT INTO badges (id, code, name_tr, name_en, tier, rule_type, rule_params) "
                    "VALUES (:id, 'first_discovery', 'Elle', 'Manual', 'gold', "
                    "'unique_species_count', '{\"threshold\": 2}')"
                ),
                {"id": uuid.uuid4()},
            )
    finally:
        await run_alembic(command.upgrade, "head")

    try:
        async with engine.connect() as connection:
            existing = (
                await connection.execute(
                    sa.text(
                        "SELECT name_en, rule_params FROM badges WHERE code = 'first_discovery'"
                    )
                )
            ).all()
            seeded = await connection.scalar(
                sa.text("SELECT count(*) FROM badges WHERE code = ANY (:codes)"),
                {"codes": sorted(DEFAULT_BADGE_CODES)},
            )
    finally:
        async with engine.begin() as connection:
            await connection.execute(sa.text("DELETE FROM badges WHERE code = 'first_discovery'"))
        await truncate_application_tables(settings)

    assert existing == [("Manual", {"threshold": 2})]
    assert seeded == len(DEFAULT_BADGES)
