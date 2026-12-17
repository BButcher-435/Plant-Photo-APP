"""Search text folding (Turkish letters, casing) and query normalisation."""

# Turkish names and places: the dotless i is a letter, not a confusable.
# ruff: noqa: RUF001

from __future__ import annotations

import pytest
from sqlalchemy.dialects import postgresql

from app.core.errors import ValidationError
from app.modules.species import service
from app.modules.species.models import Species


@pytest.mark.parametrize(
    ("text", "folded"),
    [
        ("Çiğdem", "cigdem"),
        ("ÇİĞDEM", "cigdem"),
        ("çiğdem", "cigdem"),
        ("cigdem", "cigdem"),
        # Dotless i, dotted capital I and plain capital I all fold to "i".
        ("Ilgın", "ilgin"),
        ("ILGIN", "ilgin"),
        ("ılgın", "ilgin"),
        ("İzmir kekiği", "izmir kekigi"),
        ("Sığla Ağacı", "sigla agaci"),
        ("Göl Kurbağası", "gol kurbagasi"),
        ("Şakayık", "sakayik"),
        ("Üzüm", "uzum"),
        ("Kâğıt Îmâr Ûmran", "kagit imar umran"),
        ("Anemone  coronaria", "anemone coronaria"),
        ("  Ters \t lale\n", "ters lale"),
        # NFKC: compatibility forms (ligatures, full-width letters) are unified.
        (chr(0xFB01) + "cus", "ficus"),  # the "fi" ligature
        (chr(0xFF21) + "nemone", "anemone"),  # a full-width capital A
        # Decomposed Turkish letters are composed first, then folded.
        ("C" + chr(0x327) + "ig" + chr(0x306) + "dem", "cigdem"),
    ],
)
def test_fold_search_text(text: str, folded: str) -> None:
    assert service.fold_search_text(text) == folded


def test_the_python_and_sql_folds_share_one_table() -> None:
    expression = service.folded_name(Species.common_name_tr)
    compiled = expression.compile(dialect=postgresql.dialect())
    rendered = str(compiled)
    parameters = list(compiled.params.values())

    assert rendered.startswith("lower(translate(species_encyclopedia.common_name_tr")
    folded_from, folded_to = parameters
    assert len(folded_from) == len(folded_to)
    assert service.fold_search_text(folded_from) == folded_to.lower()


@pytest.mark.parametrize(
    "text", ["a", " " + chr(0x131) + " ", "   ", "\t", "%%", "_a_", "a.", "x" * 101]
)
def test_search_queries_need_two_letters_or_digits_and_at_most_a_hundred_characters(
    text: str,
) -> None:
    with pytest.raises(service.InvalidSearchQueryError) as caught:
        service.normalize_search_query(text)

    assert isinstance(caught.value, ValidationError)
    assert caught.value.code == "invalid_search_query"
    assert caught.value.status_code == 422


def test_search_queries_are_folded() -> None:
    assert service.normalize_search_query("  ÇİĞDEM  ") == "cigdem"
    assert service.normalize_search_query("ab") == "ab"
    assert service.normalize_search_query("a1") == "a1"
    assert service.normalize_search_query("Iı%") == "ii%"
    assert service.normalize_search_query("x" * 100) == "x" * 100


def test_scientific_names_are_normalised_like_stored_names() -> None:
    assert service.normalize_scientific_name("  Anemone \t coronaria ") == "Anemone coronaria"


def test_like_wildcards_in_queries_match_literally() -> None:
    statement = service.search_statement(
        "50%_off", filters=service.SpeciesFilters(category_code="flower"), limit=5
    )
    compiled = statement.compile(dialect=postgresql.dialect())
    rendered = str(compiled)

    assert "ESCAPE '/'" in rendered
    assert "word_similarity" in rendered
    assert " 50/%/_off" in compiled.params.values()
    assert "flower" in compiled.params.values()
