"""site/learned.js, the learned order as plain data (DESIGN.md 68), run in a bare page; and that the
Python copies of the page's order (atelier.me.taste) say the same as the page. Invented labs."""

import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from learn_world import page as invented
from v6_helpers import launch

from atelier.me.taste import by_fit, places, read_labs, sequence

pytestmark = pytest.mark.browser

SITE = Path(__file__).resolve().parents[1] / "site"
AT = "2026-12-23T01:00:00.000Z"
LATER = "2026-12-23T02:00:00.000Z"
SAID = {"id": "s1", "text": "you put birdsong above tides", "from": ["starred Echo Lab"]}
RUN = {"id": "r2", "at": AT, "moved": 9, "order": {"5": ["b", "a"]}, "said": [SAID]}
BEFORE = {"id": "r1", "at": AT, "moved": 1, "order": {"5": ["a", "b"]}, "said": []}
LEARNED = {"runs": [RUN, BEFORE], "test": None}


@pytest.fixture(scope="module")
def page() -> Iterator[Any]:
    for browser in launch():
        page = browser.new_page()
        for name in ("order.js", "learned.js"):
            page.evaluate((SITE / name).read_text(encoding="utf-8"))
        yield page


def js(page: Any, name: str, *args: Any) -> Any:
    return page.evaluate("([name, args]) => AtlrLearned[name](...args)", [name, list(args)])


# ---- the same rule in the page and in Python -------------------------------------------------------


def test_a_lab_stands_where_python_says(page: Any) -> None:
    chance = random.Random(5)
    for _ in range(40):
        labs = read_labs(
            invented(), {f"p{n}": {"mine_fit": 5} for n in chance.sample(range(18), 3)}
        )
        labs = [x for x in labs if chance.random() < 0.9]
        known = [f"lab:{n:02d}" for n in range(20)]  # two of them are no labs
        chance.shuffle(known)
        order = {5: known[:9], 4: known[9:14]}
        got = page.evaluate(
            """([order, labs]) => {
              const by = new Map(labs.map((x) => [x[0], x]));
              const place = AtlrLearned.places({ order }, (id) => by.has(id) ? by.get(id).slice(1) : null);
              return Object.fromEntries(labs.map(([id, fit, tie]) => [id, place(id, fit, tie)]));
            }""",
            [{str(k): v for k, v in order.items()}, [[x.id, x.fit, x.tie] for x in labs]],
        )
        assert got == places(labs, order)
        assert len(by_fit(labs, order)) == len(labs)


def test_your_own_order_is_the_same_in_python(page: Any) -> None:
    chance = random.Random(9)
    for _ in range(60):
        ids = [f"lab{n}" for n in range(9)]
        moves: dict[str, Any] = {}
        for n, one in enumerate(chance.sample([*ids, "gone"], 5)):
            trail = chance.sample([i for i in [*ids, "other"] if i != one], 3)
            after = [*trail, chance.choice("^$")] if chance.random() < 0.7 else trail
            moves[one] = {
                "after": after,
                "at": f"2026-12-23T01:00:{chance.randrange(3):02d}.{n:03d}Z",
            }
        shown = page.evaluate("([ids, moves]) => AtlrOrder.sequence(ids, moves)", [ids, moves])
        assert shown == sequence(ids, moves), moves


def test_without_an_order_nothing_has_a_place(page: Any) -> None:
    got = page.evaluate(
        """() => { const p = AtlrLearned.places(null); const q = AtlrLearned.places({ order: { 5: [] } }, () => null);
          return [p('a', 5, 1), q('a', 5, 1), q('a', 3, 1), q('a', null, 1)]; }"""
    )
    assert got == [0, -0.5, 0, 0]


# ---- what you said about it --------------------------------------------------------------------------


def test_an_order_taken_back_makes_room_for_the_one_before(page: Any) -> None:
    assert js(page, "current", LEARNED, None)["id"] == "r2"
    once = js(page, "turn", None, RUN, 1_766_500_000_000)
    assert list(once) == ["run:r2"] and js(page, "current", LEARNED, once)["id"] == "r1"
    assert js(page, "statements", LEARNED, once) == []  # what it rested on goes with it
    both = js(page, "turn", once, BEFORE, 1_766_500_000_000)
    assert js(page, "current", LEARNED, both) is None
    assert js(page, "turn", once, RUN, 1_766_500_000_000) == {}
    assert js(page, "current", None, None) is None


def test_an_order_the_page_cannot_read_is_as_none(page: Any) -> None:
    broken = [{**RUN, "at": "soon"}, {**RUN, "order": None}, {**RUN, "order": {"5": 3}}, 7, {}]
    for one in broken:
        assert js(page, "current", {"runs": [one]}, None) is None, one
        assert js(page, "current", {"runs": [one, BEFORE]}, None)["id"] == "r1"
    assert js(page, "current", {"runs": "x"}, None) is None


def test_your_words_replace_a_statement_and_stay(page: Any) -> None:
    assert js(page, "statements", LEARNED, None) == [{**SAID, "yours": False}]
    mine = js(page, "reword", LEARNED, None, "s1", "I want birds", 1_766_500_000_000)
    assert mine["said:s1"]["was"] == SAID["text"]
    assert js(page, "statements", LEARNED, mine) == [
        {**SAID, "text": "I want birds", "yours": True}
    ]
    kept = [{"id": "s1", "text": "I want birds", "from": [], "yours": True}]
    assert (
        js(page, "statements", {"runs": [BEFORE]}, mine) == kept
    )  # a newer order says other things
    again = js(page, "reword", {"runs": [BEFORE]}, mine, "s1", "", 1_766_500_000_000)
    assert again["said:s1"]["was"] == SAID["text"]  # still what was learned, not your first words
    assert js(page, "statements", LEARNED, again) == []
    assert js(page, "reword", LEARNED, None, "none", "x", 0)["said:none"]["was"] == ""


def test_the_oldest_words_go_when_there_are_too_many(page: Any) -> None:
    full = {f"run:{n}": {"at": f"2025-12-01T01:00:00.{n:03d}Z"} for n in range(500)}
    more = js(page, "reword", LEARNED, full, "s1", "", 1_766_500_000_000)
    assert len(more) == 500 and "said:s1" in more and "run:0" not in more
    assert len(js(page, "turn", full, RUN, 1_766_500_000_000)) == 500


def test_the_line_that_says_what_changed(page: Any) -> None:
    line = "moved 9 labs: you put birdsong above tides"
    assert js(page, "change", LEARNED, None) == line
    gone = js(page, "reword", LEARNED, None, "s1", "", 0)
    assert js(page, "change", LEARNED, gone) == "moved 9 labs, after your marks"
    assert js(page, "change", {"runs": [BEFORE]}, None) == "moved 1 lab, after your marks"


# ---- as it is saved ------------------------------------------------------------------------------------


def checked(page: Any, raw: Any) -> Any:
    return page.evaluate(
        """(raw) => { const text = (s) => { if (typeof s !== 'string' || !s) throw new Error('bad'); return s; };
          try { return AtlrLearned.plain(AtlrLearned.check(raw, text, text)); } catch (e) { return e.message; } }""",
        raw,
    )


def test_a_good_state_is_kept_and_a_bad_one_refused(page: Any) -> None:
    good = {"run:a": {"at": AT}, "said:b": {"at": AT, "was": "x", "text": ""}}
    assert checked(page, good) == good and list(
        checked(page, dict(reversed(good.items())))
    ) == list(good)
    bad = [
        [],
        {"other": {"at": AT}},
        {"run:a": 3},
        {"run:a": {"at": ""}},
        {"run:a": {"at": AT, "text": "x"}},
        {"said:a": {"at": AT, "was": "x"}},
        {"said:a": {"at": AT, "was": "x", "text": "y" * 201}},
        {f"run:{n}": {"at": AT} for n in range(501)},
    ]
    assert all(isinstance(checked(page, raw), str) for raw in bad)


def test_two_windows_keep_what_both_said(page: Any) -> None:
    a, b = {"run:a": {"at": AT}}, {"said:b": {"at": AT, "was": "x", "text": "y"}}
    newer = {"said:b": {"at": LATER, "was": "x", "text": ""}}
    assert js(page, "merge", None, a, b) == {**a, **b}
    assert js(page, "merge", None, a, None) == a and js(page, "merge", None, None, b) == b
    assert js(page, "merge", None, None, None) is None
    assert js(page, "merge", a, {}, a) == {}  # one window took it back
    assert js(page, "merge", b, b, newer) == js(page, "merge", b, newer, b) == newer
    assert js(page, "merge", None, b, newer) == js(page, "merge", None, newer, b) == newer
    assert [js(page, "any", x) for x in (None, {}, a)] == [False, False, True]
