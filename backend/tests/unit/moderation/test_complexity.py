"""The built-in text rules are linear: adversarial 5,000-character inputs stay under 50 ms
(contract 15.3, complexity bound). Coverage tracing is paused (``no_cover``) so the bound
measures the rules, not the tracer; each input is timed as the best of three runs so a
scheduler pause of the test machine is not mistaken for backtracking."""

# Turkish test texts: the dotless i is a real letter.
# ruff: noqa: RUF001

from __future__ import annotations

import time
from typing import Final

import pytest

from app.core.config import Settings
from app.core.moderation import ContentSurface, DisabledImageModeration
from app.core.moderation_rules import BUILTIN_RULES
from tests.factories.moderation import text_subject

pytestmark = pytest.mark.no_cover

LENGTH: Final = 5000
BOUND_SECONDS: Final = 0.050
TEXT_RULES: Final = ("blocked_terms", "link_limit", "coordinate_disclosure", "reserved_names")


def _fill(unit: str) -> str:
    return (unit * (LENGTH // len(unit) + 1))[:LENGTH]


ADVERSARIAL: Final = {
    "digits": _fill("1"),
    "digit_commas": _fill("1,"),
    "digit_dots": _fill("1."),
    "spaces_and_dots": _fill(" ."),
    "long_url": "https://" + _fill("a")[8:],
    "digits_with_zwsp": _fill("1\u200b"),
    "letters": _fill("a"),
    "scheme_separators": _fill("://"),
    "www_runs": _fill("www."),
    "degree_runs": _fill("1°1'"),
    "decimal_pairs": _fill("38.5512, "),
    "dms_hemispheres": _fill("n 1°1' "),
    "full_width_digits": _fill("\uff11"),
    "map_link_markers": _fill("@1.1,"),
    "geo_prefixes": _fill("geo:"),
    "terms": _fill("orospu "),
    "phrase_starts": _fill("amına "),
    "doubled_letters": _fill("ab"),
    "mixed_separators": _fill("1.1,1 "),
    "dash_separated_pairs": _fill("1.1111 - "),
    "labelled_pairs": _fill("lat 1.1111 lon "),
    "connector_runs": _fill("1.1111 ve "),
    "plain_dms": _fill("1 1 1 n "),
    "plain_dms_colons": _fill("1:1:"),
    "hemisphere_runs": _fill("n "),
    "variation_selectors": _fill("a\ufe00"),
    "look_alike_letters": _fill("\u1d04\u026a"),
    "brand_fragments": _fill("circu"),
}


@pytest.mark.parametrize("rule_name", TEXT_RULES)
@pytest.mark.parametrize("name", sorted(ADVERSARIAL))
async def test_text_rules_are_linear(rule_name: str, name: str) -> None:
    rule = BUILTIN_RULES[rule_name](Settings(_env_file=None), DisabledImageModeration())
    text = ADVERSARIAL[name]
    assert len(text) == LENGTH
    surface = (
        ContentSurface.POST if ContentSurface.POST in rule.surfaces else ContentSurface.IDENTITY
    )
    subject = text_subject(text, surface=surface)

    timings = []
    for _ in range(3):
        start = time.perf_counter()
        await rule.check(subject)  # type: ignore[arg-type]
        timings.append(time.perf_counter() - start)

    assert min(timings) < BOUND_SECONDS, (rule_name, name, min(timings))
