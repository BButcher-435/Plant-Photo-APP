"""Revision 0005 (Phase 4: social, messages, settings, erasure, media lifecycle).

The round trips run against the session's migrated database: data is written
at head, the schema goes back to 0004, Phase 3 shaped rows are added with
plain SQL, and the upgrade's backfills are checked. Every new CHECK and
unique index is exercised with a violating insert inside a rolled back
transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.enums import ContentVisibility
from app.modules.media.enums import MediaPurpose
from app.modules.observations.enums import ObservationStatus
from tests.factories.auth import create_user
from tests.factories.media import insert_media_asset
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.conftest import truncate_application_tables
from tests.integration.db.helpers import (
    alembic_config,
    migrated_and_declared_catalogs,
    run_alembic,
)

pytestmark = pytest.mark.integration

NEW_INDEXES = {
    "ix_comments_post_top_level": (
        "CREATE INDEX ix_comments_post_top_level ON public.comments USING btree "
        "(post_id, created_at, id) WHERE ((parent_id IS NULL) AND (deleted_at IS NULL))"
    ),
    "ix_comments_parent_id_created_at": (
        "CREATE INDEX ix_comments_parent_id_created_at ON public.comments USING btree "
        "(parent_id, created_at, id)"
    ),
    "ix_follows_followee_status_follower": (
        "CREATE INDEX ix_follows_followee_status_follower ON public.follows USING btree "
        "(followee_id, status, follower_id)"
    ),
    "ix_follows_followers_page": (
        "CREATE INDEX ix_follows_followers_page ON public.follows USING btree "
        "(followee_id, accepted_at DESC, follower_id DESC) "
        "WHERE ((status)::text = 'accepted'::text)"
    ),
    "ix_follows_following_page": (
        "CREATE INDEX ix_follows_following_page ON public.follows USING btree "
        "(follower_id, accepted_at DESC, followee_id DESC) "
        "WHERE ((status)::text = 'accepted'::text)"
    ),
    "ix_follows_requests_page": (
        "CREATE INDEX ix_follows_requests_page ON public.follows USING btree "
        "(followee_id, created_at DESC, follower_id DESC) "
        "WHERE ((status)::text = 'pending'::text)"
    ),
    "ix_user_blocks_blocker_page": (
        "CREATE INDEX ix_user_blocks_blocker_page ON public.user_blocks USING btree "
        "(blocker_id, created_at DESC, blocked_id DESC)"
    ),
    "ix_bookmarks_user_saved_page": (
        "CREATE INDEX ix_bookmarks_user_saved_page ON public.bookmarks USING btree "
        "(user_id, created_at DESC, id DESC)"
    ),
    "uq_moderation_reports_open_user": (
        "CREATE UNIQUE INDEX uq_moderation_reports_open_user ON public.moderation_reports "
        "USING btree (reporter_id, target_type, target_id) WHERE (((source)::text = "
        "'user'::text) AND ((status)::text = ANY ((ARRAY['open'::character varying, "
        "'reviewing'::character varying])::text[])))"
    ),
    "uq_moderation_reports_open_system": (
        "CREATE UNIQUE INDEX uq_moderation_reports_open_system ON public.moderation_reports "
        "USING btree (target_type, target_id) WHERE (((source)::text = 'system'::text) AND "
        "((status)::text = ANY ((ARRAY['open'::character varying, "
        "'reviewing'::character varying])::text[])))"
    ),
    "ix_moderation_reports_queue": (
        "CREATE INDEX ix_moderation_reports_queue ON public.moderation_reports USING btree "
        "(status, priority, created_at, id)"
    ),
    "ix_moderation_reports_handled": (
        "CREATE INDEX ix_moderation_reports_handled ON public.moderation_reports USING btree "
        "(status, handled_at DESC, id DESC) WHERE (handled_at IS NOT NULL)"
    ),
    "ix_moderation_reports_target_owner_id": (
        "CREATE INDEX ix_moderation_reports_target_owner_id ON public.moderation_reports "
        "USING btree (target_owner_id)"
    ),
    "ix_user_profiles_avatar_media_id": (
        "CREATE INDEX ix_user_profiles_avatar_media_id ON public.user_profiles USING btree "
        "(avatar_media_id)"
    ),
    "ix_dm_participants_inbox": (
        "CREATE INDEX ix_dm_participants_inbox ON public.dm_participants USING btree "
        "(user_id, is_archived, last_message_at DESC, conversation_id DESC) "
        "WHERE (last_message_at IS NOT NULL)"
    ),
    "ix_users_pending_erasure": (
        "CREATE INDEX ix_users_pending_erasure ON public.users USING btree (deleted_at) "
        "WHERE (((status)::text = 'deleted'::text) AND (erased_at IS NULL))"
    ),
    "ix_media_assets_discarded": (
        "CREATE INDEX ix_media_assets_discarded ON public.media_assets USING btree "
        "(deleted_at) WHERE (((status)::text = 'deleted'::text) AND "
        "(objects_purged_at IS NULL))"
    ),
    "ix_media_assets_unattached": (
        "CREATE INDEX ix_media_assets_unattached ON public.media_assets USING btree "
        "(created_at) WHERE ((attached_at IS NULL) AND ((status)::text <> 'deleted'::text) "
        "AND ((purpose)::text = ANY ((ARRAY['post'::character varying, "
        "'message'::character varying, 'avatar'::character varying])::text[])))"
    ),
    "ix_media_assets_original_pending": (
        "CREATE INDEX ix_media_assets_original_pending ON public.media_assets USING btree "
        "(attached_at) WHERE ((attached_at IS NOT NULL) AND (original_purged_at IS NULL) "
        "AND ((purpose)::text = ANY ((ARRAY['post'::character varying, "
        "'message'::character varying, 'avatar'::character varying])::text[])))"
    ),
    "ix_support_tickets_user_page": (
        "CREATE INDEX ix_support_tickets_user_page ON public.support_tickets USING btree "
        "(user_id, created_at DESC, id DESC)"
    ),
    "uq_post_media_media_id": (
        "CREATE UNIQUE INDEX uq_post_media_media_id ON public.post_media USING btree (media_id)"
    ),
    "uq_direct_messages_conversation_id_seq": (
        "CREATE UNIQUE INDEX uq_direct_messages_conversation_id_seq ON public.direct_messages "
        "USING btree (conversation_id, seq)"
    ),
    "uq_direct_messages_sender_id_client_message_id": (
        "CREATE UNIQUE INDEX uq_direct_messages_sender_id_client_message_id ON "
        "public.direct_messages USING btree (sender_id, client_message_id)"
    ),
    "uq_direct_messages_media_id": (
        "CREATE UNIQUE INDEX uq_direct_messages_media_id ON public.direct_messages "
        "USING btree (media_id)"
    ),
}
# Indexes 0005 replaces (gone at head, back after a downgrade to 0004).
REPLACED_INDEXES = (
    "ix_post_media_media_id",
    "ix_comments_parent_id",
    "ix_follows_followee_id_status",
    "ix_bookmarks_user_id_created_at",
    "ix_moderation_reports_status_created_at",
    "ix_direct_messages_conversation_id_created_at",
    "ix_direct_messages_sender_id",
    "ix_direct_messages_media_id",
    "ix_dm_participants_last_read_message_id",
    "ix_support_tickets_user_id",
)
NEW_COLUMNS = {
    ("posts", "status"): ("character varying(32)", True),
    ("posts", "moderation_reason"): ("character varying(64)", False),
    ("posts", "revision"): ("bigint", True),
    ("posts", "edited_at"): ("timestamp with time zone", False),
    ("comments", "status"): ("character varying(32)", True),
    ("comments", "moderation_reason"): ("character varying(64)", False),
    ("moderation_reports", "source"): ("character varying(32)", True),
    ("moderation_reports", "priority"): ("smallint", True),
    ("moderation_reports", "target_owner_id"): ("uuid", False),
    ("moderation_reports", "rule_name"): ("character varying(64)", False),
    ("moderation_reports", "action"): ("character varying(32)", False),
    ("user_profiles", "avatar_media_id"): ("uuid", False),
    ("dm_conversations", "last_seq"): ("bigint", True),
    ("direct_messages", "seq"): ("bigint", True),
    ("direct_messages", "client_message_id"): ("uuid", True),
    ("dm_participants", "last_read_seq"): ("bigint", True),
    ("dm_participants", "cleared_through_seq"): ("bigint", True),
    ("dm_participants", "accepted_at"): ("timestamp with time zone", False),
    ("dm_participants", "last_message_at"): ("timestamp with time zone", False),
    ("users", "erased_at"): ("timestamp with time zone", False),
    ("media_assets", "original_purged_at"): ("timestamp with time zone", False),
    ("media_assets", "objects_purged_at"): ("timestamp with time zone", False),
    ("media_assets", "attached_at"): ("timestamp with time zone", False),
    ("support_tickets", "response"): ("character varying(5000)", False),
    ("support_tickets", "responded_at"): ("timestamp with time zone", False),
}
DROPPED_COLUMNS = (("direct_messages", "edited_at"), ("dm_participants", "last_read_message_id"))


async def _version(connection: AsyncConnection) -> str | None:
    version: str | None = await connection.scalar(
        sa.text("SELECT version_num FROM alembic_version")
    )
    return version


async def _index(connection: AsyncConnection, name: str) -> str | None:
    definition: str | None = await connection.scalar(
        sa.text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = :n"),
        {"n": name},
    )
    return definition


async def _column(connection: AsyncConnection, table: str, column: str) -> tuple[str, bool] | None:
    row = (
        await connection.execute(
            sa.text(
                "SELECT format_type(atttypid, atttypmod), attnotnull FROM pg_attribute "
                "WHERE attrelid = to_regclass(:table) AND attname = :column "
                "AND NOT attisdropped"
            ),
            {"table": f"public.{table}", "column": column},
        )
    ).first()
    return None if row is None else (str(row[0]), bool(row[1]))


def _head() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert head is not None
    return head


def test_revision_0005_follows_0004_and_is_the_head() -> None:
    script = ScriptDirectory.from_config(alembic_config())

    assert script.get_current_head() == "0005"
    revision = script.get_revision("0005")
    assert revision is not None
    assert revision.down_revision == "0004"


async def test_revision_0005_adds_its_columns_indexes_and_tables(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        indexes = {name: await _index(connection, name) for name in NEW_INDEXES}
        replaced = {name: await _index(connection, name) for name in REPLACED_INDEXES}
        columns = {key: await _column(connection, *key) for key in NEW_COLUMNS}
        dropped = {key: await _column(connection, *key) for key in DROPPED_COLUMNS}
        sync_states = await connection.scalar(
            sa.text("SELECT to_regclass('public.dm_sync_states')")
        )
        sync_events = await connection.scalar(
            sa.text("SELECT to_regclass('public.dm_sync_events')")
        )
        checks_validated = await connection.scalar(
            sa.text(
                "SELECT bool_and(convalidated) FROM pg_constraint "
                "WHERE connamespace = 'public'::regnamespace AND contype = 'c'"
            )
        )

    assert indexes == NEW_INDEXES
    assert replaced == dict.fromkeys(REPLACED_INDEXES)
    assert columns == NEW_COLUMNS
    assert dropped == dict.fromkeys(DROPPED_COLUMNS)
    assert sync_states == "dm_sync_states"
    assert sync_events == "dm_sync_events"
    # Every CHECK added NOT VALID was validated by the migration.
    assert checks_validated is True


async def _populate_at_head(session: AsyncSession) -> dict[str, Any]:
    """Accounts, an observation and media written at head (they survive the downgrade)."""
    author = await create_user(session)
    follower = await create_user(session)
    requester = await create_user(session)
    species = await create_species(session)
    observation = await create_observation(
        session,
        user_id=author.id,
        status=ObservationStatus.VERIFIED,
        species_id=species.id,
        visibility=ContentVisibility.PUBLIC,
    )
    post_media = await insert_media_asset(session, purpose=MediaPurpose.POST, owner_id=author.id)
    message_media = await insert_media_asset(
        session, purpose=MediaPurpose.MESSAGE, owner_id=follower.id
    )
    avatar_media = await insert_media_asset(
        session, purpose=MediaPurpose.AVATAR, owner_id=author.id
    )
    return {
        "author": author.id,
        "follower": follower.id,
        "requester": requester.id,
        "observation": observation.id,
        "post_media": post_media,
        "message_media": message_media,
        "avatar_media": avatar_media,
    }


async def _populate_at_0004(connection: AsyncConnection, ids: dict[str, Any]) -> dict[str, Any]:
    """Phase 3 shaped social and messaging rows, written with 0004's schema."""
    start = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
    low, high = sorted([ids["author"], ids["follower"]])
    rows = {
        **ids,
        "share": uuid.uuid4(),
        "note": uuid.uuid4(),
        "ineligible": uuid.uuid4(),
        "deleted": uuid.uuid4(),
        "photo": uuid.uuid4(),
        "conversation": uuid.uuid4(),
        "first": uuid.uuid4(),
        "second": uuid.uuid4(),
        "third": uuid.uuid4(),
        "report": uuid.uuid4(),
        "low": low,
        "high": high,
        "t1": start,
        "t2": start + timedelta(minutes=5),
        "t3": start + timedelta(minutes=10),
        "follow_at": start - timedelta(days=3),
        "stale": start - timedelta(days=2),
    }
    statements = [
        # posts: a share post, a note, a moderated (ineligible) note, a deleted note, a photo post
        "INSERT INTO posts (id, author_id, kind, observation_id, body, visibility) VALUES "
        "(:share, :author, 'observation', :observation, NULL, 'public')",
        "INSERT INTO posts (id, author_id, kind, body) VALUES (:note, :author, 'note', 'Not')",
        "INSERT INTO posts (id, author_id, kind, body, is_feed_eligible) VALUES "
        "(:ineligible, :author, 'note', 'Gizli', false)",
        "INSERT INTO posts (id, author_id, kind, body, deleted_at) VALUES "
        "(:deleted, :author, 'note', 'Silindi', now())",
        "INSERT INTO posts (id, author_id, kind, body) VALUES (:photo, :author, 'photo', NULL)",
        "INSERT INTO post_media (post_id, media_id, position) VALUES (:photo, :post_media, 0)",
        # follows: accepted without accepted_at, pending with a stale accepted_at, accepted
        "INSERT INTO follows (follower_id, followee_id, status, accepted_at, created_at) VALUES "
        "(:follower, :author, 'accepted', NULL, :follow_at)",
        "INSERT INTO follows (follower_id, followee_id, status, accepted_at) VALUES "
        "(:requester, :author, 'pending', :stale)",
        "INSERT INTO follows (follower_id, followee_id, status, accepted_at) VALUES "
        "(:author, :follower, 'accepted', :stale)",
        # a conversation with three messages and the author's read marker on the second
        "INSERT INTO dm_conversations (id, user_low_id, user_high_id, last_message_at) VALUES "
        "(:conversation, :low, :high, :t3)",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, created_at) "
        "VALUES (:first, :conversation, :author, 'text', 'Merhaba', :t1)",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, media_id, created_at) "
        "VALUES (:second, :conversation, :follower, 'image', :message_media, :t2)",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, created_at) "
        "VALUES (:third, :conversation, :author, 'text', 'Görüşürüz', :t3)",
        "INSERT INTO dm_participants (conversation_id, user_id, last_read_message_id) VALUES "
        "(:conversation, :author, :second)",
        "INSERT INTO dm_participants (conversation_id, user_id, unread_count) VALUES "
        "(:conversation, :follower, 1)",
        # a report resolved before Phase 4 (no action column yet)
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "status) VALUES (:report, :follower, 'post', :note, 'spam', 'actioned')",
    ]
    for statement in statements:
        await connection.execute(sa.text(statement), rows)
    return rows


async def test_revision_0005_upgrade_backfills_phase3_data(
    engine: AsyncEngine, settings: Settings
) -> None:
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            ids = await _populate_at_head(session)
        try:
            await run_alembic(command.downgrade, "0004")
            async with engine.begin() as connection:
                version_after_downgrade = await _version(connection)
                rows = await _populate_at_0004(connection, ids)
        finally:
            await run_alembic(command.upgrade, "head")

        async with engine.connect() as connection:
            version_after_upgrade = await _version(connection)
            posts = dict(
                (
                    await connection.execute(
                        sa.text(
                            "SELECT id, (status, moderation_reason, revision, is_feed_eligible) "
                            "FROM posts WHERE author_id = :author"
                        ),
                        rows,
                    )
                ).all()
            )
            follows = {
                (follower, followee): accepted_at
                for follower, followee, accepted_at in (
                    await connection.execute(
                        sa.text("SELECT follower_id, followee_id, accepted_at FROM follows")
                    )
                ).all()
            }
            counters = {
                user_id: (followers, following, posts_count)
                for user_id, followers, following, posts_count in (
                    await connection.execute(
                        sa.text(
                            "SELECT user_id, follower_count, following_count, post_count "
                            "FROM user_profiles"
                        )
                    )
                ).all()
            }
            messages = (
                await connection.execute(
                    sa.text(
                        "SELECT id, seq, client_message_id FROM direct_messages "
                        "WHERE conversation_id = :conversation ORDER BY seq"
                    ),
                    rows,
                )
            ).all()
            last_seq = await connection.scalar(
                sa.text("SELECT last_seq FROM dm_conversations WHERE id = :conversation"), rows
            )
            participants = {
                user_id: (read_seq, cleared, accepted_at, last_message_at)
                for user_id, read_seq, cleared, accepted_at, last_message_at in (
                    await connection.execute(
                        sa.text(
                            "SELECT user_id, last_read_seq, cleared_through_seq, accepted_at, "
                            "last_message_at FROM dm_participants "
                            "WHERE conversation_id = :conversation"
                        ),
                        rows,
                    )
                ).all()
            }
            attached = dict(
                (
                    await connection.execute(
                        sa.text(
                            "SELECT id, attached_at = created_at FROM media_assets "
                            "WHERE id IN (:post_media, :message_media, :avatar_media)"
                        ),
                        rows,
                    )
                ).all()
            )
            avatar_attached = await connection.scalar(
                sa.text("SELECT attached_at FROM media_assets WHERE id = :avatar_media"), rows
            )
            report = (
                await connection.execute(
                    sa.text(
                        "SELECT source, priority, action, handled_at IS NOT NULL, rule_name "
                        "FROM moderation_reports WHERE id = :report"
                    ),
                    rows,
                )
            ).one()
    finally:
        await truncate_application_tables(settings)

    assert version_after_downgrade == "0004"
    assert version_after_upgrade == _head()
    # item 3: moderated posts become ``removed`` by a moderator
    assert posts[rows["share"]] == ("published", None, 0, True)
    assert posts[rows["note"]] == ("published", None, 0, True)
    assert posts[rows["ineligible"]] == ("removed", "moderator", 0, False)
    assert posts[rows["photo"]] == ("published", None, 0, True)
    # item 8: accepted edges get their creation time, pending ones none
    assert follows[(rows["follower"], rows["author"])] == rows["follow_at"]
    assert follows[(rows["requester"], rows["author"])] is None
    assert follows[(rows["author"], rows["follower"])] == rows["stale"]
    # item 18: exact counters (the pending request and the removed/deleted posts do not count)
    assert counters[rows["author"]] == (1, 1, 3)
    assert counters[rows["follower"]] == (1, 1, 0)
    assert counters[rows["requester"]] == (0, 0, 0)
    # item 20: sequences in history order, every message gets a client id
    assert [(message_id, seq) for message_id, seq, _ in messages] == [
        (rows["first"], 1),
        (rows["second"], 2),
        (rows["third"], 3),
    ]
    assert len({client_id for _, _, client_id in messages}) == 3
    # item 23
    assert last_seq == 3
    # item 25: read markers, inbox order and acceptance from the history
    assert participants[rows["author"]] == (2, 0, rows["t1"], rows["t3"])
    assert participants[rows["follower"]] == (0, 0, rows["t2"], rows["t3"])
    # attached_at: media referenced by a post or a message
    assert attached[rows["post_media"]] is True
    assert attached[rows["message_media"]] is True
    assert avatar_attached is None
    # resolved reports get an action and a handling time
    assert report == ("user", 3, "remove_content", True, None)


async def test_revision_0005_downgrade_drops_new_kinds_and_restores_read_markers(
    engine: AsyncEngine, settings: Settings
) -> None:
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            first = await create_user(session)
            second = await create_user(session)
        low, high = sorted([first.id, second.id])
        params: dict[str, Any] = {
            "first": first.id,
            "second": second.id,
            "low": low,
            "high": high,
            "conversation": uuid.uuid4(),
            "m1": uuid.uuid4(),
            "m2": uuid.uuid4(),
        }
        async with engine.begin() as connection:
            for statement in (
                "INSERT INTO notifications (id, user_id, kind, dedupe_key) VALUES "
                "(gen_random_uuid(), :first, 'follow_accepted', 'a'), "
                "(gen_random_uuid(), :first, 'comment_replied', 'b'), "
                "(gen_random_uuid(), :first, 'support_ticket_answered', 'c'), "
                "(gen_random_uuid(), :first, 'new_follower', 'd')",
                "INSERT INTO dm_conversations (id, user_low_id, user_high_id, last_seq) VALUES "
                "(:conversation, :low, :high, 2)",
                # Sent one after the other: the upgrade numbers messages by
                # (created_at, id), so the random ids never decide the order.
                "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, seq, "
                "client_message_id, created_at) VALUES "
                "(:m1, :conversation, :second, 'text', 'Bir', 1, gen_random_uuid(), "
                "now() - interval '1 minute'), "
                "(:m2, :conversation, :second, 'text', 'İki', 2, gen_random_uuid(), now())",
                "INSERT INTO dm_participants (conversation_id, user_id, last_read_seq) VALUES "
                "(:conversation, :first, 2), (:conversation, :second, 0)",
            ):
                await connection.execute(sa.text(statement), params)
        try:
            await run_alembic(command.downgrade, "0004")
            async with engine.connect() as connection:
                kinds_after_downgrade = sorted(
                    await connection.scalars(
                        sa.text("SELECT kind FROM notifications WHERE user_id = :first"), params
                    )
                )
                markers_after_downgrade = dict(
                    (
                        await connection.execute(
                            sa.text(
                                "SELECT user_id, last_read_message_id FROM dm_participants "
                                "WHERE conversation_id = :conversation"
                            ),
                            params,
                        )
                    ).all()
                )
        finally:
            await run_alembic(command.upgrade, "head")

        async with engine.connect() as connection:
            seqs_after_upgrade = dict(
                (
                    await connection.execute(
                        sa.text(
                            "SELECT user_id, last_read_seq FROM dm_participants "
                            "WHERE conversation_id = :conversation"
                        ),
                        params,
                    )
                ).all()
            )
    finally:
        await truncate_application_tables(settings)

    assert kinds_after_downgrade == ["new_follower"]
    assert markers_after_downgrade == {first.id: params["m2"], second.id: None}
    assert seqs_after_upgrade == {first.id: 2, second.id: 0}


async def test_revision_0005_round_trip_leaves_the_models_ddl(engine: AsyncEngine) -> None:
    try:
        await run_alembic(command.downgrade, "0004")
    finally:
        await run_alembic(command.upgrade, "head")

    migrated, declared = await migrated_and_declared_catalogs(engine)

    assert all(migrated.values())
    assert declared == migrated


# --- Constraints ------------------------------------------------------------------------


@asynccontextmanager
async def _violates(session: AsyncSession, constraint: str) -> AsyncIterator[None]:
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        async with session.begin_nested():
            yield


async def _base_rows(session: AsyncSession) -> dict[str, Any]:
    """Two users, a post, a comment, a media asset and a conversation (rolled back)."""
    ids: dict[str, Any] = {
        "u1": uuid.uuid4(),
        "u2": uuid.uuid4(),
        "post": uuid.uuid4(),
        "comment": uuid.uuid4(),
        "media": uuid.uuid4(),
        "conversation": uuid.uuid4(),
        "message": uuid.uuid4(),
        "client": uuid.uuid4(),
    }
    ids["low"], ids["high"] = sorted([ids["u1"], ids["u2"]])
    for statement in (
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(:u1, 'm5-a@example.org', 'x'), (:u2, 'm5-b@example.org', 'x')",
        "INSERT INTO posts (id, author_id, kind, body) VALUES (:post, :u1, 'note', 'Not')",
        "INSERT INTO comments (id, post_id, author_id, body) VALUES (:comment, :post, :u2, 'Yo')",
        "INSERT INTO media_assets (id, owner_id, purpose, bucket, object_key, content_type) "
        "VALUES (:media, :u1, 'post', 'b', 'ingested/m5', 'image/jpeg')",
        "INSERT INTO dm_conversations (id, user_low_id, user_high_id, last_seq) VALUES "
        "(:conversation, :low, :high, 1)",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, seq, "
        "client_message_id) VALUES (:message, :conversation, :u1, 'text', 'Selam', 1, :client)",
        "INSERT INTO dm_participants (conversation_id, user_id) VALUES (:conversation, :u1)",
    ):
        await session.execute(sa.text(statement), ids)
    return ids


VIOLATIONS: list[tuple[str, str]] = [
    (
        "ck_posts_status",
        "INSERT INTO posts (author_id, id, kind, body, status, is_feed_eligible) "
        "VALUES (:u1, gen_random_uuid(), 'note', 'x', 'hidden', false)",
    ),
    (
        "ck_posts_feed_eligible_status",
        "INSERT INTO posts (author_id, id, kind, body, status) "
        "VALUES (:u1, gen_random_uuid(), 'note', 'x', 'held')",
    ),
    (
        "ck_posts_moderation_reason_state",
        "INSERT INTO posts (author_id, id, kind, body, moderation_reason) "
        "VALUES (:u1, gen_random_uuid(), 'note', 'x', 'spam')",
    ),
    (
        "ck_posts_revision_non_negative",
        "UPDATE posts SET revision = -1 WHERE id = :post",
    ),
    (
        "uq_post_media_media_id",
        "INSERT INTO post_media (post_id, media_id, position) VALUES (:post, :media, 0); "
        "INSERT INTO posts (id, author_id, kind) VALUES ('00000000-0000-7000-8000-000000000005', "
        ":u1, 'photo'); INSERT INTO post_media (post_id, media_id, position) VALUES "
        "('00000000-0000-7000-8000-000000000005', :media, 0)",
    ),
    ("ck_comments_status", "UPDATE comments SET status = 'gone' WHERE id = :comment"),
    (
        "ck_comments_moderation_reason_state",
        "UPDATE comments SET moderation_reason = 'spam' WHERE id = :comment",
    ),
    ("ck_comments_not_own_parent", "UPDATE comments SET parent_id = id WHERE id = :comment"),
    (
        "ck_follows_accepted_at_status",
        "INSERT INTO follows (follower_id, followee_id, status) VALUES (:u1, :u2, 'accepted')",
    ),
    (
        "ck_moderation_reports_priority_range",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "priority) VALUES (gen_random_uuid(), :u1, 'post', :post, 'spam', 4)",
    ),
    (
        "ck_moderation_reports_rule_name_source",
        "INSERT INTO moderation_reports (id, target_type, target_id, reason, source) "
        "VALUES (gen_random_uuid(), 'post', :post, 'spam', 'system')",
    ),
    (
        "ck_moderation_reports_resolution",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "status) VALUES (gen_random_uuid(), :u1, 'post', :post, 'spam', 'dismissed')",
    ),
    (
        "ck_moderation_reports_system_reporter",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "source, rule_name) VALUES (gen_random_uuid(), :u1, 'post', :post, 'spam', 'system', "
        "'blocked_terms')",
    ),
    (
        "ck_moderation_reports_action",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "status, action, handled_at) VALUES (gen_random_uuid(), :u1, 'post', :post, 'spam', "
        "'actioned', 'delete', now())",
    ),
    (
        "uq_moderation_reports_open_user",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason) "
        "VALUES (gen_random_uuid(), :u1, 'post', :post, 'spam'), "
        "(gen_random_uuid(), :u1, 'post', :post, 'harassment')",
    ),
    (
        "uq_moderation_reports_open_system",
        "INSERT INTO moderation_reports (id, target_type, target_id, reason, source, rule_name) "
        "VALUES (gen_random_uuid(), 'post', :post, 'spam', 'system', 'a'), "
        "(gen_random_uuid(), 'post', :post, 'spam', 'system', 'b')",
    ),
    (
        "ck_notifications_kind",
        "INSERT INTO notifications (id, user_id, kind) VALUES "
        "(gen_random_uuid(), :u1, 'mentioned')",
    ),
    (
        "ck_dm_conversations_last_seq_non_negative",
        "UPDATE dm_conversations SET last_seq = -1 WHERE id = :conversation",
    ),
    ("ck_direct_messages_seq_positive", "UPDATE direct_messages SET seq = 0 WHERE id = :message"),
    (
        "uq_direct_messages_conversation_id_seq",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, seq, "
        "client_message_id) VALUES (gen_random_uuid(), :conversation, :u2, 'text', 'x', 1, "
        "gen_random_uuid())",
    ),
    (
        "uq_direct_messages_sender_id_client_message_id",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, body, seq, "
        "client_message_id) VALUES (gen_random_uuid(), :conversation, :u1, 'text', 'x', 2, "
        ":client)",
    ),
    (
        "uq_direct_messages_media_id",
        "INSERT INTO direct_messages (id, conversation_id, sender_id, kind, media_id, seq, "
        "client_message_id) VALUES (gen_random_uuid(), :conversation, :u1, 'image', :media, 2, "
        "gen_random_uuid()), (gen_random_uuid(), :conversation, :u1, 'image', :media, 3, "
        "gen_random_uuid())",
    ),
    (
        "ck_dm_participants_seqs_non_negative",
        "UPDATE dm_participants SET last_read_seq = -1, cleared_through_seq = -1 "
        "WHERE user_id = :u1",
    ),
    (
        "ck_dm_participants_read_covers_cleared",
        "UPDATE dm_participants SET cleared_through_seq = 1 WHERE user_id = :u1",
    ),
    (
        "ck_dm_sync_states_purge_bounds",
        "INSERT INTO dm_sync_states (user_id, last_seq, purged_through_seq) VALUES (:u1, 1, 2)",
    ),
    (
        "ck_dm_sync_events_message_has_id",
        "INSERT INTO dm_sync_events (user_id, seq, kind, conversation_id) "
        "VALUES (:u1, 1, 'message', :conversation)",
    ),
    (
        "ck_dm_sync_events_kind",
        "INSERT INTO dm_sync_events (user_id, seq, kind, conversation_id) "
        "VALUES (:u1, 1, 'typing', :conversation)",
    ),
    ("ck_users_erased_only_when_deleted", "UPDATE users SET erased_at = now() WHERE id = :u1"),
    (
        "ck_media_assets_objects_purged_when_deleted",
        "UPDATE media_assets SET objects_purged_at = now() WHERE id = :media",
    ),
    (
        "ck_support_tickets_response_consistent",
        "INSERT INTO support_tickets (id, user_id, category, subject, body, response) VALUES "
        "(gen_random_uuid(), :u1, 'bug', 'Konu', 'Gövde metni', 'Cevap')",
    ),
]


@pytest.mark.parametrize(("constraint", "statement"), VIOLATIONS, ids=[v[0] for v in VIOLATIONS])
async def test_revision_0005_constraints_reject_inconsistent_rows(
    db_session: AsyncSession, constraint: str, statement: str
) -> None:
    ids = await _base_rows(db_session)

    async with _violates(db_session, constraint):
        for part in statement.split("; "):
            await db_session.execute(sa.text(part), ids)


async def test_revision_0005_constraints_accept_consistent_rows(db_session: AsyncSession) -> None:
    ids = await _base_rows(db_session)

    for statement in (
        "INSERT INTO posts (id, author_id, kind, body, status, is_feed_eligible, "
        "moderation_reason, revision, edited_at) VALUES (gen_random_uuid(), :u1, 'note', 'x', "
        "'held', false, 'review', 3, now())",
        "INSERT INTO follows (follower_id, followee_id, status) VALUES (:u1, :u2, 'pending')",
        "INSERT INTO follows (follower_id, followee_id, status, accepted_at) VALUES "
        "(:u2, :u1, 'accepted', now())",
        "INSERT INTO moderation_reports (id, target_type, target_id, reason, source, rule_name, "
        "priority, target_owner_id) VALUES (gen_random_uuid(), 'post', :post, 'spam', "
        "'system', 'link_limit', 3, :u1)",
        "INSERT INTO moderation_reports (id, reporter_id, target_type, target_id, reason, "
        "status, action, handled_at, handled_by_id) VALUES (gen_random_uuid(), :u2, 'post', "
        ":post, 'spam', 'actioned', 'remove_content', now(), :u1)",
        "INSERT INTO notifications (id, user_id, kind) VALUES "
        "(gen_random_uuid(), :u1, 'follow_accepted'), (gen_random_uuid(), :u1, "
        "'comment_replied'), (gen_random_uuid(), :u1, 'support_ticket_answered')",
        "INSERT INTO dm_sync_states (user_id, last_seq, purged_through_seq) VALUES (:u1, 2, 1)",
        "INSERT INTO dm_sync_events (user_id, seq, kind, conversation_id, message_id) VALUES "
        "(:u1, 1, 'message', :conversation, :message), (:u1, 2, 'read', :conversation, NULL)",
        "INSERT INTO support_tickets (id, user_id, category, subject, body, response, "
        "responded_at) VALUES (gen_random_uuid(), :u1, 'bug', 'Konu', 'Gövde', 'Cevap', now())",
        "UPDATE media_assets SET status = 'deleted', deleted_at = now(), "
        "objects_purged_at = now(), attached_at = now() WHERE id = :media",
        "UPDATE users SET status = 'deleted', email = NULL, password_hash = NULL, "
        "deleted_at = now(), erased_at = now() WHERE id = :u2",
    ):
        await db_session.execute(sa.text(statement), ids)
    await db_session.flush()
