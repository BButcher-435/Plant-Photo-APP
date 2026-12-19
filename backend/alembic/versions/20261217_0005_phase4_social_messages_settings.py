"""Phase 4: social, messages, settings, account erasure and media lifecycle.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17 12:00:00.000000+00:00

* ``posts``: moderation ``status`` (``published``/``held``/``removed``, tied to
  ``is_feed_eligible`` by a CHECK), ``moderation_reason``, ``revision`` (the
  feed hash guard) and ``edited_at``. Ineligible posts are backfilled as
  ``removed`` by a moderator.
* ``post_media``: a media asset belongs to at most one post
  (``uq_post_media_media_id`` replaces ``ix_post_media_media_id``).
* ``comments``: moderation ``status`` and ``moderation_reason``, no comment is
  its own parent, keyset indexes for top-level comments and replies.
* ``follows``: ``accepted_at`` is set exactly for accepted edges (backfilled),
  the fan-out index ``ix_follows_followee_status_follower`` and the follower,
  following and request page indexes replace ``ix_follows_followee_id_status``.
* ``user_blocks``, ``bookmarks``, ``support_tickets``: keyset page indexes.
* ``moderation_reports``: ``source`` (user or system), ``priority``,
  ``target_owner_id``, ``rule_name`` and ``action``, resolution consistency
  CHECKs, one open report per reporter and target (and per target for system
  reports), the queue and handled-history indexes.
* ``notifications``: the ``follow_accepted``, ``comment_replied`` and
  ``support_ticket_answered`` kinds.
* ``user_profiles``: ``avatar_media_id``; the follower, following and post
  counters are backfilled from the source tables.
* Messaging: per-conversation message sequences (``direct_messages.seq``,
  ``dm_conversations.last_seq``), idempotent sends
  (``client_message_id``), sequence-based read markers and the "cleared for
  me" point, acceptance and inbox order on ``dm_participants`` (backfilled),
  ``direct_messages.edited_at`` and ``dm_participants.last_read_message_id``
  dropped; the per-user sync log tables ``dm_sync_states`` and
  ``dm_sync_events``.
* ``users.erased_at`` (account erasure completed) with the sweep index.
* ``media_assets``: ``original_purged_at``, ``objects_purged_at`` and
  ``attached_at`` (backfilled for media referenced by posts and messages) with
  the media GC indexes.
* ``support_tickets``: the moderator's ``response`` and ``responded_at``.

CHECK constraints on existing tables are added ``NOT VALID`` and validated
right after their backfill, so the scan that validates them takes only a
``SHARE UPDATE EXCLUSIVE`` lock. The social and messaging tables hold only
Phase 3 observation share posts and test data, and there is no production
data yet, so the index builds are plain (transactional) ones.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of the enum values (in enum order, as the models render them).
CONTENT_STATUSES = ("published", "held", "removed")
REPORT_SOURCES = ("user", "system")
MODERATION_ACTIONS = ("dismiss", "remove_content", "ban_user")
SYNC_EVENT_KINDS = ("message", "read", "conversation")
PHASE3_NOTIFICATION_KINDS = (
    "observation_verified",
    "observation_rejected",
    "observation_in_review",
    "new_follower",
    "follow_request",
    "post_liked",
    "post_commented",
    "badge_awarded",
    "contest_result",
    "message_received",
    "announcement",
)
NOTIFICATION_KINDS = (
    "observation_verified",
    "observation_rejected",
    "observation_in_review",
    "new_follower",
    "follow_request",
    "follow_accepted",
    "post_liked",
    "post_commented",
    "comment_replied",
    "badge_awarded",
    "contest_result",
    "message_received",
    "announcement",
    "support_ticket_answered",
)
NEW_NOTIFICATION_KINDS = tuple(sorted(set(NOTIFICATION_KINDS) - set(PHASE3_NOTIFICATION_KINDS)))
MODERATION_REASON_STATE = "moderation_reason IS NULL OR status <> 'published'"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _add_check(table: str, name: str, condition: str) -> None:
    """Add a CHECK without a full-table lock while scanning: NOT VALID, then VALIDATE."""
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({condition}) NOT VALID")
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _timestamp(name: str) -> sa.Column[sa.DateTime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _counter(name: str) -> sa.Column[sa.BigInteger]:
    return sa.Column(name, sa.BigInteger(), server_default=sa.text("0"), nullable=False)


def upgrade() -> None:
    _upgrade_social()
    _upgrade_notifications_and_profiles()
    _upgrade_messages()
    _upgrade_account_media_support()


def _upgrade_social() -> None:
    # posts
    op.add_column(
        "posts",
        sa.Column(
            "status", sa.String(length=32), server_default=CONTENT_STATUSES[0], nullable=False
        ),
    )
    op.add_column("posts", sa.Column("moderation_reason", sa.String(length=64), nullable=True))
    op.add_column("posts", _counter("revision"))
    op.add_column("posts", _timestamp("edited_at"))
    op.execute(
        "UPDATE posts SET status = 'removed', moderation_reason = 'moderator' "
        "WHERE NOT is_feed_eligible"
    )
    _add_check("posts", "ck_posts_status", _in("status", CONTENT_STATUSES))
    _add_check(
        "posts", "ck_posts_feed_eligible_status", "is_feed_eligible = (status = 'published')"
    )
    _add_check("posts", "ck_posts_moderation_reason_state", MODERATION_REASON_STATE)
    _add_check("posts", "ck_posts_revision_non_negative", "revision >= 0")

    # post_media
    op.drop_index("ix_post_media_media_id", table_name="post_media")
    op.create_unique_constraint(op.f("uq_post_media_media_id"), "post_media", ["media_id"])

    # comments
    op.add_column(
        "comments",
        sa.Column(
            "status", sa.String(length=32), server_default=CONTENT_STATUSES[0], nullable=False
        ),
    )
    op.add_column("comments", sa.Column("moderation_reason", sa.String(length=64), nullable=True))
    _add_check("comments", "ck_comments_status", _in("status", CONTENT_STATUSES))
    _add_check("comments", "ck_comments_moderation_reason_state", MODERATION_REASON_STATE)
    _add_check("comments", "ck_comments_not_own_parent", "parent_id IS NULL OR parent_id <> id")
    op.create_index(
        "ix_comments_post_top_level",
        "comments",
        ["post_id", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text("parent_id IS NULL AND deleted_at IS NULL"),
    )
    op.drop_index("ix_comments_parent_id", table_name="comments")
    op.create_index(
        "ix_comments_parent_id_created_at",
        "comments",
        ["parent_id", "created_at", "id"],
        unique=False,
    )

    # follows
    op.execute(
        "UPDATE follows SET accepted_at = created_at "
        "WHERE status = 'accepted' AND accepted_at IS NULL"
    )
    op.execute(
        "UPDATE follows SET accepted_at = NULL WHERE status = 'pending' AND accepted_at IS NOT NULL"
    )
    _add_check(
        "follows",
        "ck_follows_accepted_at_status",
        "(status = 'accepted') = (accepted_at IS NOT NULL)",
    )
    op.drop_index("ix_follows_followee_id_status", table_name="follows")
    op.create_index(
        "ix_follows_followee_status_follower",
        "follows",
        ["followee_id", "status", "follower_id"],
        unique=False,
    )
    op.create_index(
        "ix_follows_followers_page",
        "follows",
        ["followee_id", sa.text("accepted_at DESC"), sa.text("follower_id DESC")],
        unique=False,
        postgresql_where=sa.text("status = 'accepted'"),
    )
    op.create_index(
        "ix_follows_following_page",
        "follows",
        ["follower_id", sa.text("accepted_at DESC"), sa.text("followee_id DESC")],
        unique=False,
        postgresql_where=sa.text("status = 'accepted'"),
    )
    op.create_index(
        "ix_follows_requests_page",
        "follows",
        ["followee_id", sa.text("created_at DESC"), sa.text("follower_id DESC")],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )

    # user_blocks, bookmarks
    op.create_index(
        "ix_user_blocks_blocker_page",
        "user_blocks",
        ["blocker_id", sa.text("created_at DESC"), sa.text("blocked_id DESC")],
        unique=False,
    )
    op.drop_index("ix_bookmarks_user_id_created_at", table_name="bookmarks")
    op.create_index(
        "ix_bookmarks_user_saved_page",
        "bookmarks",
        ["user_id", sa.text("created_at DESC"), sa.text("id DESC")],
        unique=False,
    )

    # moderation_reports
    op.add_column(
        "moderation_reports",
        sa.Column("source", sa.String(length=32), server_default=REPORT_SOURCES[0], nullable=False),
    )
    op.add_column(
        "moderation_reports",
        sa.Column("priority", sa.SmallInteger(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column("moderation_reports", sa.Column("target_owner_id", sa.UUID(), nullable=True))
    op.add_column("moderation_reports", sa.Column("rule_name", sa.String(length=64), nullable=True))
    op.add_column("moderation_reports", sa.Column("action", sa.String(length=32), nullable=True))
    op.create_foreign_key(
        op.f("fk_moderation_reports_target_owner_id_users"),
        "moderation_reports",
        "users",
        ["target_owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_moderation_reports_target_owner_id",
        "moderation_reports",
        ["target_owner_id"],
        unique=False,
    )
    # Reports resolved before Phase 4 carry no action: derive it from the status.
    op.execute(
        "UPDATE moderation_reports SET "
        "action = CASE status WHEN 'actioned' THEN 'remove_content' ELSE 'dismiss' END, "
        "handled_at = coalesce(handled_at, updated_at) "
        "WHERE status IN ('actioned', 'dismissed')"
    )
    _add_check("moderation_reports", "ck_moderation_reports_source", _in("source", REPORT_SOURCES))
    _add_check(
        "moderation_reports", "ck_moderation_reports_action", _in("action", MODERATION_ACTIONS)
    )
    _add_check(
        "moderation_reports", "ck_moderation_reports_priority_range", "priority BETWEEN 0 AND 3"
    )
    _add_check(
        "moderation_reports",
        "ck_moderation_reports_rule_name_source",
        "(source = 'system') = (rule_name IS NOT NULL)",
    )
    _add_check(
        "moderation_reports",
        "ck_moderation_reports_resolution",
        "(status IN ('actioned', 'dismissed')) = (action IS NOT NULL AND handled_at IS NOT NULL)",
    )
    _add_check(
        "moderation_reports",
        "ck_moderation_reports_system_reporter",
        "source = 'user' OR reporter_id IS NULL",
    )
    op.create_index(
        "uq_moderation_reports_open_user",
        "moderation_reports",
        ["reporter_id", "target_type", "target_id"],
        unique=True,
        postgresql_where=sa.text("source = 'user' AND status IN ('open', 'reviewing')"),
    )
    op.create_index(
        "uq_moderation_reports_open_system",
        "moderation_reports",
        ["target_type", "target_id"],
        unique=True,
        postgresql_where=sa.text("source = 'system' AND status IN ('open', 'reviewing')"),
    )
    op.drop_index("ix_moderation_reports_status_created_at", table_name="moderation_reports")
    op.create_index(
        "ix_moderation_reports_queue",
        "moderation_reports",
        ["status", "priority", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_moderation_reports_handled",
        "moderation_reports",
        ["status", sa.text("handled_at DESC"), sa.text("id DESC")],
        unique=False,
        postgresql_where=sa.text("handled_at IS NOT NULL"),
    )


def _upgrade_notifications_and_profiles() -> None:
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    _add_check("notifications", "ck_notifications_kind", _in("kind", NOTIFICATION_KINDS))

    op.add_column("user_profiles", sa.Column("avatar_media_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_user_profiles_avatar_media_id_media_assets"),
        "user_profiles",
        "media_assets",
        ["avatar_media_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_user_profiles_avatar_media_id", "user_profiles", ["avatar_media_id"], unique=False
    )
    # Exact counters from the source tables (observation and species counts stay unmaintained).
    op.execute(
        """
        UPDATE user_profiles AS profile SET
            follower_count = (
                SELECT count(*) FROM follows
                WHERE follows.followee_id = profile.user_id AND follows.status = 'accepted'
            ),
            following_count = (
                SELECT count(*) FROM follows
                WHERE follows.follower_id = profile.user_id AND follows.status = 'accepted'
            ),
            post_count = (
                SELECT count(*) FROM posts
                WHERE posts.author_id = profile.user_id
                  AND posts.deleted_at IS NULL AND posts.status = 'published'
            )
        """
    )


def _upgrade_messages() -> None:
    # dm_conversations: the newest message's sequence
    op.add_column("dm_conversations", _counter("last_seq"))

    # direct_messages: sequences and client ids, backfilled in history order
    op.add_column("direct_messages", sa.Column("seq", sa.BigInteger(), nullable=True))
    op.add_column("direct_messages", sa.Column("client_message_id", sa.UUID(), nullable=True))
    op.execute(
        """
        UPDATE direct_messages AS message SET seq = numbered.seq,
            client_message_id = gen_random_uuid()
        FROM (
            SELECT id, row_number() OVER (
                PARTITION BY conversation_id ORDER BY created_at, id
            ) AS seq
            FROM direct_messages
        ) AS numbered
        WHERE numbered.id = message.id
        """
    )
    op.alter_column("direct_messages", "seq", nullable=False)
    op.alter_column("direct_messages", "client_message_id", nullable=False)
    _add_check("direct_messages", "ck_direct_messages_seq_positive", "seq > 0")
    op.drop_column("direct_messages", "edited_at")
    op.drop_index("ix_direct_messages_conversation_id_created_at", table_name="direct_messages")
    op.drop_index("ix_direct_messages_sender_id", table_name="direct_messages")
    op.drop_index("ix_direct_messages_media_id", table_name="direct_messages")
    op.create_unique_constraint(
        op.f("uq_direct_messages_conversation_id_seq"),
        "direct_messages",
        ["conversation_id", "seq"],
    )
    op.create_unique_constraint(
        op.f("uq_direct_messages_sender_id_client_message_id"),
        "direct_messages",
        ["sender_id", "client_message_id"],
    )
    op.create_unique_constraint(
        op.f("uq_direct_messages_media_id"), "direct_messages", ["media_id"]
    )
    op.execute(
        "UPDATE dm_conversations AS conversation SET last_seq = latest.seq "
        "FROM (SELECT conversation_id, max(seq) AS seq FROM direct_messages "
        "GROUP BY conversation_id) AS latest "
        "WHERE latest.conversation_id = conversation.id"
    )
    _add_check("dm_conversations", "ck_dm_conversations_last_seq_non_negative", "last_seq >= 0")

    # dm_participants: sequence read markers, acceptance and inbox order
    op.add_column("dm_participants", _counter("last_read_seq"))
    op.add_column("dm_participants", _counter("cleared_through_seq"))
    op.add_column("dm_participants", _timestamp("accepted_at"))
    op.add_column("dm_participants", _timestamp("last_message_at"))
    op.execute(
        """
        UPDATE dm_participants AS participant SET
            last_read_seq = coalesce((
                SELECT message.seq FROM direct_messages AS message
                WHERE message.id = participant.last_read_message_id
            ), 0),
            last_message_at = (
                SELECT conversation.last_message_at FROM dm_conversations AS conversation
                WHERE conversation.id = participant.conversation_id
            ),
            accepted_at = (
                SELECT min(message.created_at) FROM direct_messages AS message
                WHERE message.conversation_id = participant.conversation_id
                  AND message.sender_id = participant.user_id
            )
        """
    )
    _add_check(
        "dm_participants",
        "ck_dm_participants_seqs_non_negative",
        "last_read_seq >= 0 AND cleared_through_seq >= 0",
    )
    _add_check(
        "dm_participants",
        "ck_dm_participants_read_covers_cleared",
        "last_read_seq >= cleared_through_seq",
    )
    op.drop_index("ix_dm_participants_last_read_message_id", table_name="dm_participants")
    op.drop_constraint(
        op.f("fk_dm_participants_last_read_message_id_direct_messages"),
        "dm_participants",
        type_="foreignkey",
    )
    op.drop_column("dm_participants", "last_read_message_id")
    op.create_index(
        "ix_dm_participants_inbox",
        "dm_participants",
        [
            "user_id",
            "is_archived",
            sa.text("last_message_at DESC"),
            sa.text("conversation_id DESC"),
        ],
        unique=False,
        postgresql_where=sa.text("last_message_at IS NOT NULL"),
    )

    # the per-user sync log
    op.create_table(
        "dm_sync_states",
        sa.Column("user_id", sa.UUID(), nullable=False),
        _counter("last_seq"),
        _counter("purged_through_seq"),
        sa.CheckConstraint(
            "0 <= purged_through_seq AND purged_through_seq <= last_seq",
            name=op.f("ck_dm_sync_states_purge_bounds"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_dm_sync_states_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_dm_sync_states")),
    )
    op.create_table(
        "dm_sync_events",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("conversation_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(_in("kind", SYNC_EVENT_KINDS), name=op.f("ck_dm_sync_events_kind")),
        sa.CheckConstraint(
            "kind <> 'message' OR message_id IS NOT NULL",
            name=op.f("ck_dm_sync_events_message_has_id"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_dm_sync_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "seq", name=op.f("pk_dm_sync_events")),
    )


def _upgrade_account_media_support() -> None:
    # users: account erasure completed
    op.add_column("users", _timestamp("erased_at"))
    _add_check(
        "users", "ck_users_erased_only_when_deleted", "erased_at IS NULL OR status = 'deleted'"
    )
    op.create_index(
        "ix_users_pending_erasure",
        "users",
        ["deleted_at"],
        unique=False,
        postgresql_where=sa.text("status = 'deleted' AND erased_at IS NULL"),
    )

    # media_assets: original purge, object purge and attachment markers
    op.add_column("media_assets", _timestamp("original_purged_at"))
    op.add_column("media_assets", _timestamp("objects_purged_at"))
    op.add_column("media_assets", _timestamp("attached_at"))
    op.execute(
        "UPDATE media_assets SET attached_at = created_at "
        "WHERE id IN (SELECT media_id FROM post_media) "
        "OR id IN (SELECT media_id FROM direct_messages WHERE media_id IS NOT NULL)"
    )
    _add_check(
        "media_assets",
        "ck_media_assets_objects_purged_when_deleted",
        "objects_purged_at IS NULL OR status = 'deleted'",
    )
    op.create_index(
        "ix_media_assets_discarded",
        "media_assets",
        ["deleted_at"],
        unique=False,
        postgresql_where=sa.text("status = 'deleted' AND objects_purged_at IS NULL"),
    )
    op.create_index(
        "ix_media_assets_unattached",
        "media_assets",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text(
            "attached_at IS NULL AND status <> 'deleted' "
            "AND purpose IN ('post', 'message', 'avatar')"
        ),
    )
    op.create_index(
        "ix_media_assets_original_pending",
        "media_assets",
        ["attached_at"],
        unique=False,
        postgresql_where=sa.text(
            "attached_at IS NOT NULL AND original_purged_at IS NULL "
            "AND purpose IN ('post', 'message', 'avatar')"
        ),
    )

    # support_tickets: the moderator's answer and the owner's page index
    op.add_column("support_tickets", sa.Column("response", sa.String(length=5000), nullable=True))
    op.add_column("support_tickets", _timestamp("responded_at"))
    _add_check(
        "support_tickets",
        "ck_support_tickets_response_consistent",
        "(response IS NULL) = (responded_at IS NULL)",
    )
    op.drop_index("ix_support_tickets_user_id", table_name="support_tickets")
    op.create_index(
        "ix_support_tickets_user_page",
        "support_tickets",
        ["user_id", sa.text("created_at DESC"), sa.text("id DESC")],
        unique=False,
    )


def downgrade() -> None:
    _downgrade_account_media_support()
    _downgrade_messages()
    _downgrade_notifications_and_profiles()
    _downgrade_social()


def _downgrade_account_media_support() -> None:
    op.drop_index("ix_support_tickets_user_page", table_name="support_tickets")
    op.create_index("ix_support_tickets_user_id", "support_tickets", ["user_id"], unique=False)
    op.drop_constraint(
        op.f("ck_support_tickets_response_consistent"), "support_tickets", type_="check"
    )
    op.drop_column("support_tickets", "responded_at")
    op.drop_column("support_tickets", "response")

    op.drop_index("ix_media_assets_original_pending", table_name="media_assets")
    op.drop_index("ix_media_assets_unattached", table_name="media_assets")
    op.drop_index("ix_media_assets_discarded", table_name="media_assets")
    op.drop_constraint(
        op.f("ck_media_assets_objects_purged_when_deleted"), "media_assets", type_="check"
    )
    op.drop_column("media_assets", "attached_at")
    op.drop_column("media_assets", "objects_purged_at")
    op.drop_column("media_assets", "original_purged_at")

    op.drop_index("ix_users_pending_erasure", table_name="users")
    op.drop_constraint(op.f("ck_users_erased_only_when_deleted"), "users", type_="check")
    op.drop_column("users", "erased_at")


def _downgrade_messages() -> None:
    op.drop_table("dm_sync_events")
    op.drop_table("dm_sync_states")

    # dm_participants: back to message-id read markers
    op.drop_index("ix_dm_participants_inbox", table_name="dm_participants")
    op.add_column("dm_participants", sa.Column("last_read_message_id", sa.UUID(), nullable=True))
    op.execute(
        """
        UPDATE dm_participants AS participant SET last_read_message_id = (
            SELECT message.id FROM direct_messages AS message
            WHERE message.conversation_id = participant.conversation_id
              AND message.seq = participant.last_read_seq
        )
        WHERE participant.last_read_seq > 0
        """
    )
    op.create_foreign_key(
        op.f("fk_dm_participants_last_read_message_id_direct_messages"),
        "dm_participants",
        "direct_messages",
        ["last_read_message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_dm_participants_last_read_message_id",
        "dm_participants",
        ["last_read_message_id"],
        unique=False,
    )
    op.drop_constraint(
        op.f("ck_dm_participants_read_covers_cleared"), "dm_participants", type_="check"
    )
    op.drop_constraint(
        op.f("ck_dm_participants_seqs_non_negative"), "dm_participants", type_="check"
    )
    op.drop_column("dm_participants", "last_message_at")
    op.drop_column("dm_participants", "accepted_at")
    op.drop_column("dm_participants", "cleared_through_seq")
    op.drop_column("dm_participants", "last_read_seq")

    # direct_messages
    op.drop_constraint(op.f("uq_direct_messages_media_id"), "direct_messages", type_="unique")
    op.drop_constraint(
        op.f("uq_direct_messages_sender_id_client_message_id"), "direct_messages", type_="unique"
    )
    op.drop_constraint(
        op.f("uq_direct_messages_conversation_id_seq"), "direct_messages", type_="unique"
    )
    op.create_index(
        "ix_direct_messages_conversation_id_created_at",
        "direct_messages",
        ["conversation_id", "created_at", "id"],
        unique=False,
    )
    op.create_index("ix_direct_messages_media_id", "direct_messages", ["media_id"], unique=False)
    op.create_index("ix_direct_messages_sender_id", "direct_messages", ["sender_id"], unique=False)
    op.add_column("direct_messages", _timestamp("edited_at"))
    op.drop_constraint(op.f("ck_direct_messages_seq_positive"), "direct_messages", type_="check")
    op.drop_column("direct_messages", "client_message_id")
    op.drop_column("direct_messages", "seq")

    op.drop_constraint(
        op.f("ck_dm_conversations_last_seq_non_negative"), "dm_conversations", type_="check"
    )
    op.drop_column("dm_conversations", "last_seq")


def _downgrade_notifications_and_profiles() -> None:
    op.drop_index("ix_user_profiles_avatar_media_id", table_name="user_profiles")
    op.drop_constraint(
        op.f("fk_user_profiles_avatar_media_id_media_assets"), "user_profiles", type_="foreignkey"
    )
    op.drop_column("user_profiles", "avatar_media_id")

    kinds = sa.bindparam("kinds", value=list(NEW_NOTIFICATION_KINDS), type_=sa.ARRAY(sa.String()))
    op.execute(sa.text("DELETE FROM notifications WHERE kind = ANY (:kinds)").bindparams(kinds))
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.create_check_constraint(
        op.f("ck_notifications_kind"), "notifications", _in("kind", PHASE3_NOTIFICATION_KINDS)
    )


def _downgrade_social() -> None:
    # moderation_reports
    op.drop_index("ix_moderation_reports_handled", table_name="moderation_reports")
    op.drop_index("ix_moderation_reports_queue", table_name="moderation_reports")
    op.create_index(
        "ix_moderation_reports_status_created_at",
        "moderation_reports",
        ["status", "created_at"],
        unique=False,
    )
    op.drop_index("uq_moderation_reports_open_system", table_name="moderation_reports")
    op.drop_index("uq_moderation_reports_open_user", table_name="moderation_reports")
    for name in (
        "ck_moderation_reports_system_reporter",
        "ck_moderation_reports_resolution",
        "ck_moderation_reports_rule_name_source",
        "ck_moderation_reports_priority_range",
        "ck_moderation_reports_action",
        "ck_moderation_reports_source",
    ):
        op.drop_constraint(op.f(name), "moderation_reports", type_="check")
    op.drop_index("ix_moderation_reports_target_owner_id", table_name="moderation_reports")
    op.drop_constraint(
        op.f("fk_moderation_reports_target_owner_id_users"),
        "moderation_reports",
        type_="foreignkey",
    )
    for column in ("action", "rule_name", "target_owner_id", "priority", "source"):
        op.drop_column("moderation_reports", column)

    # bookmarks, user_blocks
    op.drop_index("ix_bookmarks_user_saved_page", table_name="bookmarks")
    op.create_index(
        "ix_bookmarks_user_id_created_at", "bookmarks", ["user_id", "created_at"], unique=False
    )
    op.drop_index("ix_user_blocks_blocker_page", table_name="user_blocks")

    # follows
    for name in (
        "ix_follows_requests_page",
        "ix_follows_following_page",
        "ix_follows_followers_page",
        "ix_follows_followee_status_follower",
    ):
        op.drop_index(name, table_name="follows")
    op.create_index(
        "ix_follows_followee_id_status", "follows", ["followee_id", "status"], unique=False
    )
    op.drop_constraint(op.f("ck_follows_accepted_at_status"), "follows", type_="check")

    # comments
    op.drop_index("ix_comments_parent_id_created_at", table_name="comments")
    op.create_index("ix_comments_parent_id", "comments", ["parent_id"], unique=False)
    op.drop_index("ix_comments_post_top_level", table_name="comments")
    for name in (
        "ck_comments_not_own_parent",
        "ck_comments_moderation_reason_state",
        "ck_comments_status",
    ):
        op.drop_constraint(op.f(name), "comments", type_="check")
    op.drop_column("comments", "moderation_reason")
    op.drop_column("comments", "status")

    # post_media
    op.drop_constraint(op.f("uq_post_media_media_id"), "post_media", type_="unique")
    op.create_index("ix_post_media_media_id", "post_media", ["media_id"], unique=False)

    # posts
    for name in (
        "ck_posts_revision_non_negative",
        "ck_posts_moderation_reason_state",
        "ck_posts_feed_eligible_status",
        "ck_posts_status",
    ):
        op.drop_constraint(op.f(name), "posts", type_="check")
    for column in ("edited_at", "revision", "moderation_reason", "status"):
        op.drop_column("posts", column)
