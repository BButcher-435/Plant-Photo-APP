"""Authentication database models.

Tables: ``users``, ``user_profiles``, ``refresh_tokens``, ``expert_specialties``.

Account deletion (KVKK) anonymises instead of deleting: the ``users`` row stays
as a tombstone (``status = 'deleted'``, e-mail and password hash wiped) so that
verified observations remain in the encyclopedia and the heatmap. Personal
social data (follows, likes, messages, ...) is removed by the account service;
the ``ON DELETE CASCADE`` rules on those tables are a safety net for an
administrative hard delete.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import CITEXT, INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import UserRole
from app.core.orm import TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.modules.auth.enums import RefreshTokenRevokeReason, UserStatus


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An account. Credentials and authorisation state only; public data lives
    in :class:`UserProfile`."""

    __tablename__ = "users"
    __table_args__ = (
        sa.CheckConstraint(
            "status <> 'deleted' OR (email IS NULL AND password_hash IS NULL)",
            name="deleted_users_are_anonymized",
        ),
        sa.CheckConstraint(
            "status = 'deleted' OR (email IS NOT NULL AND password_hash IS NOT NULL)",
            name="live_users_have_credentials",
        ),
        sa.CheckConstraint("token_version >= 0", name="token_version_non_negative"),
        sa.CheckConstraint(
            "erased_at IS NULL OR status = 'deleted'", name="erased_only_when_deleted"
        ),
        # Deleted accounts whose erasure has not completed (the hourly sweep).
        sa.Index(
            "ix_users_pending_erasure",
            "deleted_at",
            postgresql_where=sa.text("status = 'deleted' AND erased_at IS NULL"),
        ),
    )

    # NULL only for anonymised (deleted) accounts; UNIQUE allows many NULLs.
    email: Mapped[str | None] = mapped_column(CITEXT(), unique=True)
    password_hash: Mapped[str | None] = mapped_column(sa.Text())
    role: Mapped[UserRole] = mapped_column(
        str_enum(UserRole, name="role"),
        default=UserRole.USER,
        server_default=UserRole.USER.value,
    )
    status: Mapped[UserStatus] = mapped_column(
        str_enum(UserStatus, name="status"),
        default=UserStatus.ACTIVE,
        server_default=UserStatus.ACTIVE.value,
    )
    # Incremented to invalidate every access token issued before (logout-all,
    # password change, role change). Access tokens carry it as the ``ver`` claim.
    token_version: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    email_verified_at: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    frozen_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]
    # Set when the erasure of a deleted account's data completed.
    erased_at: Mapped[datetime | None] = mapped_column(sort_order=200)

    profile: Mapped[UserProfile] = relationship(
        back_populates="user", uselist=False, lazy="raise", passive_deletes=True
    )
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user", lazy="raise", passive_deletes=True
    )
    expert_specialties: Mapped[list[ExpertSpecialty]] = relationship(
        back_populates="user",
        lazy="raise",
        passive_deletes=True,
        foreign_keys="ExpertSpecialty.user_id",
    )

    @property
    def is_active(self) -> bool:
        return self.status is UserStatus.ACTIVE


class UserProfile(TimestampMixin, Base):
    """Public profile (1:1 with ``users``) with denormalised counters."""

    __tablename__ = "user_profiles"
    __table_args__ = (
        sa.CheckConstraint(
            "username ~ '^[A-Za-z0-9_.]{3,30}$'",
            name="username_format",
        ),
        sa.CheckConstraint(
            "follower_count >= 0 AND following_count >= 0 AND post_count >= 0 "
            "AND observation_count >= 0 AND species_count >= 0",
            name="counters_non_negative",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    username: Mapped[str] = mapped_column(CITEXT(), unique=True)
    display_name: Mapped[str | None] = mapped_column(sa.String(80))
    bio: Mapped[str | None] = mapped_column(sa.String(500))
    # Object key in the public bucket (EXIF-stripped derivative).
    avatar_key: Mapped[str | None] = mapped_column(sa.String(512))
    # The avatar's media asset (its derivatives live under a key without the owner id).
    avatar_media_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("media_assets.id", ondelete="SET NULL"), index=True, sort_order=200
    )
    location_label: Mapped[str | None] = mapped_column(sa.String(120))
    follower_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    following_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    post_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    # Verified observations / unique verified species (badge & leaderboard input).
    observation_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))
    species_count: Mapped[int] = mapped_column(default=0, server_default=sa.text("0"))

    user: Mapped[User] = relationship(back_populates="profile", lazy="raise")


class RefreshToken(UUIDPrimaryKeyMixin, Base):
    """Opaque refresh token (only its keyed hash is stored).

    Rotation: every use revokes the presented token (``rotated``) and issues a
    successor in the same ``family_id``. Presenting an already revoked token is
    treated as theft and revokes the whole family (``reuse_detected``).
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        sa.CheckConstraint("expires_at > issued_at", name="expires_after_issued"),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="revocation_is_consistent",
        ),
        sa.Index(
            "ix_refresh_tokens_active_expires_at",
            "expires_at",
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # HMAC-SHA256 (hex) of the raw token, keyed with the server-side pepper.
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    issued_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[RefreshTokenRevokeReason | None] = mapped_column(
        str_enum(RefreshTokenRevokeReason, name="revoked_reason")
    )
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("refresh_tokens.id", ondelete="SET NULL"), index=True
    )
    user_agent: Mapped[str | None] = mapped_column(sa.String(256))
    ip_address: Mapped[IPv4Address | IPv6Address | None] = mapped_column(INET())

    user: Mapped[User] = relationship(back_populates="refresh_tokens", lazy="raise")


class ExpertSpecialty(Base):
    """Taxon categories an expert may verify (routes the review queue)."""

    __tablename__ = "expert_specialties"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    category_code: Mapped[str] = mapped_column(
        sa.ForeignKey("taxon_categories.code", ondelete="RESTRICT", onupdate="CASCADE"),
        primary_key=True,
        index=True,
    )
    granted_at: Mapped[datetime] = mapped_column(server_default=sa.func.now())
    granted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    user: Mapped[User] = relationship(
        back_populates="expert_specialties", lazy="raise", foreign_keys=[user_id]
    )
