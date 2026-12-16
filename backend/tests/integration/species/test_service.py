"""The species service against PostgreSQL: entries, briefs, name resolution,
categories and reference images."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.species import service
from app.modules.species.enums import EntityKind, IucnStatus
from app.modules.species.schemas import SpeciesCreate
from tests.factories.species import (
    MANISA_HABITAT_WKT,
    add_reference_image,
    create_anemone_coronaria,
    create_species,
)
from tests.integration.species.helpers import add_category, insert_media_asset, remove_category

SEEDED_CATEGORY_CODES = ["plant", "flower", "tree", "animal", "insect", "rock", "mountain"]


# --- create_species -----------------------------------------------------------------------------


async def test_create_species_returns_the_brief_with_computed_sensitivity(
    session: AsyncSession,
) -> None:
    anemone = await create_anemone_coronaria(session)
    plain = await create_species(session, scientific_name="Quercus coccifera", category_code="tree")
    threatened = await create_species(
        session,
        scientific_name="Testudo graeca",
        category_code="animal",
        iucn_status=IucnStatus.VULNERABLE,
    )

    assert anemone.scientific_name == "Anemone coronaria"
    assert anemone.common_name_tr == "Anemon lalesi"
    assert anemone.category_code == "flower"
    assert anemone.is_endemic is True
    assert anemone.is_location_sensitive is True
    assert anemone.has_habitat_range is True
    assert anemone.active_months == (2, 3, 4, 5)
    assert anemone.external_refs == {"gbif_key": 3033830}
    assert anemone.rarity_score == pytest.approx(0.8)
    assert anemone.is_active is True
    assert plain.is_location_sensitive is False
    assert plain.has_habitat_range is False
    assert plain.active_months is None
    assert threatened.iucn_status is IucnStatus.VULNERABLE
    assert threatened.is_location_sensitive is True
    assert await service.get_species_brief(session, anemone.id) == anemone


async def test_the_habitat_is_stored_as_a_multipolygon_with_full_precision(
    session: AsyncSession,
) -> None:
    precise = "POLYGON((27.123456789 38.1, 28 38.1, 28 39.987654321, 27.123456789 38.1))"
    brief = await create_species(session, habitat_wkt=precise)

    stored = (
        await session.execute(
            sa.text(
                "SELECT GeometryType(habitat_polygon), ST_SRID(habitat_polygon), "
                "ST_Equals(habitat_polygon, ST_GeomFromText(:wkt, 4326)), "
                "ST_XMin(habitat_polygon), ST_YMax(habitat_polygon) "
                "FROM species_encyclopedia WHERE id = :id"
            ),
            {"id": brief.id, "wkt": precise},
        )
    ).one()

    assert tuple(stored) == ("MULTIPOLYGON", 4326, True, 27.123456789, 39.987654321)


async def test_duplicate_scientific_names_conflict_and_leave_the_session_usable(
    session: AsyncSession,
) -> None:
    first = await create_species(session, scientific_name="Crocus biflorus")

    with pytest.raises(service.SpeciesExistsError) as caught:
        await service.create_species(
            session,
            SpeciesCreate(scientific_name="  Crocus   biflorus ", category_code="flower"),
        )
    other = await create_species(session, scientific_name="Crocus ancyrensis")

    assert caught.value.status_code == 409
    assert caught.value.code == "species_exists"
    briefs = await service.get_species_briefs(session, [first.id, other.id])
    assert set(briefs) == {first.id, other.id}


async def test_unknown_and_inactive_categories_are_rejected(session: AsyncSession) -> None:
    await add_category(session, "zz_retired", is_active=False)
    try:
        for code in ("no_such_category", "zz_retired"):
            with pytest.raises(service.UnknownCategoryError) as caught:
                await service.create_species(
                    session, SpeciesCreate(scientific_name="Orphanus testii", category_code=code)
                )
            assert caught.value.status_code == 422
            assert caught.value.code == "unknown_category"
    finally:
        await remove_category(session, "zz_retired")


# --- Briefs -------------------------------------------------------------------------------------


async def test_briefs_include_inactive_entries_and_skip_unknown_ids(session: AsyncSession) -> None:
    active = await create_species(session)
    retired = await create_species(session, is_active=False)
    unknown = uuid.uuid4()

    briefs = await service.get_species_briefs(session, [active.id, retired.id, unknown, active.id])

    assert set(briefs) == {active.id, retired.id}
    assert briefs[retired.id].is_active is False
    assert await service.get_species_brief(session, unknown) is None
    assert await service.get_species_briefs(session, []) == {}


# --- find_species_by_scientific_names -------------------------------------------------------


async def test_scientific_names_resolve_ignoring_case_and_whitespace(session: AsyncSession) -> None:
    anemone = await create_anemone_coronaria(session)
    await create_species(session, scientific_name="Anemone retirata", is_active=False)

    resolved = await service.find_species_by_scientific_names(
        session,
        [
            "Anemone coronaria",
            "  anemone   CORONARIA ",
            "Anemone retirata",
            "Nonexistia imaginaria",
            "",
        ],
    )

    assert resolved == {"Anemone coronaria": anemone, "  anemone   CORONARIA ": anemone}


async def test_inactive_entries_resolve_only_on_request(session: AsyncSession) -> None:
    retired = await create_species(session, scientific_name="Anemone retirata", is_active=False)

    assert await service.find_species_by_scientific_names(session, ["Anemone retirata"]) == {}
    assert await service.find_species_by_scientific_names(
        session, ["anemone retirata"], active_only=False
    ) == {"anemone retirata": retired}


async def test_names_differing_only_in_case_resolve_exactly_or_not_at_all(
    session: AsyncSession,
) -> None:
    lower = await create_species(session, scientific_name="Testia alpha")
    upper = await create_species(session, scientific_name="Testia ALPHA")

    resolved = await service.find_species_by_scientific_names(
        session, ["Testia alpha", "Testia ALPHA", "TESTIA ALPHA"]
    )

    # The ambiguous spelling stays unresolved instead of picking one at random.
    assert resolved == {"Testia alpha": lower, "Testia ALPHA": upper}


async def test_no_names_need_no_query(session: AsyncSession) -> None:
    assert await service.find_species_by_scientific_names(session, []) == {}
    assert await service.find_species_by_scientific_names(session, ["  ", ""]) == {}


# --- Categories ---------------------------------------------------------------------------------


async def test_categories_are_the_active_ones_in_display_order(session: AsyncSession) -> None:
    await add_category(session, "zz_hidden", is_active=False)
    try:
        categories = await service.list_categories(session)
        hidden_exists = await service.category_exists(session, "zz_hidden")
    finally:
        await remove_category(session, "zz_hidden")

    assert [category.code for category in categories] == SEEDED_CATEGORY_CODES
    rock = next(category for category in categories if category.code == "rock")
    assert rock == service.CategoryBrief(
        code="rock",
        name_tr="Taş ve Kayaç",
        name_en="Stone and Rock",
        kind=EntityKind.GEOLOGICAL,
        icon_key=None,
        sort_order=60,
    )
    assert await service.category_exists(session, "flower") is True
    assert await service.category_exists(session, "unicorn") is False
    assert hidden_exists is False


# --- Reference images ---------------------------------------------------------------------------


async def test_reference_images_append_in_order_and_one_is_the_cover(
    session: AsyncSession,
) -> None:
    species = await create_species(session)

    first = await add_reference_image(session, species.id, object_key="species/a/first.webp")
    cover = await add_reference_image(
        session, species.id, object_key="species/a/cover.webp", is_primary=True
    )
    new_cover = await add_reference_image(
        session, species.id, object_key="species/a/new-cover.webp", is_primary=True
    )
    images = await service.list_reference_images(session, species.id)

    assert [image.sort_order for image in (first, cover, new_cover)] == [0, 1, 2]
    assert [(image.object_key, image.is_primary) for image in images] == [
        ("species/a/first.webp", False),
        ("species/a/cover.webp", False),
        ("species/a/new-cover.webp", True),
    ]
    assert first.license == "CC BY 4.0"
    covers = await service.cover_images(session, [species.id])
    assert covers[species.id].id == new_cover.id


async def test_the_cover_falls_back_to_the_first_image(session: AsyncSession) -> None:
    with_images = await create_species(session)
    without_images = await create_species(session)
    first = await add_reference_image(session, with_images.id)
    await add_reference_image(session, with_images.id)

    covers = await service.cover_images(session, [with_images.id, without_images.id])

    assert covers == {with_images.id: first}
    assert await service.cover_images(session, []) == {}


async def test_reference_images_link_media_assets_once(session: AsyncSession) -> None:
    species = await create_species(session)
    other = await create_species(session)
    media_id = await insert_media_asset(session)

    image = await add_reference_image(session, species.id, media_id=media_id)
    with pytest.raises(service.ReferenceMediaTakenError) as taken:
        await service.add_reference_media(
            session,
            other.id,
            media_id=media_id,
            object_key="species/b/copy.webp",
            license=None,
            attribution=None,
            source_url=None,
            is_primary=False,
        )
    await session.rollback()
    with pytest.raises(service.ReferenceMediaNotFoundError) as missing:
        await service.add_reference_media(
            session,
            other.id,
            media_id=uuid.uuid4(),
            object_key="species/b/ghost.webp",
            license=None,
            attribution=None,
            source_url=None,
            is_primary=False,
        )
    await session.rollback()

    assert image.media_id == media_id
    assert taken.value.status_code == 409
    assert taken.value.code == "reference_media_taken"
    assert missing.value.status_code == 422
    assert missing.value.code == "unknown_media"
    assert await service.list_reference_images(session, other.id) == []


async def test_deleting_the_media_asset_unlinks_the_image(session: AsyncSession) -> None:
    species = await create_species(session)
    media_id = await insert_media_asset(session)
    image = await add_reference_image(session, species.id, media_id=media_id)

    await session.execute(sa.text("DELETE FROM media_assets WHERE id = :id"), {"id": media_id})
    await session.commit()
    session.expire_all()
    images = await service.list_reference_images(session, species.id)

    assert [(kept.id, kept.media_id) for kept in images] == [(image.id, None)]


async def test_images_of_unknown_species_are_refused(session: AsyncSession) -> None:
    with pytest.raises(service.SpeciesNotFoundError) as caught:
        await add_reference_image(session, uuid.uuid4())

    assert caught.value.status_code == 404
    assert caught.value.code == "species_not_found"


async def test_reference_image_texts_are_trimmed(session: AsyncSession) -> None:
    species = await create_species(session)

    image = await add_reference_image(
        session,
        species.id,
        license="  CC BY-SA 4.0 ",
        attribution="   ",
        source_url=" https://commons.wikimedia.org/wiki/File:Anemone.jpg ",
    )

    assert image.license == "CC BY-SA 4.0"
    assert image.attribution is None
    assert image.source_url == "https://commons.wikimedia.org/wiki/File:Anemone.jpg"


# --- Profiles -----------------------------------------------------------------------------------


async def test_profiles_show_active_entries_with_their_images(session: AsyncSession) -> None:
    anemone = await create_anemone_coronaria(session)
    retired = await create_species(session, is_active=False, habitat_wkt=MANISA_HABITAT_WKT)
    image = await add_reference_image(session, anemone.id)

    profile = await service.get_species_profile(session, anemone.id)

    assert profile.brief == anemone
    assert profile.family == "Ranunculaceae"
    assert profile.endemic_region == "Manisa (Spil Dağı)"
    assert profile.images == (image,)
    assert profile.cover == image
    for missing in (retired.id, uuid.uuid4()):
        with pytest.raises(service.SpeciesNotFoundError):
            await service.get_species_profile(session, missing)
