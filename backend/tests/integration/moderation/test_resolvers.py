"""The report target resolvers called directly (contract 7.10.1, 15.4): owners, missing
targets, unsupported restores and locks of vanished rows."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import db
from app.core.errors import NotFoundError
from app.modules.observations.enums import ObservationStatus
from app.modules.social.enums import ReportTargetType
from app.modules.social.report_targets import AfterCommit, default_resolvers
from tests.factories.messages import add_message, create_conversation
from tests.factories.observations import create_observation
from tests.factories.species import create_species
from tests.integration.moderation.helpers import ActorFactory, comment, note

pytestmark = pytest.mark.usefixtures("counters_consistent")


async def test_every_resolver_knows_its_owner(
    session: AsyncSession, actors: ActorFactory, worker_resources: Settings
) -> None:
    author, other = await actors(), await actors()
    post = await note(session, author.id)
    reply = await comment(session, post, author.id)
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=author.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    conversation = await create_conversation(session, author.id, other.id)
    message = await add_message(session, conversation.id, author.id)
    registry = default_resolvers()
    targets = {
        ReportTargetType.USER: author.id,
        ReportTargetType.POST: post.id,
        ReportTargetType.COMMENT: reply.id,
        ReportTargetType.OBSERVATION: observation.id,
        ReportTargetType.MESSAGE: message.id,
    }

    async with db.sessionmaker() as work:
        for target_type, target_id in targets.items():
            resolver = registry.get(target_type)
            assert await resolver.owner(work, target_id) == author.id
            with pytest.raises(NotFoundError):
                await resolver.owner(work, uuid.uuid4())


@pytest.mark.parametrize("target_type", list(ReportTargetType))
async def test_missing_targets_are_unavailable_and_unchanged(
    session: AsyncSession, worker_resources: Settings, target_type: ReportTargetType
) -> None:
    resolver = default_resolvers().get(target_type)
    missing = uuid.uuid4()
    effects = AfterCommit()
    now = datetime.now(UTC)

    async with db.sessionmaker() as work:
        await resolver.lock(work, missing)
        preview = await resolver.preview(work, missing)
        resolved = await resolver.resolve(work, reporter_id=uuid.uuid4(), target_id=missing)
        removed = await resolver.remove(
            work, missing, moderator_id=uuid.uuid4(), now=now, effects=effects
        )
        restored = await resolver.restore(
            work, missing, moderator_id=uuid.uuid4(), now=now, effects=effects
        )
        await resolver.release(work, missing, effects=effects)
        await work.rollback()

    assert preview.available is False
    assert resolved is None
    assert (removed, restored) == (False, False)
    assert len(effects) == 0


async def test_observations_and_messages_cannot_be_restored(
    session: AsyncSession, actors: ActorFactory, worker_resources: Settings
) -> None:
    author, other = await actors(), await actors()
    species = await create_species(session)
    observation = await create_observation(
        session, user_id=author.id, status=ObservationStatus.VERIFIED, species_id=species.id
    )
    conversation = await create_conversation(session, author.id, other.id)
    message = await add_message(session, conversation.id, author.id)
    registry = default_resolvers()
    effects = AfterCommit()

    async with db.sessionmaker() as work:
        for target_type, target_id in (
            (ReportTargetType.OBSERVATION, observation.id),
            (ReportTargetType.MESSAGE, message.id),
            (ReportTargetType.USER, author.id),
        ):
            restored = await registry.get(target_type).restore(
                work,
                target_id,
                moderator_id=other.id,
                now=datetime.now(UTC),
                effects=effects,
            )
            assert restored is False
        await work.rollback()
