"""Initial schema: extensions, every Phase 1 table and the photo category seed.

Revision ID: 0001
Revises: base
Create Date: 2026-12-15 19:43:37.862641+00:00

Generated with ``alembic revision --autogenerate`` against an empty database,
then reviewed by hand:

* enumerations are spelled out as VARCHAR plus a named CHECK constraint (what
  ``app.core.orm.str_enum`` declares), so the constraint names are fixed in
  this file instead of depending on the naming convention in effect when the
  revision runs;
* tables are grouped by module, in foreign key dependency order;
* the photo categories are seeded here: they are reference data the
  application needs before any user can upload.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Photo categories offered at upload: (code, name_tr, name_en, kind, sort_order).
TAXON_CATEGORY_SEED = (
    ("plant", "Bitki", "Plant", "biological", 10),
    ("flower", "Çiçek", "Flower", "biological", 20),
    ("tree", "Ağaç", "Tree", "biological", 30),
    ("animal", "Hayvan", "Animal", "biological", 40),
    ("insect", "Böcek", "Insect", "biological", 50),
    ("rock", "Taş ve Kayaç", "Stone and Rock", "geological", 60),
    ("mountain", "Dağ", "Mountain", "landform", 70),
)


def upgrade() -> None:  # noqa: PLR0915 - one statement per table and index
    # postgis: geometry columns and GiST indexes; pg_trgm: typo-tolerant name
    # search; citext: case-insensitive e-mail and username; vector: image
    # embeddings (pgvector). IF NOT EXISTS: they are usually provisioned with
    # the database already (infra/postgres/initdb).
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # species (reference data): photo categories, needed by auth.expert_specialties
    taxon_categories = op.create_table(
        "taxon_categories",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name_tr", sa.String(length=64), nullable=False),
        sa.Column("name_en", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("icon_key", sa.String(length=512), nullable=True),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('biological', 'geological', 'landform')",
            name=op.f("ck_taxon_categories_kind"),
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_taxon_categories")),
    )
    op.bulk_insert(
        taxon_categories,
        [
            dict(zip(("code", "name_tr", "name_en", "kind", "sort_order"), row, strict=True))
            for row in TAXON_CATEGORY_SEED
        ],
    )

    # auth: accounts, public profiles, refresh tokens, expert specialties
    op.create_table(
        "users",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("role", sa.String(length=32), server_default="user", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status <> 'deleted' OR (email IS NULL AND password_hash IS NULL)",
            name=op.f("ck_users_deleted_users_are_anonymized"),
        ),
        sa.CheckConstraint(
            "status = 'deleted' OR (email IS NOT NULL AND password_hash IS NOT NULL)",
            name=op.f("ck_users_live_users_have_credentials"),
        ),
        sa.CheckConstraint("role IN ('user', 'expert', 'moderator')", name=op.f("ck_users_role")),
        sa.CheckConstraint(
            "status IN ('active', 'frozen', 'banned', 'deleted')", name=op.f("ck_users_status")
        ),
        sa.CheckConstraint("token_version >= 0", name=op.f("ck_users_token_version_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("username", postgresql.CITEXT(), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=True),
        sa.Column("bio", sa.String(length=500), nullable=True),
        sa.Column("avatar_key", sa.String(length=512), nullable=True),
        sa.Column("location_label", sa.String(length=120), nullable=True),
        sa.Column("follower_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("following_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("post_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("observation_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("species_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "follower_count >= 0 AND following_count >= 0 AND post_count >= 0 AND observation_count >= 0 AND species_count >= 0",
            name=op.f("ck_user_profiles_counters_non_negative"),
        ),
        sa.CheckConstraint(
            "username ~ '^[A-Za-z0-9_.]{3,30}$'", name=op.f("ck_user_profiles_username_format")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_profiles")),
        sa.UniqueConstraint("username", name=op.f("uq_user_profiles_username")),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("family_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=32), nullable=True),
        sa.Column("replaced_by_id", sa.UUID(), nullable=True),
        sa.Column("user_agent", sa.String(length=256), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.CheckConstraint(
            "expires_at > issued_at", name=op.f("ck_refresh_tokens_expires_after_issued")
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name=op.f("ck_refresh_tokens_revocation_is_consistent"),
        ),
        sa.CheckConstraint(
            "revoked_reason IN ('rotated', 'logout', 'reuse_detected', 'password_changed', 'account_frozen', 'account_deleted', 'admin')",
            name=op.f("ck_refresh_tokens_revoked_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_tokens.id"],
            name=op.f("fk_refresh_tokens_replaced_by_id_refresh_tokens"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_refresh_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(
        "ix_refresh_tokens_active_expires_at",
        "refresh_tokens",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        op.f("ix_refresh_tokens_family_id"), "refresh_tokens", ["family_id"], unique=False
    )
    op.create_index(
        op.f("ix_refresh_tokens_replaced_by_id"), "refresh_tokens", ["replaced_by_id"], unique=False
    )
    op.create_index(op.f("ix_refresh_tokens_user_id"), "refresh_tokens", ["user_id"], unique=False)
    op.create_table(
        "expert_specialties",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("granted_by_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_expert_specialties_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by_id"],
            ["users.id"],
            name=op.f("fk_expert_specialties_granted_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_expert_specialties_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "category_code", name=op.f("pk_expert_specialties")),
    )
    op.create_index(
        op.f("ix_expert_specialties_category_code"),
        "expert_specialties",
        ["category_code"],
        unique=False,
    )
    op.create_index(
        op.f("ix_expert_specialties_granted_by_id"),
        "expert_specialties",
        ["granted_by_id"],
        unique=False,
    )

    # settings: preferences and support tickets
    op.create_table(
        "user_settings",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "profile_visibility", sa.String(length=32), server_default="public", nullable=False
        ),
        sa.Column(
            "location_precision", sa.String(length=32), server_default="exact", nullable=False
        ),
        sa.Column(
            "messages_from", sa.String(length=32), server_default="followers", nullable=False
        ),
        sa.Column(
            "show_in_leaderboards", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "show_journal_publicly", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "notification_preferences",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=8), server_default="tr", nullable=False),
        sa.Column("theme", sa.String(length=32), server_default="system", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "location_precision IN ('exact', 'generalized', 'hidden')",
            name=op.f("ck_user_settings_location_precision"),
        ),
        sa.CheckConstraint(
            "messages_from IN ('everyone', 'followers', 'nobody')",
            name=op.f("ck_user_settings_messages_from"),
        ),
        sa.CheckConstraint(
            "profile_visibility IN ('public', 'followers', 'private')",
            name=op.f("ck_user_settings_profile_visibility"),
        ),
        sa.CheckConstraint(
            "theme IN ('system', 'light', 'dark')", name=op.f("ck_user_settings_theme")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_settings_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_settings")),
    )
    op.create_table(
        "support_tickets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="open", nullable=False),
        sa.Column("handled_by_id", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ('account', 'verification', 'bug', 'abuse', 'other')",
            name=op.f("ck_support_tickets_category"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'in_progress', 'resolved', 'closed')",
            name=op.f("ck_support_tickets_status"),
        ),
        sa.ForeignKeyConstraint(
            ["handled_by_id"],
            ["users.id"],
            name=op.f("fk_support_tickets_handled_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_support_tickets_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_tickets")),
    )
    op.create_index(
        op.f("ix_support_tickets_handled_by_id"), "support_tickets", ["handled_by_id"], unique=False
    )
    op.create_index(
        "ix_support_tickets_status_created_at",
        "support_tickets",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_tickets_user_id"), "support_tickets", ["user_id"], unique=False
    )

    # species: encyclopedia and its reference images
    op.create_table(
        "species_encyclopedia",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("scientific_name", sa.String(length=255), nullable=False),
        sa.Column("common_name_tr", sa.String(length=255), nullable=True),
        sa.Column("common_name_en", sa.String(length=255), nullable=True),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("taxon_rank", sa.String(length=32), nullable=True),
        sa.Column("kingdom", sa.String(length=128), nullable=True),
        sa.Column("phylum", sa.String(length=128), nullable=True),
        sa.Column("class_name", sa.String(length=128), nullable=True),
        sa.Column("order_name", sa.String(length=128), nullable=True),
        sa.Column("family", sa.String(length=128), nullable=True),
        sa.Column("genus", sa.String(length=128), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_endemic", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_protected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("iucn_status", sa.String(length=32), nullable=True),
        sa.Column("endemic_region", sa.String(length=128), nullable=True),
        sa.Column(
            "habitat_polygon",
            Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False),
            nullable=True,
        ),
        sa.Column("active_months", postgresql.ARRAY(sa.SmallInteger()), nullable=True),
        sa.Column("rarity_score", sa.Double(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "external_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "is_location_sensitive",
            sa.Boolean(),
            sa.Computed(
                "is_endemic OR is_protected OR COALESCE(iucn_status = ANY (ARRAY['VU', 'EN', 'CR']), false)",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "active_months IS NULL OR active_months <@ ARRAY[1,2,3,4,5,6,7,8,9,10,11,12]::smallint[]",
            name=op.f("ck_species_encyclopedia_active_months_valid"),
        ),
        sa.CheckConstraint(
            "iucn_status IN ('NE', 'DD', 'LC', 'NT', 'VU', 'EN', 'CR', 'EW', 'EX')",
            name=op.f("ck_species_encyclopedia_iucn_status"),
        ),
        sa.CheckConstraint(
            "rarity_score >= 0 AND rarity_score <= 1",
            name=op.f("ck_species_encyclopedia_rarity_score_range"),
        ),
        sa.CheckConstraint(
            "taxon_rank IN ('kingdom', 'phylum', 'class', 'order', 'family', 'genus', 'species', 'subspecies', 'variety', 'form')",
            name=op.f("ck_species_encyclopedia_taxon_rank"),
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_species_encyclopedia_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_species_encyclopedia_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_species_encyclopedia")),
        sa.UniqueConstraint(
            "scientific_name", name=op.f("uq_species_encyclopedia_scientific_name")
        ),
    )
    op.create_index(
        op.f("ix_species_encyclopedia_category_code"),
        "species_encyclopedia",
        ["category_code"],
        unique=False,
    )
    op.create_index(
        "ix_species_encyclopedia_common_name_tr_trgm",
        "species_encyclopedia",
        ["common_name_tr"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"common_name_tr": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_species_encyclopedia_created_by_id"),
        "species_encyclopedia",
        ["created_by_id"],
        unique=False,
    )
    op.create_index(
        "ix_species_encyclopedia_habitat_polygon",
        "species_encyclopedia",
        ["habitat_polygon"],
        unique=False,
        postgresql_using="gist",
    )
    op.create_index(
        "ix_species_encyclopedia_scientific_name_trgm",
        "species_encyclopedia",
        ["scientific_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"scientific_name": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_species_encyclopedia_sensitive",
        "species_encyclopedia",
        ["category_code"],
        unique=False,
        postgresql_where=sa.text("is_location_sensitive"),
    )
    op.create_table(
        "species_media",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("species_id", sa.UUID(), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("source_url", sa.String(length=1024), nullable=True),
        sa.Column("license", sa.String(length=64), nullable=True),
        sa.Column("attribution", sa.String(length=255), nullable=True),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_species_media_species_id_species_encyclopedia"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_species_media")),
    )
    op.create_index(
        op.f("ix_species_media_species_id"), "species_media", ["species_id"], unique=False
    )
    op.create_index(
        "uq_species_media_primary",
        "species_media",
        ["species_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )

    # media: uploaded binaries and their embeddings
    op.create_table(
        "media_assets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending_upload", nullable=False),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("phash", sa.BigInteger(), nullable=True),
        sa.Column("dhash", sa.BigInteger(), nullable=True),
        sa.Column(
            "variants",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("exif", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("byte_size >= 0", name=op.f("ck_media_assets_byte_size_non_negative")),
        sa.CheckConstraint(
            "(width IS NULL OR width > 0) AND (height IS NULL OR height > 0)",
            name=op.f("ck_media_assets_dimensions_positive"),
        ),
        sa.CheckConstraint(
            "purpose IN ('observation', 'post', 'message', 'avatar', 'species_reference', 'badge_icon', 'contest_cover', 'event_gallery')",
            name=op.f("ck_media_assets_purpose"),
        ),
        sa.CheckConstraint(
            "status IN ('pending_upload', 'uploaded', 'processed', 'failed', 'quarantined', 'deleted')",
            name=op.f("ck_media_assets_status"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_media_assets_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_assets")),
        sa.UniqueConstraint("bucket", "object_key", name=op.f("uq_media_assets_bucket_object_key")),
    )
    op.create_index(op.f("ix_media_assets_owner_id"), "media_assets", ["owner_id"], unique=False)
    op.create_index(op.f("ix_media_assets_phash"), "media_assets", ["phash"], unique=False)
    op.create_index(op.f("ix_media_assets_sha256"), "media_assets", ["sha256"], unique=False)
    op.create_table(
        "media_embeddings",
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("embedding", Vector(512), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_assets.id"],
            name=op.f("fk_media_embeddings_media_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("media_id", "model_version", name=op.f("pk_media_embeddings")),
    )
    # One partial HNSW index per embedding model version (see
    # app.modules.media.models): the table is still empty here, so a plain
    # CREATE INDEX is fine; later versions build theirs CONCURRENTLY.
    op.create_index(
        "ix_media_embeddings_v1_hnsw",
        "media_embeddings",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text("model_version = 'v1'"),
    )

    # observations: sightings and the verification audit trail
    op.create_table(
        "observations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=True),
        sa.Column("user_suggested_species_id", sa.UUID(), nullable=True),
        sa.Column("predicted_species_id", sa.UUID(), nullable=True),
        sa.Column("species_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("confidence_score", sa.Double(), nullable=True),
        sa.Column("rejection_reason", sa.String(length=32), nullable=True),
        sa.Column("duplicate_of_id", sa.UUID(), nullable=True),
        sa.Column(
            "raw_location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.Column("coordinate_uncertainty_m", sa.Double(), nullable=True),
        sa.Column("altitude_m", sa.Double(), nullable=True),
        sa.Column("public_altitude_m", sa.Double(), nullable=True),
        sa.Column("location_source", sa.String(length=32), nullable=False),
        sa.Column(
            "is_location_sensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("requested_location_visibility", sa.String(length=32), nullable=False),
        sa.Column("location_visibility", sa.String(length=32), nullable=False),
        sa.Column("generalized_grid_id", sa.BigInteger(), nullable=False),
        sa.Column("grid_resolution", sa.SmallInteger(), nullable=False),
        sa.Column(
            "public_location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=True,
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=2000), nullable=True),
        sa.Column("visibility", sa.String(length=32), server_default="public", nullable=False),
        sa.Column("verification_method", sa.String(length=32), nullable=True),
        sa.Column("verified_by_id", sa.UUID(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "verification_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("last_verification_error", sa.Text(), nullable=True),
        sa.Column("version_id", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name=op.f("ck_observations_confidence_score_range"),
        ),
        # H3 index bits 52-55 hold the resolution and bits 59-62 the mode (1 = cell).
        sa.CheckConstraint(
            "((generalized_grid_id >> 52) & 15) = grid_resolution AND ((generalized_grid_id >> 59) & 15) = 1",
            name=op.f("ck_observations_grid_id_matches_resolution"),
        ),
        sa.CheckConstraint(
            "grid_resolution BETWEEN 0 AND 15", name=op.f("ck_observations_grid_resolution_range")
        ),
        sa.CheckConstraint(
            "location_source IN ('exif', 'device_gps', 'manual')",
            name=op.f("ck_observations_location_source"),
        ),
        sa.CheckConstraint(
            "location_visibility IN ('exact', 'generalized', 'hidden')",
            name=op.f("ck_observations_location_visibility"),
        ),
        sa.CheckConstraint(
            "location_visibility = 'exact' OR public_altitude_m IS NULL",
            name=op.f("ck_observations_public_altitude_only_when_exact"),
        ),
        sa.CheckConstraint(
            "(location_visibility = 'hidden') = (public_location IS NULL)",
            name=op.f("ck_observations_public_location_matches_visibility"),
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL",
            name=op.f("ck_observations_rejected_has_reason"),
        ),
        sa.CheckConstraint(
            "rejection_reason IN ('duplicate', 'not_nature', 'low_quality', 'misidentified', 'out_of_range', 'inappropriate', 'other')",
            name=op.f("ck_observations_rejection_reason"),
        ),
        sa.CheckConstraint(
            "requested_location_visibility IN ('exact', 'generalized', 'hidden')",
            name=op.f("ck_observations_requested_location_visibility"),
        ),
        # H3 resolution 6 (app.core.geo.MAX_SENSITIVE_H3_RESOLUTION) at most.
        sa.CheckConstraint(
            "NOT is_location_sensitive OR (location_visibility <> 'exact' AND grid_resolution <= 6)",
            name=op.f("ck_observations_sensitive_location_generalized"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'verified', 'expert_review', 'rejected')",
            name=op.f("ck_observations_status"),
        ),
        sa.CheckConstraint(
            "verification_attempts >= 0",
            name=op.f("ck_observations_verification_attempts_non_negative"),
        ),
        sa.CheckConstraint(
            "verification_method IN ('automatic', 'expert', 'community')",
            name=op.f("ck_observations_verification_method"),
        ),
        sa.CheckConstraint(
            "status <> 'verified' OR species_id IS NOT NULL",
            name=op.f("ck_observations_verified_has_species"),
        ),
        sa.CheckConstraint(
            "visibility IN ('public', 'followers', 'private')",
            name=op.f("ck_observations_visibility"),
        ),
        sa.CheckConstraint(
            "requested_location_visibility = 'exact' OR location_visibility = 'hidden' OR location_visibility = requested_location_visibility",
            name=op.f("ck_observations_visibility_honours_request"),
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_observations_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["duplicate_of_id"],
            ["observations.id"],
            name=op.f("fk_observations_duplicate_of_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_assets.id"],
            name=op.f("fk_observations_media_id_media_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["predicted_species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_observations_predicted_species_id_species_encyclopedia"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_observations_species_id_species_encyclopedia"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_observations_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_suggested_species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_observations_user_suggested_species_id_species_encyclopedia"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_id"],
            ["users.id"],
            name=op.f("fk_observations_verified_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_observations")),
        sa.UniqueConstraint("media_id", name=op.f("uq_observations_media_id")),
    )
    op.create_index(
        op.f("ix_observations_category_code"), "observations", ["category_code"], unique=False
    )
    op.create_index(
        op.f("ix_observations_duplicate_of_id"), "observations", ["duplicate_of_id"], unique=False
    )
    op.create_index(
        op.f("ix_observations_generalized_grid_id"),
        "observations",
        ["generalized_grid_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_observations_predicted_species_id"),
        "observations",
        ["predicted_species_id"],
        unique=False,
    )
    op.create_index(
        "ix_observations_public_location",
        "observations",
        ["public_location"],
        unique=False,
        postgresql_using="gist",
    )
    op.create_index(
        "ix_observations_raw_location",
        "observations",
        ["raw_location"],
        unique=False,
        postgresql_using="gist",
    )
    op.create_index(
        "ix_observations_review_queue",
        "observations",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'expert_review' AND deleted_at IS NULL"),
    )
    op.create_index(
        "ix_observations_species_id_observed_at",
        "observations",
        ["species_id", "observed_at"],
        unique=False,
    )
    op.create_index(
        "ix_observations_status_created_at", "observations", ["status", "created_at"], unique=False
    )
    op.create_index(
        "ix_observations_user_id_created_at",
        "observations",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_observations_user_suggested_species_id"),
        "observations",
        ["user_suggested_species_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_observations_verified_by_id"), "observations", ["verified_by_id"], unique=False
    )
    op.create_table(
        "verification_logs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("seq", sa.SmallInteger(), nullable=False),
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("rule_name", sa.String(length=64), nullable=False),
        sa.Column("rule_version", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Double(), nullable=True),
        sa.Column("weight", sa.Double(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "duration_ms >= 0", name=op.f("ck_verification_logs_duration_ms_non_negative")
        ),
        sa.CheckConstraint(
            "outcome IN ('passed', 'failed', 'inconclusive', 'error', 'skipped')",
            name=op.f("ck_verification_logs_outcome"),
        ),
        sa.CheckConstraint(
            "score >= 0 AND score <= 1", name=op.f("ck_verification_logs_score_range")
        ),
        sa.CheckConstraint("seq >= 0", name=op.f("ck_verification_logs_seq_non_negative")),
        sa.CheckConstraint(
            "step IN ('duplicate_check', 'visual_recognition', 'habitat_match', 'external_reference', 'content_moderation', 'aggregate', 'expert_decision')",
            name=op.f("ck_verification_logs_step"),
        ),
        sa.CheckConstraint("weight >= 0", name=op.f("ck_verification_logs_weight_non_negative")),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_verification_logs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_verification_logs_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_logs")),
        sa.UniqueConstraint(
            "observation_id",
            "attempt",
            "seq",
            name=op.f("uq_verification_logs_observation_id_attempt_seq"),
        ),
    )
    op.create_index(
        op.f("ix_verification_logs_actor_id"), "verification_logs", ["actor_id"], unique=False
    )
    op.create_index(
        "ix_verification_logs_observation_id_created_at",
        "verification_logs",
        ["observation_id", "created_at"],
        unique=False,
    )

    # agenda: personal discovery journal
    op.create_table(
        "journal_entries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("species_id", sa.UUID(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "is_first_of_species", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_journal_entries_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_journal_entries_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_journal_entries_species_id_species_encyclopedia"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_journal_entries_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journal_entries")),
        sa.UniqueConstraint("observation_id", name=op.f("uq_journal_entries_observation_id")),
    )
    op.create_index(
        op.f("ix_journal_entries_category_code"), "journal_entries", ["category_code"], unique=False
    )
    op.create_index(
        op.f("ix_journal_entries_species_id"), "journal_entries", ["species_id"], unique=False
    )
    op.create_index(
        "ix_journal_entries_user_id_category_code",
        "journal_entries",
        ["user_id", "category_code", "observed_at"],
        unique=False,
    )
    op.create_index(
        "ix_journal_entries_user_id_observed_at",
        "journal_entries",
        ["user_id", "observed_at"],
        unique=False,
    )
    op.create_index(
        "ix_journal_entries_user_id_species_id",
        "journal_entries",
        ["user_id", "species_id"],
        unique=False,
    )
    op.create_index(
        "uq_journal_entries_first_species",
        "journal_entries",
        ["user_id", "species_id"],
        unique=True,
        postgresql_where=sa.text("is_first_of_species"),
    )

    # map: pre-aggregated H3 heatmap
    op.create_table(
        "heatmap_cells",
        sa.Column("resolution", sa.SmallInteger(), nullable=False),
        sa.Column("h3_index", sa.BigInteger(), nullable=False),
        sa.Column("species_id", sa.UUID(), nullable=False),
        sa.Column("month", sa.SmallInteger(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("is_sensitive", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("observation_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "((h3_index >> 52) & 15) = resolution AND ((h3_index >> 59) & 15) = 1",
            name=op.f("ck_heatmap_cells_h3_index_matches_resolution"),
        ),
        sa.CheckConstraint("month BETWEEN 1 AND 12", name=op.f("ck_heatmap_cells_month_range")),
        sa.CheckConstraint(
            "observation_count >= 0", name=op.f("ck_heatmap_cells_observation_count_non_negative")
        ),
        sa.CheckConstraint(
            "resolution BETWEEN 0 AND 15", name=op.f("ck_heatmap_cells_resolution_range")
        ),
        sa.CheckConstraint(
            "NOT is_sensitive OR resolution <= 6",
            name=op.f("ck_heatmap_cells_sensitive_resolution_limit"),
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_heatmap_cells_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_heatmap_cells_species_id_species_encyclopedia"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "resolution", "h3_index", "species_id", "month", name=op.f("pk_heatmap_cells")
        ),
    )
    op.create_index(
        op.f("ix_heatmap_cells_category_code"), "heatmap_cells", ["category_code"], unique=False
    )
    op.create_index(
        "ix_heatmap_cells_resolution_month", "heatmap_cells", ["resolution", "month"], unique=False
    )
    op.create_index(
        "ix_heatmap_cells_species_id_resolution",
        "heatmap_cells",
        ["species_id", "resolution"],
        unique=False,
    )

    # notifications
    op.create_table(
        "notifications",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(length=128), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('observation_verified', 'observation_rejected', 'observation_in_review', 'new_follower', 'follow_request', 'post_liked', 'post_commented', 'badge_awarded', 'contest_result', 'message_received', 'announcement')",
            name=op.f("ck_notifications_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_notifications_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint(
            "user_id", "dedupe_key", name=op.f("uq_notifications_user_id_dedupe_key")
        ),
    )
    op.create_index(op.f("ix_notifications_actor_id"), "notifications", ["actor_id"], unique=False)
    op.create_index(
        "ix_notifications_unread",
        "notifications",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_index(
        "ix_notifications_user_id_created_at",
        "notifications",
        ["user_id", "created_at"],
        unique=False,
    )

    # social: follows, blocks, posts, likes, comments, bookmarks, reports
    op.create_table(
        "follows",
        sa.Column("follower_id", sa.UUID(), nullable=False),
        sa.Column("followee_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="accepted", nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("follower_id <> followee_id", name=op.f("ck_follows_no_self_follow")),
        sa.CheckConstraint("status IN ('accepted', 'pending')", name=op.f("ck_follows_status")),
        sa.ForeignKeyConstraint(
            ["followee_id"],
            ["users.id"],
            name=op.f("fk_follows_followee_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["follower_id"],
            ["users.id"],
            name=op.f("fk_follows_follower_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("follower_id", "followee_id", name=op.f("pk_follows")),
    )
    op.create_index(
        "ix_follows_followee_id_status", "follows", ["followee_id", "status"], unique=False
    )
    op.create_table(
        "user_blocks",
        sa.Column("blocker_id", sa.UUID(), nullable=False),
        sa.Column("blocked_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("blocker_id <> blocked_id", name=op.f("ck_user_blocks_no_self_block")),
        sa.ForeignKeyConstraint(
            ["blocked_id"],
            ["users.id"],
            name=op.f("fk_user_blocks_blocked_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["blocker_id"],
            ["users.id"],
            name=op.f("fk_user_blocks_blocker_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("blocker_id", "blocked_id", name=op.f("pk_user_blocks")),
    )
    op.create_index(op.f("ix_user_blocks_blocked_id"), "user_blocks", ["blocked_id"], unique=False)
    op.create_table(
        "posts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("observation_id", sa.UUID(), nullable=True),
        sa.Column("body", sa.String(length=5000), nullable=True),
        sa.Column("visibility", sa.String(length=32), server_default="public", nullable=False),
        sa.Column("like_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("comment_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("bookmark_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_feed_eligible", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "like_count >= 0 AND comment_count >= 0 AND bookmark_count >= 0",
            name=op.f("ck_posts_counters_non_negative"),
        ),
        sa.CheckConstraint("kind IN ('observation', 'photo', 'note')", name=op.f("ck_posts_kind")),
        sa.CheckConstraint(
            "kind <> 'note' OR body IS NOT NULL", name=op.f("ck_posts_note_has_body")
        ),
        sa.CheckConstraint(
            "kind <> 'observation' OR observation_id IS NOT NULL",
            name=op.f("ck_posts_observation_kind_has_observation"),
        ),
        sa.CheckConstraint(
            "visibility IN ('public', 'followers', 'private')", name=op.f("ck_posts_visibility")
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_posts_author_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_posts_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_posts")),
    )
    op.create_index(
        "ix_posts_author_id_created_at", "posts", ["author_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_posts_observation_id"), "posts", ["observation_id"], unique=False)
    op.create_index(
        "ix_posts_public_created_at",
        "posts",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND visibility = 'public' AND is_feed_eligible"
        ),
    )
    op.create_index(
        "uq_posts_observation_share",
        "posts",
        ["observation_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'observation' AND deleted_at IS NULL"),
    )
    op.create_table(
        "post_media",
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("position >= 0", name=op.f("ck_post_media_position_non_negative")),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_assets.id"],
            name=op.f("fk_post_media_media_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_post_media_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("post_id", "media_id", name=op.f("pk_post_media")),
        sa.UniqueConstraint("post_id", "position", name=op.f("uq_post_media_post_id_position")),
    )
    op.create_index(op.f("ix_post_media_media_id"), "post_media", ["media_id"], unique=False)
    op.create_table(
        "likes",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_likes_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_likes_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "post_id", name=op.f("pk_likes")),
    )
    op.create_index(op.f("ix_likes_post_id"), "likes", ["post_id"], unique=False)
    op.create_table(
        "comments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("body", sa.String(length=2000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_comments_author_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["comments.id"],
            name=op.f("fk_comments_parent_id_comments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_comments_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comments")),
    )
    op.create_index(op.f("ix_comments_author_id"), "comments", ["author_id"], unique=False)
    op.create_index(op.f("ix_comments_parent_id"), "comments", ["parent_id"], unique=False)
    op.create_index(
        "ix_comments_post_id_created_at", "comments", ["post_id", "created_at"], unique=False
    )
    op.create_table(
        "bookmarks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.UUID(), nullable=True),
        sa.Column("species_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(post_id, species_id) = 1", name=op.f("ck_bookmarks_exactly_one_target")
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_bookmarks_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_bookmarks_species_id_species_encyclopedia"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_bookmarks_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bookmarks")),
    )
    op.create_index(op.f("ix_bookmarks_post_id"), "bookmarks", ["post_id"], unique=False)
    op.create_index(op.f("ix_bookmarks_species_id"), "bookmarks", ["species_id"], unique=False)
    op.create_index(
        "ix_bookmarks_user_id_created_at", "bookmarks", ["user_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_bookmarks_user_post",
        "bookmarks",
        ["user_id", "post_id"],
        unique=True,
        postgresql_where=sa.text("post_id IS NOT NULL"),
    )
    op.create_index(
        "uq_bookmarks_user_species",
        "bookmarks",
        ["user_id", "species_id"],
        unique=True,
        postgresql_where=sa.text("species_id IS NOT NULL"),
    )
    op.create_table(
        "moderation_reports",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("reporter_id", sa.UUID(), nullable=True),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("details", sa.String(length=2000), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="open", nullable=False),
        sa.Column("handled_by_id", sa.UUID(), nullable=True),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.String(length=2000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason IN ('spam', 'harassment', 'inappropriate', 'misinformation', 'sensitive_location', 'copyright', 'other')",
            name=op.f("ck_moderation_reports_reason"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'reviewing', 'actioned', 'dismissed')",
            name=op.f("ck_moderation_reports_status"),
        ),
        sa.CheckConstraint(
            "target_type IN ('user', 'post', 'comment', 'observation', 'message')",
            name=op.f("ck_moderation_reports_target_type"),
        ),
        sa.ForeignKeyConstraint(
            ["handled_by_id"],
            ["users.id"],
            name=op.f("fk_moderation_reports_handled_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_id"],
            ["users.id"],
            name=op.f("fk_moderation_reports_reporter_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_moderation_reports")),
    )
    op.create_index(
        op.f("ix_moderation_reports_handled_by_id"),
        "moderation_reports",
        ["handled_by_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_moderation_reports_reporter_id"),
        "moderation_reports",
        ["reporter_id"],
        unique=False,
    )
    op.create_index(
        "ix_moderation_reports_status_created_at",
        "moderation_reports",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_moderation_reports_target",
        "moderation_reports",
        ["target_type", "target_id"],
        unique=False,
    )

    # messages: one-to-one conversations
    op.create_table(
        "dm_conversations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_low_id", sa.UUID(), nullable=False),
        sa.Column("user_high_id", sa.UUID(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "user_low_id < user_high_id", name=op.f("ck_dm_conversations_ordered_pair")
        ),
        sa.ForeignKeyConstraint(
            ["user_high_id"],
            ["users.id"],
            name=op.f("fk_dm_conversations_user_high_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_low_id"],
            ["users.id"],
            name=op.f("fk_dm_conversations_user_low_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dm_conversations")),
        sa.UniqueConstraint(
            "user_low_id", "user_high_id", name=op.f("uq_dm_conversations_user_low_id_user_high_id")
        ),
    )
    op.create_index(
        op.f("ix_dm_conversations_user_high_id"), "dm_conversations", ["user_high_id"], unique=False
    )
    op.create_table(
        "direct_messages",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("sender_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("body", sa.String(length=4000), nullable=True),
        sa.Column("media_id", sa.UUID(), nullable=True),
        sa.Column("observation_id", sa.UUID(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('text', 'image', 'observation_card')", name=op.f("ck_direct_messages_kind")
        ),
        sa.CheckConstraint(
            "kind <> 'text' OR body IS NOT NULL OR deleted_at IS NOT NULL",
            name=op.f("ck_direct_messages_text_has_body"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["dm_conversations.id"],
            name=op.f("fk_direct_messages_conversation_id_dm_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_assets.id"],
            name=op.f("fk_direct_messages_media_id_media_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_direct_messages_observation_id_observations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sender_id"],
            ["users.id"],
            name=op.f("fk_direct_messages_sender_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_direct_messages")),
    )
    op.create_index(
        "ix_direct_messages_conversation_id_created_at",
        "direct_messages",
        ["conversation_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_direct_messages_media_id"), "direct_messages", ["media_id"], unique=False
    )
    op.create_index(
        op.f("ix_direct_messages_observation_id"),
        "direct_messages",
        ["observation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_direct_messages_sender_id"), "direct_messages", ["sender_id"], unique=False
    )
    op.create_table(
        "dm_participants",
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_read_message_id", sa.UUID(), nullable=True),
        sa.Column("unread_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_muted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "unread_count >= 0", name=op.f("ck_dm_participants_unread_count_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["dm_conversations.id"],
            name=op.f("fk_dm_participants_conversation_id_dm_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["last_read_message_id"],
            ["direct_messages.id"],
            name=op.f("fk_dm_participants_last_read_message_id_direct_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_dm_participants_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("conversation_id", "user_id", name=op.f("pk_dm_participants")),
    )
    op.create_index(
        op.f("ix_dm_participants_last_read_message_id"),
        "dm_participants",
        ["last_read_message_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dm_participants_user_id"), "dm_participants", ["user_id"], unique=False
    )

    # badges: catalogue (contests reference it as a prize)
    op.create_table(
        "badges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name_tr", sa.String(length=120), nullable=False),
        sa.Column("name_en", sa.String(length=120), nullable=False),
        sa.Column("description_tr", sa.Text(), nullable=True),
        sa.Column("description_en", sa.Text(), nullable=True),
        sa.Column("icon_key", sa.String(length=512), nullable=True),
        sa.Column("tier", sa.String(length=32), nullable=False),
        sa.Column("rule_type", sa.String(length=64), nullable=False),
        sa.Column(
            "rule_params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("is_repeatable", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "tier IN ('bronze', 'silver', 'gold', 'platinum', 'special')",
            name=op.f("ck_badges_tier"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_badges")),
        sa.UniqueConstraint("code", name=op.f("uq_badges_code")),
    )
    op.create_index(op.f("ix_badges_rule_type"), "badges", ["rule_type"], unique=False)

    # contests: contests and their categories, entries, community events, announcements
    op.create_table(
        "contests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("rules_text", sa.Text(), nullable=True),
        sa.Column("scoring_rule", sa.String(length=32), nullable=False),
        sa.Column("region_name", sa.String(length=120), nullable=True),
        sa.Column(
            "region",
            Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False),
            nullable=True,
        ),
        sa.Column("endemic_only", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="draft", nullable=False),
        sa.Column("prize_badge_id", sa.UUID(), nullable=True),
        sa.Column("cover_media_id", sa.UUID(), nullable=True),
        sa.Column("max_entries_per_user", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("ends_at > starts_at", name=op.f("ck_contests_ends_after_starts")),
        sa.CheckConstraint(
            "max_entries_per_user > 0", name=op.f("ck_contests_max_entries_per_user_positive")
        ),
        sa.CheckConstraint(
            "scoring_rule IN ('unique_species', 'verified_count', 'rarity_weighted', 'endemic_count')",
            name=op.f("ck_contests_scoring_rule"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'scheduled', 'active', 'finished', 'archived')",
            name=op.f("ck_contests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["media_assets.id"],
            name=op.f("fk_contests_cover_media_id_media_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_contests_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["prize_badge_id"],
            ["badges.id"],
            name=op.f("fk_contests_prize_badge_id_badges"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contests")),
        sa.UniqueConstraint("slug", name=op.f("uq_contests_slug")),
    )
    op.create_index(
        op.f("ix_contests_cover_media_id"), "contests", ["cover_media_id"], unique=False
    )
    op.create_index(op.f("ix_contests_created_by_id"), "contests", ["created_by_id"], unique=False)
    op.create_index(op.f("ix_contests_ends_at"), "contests", ["ends_at"], unique=False)
    op.create_index(
        op.f("ix_contests_prize_badge_id"), "contests", ["prize_badge_id"], unique=False
    )
    op.create_index(
        "ix_contests_region", "contests", ["region"], unique=False, postgresql_using="gist"
    )
    op.create_index(
        "ix_contests_status_starts_at", "contests", ["status", "starts_at"], unique=False
    )
    # No rows for a contest: every category counts.
    op.create_table(
        "contest_categories",
        sa.Column("contest_id", sa.UUID(), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["taxon_categories.code"],
            name=op.f("fk_contest_categories_category_code_taxon_categories"),
            onupdate="CASCADE",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["contest_id"],
            ["contests.id"],
            name=op.f("fk_contest_categories_contest_id_contests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("contest_id", "category_code", name=op.f("pk_contest_categories")),
    )
    op.create_index(
        op.f("ix_contest_categories_category_code"),
        "contest_categories",
        ["category_code"],
        unique=False,
    )
    op.create_table(
        "contest_participants",
        sa.Column("contest_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("score", sa.Double(), server_default=sa.text("0"), nullable=False),
        sa.Column("entry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("final_rank", sa.Integer(), nullable=True),
        sa.Column("is_winner", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "entry_count >= 0", name=op.f("ck_contest_participants_entry_count_non_negative")
        ),
        sa.CheckConstraint(
            "final_rank > 0", name=op.f("ck_contest_participants_final_rank_positive")
        ),
        sa.ForeignKeyConstraint(
            ["contest_id"],
            ["contests.id"],
            name=op.f("fk_contest_participants_contest_id_contests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_contest_participants_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("contest_id", "user_id", name=op.f("pk_contest_participants")),
    )
    op.create_index(
        "ix_contest_participants_contest_id_score",
        "contest_participants",
        ["contest_id", "score"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contest_participants_user_id"), "contest_participants", ["user_id"], unique=False
    )
    op.create_table(
        "contest_entries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("contest_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("observation_id", sa.UUID(), nullable=False),
        sa.Column("species_id", sa.UUID(), nullable=False),
        sa.Column("points", sa.Double(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('counted', 'pending', 'disqualified')",
            name=op.f("ck_contest_entries_status"),
        ),
        sa.ForeignKeyConstraint(
            ["contest_id", "user_id"],
            ["contest_participants.contest_id", "contest_participants.user_id"],
            name=op.f("fk_contest_entries_contest_id_contest_participants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["observation_id"],
            ["observations.id"],
            name=op.f("fk_contest_entries_observation_id_observations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["species_id"],
            ["species_encyclopedia.id"],
            name=op.f("fk_contest_entries_species_id_species_encyclopedia"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contest_entries")),
        sa.UniqueConstraint(
            "contest_id",
            "observation_id",
            name=op.f("uq_contest_entries_contest_id_observation_id"),
        ),
    )
    op.create_index(
        "ix_contest_entries_contest_id_user_id",
        "contest_entries",
        ["contest_id", "user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contest_entries_observation_id"),
        "contest_entries",
        ["observation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contest_entries_species_id"), "contest_entries", ["species_id"], unique=False
    )
    op.create_table(
        "events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="draft", nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("location_name", sa.String(length=200), nullable=True),
        sa.Column(
            "location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=True,
        ),
        sa.Column("contest_id", sa.UUID(), nullable=True),
        sa.Column("cover_media_id", sa.UUID(), nullable=True),
        sa.Column(
            "winners_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("ends_at >= starts_at", name=op.f("ck_events_ends_not_before_starts")),
        sa.CheckConstraint(
            "kind IN ('field_trip', 'workshop', 'bioblitz', 'ceremony', 'online', 'other')",
            name=op.f("ck_events_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'cancelled', 'completed')",
            name=op.f("ck_events_status"),
        ),
        sa.ForeignKeyConstraint(
            ["contest_id"],
            ["contests.id"],
            name=op.f("fk_events_contest_id_contests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["media_assets.id"],
            name=op.f("fk_events_cover_media_id_media_assets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_events_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
        sa.UniqueConstraint("slug", name=op.f("uq_events_slug")),
    )
    op.create_index(op.f("ix_events_contest_id"), "events", ["contest_id"], unique=False)
    op.create_index(op.f("ix_events_cover_media_id"), "events", ["cover_media_id"], unique=False)
    op.create_index(op.f("ix_events_created_by_id"), "events", ["created_by_id"], unique=False)
    op.create_index(
        "ix_events_location", "events", ["location"], unique=False, postgresql_using="gist"
    )
    op.create_index("ix_events_status_starts_at", "events", ["status", "starts_at"], unique=False)
    op.create_table(
        "announcements",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("contest_id", sa.UUID(), nullable=True),
        sa.Column("event_id", sa.UUID(), nullable=True),
        sa.Column("is_pinned", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "expires_at IS NULL OR published_at IS NULL OR expires_at > published_at",
            name=op.f("ck_announcements_expires_after_published"),
        ),
        sa.CheckConstraint(
            "kind IN ('system', 'contest', 'event', 'maintenance')",
            name=op.f("ck_announcements_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["contest_id"],
            ["contests.id"],
            name=op.f("fk_announcements_contest_id_contests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_announcements_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_announcements_event_id_events"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
    )
    op.create_index(
        op.f("ix_announcements_contest_id"), "announcements", ["contest_id"], unique=False
    )
    op.create_index(
        op.f("ix_announcements_created_by_id"), "announcements", ["created_by_id"], unique=False
    )
    op.create_index(op.f("ix_announcements_event_id"), "announcements", ["event_id"], unique=False)
    op.create_index(
        "ix_announcements_published",
        "announcements",
        ["published_at"],
        unique=False,
        postgresql_where=sa.text("published_at IS NOT NULL"),
    )
    op.create_table(
        "event_media",
        sa.Column("event_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("caption", sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_event_media_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_assets.id"],
            name=op.f("fk_event_media_media_id_media_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("event_id", "media_id", name=op.f("pk_event_media")),
    )
    op.create_index(op.f("ix_event_media_media_id"), "event_media", ["media_id"], unique=False)

    # badges: awards (reference contests)
    op.create_table(
        "user_badges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("badge_id", sa.UUID(), nullable=False),
        sa.Column("context_key", sa.String(length=128), server_default="", nullable=False),
        sa.Column("contest_id", sa.UUID(), nullable=True),
        sa.Column("source_event_id", sa.UUID(), nullable=True),
        sa.Column(
            "awarded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["badge_id"],
            ["badges.id"],
            name=op.f("fk_user_badges_badge_id_badges"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["contest_id"],
            ["contests.id"],
            name=op.f("fk_user_badges_contest_id_contests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_badges_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_badges")),
        sa.UniqueConstraint(
            "user_id",
            "badge_id",
            "context_key",
            name=op.f("uq_user_badges_user_id_badge_id_context_key"),
        ),
    )
    op.create_index(op.f("ix_user_badges_badge_id"), "user_badges", ["badge_id"], unique=False)
    op.create_index(op.f("ix_user_badges_contest_id"), "user_badges", ["contest_id"], unique=False)
    op.create_index(
        "ix_user_badges_user_id_awarded_at", "user_badges", ["user_id", "awarded_at"], unique=False
    )

    # domain events: transactional outbox and consumer idempotency
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("event_version", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "headers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_outbox_events_attempts_non_negative")),
        sa.CheckConstraint(
            "status IN ('pending', 'published', 'dead')", name=op.f("ck_outbox_events_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
    )
    op.create_index(
        "ix_outbox_events_aggregate",
        "outbox_events",
        ["aggregate_type", "aggregate_id"],
        unique=False,
    )
    op.create_index(
        "ix_outbox_events_pending",
        "outbox_events",
        ["available_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "processed_events",
        sa.Column("consumer", sa.String(length=128), nullable=False),
        sa.Column("event_id", sa.UUID(), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("consumer", "event_id", name=op.f("pk_processed_events")),
    )
    op.create_index(
        op.f("ix_processed_events_processed_at"), "processed_events", ["processed_at"], unique=False
    )


def downgrade() -> None:
    # Reverse dependency order; a dropped table takes its indexes, constraints
    # and rows (the seed included) with it. The extensions are deliberately
    # kept: they are database-level objects provisioned with the database
    # (infra/postgres/initdb) and possibly used outside this schema, and
    # dropping them needs privileges a schema downgrade should not require.
    op.drop_table("processed_events")
    op.drop_table("outbox_events")
    op.drop_table("user_badges")
    op.drop_table("event_media")
    op.drop_table("announcements")
    op.drop_table("events")
    op.drop_table("contest_entries")
    op.drop_table("contest_participants")
    op.drop_table("contest_categories")
    op.drop_table("contests")
    op.drop_table("badges")
    op.drop_table("dm_participants")
    op.drop_table("direct_messages")
    op.drop_table("dm_conversations")
    op.drop_table("moderation_reports")
    op.drop_table("bookmarks")
    op.drop_table("comments")
    op.drop_table("likes")
    op.drop_table("post_media")
    op.drop_table("posts")
    op.drop_table("user_blocks")
    op.drop_table("follows")
    op.drop_table("notifications")
    op.drop_table("heatmap_cells")
    op.drop_table("journal_entries")
    op.drop_table("verification_logs")
    op.drop_table("observations")
    op.drop_table("media_embeddings")
    op.drop_table("media_assets")
    op.drop_table("species_media")
    op.drop_table("species_encyclopedia")
    op.drop_table("support_tickets")
    op.drop_table("user_settings")
    op.drop_table("expert_specialties")
    op.drop_table("refresh_tokens")
    op.drop_table("user_profiles")
    op.drop_table("users")
    op.drop_table("taxon_categories")
