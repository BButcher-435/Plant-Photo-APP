"""Report target resolvers (Open/Closed; contract 7.10.1, 15.4, 15.6, 15.7; decision D63).

A :class:`ReportTargetResolver` per :class:`~app.modules.social.enums.ReportTargetType`
answers everything the report queue needs to know about a target: whether a
reporter may report it (:meth:`~ReportTargetResolver.resolve`, blocks
ignored: reporting stays possible both ways), its owner, a moderator preview
(never a raw location, EXIF or an e-mail address), the row lock that
serialises reports, deletions and resolutions, and how to remove, restore and
release it. A new target type is a new resolver class registered in
:func:`default_resolvers`; nothing else changes.

* ``user``: resolvable while the account exists and is not deleted; removal
  clears the profile content (display name, bio, location label, avatar; the
  avatar is discarded and its objects purged after the commit); restoring is
  not supported.
* ``post``: the post rule for the reporter (interactable posts);
  ``set_post_status_by_moderator`` removes and restores.
* ``comment``: the comment rule for the reporter;
  ``set_comment_status_by_moderator`` removes and restores.
* ``observation``: the observation read rule, the owner from its card;
  ``observations.remove_by_moderator`` removes (its photo's derivatives move
  after the commit); restoring is not supported.
* ``message``: ``messages.report_target``; ``messages.remove_by_moderator``
  wipes it for both participants (their devices are woken after the
  commit); restoring is not supported.

``release`` runs once the target's last open report is resolved: posts,
comments and messages their authors deleted while reported are wiped then.

Only routers import this module: it imports the messages module, which
``social.service`` must never do (import direction of contract section 0).
"""

from __future__ import annotations

import functools
import inspect
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import ClassVar, Final, Protocol

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MessagesSettings
from app.core.db import db
from app.core.storage import Bucket, object_storage
from app.core.viewer import ViewerRelations
from app.modules.auth import service as auth_service
from app.modules.auth.enums import UserStatus
from app.modules.media import service as media_service
from app.modules.messages import realtime as messages_realtime
from app.modules.messages import service as messages_service
from app.modules.observations import service as observations_service
from app.modules.social import service as social_service
from app.modules.social.enums import ContentStatus, ReportTargetType
from app.modules.social.models import Comment
from app.modules.social.posts import lock_post
from app.modules.social.presenter import location_out, media_out, species_out
from app.modules.social.report_schemas import (
    UNAVAILABLE_TARGET,
    AdminUserOut,
    ReportCommentPreviewOut,
    ReportImageOut,
    ReportMessagePreviewOut,
    ReportObservationPreviewOut,
    ReportPostPreviewOut,
    ReportTargetPreviewOut,
    ReportUserPreviewOut,
)

__all__ = [
    "AfterCommit",
    "CommentResolver",
    "MessageResolver",
    "ObservationResolver",
    "PostResolver",
    "ReportTarget",
    "ReportTargetResolver",
    "ResolverRegistry",
    "UserResolver",
    "admin_user_out",
    "default_resolvers",
]

logger = structlog.get_logger(__name__)

# Objects of a removed avatar are purged right after the commit, one asset.
_AVATAR_PURGE_BATCH: Final = 1


# --- Work after the commit ------------------------------------------------------------------


class AfterCommit:
    """Follow-up work a moderation transaction queues for after its commit.

    Storage I/O and Redis calls never run while the transaction holds its row
    locks; the router runs :meth:`run` after the commit. Every action is best
    effort: a failure is logged with the action name and the error type only
    (the media GC, the Phase 2 visibility repair and the WebSocket safety poll
    catch up later).
    """

    def __init__(self) -> None:
        self._actions: list[tuple[str, Callable[[], Awaitable[object]]]] = []

    def add(self, name: str, action: Callable[[], Awaitable[object]]) -> None:
        self._actions.append((name, action))

    def __len__(self) -> int:
        return len(self._actions)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self._actions)

    async def run(self) -> None:
        for name, action in self._actions:
            try:
                await action()
            except Exception as exc:
                logger.warning(
                    "moderation_follow_up_failed", action=name, error_type=type(exc).__name__
                )


# --- Protocol and registry ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReportTarget:
    """A reportable target: whose it is (``None`` when no account owns it)."""

    owner_id: uuid.UUID | None


class ReportTargetResolver(Protocol):
    """Everything the report queue needs to know about one target type (module docstring)."""

    target_type: ClassVar[ReportTargetType]

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        """The target if it exists and the reporter may see it (blocks ignored), else ``None``."""
        ...

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        """The owner of an existing target; the type's 404 error when it is unknown."""
        ...

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        """The moderator view of the target (``available`` false when it is gone)."""
        ...

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        """Lock the target's row until the transaction ends (a missing target: no-op)."""
        ...

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        """Take the target down; whether anything changed."""
        ...

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        """Publish held (and, unless ``held_only``, removed) content; whether it changed."""
        ...

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        """The target's last open report was resolved: wipe content deleted while reported."""
        ...


_RESOLVER_METHODS: Final = ("resolve", "owner", "preview", "lock", "remove", "restore", "release")


class ResolverRegistry:
    """The resolvers by target type (one per type)."""

    def __init__(self, resolvers: Iterable[ReportTargetResolver] = ()) -> None:
        self._resolvers: dict[ReportTargetType, ReportTargetResolver] = {}
        for resolver in resolvers:
            self.register(resolver)

    def register(self, resolver: ReportTargetResolver) -> None:
        """Add ``resolver``; :class:`TypeError` for a protocol violation, :class:`ValueError`
        for a second resolver of the same target type."""
        target_type = getattr(resolver, "target_type", None)
        if not isinstance(target_type, ReportTargetType):
            msg = f"{type(resolver).__name__} must define 'target_type' as a ReportTargetType"
            raise TypeError(msg)
        for method in _RESOLVER_METHODS:
            if not inspect.iscoroutinefunction(getattr(resolver, method, None)):
                msg = f"{type(resolver).__name__} must define 'async def {method}'"
                raise TypeError(msg)
        if target_type in self._resolvers:
            msg = f"a resolver of {target_type.value!r} targets is already registered"
            raise ValueError(msg)
        self._resolvers[target_type] = resolver

    def get(self, target_type: ReportTargetType) -> ReportTargetResolver:
        try:
            return self._resolvers[target_type]
        except KeyError:
            msg = f"no report target resolver for {target_type.value!r}"
            raise LookupError(msg) from None

    @property
    def target_types(self) -> frozenset[ReportTargetType]:
        return frozenset(self._resolvers)


# --- Shared helpers -------------------------------------------------------------------------


async def _reporter_viewer(session: AsyncSession, reporter_id: uuid.UUID) -> ViewerRelations:
    """The reporter's viewer relations without blocks (reporting stays possible both ways)."""
    viewer = await social_service.load_viewer(session, reporter_id)
    return ViewerRelations(user_id=reporter_id, followee_ids=viewer.followee_ids)


def admin_user_out(brief: auth_service.AdminUserBrief | None) -> AdminUserOut | None:
    """The moderator view of an account (``None`` for an unknown id)."""
    if brief is None:
        return None
    return AdminUserOut(id=brief.id, username=brief.username, role=brief.role, status=brief.status)


async def _image_out(brief: media_service.MediaBrief, *, now: datetime) -> ReportImageOut:
    """The derivatives of a reported image; presigned (with ``expires_at``) when private."""
    presigned = any(location.bucket is Bucket.ORIGINALS for location in brief.variants.values())
    ttl = object_storage.settings.presign_ttl_seconds
    return ReportImageOut(
        thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
        width=brief.width,
        height=brief.height,
        expires_at=now + timedelta(seconds=ttl) if presigned else None,
    )


# --- Users ----------------------------------------------------------------------------------


class UserResolver:
    """Accounts: reported for their profile content; removal clears it (decision D78)."""

    target_type: ClassVar[ReportTargetType] = ReportTargetType.USER

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        summary = (await auth_service.get_user_summaries(session, [target_id])).get(target_id)
        if summary is None or summary.status is UserStatus.DELETED:
            return None
        return ReportTarget(owner_id=target_id)

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        summary = (await auth_service.get_user_summaries(session, [target_id])).get(target_id)
        if summary is None or summary.status is UserStatus.DELETED:
            raise auth_service.UserNotFoundError
        return target_id

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        account = await auth_service.get_account_profile(session, target_id)
        if account is None:
            return UNAVAILABLE_TARGET
        return ReportTargetPreviewOut(
            available=True,
            user=ReportUserPreviewOut(
                id=account.id,
                username=account.username,
                display_name=account.display_name,
                bio=account.bio,
                avatar_url=account.avatar_url,
                status=account.status,
                created_at=account.created_at,
            ),
        )

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        # The account row: serialises with account deletion, freezes and bans
        # (users come first in the lock order); clear_profile_content then
        # locks the profile row itself.
        await auth_service.lock_account(session, target_id)

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        cleared = await auth_service.clear_profile_content(session, target_id)
        avatar = cleared.avatar_media_id
        if avatar is not None:
            await media_service.discard_media(session, [avatar])
            effects.add(
                "purge_avatar",
                functools.partial(_purge_media, (avatar,)),
            )
        return cleared.changed

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        return False

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        return None


async def _purge_media(media_ids: tuple[uuid.UUID, ...]) -> None:
    await media_service.purge_discarded_media(
        db.sessionmaker, batch_size=_AVATAR_PURGE_BATCH, media_ids=media_ids
    )


# --- Posts ----------------------------------------------------------------------------------


class PostResolver:
    """Posts (photo, note and observation share posts)."""

    target_type: ClassVar[ReportTargetType] = ReportTargetType.POST

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        viewer = await _reporter_viewer(session, reporter_id)
        post = (
            await social_service.visible_posts(session, viewer, [target_id], interact=True)
        ).get(target_id)
        return ReportTarget(owner_id=post.author_id) if post is not None else None

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        post = (await social_service.get_posts(session, [target_id])).get(target_id)
        if post is None:
            raise social_service.PostNotFoundError
        return post.author_id

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        post = (await social_service.get_posts(session, [target_id])).get(target_id)
        if post is None:
            return UNAVAILABLE_TARGET
        media_ids = (await social_service.post_media_ids(session, [post.id])).get(post.id, ())
        briefs = await media_service.get_media_briefs(session, media_ids)
        now = datetime.now(UTC)
        return ReportTargetPreviewOut(
            available=True,
            post=ReportPostPreviewOut(
                id=post.id,
                kind=post.kind,
                body=post.body,
                status=post.status,
                visibility=post.visibility,
                deleted=post.is_deleted,
                observation_id=post.observation_id,
                created_at=post.created_at,
                media=[
                    await _image_out(briefs[media_id], now=now)
                    for media_id in media_ids
                    if media_id in briefs
                ],
            ),
        )

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        await lock_post(session, target_id)

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        before = await lock_post(session, target_id)
        if before is None:
            return False
        after = await social_service.set_post_status_by_moderator(
            session, post_id=target_id, moderator_id=moderator_id, restore=False
        )
        return after.status is not before.status

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        before = await lock_post(session, target_id)
        if before is None or (held_only and before.status is not ContentStatus.HELD):
            return False
        after = await social_service.set_post_status_by_moderator(
            session, post_id=target_id, moderator_id=moderator_id, restore=True
        )
        return after.status is not before.status

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        await social_service.release_deleted_post(session, target_id)


# --- Comments -------------------------------------------------------------------------------


async def _lock_comment(session: AsyncSession, comment_id: uuid.UUID) -> None:
    """The comment's parent ``FOR SHARE``, then the comment ``FOR UPDATE`` (parent first)."""
    parent_id = await session.scalar(sa.select(Comment.parent_id).where(Comment.id == comment_id))
    if parent_id is not None:
        await session.execute(
            sa.select(Comment.id).where(Comment.id == parent_id).with_for_update(read=True)
        )
    await session.execute(sa.select(Comment.id).where(Comment.id == comment_id).with_for_update())


class CommentResolver:
    """Comments and replies."""

    target_type: ClassVar[ReportTargetType] = ReportTargetType.COMMENT

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        viewer = await _reporter_viewer(session, reporter_id)
        comment = (await social_service.visible_comments(session, viewer, [target_id])).get(
            target_id
        )
        return ReportTarget(owner_id=comment.author_id) if comment is not None else None

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        comment = (await social_service.get_comments(session, [target_id])).get(target_id)
        if comment is None:
            raise social_service.CommentNotFoundError
        return comment.author_id

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        view = await social_service.comment_view(session, target_id)
        if view is None:
            return UNAVAILABLE_TARGET
        row = view.row
        return ReportTargetPreviewOut(
            available=True,
            comment=ReportCommentPreviewOut(
                id=row.id,
                post_id=row.post_id,
                parent_id=row.parent_id,
                body=view.body,
                status=row.status,
                deleted=row.is_deleted,
                created_at=row.created_at,
            ),
        )

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        await _lock_comment(session, target_id)

    async def _current(
        self, session: AsyncSession, target_id: uuid.UUID
    ) -> social_service.CommentRow | None:
        return (await social_service.get_comments(session, [target_id])).get(target_id)

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        before = await self._current(session, target_id)
        if before is None:
            return False
        after = await social_service.set_comment_status_by_moderator(
            session, comment_id=target_id, moderator_id=moderator_id, restore=False
        )
        return after.status is not before.status

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        before = await self._current(session, target_id)
        if before is None or (held_only and before.status is not ContentStatus.HELD):
            return False
        after = await social_service.set_comment_status_by_moderator(
            session, comment_id=target_id, moderator_id=moderator_id, restore=True
        )
        return after.status is not before.status

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        await social_service.release_deleted_comment(session, target_id)


# --- Observations ---------------------------------------------------------------------------


class ObservationResolver:
    """Observations: removal deletes the observation; restoring is not supported."""

    target_type: ClassVar[ReportTargetType] = ReportTargetType.OBSERVATION

    async def _card(
        self, session: AsyncSession, target_id: uuid.UUID
    ) -> observations_service.ObservationCard | None:
        return (await observations_service.observation_cards(session, [target_id])).get(target_id)

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        viewer = await _reporter_viewer(session, reporter_id)
        if target_id not in await observations_service.viewable_observation_ids(
            session, viewer, [target_id]
        ):
            return None
        card = await self._card(session, target_id)
        return ReportTarget(owner_id=card.user_id) if card is not None else None

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        card = await self._card(session, target_id)
        if card is None:
            raise observations_service.ObservationNotFoundError
        return card.user_id

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        cards, species = await observations_service.observation_cards_with_species(
            session, [target_id]
        )
        card = cards.get(target_id)
        if card is None:
            return UNAVAILABLE_TARGET
        brief = (await media_service.get_media_briefs(session, [card.media_id])).get(card.media_id)
        return ReportTargetPreviewOut(
            available=True,
            observation=ReportObservationPreviewOut(
                id=card.observation_id,
                status=card.status,
                visibility=card.visibility,
                deleted=card.is_deleted,
                species=species_out(
                    species.get(card.species_id) if card.species_id is not None else None
                ),
                observed_at=card.observed_at,
                verified_at=card.verified_at,
                media=await media_out(brief),
                location=location_out(card.location),
            ),
        )

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        card = await self._card(session, target_id)
        if card is None:
            return
        try:
            await observations_service.lock_own_observation(
                session, target_id, user_id=card.user_id
            )
        except observations_service.ObservationNotFoundError:
            return

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        owner = await observations_service.remove_by_moderator(session, target_id, now=now)
        if owner is None:
            return False
        effects.add(
            "sync_media_visibility",
            functools.partial(_sync_observation_media, target_id),
        )
        return True

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        return False

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        return None


async def _sync_observation_media(observation_id: uuid.UUID) -> None:
    await observations_service.sync_media_visibility(db.sessionmaker, observation_id)


# --- Direct messages ------------------------------------------------------------------------


class MessageResolver:
    """Direct messages: moderators see only the reported message (decision D26)."""

    target_type: ClassVar[ReportTargetType] = ReportTargetType.MESSAGE

    def __init__(self, messages_settings: MessagesSettings | None = None) -> None:
        self._settings = messages_settings

    async def resolve(
        self, session: AsyncSession, *, reporter_id: uuid.UUID, target_id: uuid.UUID
    ) -> ReportTarget | None:
        sender = await messages_service.report_target(
            session, reporter_id=reporter_id, message_id=target_id
        )
        return ReportTarget(owner_id=sender) if sender is not None else None

    async def owner(self, session: AsyncSession, target_id: uuid.UUID) -> uuid.UUID | None:
        preview = await messages_service.moderation_preview(session, target_id)
        if preview is None:
            raise messages_service.MessageNotFoundError
        return preview.sender_id

    async def preview(self, session: AsyncSession, target_id: uuid.UUID) -> ReportTargetPreviewOut:
        message = await messages_service.moderation_preview(session, target_id)
        if message is None:
            return UNAVAILABLE_TARGET
        senders = await auth_service.get_admin_user_briefs(session, [message.sender_id])
        image = None
        if message.media_id is not None:
            brief = (await media_service.get_media_briefs(session, [message.media_id])).get(
                message.media_id
            )
            if brief is not None:
                image = await _image_out(brief, now=datetime.now(UTC))
        return ReportTargetPreviewOut(
            available=True,
            message=ReportMessagePreviewOut(
                id=message.message_id,
                kind=message.kind,
                body=message.body,
                deleted=message.deleted,
                created_at=message.created_at,
                sender=admin_user_out(senders.get(message.sender_id)),
                image=image,
                observation_id=message.observation_id,
            ),
        )

    async def lock(self, session: AsyncSession, target_id: uuid.UUID) -> None:
        await messages_service.lock_message(session, target_id)

    async def remove(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
    ) -> bool:
        before = await messages_service.moderation_preview(session, target_id)
        if before is None:
            return False
        notices = await messages_service.remove_by_moderator(
            session, target_id, now=now, messages_settings=self._settings
        )
        if notices:
            effects.add("dm_announce", functools.partial(messages_realtime.announce, notices))
        wiped = before.deleted and (
            before.body is None and before.media_id is None and before.observation_id is None
        )
        return not wiped

    async def restore(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
        *,
        moderator_id: uuid.UUID,
        now: datetime,
        effects: AfterCommit,
        held_only: bool = False,
    ) -> bool:
        return False

    async def release(
        self, session: AsyncSession, target_id: uuid.UUID, *, effects: AfterCommit
    ) -> None:
        notices = await messages_service.release_reported_message(session, target_id)
        if notices:
            effects.add("dm_announce", functools.partial(messages_realtime.announce, notices))


def default_resolvers(messages_settings: MessagesSettings | None = None) -> ResolverRegistry:
    """The resolvers of every target type: user, post, comment, observation, message.

    ``messages_settings`` (the application's ``settings.messages``) configures
    the sync log writes of message removals; ``None`` reads the process settings.
    """
    return ResolverRegistry(
        [
            UserResolver(),
            PostResolver(),
            CommentResolver(),
            ObservationResolver(),
            MessageResolver(messages_settings),
        ]
    )
