"""site/order.js, the scheme of your own order (DESIGN.md 66): plain data, run in a bare page.

A move is remembered as "stands right after X"; everything else keeps the order by fit it is given.
Letters stand for labs, and a list is always given as the page sorts it.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import launch

pytestmark = pytest.mark.browser

ORDER_JS = Path(__file__).resolve().parents[1] / "site" / "order.js"
T0 = 1_766_000_000_000  # any moment, in ms


@pytest.fixture(scope="module")
def page() -> Iterator[Any]:
    for browser in launch():
        page = browser.new_page()
        page.evaluate(ORDER_JS.read_text(encoding="utf-8"))
        yield page


def ids(text: str) -> list[str]:
    return list(text)


class List:
    """One list and its moves, as a window holds them."""

    def __init__(self, page: Any, labs: str, moves: dict[str, Any] | None = None) -> None:
        self.page, self.labs, self.moves, self.now = page, labs, moves or {}, T0

    def move(self, lab: str, to: Any) -> "List":
        self.now += 1000
        self.moves = self.page.evaluate(
            "([ids, moves, id, to, now]) => AtlrOrder.move(ids, moves, id, to, now)",
            [ids(self.labs), self.moves, lab, to, self.now],
        )
        return self

    def shown(self, labs: str | None = None) -> str:
        out: list[str] = self.page.evaluate(
            "([ids, moves]) => AtlrOrder.sequence(ids, moves)", [ids(labs or self.labs), self.moves]
        )
        return "".join(out)


def after(lab: str) -> dict[str, str]:
    return {"after": lab}


def before(lab: str) -> dict[str, str]:
    return {"before": lab}


def merge(page: Any, base: Any, local: Any, remote: Any) -> Any:
    return page.evaluate("(sides) => AtlrOrder.merge(...sides)", [base, local, remote])


# ---- one window ---------------------------------------------------------------------------------


def test_only_the_moved_lab_is_remembered(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("a"))
    assert held.shown() == "aebcdf"
    assert {lab: m["after"] for lab, m in held.moves.items()} == {"e": ["a", "^"]}


def test_a_lab_back_in_its_place_by_fit_is_no_longer_remembered(page: Any) -> None:
    held = List(page, "abcdef").move("e", before("d"))
    assert held.shown() == "abcedf" and list(held.moves) == ["e"]
    assert held.move("e", after("d")).moves == {}
    assert held.move("a", "^").moves == {}  # it was on top already


def test_the_two_ends_of_a_list(page: Any) -> None:
    held = List(page, "abcd").move("c", "^").move("d", "^").move("a", "$").move("b", "$")
    assert held.shown() == "dcab"
    # a new lab with the best or the lowest fit does not come between a lab and its end
    assert held.shown("nabcdz") == "dcnzab"


def test_every_move_puts_one_lab_there_and_leaves_the_others(page: Any) -> None:
    """1,800 moves without a rule in them: after each the list is the one before it with that one lab
    taken out and put where it was asked for, and of each lab at most one move is kept."""
    wrong = page.evaluate(
        """() => {
          let seed = 7;
          const pick = (n) => (seed = (seed * 48271) % 2147483647) % n;
          const ids = Array.from({ length: 14 }, (_, i) => 'lab' + i);
          const wrong = [];
          for (let round = 0; round < 60; round++) {
            let moves = {};
            for (let step = 0; step < 30; step++) {
              const was = AtlrOrder.sequence(ids, moves);
              const id = ids[pick(14)];
              const rest = was.filter((x) => x !== id);
              const at = pick(14);
              const to = [AtlrOrder.TOP, AtlrOrder.END, at < 13 ? { before: rest[at] } : { after: rest[12] },
                at ? { after: rest[at - 1] } : { before: rest[0] }][pick(4)];
              const want = rest.slice();
              want.splice(to === AtlrOrder.TOP ? 0 : to === AtlrOrder.END ? 13 : at, 0, id);
              moves = AtlrOrder.move(ids, moves, id, to, 1766000000000 + (pick(9) - 4) * 1000);
              const is = AtlrOrder.sequence(ids, moves);
              if (is.join() !== want.join()) wrong.push([round, step, want.join(), is.join()]);
            }
          }
          return wrong;
        }"""
    )
    assert wrong == []


# ---- after a refresh ----------------------------------------------------------------------------


def test_new_labs_take_their_place_by_fit_around_yours(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("a")).move("f", after("e"))
    assert held.shown() == "aefbcd"
    assert held.shown("naxbcdef") == "naefxbcd"  # n and x are new


def test_a_moved_lab_that_is_rated_anew_stays_where_you_put_it(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("b"))
    assert held.shown() == held.shown("abcdfe") == held.shown("eabcdf") == "abecdf"


def test_a_lab_stays_with_the_one_it_was_put_after(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("b"))
    assert held.shown("bacdef") == "beacdf"


def test_when_the_lab_before_it_is_gone_the_next_one_before_counts(page: Any) -> None:
    held = List(page, "abcdef").move("f", after("c"))
    assert held.shown() == "abcfde"
    assert held.shown("abdef") == "abfde"
    assert held.shown("adef") == "afde"
    assert held.shown("def") == "fde"  # it had stood near the top: nothing was before a
    assert held.shown() == "abcfde"  # and they come back to what it was


def test_a_lab_of_which_nothing_is_left_goes_by_its_fit(page: Any) -> None:
    held = List(page, "abcdefgh").move("h", after("f"))
    assert held.moves["h"]["after"] == ["f", "e", "d", "c"]
    assert held.shown("abgh") == "abgh"


def test_the_others_stay_when_the_lab_they_stood_after_is_moved_away(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("b")).move("f", after("e"))
    assert held.shown() == "abefcd"
    assert held.move("b", "$").shown() == "aefcdb"
    assert held.move("a", after("c")).shown() == "efcadb"


def test_a_lab_with_a_new_id_keeps_its_place_and_those_after_it_too(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("b")).move("f", after("e"))
    out = page.evaluate(
        """(order) => {
          const n = AtlrOrder.follow(order, new Map([['b', 'B'], ['e', 'E'], ['f', 'F'], ['zz', 'x']]));
          return [n, order, AtlrOrder.follow(order, new Map([['b', 'B']]))];
        }""",
        {"field:ai": held.moves},
    )
    assert out[0] == 2 and out[2] == 0  # followed once, and never again
    assert List(page, "aBcdEF", out[1]["field:ai"]).shown() == "aBEFcd"


def test_two_records_that_became_one_keep_the_newer_place(page: Any) -> None:
    held = List(page, "abcdef").move("e", after("a")).move("f", after("c"))
    out = page.evaluate(
        "(o) => { AtlrOrder.follow(o, new Map([['e', 'f'], ['b', 'a']])); return o; }",
        {"l": held.moves},
    )
    assert out == {"l": {"f": {"after": ["c", "a"], "at": held.moves["f"]["at"]}}}


# ---- two windows --------------------------------------------------------------------------------


def test_the_moves_of_two_windows_are_both_kept(page: Any) -> None:
    base = List(page, "abcdef").move("f", after("a"))
    one = List(page, "abcdef", base.moves).move("e", after("b"))
    two = List(page, "abcdef", base.moves).move("a", after("d"))
    both = merge(page, {"l": base.moves}, {"l": one.moves}, {"l": two.moves})
    assert set(both["l"]) == {"a", "e", "f"}
    assert both == merge(page, {"l": base.moves}, {"l": two.moves}, {"l": one.moves})
    assert List(page, "abcdef", both["l"]).shown() == "fbecda"


def test_what_both_windows_moved_goes_to_the_newer_and_a_removal_stands(page: Any) -> None:
    base = List(page, "abcdef").move("f", after("a")).move("e", after("b"))
    one = List(page, "abcdef", base.moves).move("f", after("c"))
    two = List(page, "abcdef", base.moves)
    two.now += 60_000
    two.move("f", "^").move("e", "$").move("e", before("f"))
    both = merge(page, {"l": base.moves}, {"l": one.moves}, {"l": two.moves})
    assert both["l"]["f"] == two.moves["f"]
    # one window forgot its order, the other did nothing: it is forgotten
    assert merge(page, {"l": base.moves}, {}, {"l": base.moves}) == {}
    # one forgot it, the other moved a lab meanwhile: that move stays
    left = merge(page, {"l": base.moves}, {}, {"l": one.moves})
    assert list(left["l"]) == ["f"]


def test_a_window_that_sends_no_order_takes_nothing_away(page: Any) -> None:
    mine = {"l": List(page, "abc").move("c", "^").moves}
    assert merge(page, mine, mine, None) == mine == merge(page, mine, None, mine)
    assert merge(page, None, None, None) is None


def test_labs_put_after_each_other_in_two_windows_make_no_circle(page: Any) -> None:
    one = List(page, "abcdef").move("b", after("e"))
    two = List(page, "abcdef")
    two.now += 60_000
    two.move("e", after("b"))
    both = merge(page, None, {"l": one.moves}, {"l": two.moves})
    shown = List(page, "abcdef", both["l"]).shown()
    assert sorted(shown) == ids("abcdef")  # nobody is lost, and the newer move holds
    assert shown.index("e") == shown.index("b") + 1
    # a later move sees the list as it is shown, and changes nothing else
    held = List(page, "abcdef", both["l"])
    held.now += 120_000
    want = "a" + "".join(x for x in shown if x != "a")
    assert held.move("a", "^").shown() == want


# ---- as it is saved -----------------------------------------------------------------------------

BAD: list[Any] = [
    [],
    {"l": []},
    {"l": {"a": {"after": [], "at": "2026-12-23"}}},
    {"l": {"a": {"after": ["b"] * 6, "at": "2026-12-23"}}},
    {"l": {"a": {"after": "b", "at": "2026-12-23"}}},
    {"l": {"a": {"after": ["b"], "at": "soon"}}},
    {"l": {"a": {"after": ["b"]}}},
    {"l": {"a": {"after": ["b"], "at": "2026-12-23", "by": "me"}}},
    {"l": {"a": {"after": [""], "at": "2026-12-23"}}},
    {"": {"a": {"after": ["b"], "at": "2026-12-23"}}},
    {"l": {f"lab{n}": {"after": ["^"], "at": "2026-12-23"} for n in range(4001)}},
]

CHECK = """(raw) => AtlrOrder.plain(AtlrOrder.check(raw,
  (k) => { if (typeof k !== 'string' || !k) throw new Error('bad key'); },
  (v) => { if (!/^\\d{4}-/.test(v)) throw new Error('bad date'); return v; }))"""


@pytest.mark.parametrize("raw", BAD)
def test_a_bad_order_is_refused(page: Any, raw: Any) -> None:
    with pytest.raises(Exception, match=r"Error"):
        page.evaluate(CHECK, raw)


def test_a_good_order_is_copied_sorted_and_without_empty_lists(page: Any) -> None:
    move = {"after": ["b", "^"], "at": "2026-12-23T01:02:03.004Z"}
    out = page.evaluate(CHECK, {"z": {"b": move, "a": move}, "e": {}, "a": {"a": move}})
    assert list(out) == ["a", "z"] and list(out["z"]) == ["a", "b"]
    assert page.evaluate(CHECK, {}) == {}


def test_the_oldest_moves_go_when_there_are_too_many(page: Any) -> None:
    out = page.evaluate(
        """() => {
          const at = (n) => new Date(1766000000000 + n).toISOString();
          const many = {};
          for (let n = 0; n < 4000; n++) many['lab' + n] = { after: ['^'], at: at(n) };
          const was = { old: many };
          const now = AtlrOrder.replaced(was, 'new', { x: { after: ['^'], at: at(9000) } });
          return [Object.keys(now.old).length, 'lab0' in now.old, Object.keys(was.old).length, now.new];
        }"""
    )
    assert out[:3] == [3999, False, 4000] and list(out[3]) == ["x"]
