"""The public species API: categories, browse with keyset cursors, Turkish-aware
search ranking, filters and the detail view."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jsoncodec
from app.core.config import Settings
from app.core.pagination import CursorCodec
from app.core.storage import object_storage
from tests.factories.species import add_reference_image, create_anemone_coronaria, create_species
from tests.integration.species.helpers import ACTIVE_NAMES, create_turkish_flora

SPECIES = "/api/v1/species"

SUMMARY_KEYS = {
    "id",
    "scientific_name",
    "common_name_tr",
    "common_name_en",
    "category_code",
    "is_endemic",
    "is_protected",
    "iucn_status",
    "is_location_sensitive",
    "has_habitat_range",
    "cover_image_url",
}


async def _names(client: httpx.AsyncClient, **params: Any) -> list[str]:
    response = await client.get(SPECIES, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["next_cursor"] is None
    return [item["scientific_name"] for item in body["items"]]


# --- Categories ---------------------------------------------------------------------------------


async def test_categories_are_listed_in_display_order(
    client: httpx.AsyncClient, api_settings: Settings
) -> None:
    response = await client.get(f"{SPECIES}/categories")
    again = await client.get(f"{SPECIES}/categories")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["code"] for item in items] == [
        "plant",
        "flower",
        "tree",
        "animal",
        "insect",
        "rock",
        "mountain",
    ]
    assert items[5] == {
        "code": "rock",
        "name_tr": "Taş ve Kayaç",
        "name_en": "Stone and Rock",
        "kind": "geological",
        "icon_url": None,
    }
    assert again.json() == response.json()


# --- Browse -------------------------------------------------------------------------------------


async def test_browsing_pages_through_active_entries_by_scientific_name(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await create_turkish_flora(session)

    names: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        response = await client.get(SPECIES, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["items"]) <= 3
        assert all(set(item) == SUMMARY_KEYS for item in body["items"])
        names.extend(item["scientific_name"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert names == ACTIVE_NAMES
    assert pages == 4
    assert "Anemone retirata" not in names


async def test_a_full_last_page_has_no_next_cursor(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    for name in ("Alpha testii", "Beta testii"):
        await create_species(session, scientific_name=name)

    response = await client.get(SPECIES, params={"limit": 2})

    assert [item["scientific_name"] for item in response.json()["items"]] == [
        "Alpha testii",
        "Beta testii",
    ]
    assert response.json()["next_cursor"] is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"category": "tree"}, ["Liquidambar orientalis", "Pinus brutia", "Tamarix smyrnensis"]),
        ({"endemic": "true"}, ["Anemone coronaria", "Liquidambar orientalis"]),
        ({"protected": "true"}, ["Fritillaria imperialis"]),
        (
            {"sensitive": "true"},
            [
                "Anemone coronaria",
                "Fritillaria imperialis",
                "Galanthus elwesii",
                "Liquidambar orientalis",
                "Testudo graeca",
            ],
        ),
        (
            {"sensitive": "false", "category": "flower"},
            ["Anemone blanda", "Crocus biflorus", "Tulipa sylvestris"],
        ),
        ({"category": "rock"}, []),
        ({"category": "unicorn"}, []),
    ],
)
async def test_browse_filters(
    client: httpx.AsyncClient,
    session: AsyncSession,
    params: dict[str, str],
    expected: list[str],
) -> None:
    await create_turkish_flora(session)

    assert await _names(client, **params) == expected


async def test_the_listing_marks_sensitive_entries_and_shows_cover_images(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    anemone = await create_anemone_coronaria(session)
    await add_reference_image(session, anemone.id, object_key="species/anemone/side.webp")
    await add_reference_image(
        session, anemone.id, object_key="species/anemone/cover.webp", is_primary=True
    )
    await create_species(session, scientific_name="Quercus coccifera", category_code="tree")

    response = await client.get(SPECIES)

    first, second = response.json()["items"]
    assert first == {
        "id": str(anemone.id),
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "is_endemic": True,
        "is_protected": False,
        "iucn_status": None,
        "is_location_sensitive": True,
        "has_habitat_range": True,
        "cover_image_url": object_storage.public_url("species/anemone/cover.webp"),
    }
    assert second["scientific_name"] == "Quercus coccifera"
    assert second["cover_image_url"] is None


@pytest.mark.parametrize(
    "cursor",
    ["garbage", "eyJzIjoic3BlY2llcy5icm93c2UiLCJrIjpbXX0.AAAA", "a.b.c"],
)
async def test_invalid_cursors_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, cursor: str
) -> None:
    response = await client.get(SPECIES, params={"cursor": cursor})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_cursor"


async def test_tampered_and_foreign_cursors_are_rejected(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    await create_turkish_flora(session)
    cursor = (await client.get(SPECIES, params={"limit": 2})).json()["next_cursor"]
    payload, _, tag = cursor.partition(".")
    tampered = f"{payload[:-2]}AA.{tag}"
    codec = CursorCodec.from_settings(api_settings.security)
    foreign = codec.encode("observations.mine", ["Anemone blanda", str(uuid.uuid4())])

    for bad in (tampered, foreign):
        response = await client.get(SPECIES, params={"cursor": bad})
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_cursor"


async def test_a_cursor_cannot_continue_a_search(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await create_turkish_flora(session)
    cursor = (await client.get(SPECIES, params={"limit": 2})).json()["next_cursor"]

    response = await client.get(SPECIES, params={"q": "lale", "cursor": cursor})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_cursor"


@pytest.mark.parametrize("limit", [0, 101, -1])
async def test_the_limit_is_bounded(client: httpx.AsyncClient, limit: int) -> None:
    response = await client.get(SPECIES, params={"limit": limit})

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


# --- Search -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "best"),
    [
        # Turkish letters typed with or without a Turkish keyboard.
        ("cigdem", "Crocus biflorus"),
        ("ÇİĞDEM", "Crocus biflorus"),
        ("çiğdem", "Crocus biflorus"),
        ("ılgın", "Tamarix smyrnensis"),
        ("ILGIN", "Tamarix smyrnensis"),
        ("Ilgin", "Tamarix smyrnensis"),
        ("sigla", "Liquidambar orientalis"),
        ("SIĞLA AĞACI", "Liquidambar orientalis"),
        ("kizilcam", "Pinus brutia"),
        ("tosbaga", "Testudo graeca"),
        # Typos.
        ("kardelan", "Galanthus elwesii"),
        ("Galantus", "Galanthus elwesii"),
        # English and scientific names.
        ("tortoise", "Testudo graeca"),
        ("sweetgum", "Liquidambar orientalis"),
        ("crocus bif", "Crocus biflorus"),
        # An exact name beats names that merely contain the query.
        ("ters lale", "Fritillaria imperialis"),
        ("anemon lalesi", "Anemone coronaria"),
    ],
)
async def test_search_finds_turkish_names_however_they_are_typed(
    client: httpx.AsyncClient, session: AsyncSession, query: str, best: str
) -> None:
    await create_turkish_flora(session)

    names = await _names(client, q=query)

    assert names[:1] == [best]


async def test_search_ranks_exact_then_word_prefix_then_similarity(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await create_turkish_flora(session)

    lale = await _names(client, q="lale")
    anemone = await _names(client, q="anemone")

    # "Ters lale" and "Yabani lale" contain the word itself (scientific name
    # breaks the tie); "Anemon lalesi" only a word starting with it.
    assert lale[:3] == ["Fritillaria imperialis", "Tulipa sylvestris", "Anemone coronaria"]
    assert "Pinus brutia" not in lale
    # Both anemones have a name word starting with "anemone"; the retired one
    # is never found.
    assert anemone[:2] == ["Anemone blanda", "Anemone coronaria"]
    assert "Anemone retirata" not in anemone


async def test_search_combines_with_filters_and_limit(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    await create_turkish_flora(session)

    assert await _names(client, q="anemone", endemic="true") == ["Anemone coronaria"]
    assert await _names(client, q="lale", category="tree") == []
    assert await _names(client, q="lale", limit=1) == ["Fritillaria imperialis"]


@pytest.mark.parametrize("query", ["zzqqxx", "qqq www"])
async def test_search_without_matches(
    client: httpx.AsyncClient, session: AsyncSession, query: str
) -> None:
    await create_turkish_flora(session)

    assert await _names(client, q=query) == []


@pytest.mark.parametrize("query", ["a", " ı ", "   ", "%%", "__", "%a%", "a-"])
async def test_search_queries_need_two_letters_or_digits(
    client: httpx.AsyncClient, session: AsyncSession, query: str
) -> None:
    response = await client.get(SPECIES, params={"q": query})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_search_query"


async def test_overlong_search_queries_are_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get(SPECIES, params={"q": "x" * 101})

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


# --- Detail -------------------------------------------------------------------------------------


async def test_the_detail_shows_the_entry_without_its_habitat_polygon(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    anemone = await create_anemone_coronaria(session)
    side = await add_reference_image(
        session,
        anemone.id,
        object_key="species/anemone/side.webp",
        source_url="https://commons.wikimedia.org/wiki/File:Anemone_coronaria.jpg",
    )
    cover = await add_reference_image(
        session, anemone.id, object_key="species/anemone/cover.webp", is_primary=True
    )

    response = await client.get(f"{SPECIES}/{anemone.id}")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "id": str(anemone.id),
        "scientific_name": "Anemone coronaria",
        "common_name_tr": "Anemon lalesi",
        "common_name_en": "Poppy anemone",
        "category_code": "flower",
        "is_endemic": True,
        "is_protected": False,
        "iucn_status": None,
        "is_location_sensitive": True,
        "has_habitat_range": True,
        "cover_image_url": object_storage.public_url("species/anemone/cover.webp"),
        "taxon_rank": "species",
        "kingdom": "Plantae",
        "phylum": None,
        "class_name": None,
        "order_name": None,
        "family": "Ranunculaceae",
        "genus": "Anemone",
        "description": None,
        "endemic_region": "Manisa (Spil Dağı)",
        "active_months": [2, 3, 4, 5],
        "rarity_score": 0.8,
        "external_refs": {"gbif_key": 3033830},
        "images": [
            {
                "id": str(side.id),
                "url": object_storage.public_url("species/anemone/side.webp"),
                "license": "CC BY 4.0",
                "attribution": "Circuif test fixture",
                "source_url": "https://commons.wikimedia.org/wiki/File:Anemone_coronaria.jpg",
                "is_primary": False,
            },
            {
                "id": str(cover.id),
                "url": object_storage.public_url("species/anemone/cover.webp"),
                "license": "CC BY 4.0",
                "attribution": "Circuif test fixture",
                "source_url": None,
                "is_primary": True,
            },
        ],
    }
    # Nothing of the range: no geometry text and none of its vertices.
    text = jsoncodec.dumps_text(body)
    assert "POLYGON" not in text.upper()
    assert "habitat_polygon" not in text
    for vertex in ("27.2", "27.8", "38.45", "38.8"):
        assert vertex not in text


async def test_reference_image_urls_point_to_the_public_bucket(
    client: httpx.AsyncClient, session: AsyncSession, api_settings: Settings
) -> None:
    species = await create_species(session)
    await add_reference_image(session, species.id, object_key="species/x/cover.webp")

    body = (await client.get(f"{SPECIES}/{species.id}")).json()

    url = body["images"][0]["url"]
    assert api_settings.storage.public_bucket in url
    assert url.endswith("/species/x/cover.webp")
    assert body["cover_image_url"] == url


async def test_inactive_and_unknown_entries_are_not_found(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    retired = await create_species(session, is_active=False)

    for species_id in (retired.id, uuid.uuid4()):
        response = await client.get(f"{SPECIES}/{species_id}")
        assert response.status_code == 404
        assert response.json()["code"] == "species_not_found"


async def test_a_malformed_id_is_a_validation_error(client: httpx.AsyncClient) -> None:
    response = await client.get(f"{SPECIES}/not-a-uuid")

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_failed"


async def test_the_api_is_public(client: httpx.AsyncClient, session: AsyncSession) -> None:
    species = await create_species(session)

    for path in (f"{SPECIES}/categories", SPECIES, f"{SPECIES}/{species.id}"):
        response = await client.get(path)
        assert response.status_code == 200, path
        assert "WWW-Authenticate" not in response.headers
