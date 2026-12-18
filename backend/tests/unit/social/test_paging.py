"""``scan_page``: keyset pages filtered after the query, with bounded top-up rounds."""

from __future__ import annotations

import pytest

from app.modules.social.paging import Key, ScanResult, keys_of, scan_page


class Rows:
    """Rows 1..``total`` in list order; ``visible`` decides what ``keep`` returns."""

    def __init__(self, total: int, visible: set[int] | None = None) -> None:
        self.rows = list(range(1, total + 1))
        self.visible = visible if visible is not None else set(self.rows)
        self.fetches: list[tuple[Key | None, int]] = []

    async def fetch(self, after: Key | None, count: int) -> list[int]:
        self.fetches.append((after, count))
        start = 0 if after is None else int(str(after[0]))
        return [row for row in self.rows if row > start][:count]

    async def keep(self, rows: list[int]) -> list[int]:
        return [row for row in rows if row in self.visible]

    async def page(self, *, after: Key | None, limit: int, rounds: int) -> ScanResult[int]:
        return await scan_page(
            after=after,
            limit=limit,
            max_rounds=rounds,
            fetch=self.fetch,
            key=lambda row: (row,),
            keep=self.keep,
        )


async def test_a_full_page_continues_after_its_last_item() -> None:
    rows = Rows(10)

    first = await rows.page(after=None, limit=3, rounds=2)
    second = await rows.page(after=first.next_key, limit=3, rounds=2)

    assert (first.items, first.next_key) == ([1, 2, 3], (3,))
    assert (second.items, second.next_key) == ([4, 5, 6], (6,))
    assert rows.fetches[0] == (None, 4)


async def test_the_last_page_has_no_cursor() -> None:
    rows = Rows(5)
    page = await rows.page(after=(3,), limit=3, rounds=2)
    assert (page.items, page.next_key) == ([4, 5], None)


async def test_an_exactly_full_last_page_has_no_cursor() -> None:
    rows = Rows(3)
    page = await rows.page(after=None, limit=3, rounds=1)
    assert (page.items, page.next_key) == ([1, 2, 3], None)


async def test_invisible_rows_are_topped_up_from_later_slices() -> None:
    rows = Rows(20, visible={2, 9, 10, 11, 15})

    page = await rows.page(after=None, limit=3, rounds=5)

    assert (page.items, page.next_key) == ([2, 9, 10], (10,))
    # Each round asks for what is still missing (plus one to detect more).
    assert [count for _, count in rows.fetches] == [4, 3, 3, 1]


async def test_a_full_page_found_in_the_last_round_continues_after_the_scanned_rows() -> None:
    rows = Rows(20, visible={2, 9, 10, 15})

    page = await rows.page(after=None, limit=3, rounds=5)

    # Rounds ran out before a fourth visible row proved there is more.
    assert (page.items, page.next_key) == ([2, 9, 10], (12,))
    rest = await rows.page(after=page.next_key, limit=3, rounds=5)
    assert (rest.items, rest.next_key) == ([15], None)


async def test_rounds_running_out_return_a_short_page_with_the_scanned_position() -> None:
    rows = Rows(50, visible={40})

    page = await rows.page(after=None, limit=3, rounds=2)

    assert page.items == []
    assert page.next_key == (8,)
    assert len(rows.fetches) == 2
    rest = await rows.page(after=page.next_key, limit=3, rounds=20)
    assert (rest.items, rest.next_key) == ([40], None)


@pytest.mark.parametrize(("limit", "rounds"), [(0, 1), (1, 0)])
async def test_limit_and_rounds_must_be_positive(limit: int, rounds: int) -> None:
    with pytest.raises(ValueError, match="must be >= 1"):
        await Rows(3).page(after=None, limit=limit, rounds=rounds)


def test_keys_of_turns_cursor_values_into_a_key() -> None:
    assert keys_of(["a", 1]) == ("a", 1)
