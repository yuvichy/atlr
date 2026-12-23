"""The rule that keeps "best in field" hidden (``atelier.best``, DESIGN 59), on invented labs."""

from typing import Any

import pytest
from research_fixture import payload

from atelier import best

DAY = "2026-12-15"


def lab(field: str | None, *known: str, org: str = "UChicago") -> dict[str, Any]:
    return {"org": org, "field_main": field, "checked_facts": dict.fromkeys(known, DAY)}


def data(*labs: dict[str, Any]) -> dict[str, Any]:
    return {"home": "UChicago", "labs": list(labs)}


GOOD = ("recent", "grants")


@pytest.mark.parametrize(
    ("known", "is_known"),
    [
        (("recent", "grants"), True),
        (("recent", "awards"), True),
        (("recent", "citations"), True),
        (("recent",), False),  # one part is not enough
        (("grants", "awards", "citations"), False),  # "active now" always counts
        ((), False),
    ],
)
def test_a_lab_is_known_by_active_now_and_one_other_part(
    known: tuple[str, ...], is_known: bool
) -> None:
    assert best.lab_known(lab("ai", *known)) is is_known


def test_looked_and_found_nothing_is_known_and_nobody_looked_is_not() -> None:
    looked = {**lab("ai", *GOOD), "recent": []}
    assert best.lab_known(looked)
    assert not best.lab_known({**lab("ai"), "recent": [{"date": DAY}]})


def test_a_field_is_ready_at_five_labs_and_sixty_percent() -> None:
    three_of_five = [lab("ai", *GOOD)] * 3 + [lab("ai")] * 2
    two_of_five = [lab("cs", *GOOD)] * 2 + [lab("cs")] * 3
    four_labs = [lab("law", *GOOD)] * 4
    assert best.ready_fields(data(*three_of_five, *two_of_five, *four_labs)) == {
        "ai": True,
        "cs": False,
    }


def test_labs_at_the_partners_or_with_no_field_do_not_count() -> None:
    away = [lab("ai", *GOOD, org="TTIC")] * 5
    assert best.ready_fields(data(*away, *[lab(None, *GOOD)] * 5)) == {}


def test_the_data_is_good_at_eighty_percent_of_the_fields() -> None:
    def fields(ready: int, not_ready: int) -> dict[str, Any]:
        good = [lab(f"g{n}", *GOOD) for n in range(ready) for _ in range(5)]
        return data(*good, *(lab(f"b{n}") for n in range(not_ready) for _ in range(5)))

    assert best.data_is_good(fields(4, 1))
    assert not best.data_is_good(fields(3, 1))
    assert not best.data_is_good(fields(0, 0))


def test_it_stays_hidden_until_somebody_has_opened_the_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = data(*[lab("ai", *GOOD)] * 5)
    assert best.data_is_good(good) and best.CHECKED_BY_HAND is False
    assert best.best_in_field(good, {}) == best.Best(False, 1, 1, {})
    monkeypatch.setattr(best, "CHECKED_BY_HAND", True)
    assert best.best_in_field(good, {}).offered is False  # and there is no order yet (A5)


def test_the_invented_world_is_not_ready() -> None:
    got = best.best_in_field(payload(), {})
    assert (got.offered, got.ready, got.fields) == (False, 0, 1)
