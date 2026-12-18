"""Hydration of posts into :class:`~app.modules.social.schemas.PostCardOut` (internal module).

:func:`present_posts` renders a page of posts the caller has already checked
(:func:`~app.modules.social.posts.visible_posts` or the feed's page check)
with a fixed number of queries whatever the page size: author briefs, the
observation cards with their species, the viewer's likes and bookmarks, the
posts' photo ids and the media briefs (photos and observation pictures).
Facts the caller already holds are passed in and not read again (the feed
passes its page check's briefs, cards, species and viewer state, so a feed
page adds only the photo queries).

Locations: an observation post renders its observation's public location
representation (``ObservationCard.location``); photo and note posts have no
location at all. Photos: EXIF-free derivatives; private-bucket derivatives
(every post photo) are presigned GET URLs valid for
``storage.presign_ttl_seconds``, and ``expires_at`` says until when.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import viewer as core_viewer
from app.core.storage import Bucket, object_storage
from app.modules.auth import service as auth_service
from app.modules.auth.schemas import public_user_out
from app.modules.media import service as media_service
from app.modules.observations import service as observations_service
from app.modules.observations.schemas import (
    H3CellOut,
    ObservationLocationOut,
    ObservationMediaOut,
    ObservationSpeciesOut,
)
from app.modules.social.enums import PostKind
from app.modules.social.posts import post_media_ids, viewer_post_states
from app.modules.social.records import PostRow
from app.modules.social.schemas import (
    PostCardOut,
    PostMediaOut,
    PostObservationOut,
    PostOut,
)
from app.modules.species import service as species_service

SpeciesBriefsLoader = Callable[
    [AsyncSession, Iterable[uuid.UUID]], Awaitable[Mapping[uuid.UUID, species_service.SpeciesBrief]]
]


def species_out(brief: species_service.SpeciesBrief | None) -> ObservationSpeciesOut | None:
    """The species object of an observation (``None`` without a species)."""
    if brief is None:
        return None
    return ObservationSpeciesOut(
        id=brief.id,
        scientific_name=brief.scientific_name,
        common_name_tr=brief.common_name_tr,
        common_name_en=brief.common_name_en,
        category_code=brief.category_code,
        is_endemic=brief.is_endemic,
        is_protected=brief.is_protected,
        is_location_sensitive=brief.is_location_sensitive,
    )


def location_out(location: observations_service.PublicLocation) -> ObservationLocationOut:
    """The public representation of an observation's location (nothing for hidden)."""
    cell = (
        H3CellOut(h3=location.cell, resolution=location.cell_resolution)
        if location.cell is not None and location.cell_resolution is not None
        else None
    )
    return ObservationLocationOut(
        visibility=location.visibility,
        latitude=location.latitude,
        longitude=location.longitude,
        public_altitude_m=location.public_altitude_m,
        cell=cell,
    )


async def media_out(brief: media_service.MediaBrief | None) -> ObservationMediaOut:
    """The derivatives of an observation picture (``null`` URLs before processing)."""
    if brief is None:
        return ObservationMediaOut(thumb_url=None, display_url=None)
    return ObservationMediaOut(
        thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
    )


def _presign_ttl() -> int:
    return object_storage.settings.presign_ttl_seconds


async def photo_out(
    position: int, brief: media_service.MediaBrief, *, now: datetime
) -> PostMediaOut:
    """One photo of a photo post; ``expires_at`` when its URLs are presigned."""
    presigned = any(location.bucket is Bucket.ORIGINALS for location in brief.variants.values())
    return PostMediaOut(
        position=position,
        thumb_url=await media_service.variant_url(brief, media_service.THUMBNAIL_VARIANT),
        display_url=await media_service.variant_url(brief, media_service.DISPLAY_VARIANT),
        width=brief.width,
        height=brief.height,
        expires_at=now + timedelta(seconds=_presign_ttl()) if presigned else None,
    )


async def present_posts(
    session: AsyncSession,
    viewer: core_viewer.ViewerRelations,
    posts: Sequence[PostRow],
    *,
    briefs: Mapping[uuid.UUID, auth_service.UserBrief] | None = None,
    cards: Mapping[uuid.UUID, observations_service.ObservationCard] | None = None,
    species: Mapping[uuid.UUID, species_service.SpeciesBrief] | None = None,
    states: Mapping[uuid.UUID, tuple[bool, bool]] | None = None,
    species_briefs: SpeciesBriefsLoader = species_service.get_species_briefs,
    card_type: type[PostCardOut] = PostCardOut,
) -> list[PostCardOut]:
    """The cards of ``posts``, in order (see the module docstring).

    ``briefs`` (authors), ``cards`` (observations), ``species`` (the cards'
    species) and ``states`` (``(liked, bookmarked)`` of the viewer per post)
    are read when not given. ``card_type`` is the model built for each post
    (a subclass of :class:`PostCardOut` without new fields, e.g. the feed's
    item).
    """
    if not posts:
        return []
    now = datetime.now(UTC)
    if briefs is None:
        briefs = await auth_service.get_user_briefs(session, {post.author_id for post in posts})
    observation_ids = {post.observation_id for post in posts if post.observation_id is not None}
    if cards is None:
        cards, species = await observations_service.observation_cards_with_species(
            session, observation_ids, species_briefs=species_briefs
        )
    if species is None:
        species = await species_briefs(
            session,
            {
                card.species_id
                for observation_id, card in cards.items()
                if observation_id in observation_ids and card.species_id is not None
            },
        )
    if states is None:
        states = (
            await viewer_post_states(session, viewer.user_id, [post.id for post in posts])
            if viewer.user_id is not None
            else {}
        )
    photo_posts = [post.id for post in posts if post.kind is PostKind.PHOTO]
    photos = await post_media_ids(session, photo_posts)
    picture_ids = {
        cards[post.observation_id].media_id
        for post in posts
        if post.observation_id is not None and post.observation_id in cards
    }
    media = await media_service.get_media_briefs(
        session, picture_ids | {media_id for ids in photos.values() for media_id in ids}
    )
    rendered: list[PostCardOut] = []
    for post in posts:
        liked, bookmarked = states.get(post.id, (False, False))
        own = viewer.is_self(post.author_id)
        observation = None
        card = cards.get(post.observation_id) if post.observation_id is not None else None
        if card is not None:
            observation = PostObservationOut(
                id=card.observation_id,
                species=species_out(
                    species.get(card.species_id) if card.species_id is not None else None
                ),
                category_code=card.category_code,
                observed_at=card.observed_at,
                verified_at=card.verified_at,
                media=await media_out(media.get(card.media_id)),
                location=location_out(card.location),
            )
        post_photos = [
            await photo_out(position, media[media_id], now=now)
            for position, media_id in enumerate(photos.get(post.id, ()))
            if media_id in media
        ]
        rendered.append(
            card_type(
                post=PostOut(
                    id=post.id,
                    kind=post.kind,
                    created_at=post.created_at,
                    edited_at=post.edited_at,
                    visibility=post.visibility,
                    body=post.body,
                    like_count=post.like_count,
                    comment_count=post.comment_count,
                    bookmark_count=post.bookmark_count,
                    liked_by_me=liked,
                    bookmarked_by_me=bookmarked,
                    status=post.status if own else None,
                    moderation_reason=post.moderation_reason if own else None,
                ),
                author=public_user_out(briefs.get(post.author_id), viewer),
                observation=observation,
                media=post_photos,
            )
        )
    return rendered
