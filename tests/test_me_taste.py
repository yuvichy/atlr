"""What your marks on labs imply, and the test a learned order must pass (atelier.me.taste). Invented
labs; the page's own scheme (site/order.js) runs beside its Python copy in tests/test_learned_scheme.py."""

import random
from collections.abc import Callable
from typing import Any

import pytest
from learn_world import AT, HOME, page, put, star

from atelier.me import taste
from atelier.me.taste import Lab, Mark, Pair, by_fit, implied, listed, moved, read_labs, read_marks


def world(state: dict[str, Any] | None = None, **labs: Any) -> tuple[list[Lab], list[Mark]]:
    state = state or {}
    rows = read_labs(page(**labs), state.get("items") or {})
    return by_fit(rows, {}), read_marks(rows, state)


def ids(*numbers: int) -> list[str]:
    return [f"lab:{n:02d}" for n in numbers]


# ---- the page's labs ------------------------------------------------------------------------------


def test_a_lab_has_the_fit_the_page_shows_and_yours_wins() -> None:
    state = {"items": {"p0": {"mine_fit": 2}, "p12": {"mine": 3}, "p1": {"mine_fit": True}}}
    labs = {x.id: x for x in world(state)[0]}
    assert (labs["lab:00"].fit, labs["lab:00"].ai, labs["lab:00"].own) == (2, 5, 2)
    assert (labs["lab:12"].fit, labs["lab:12"].own) == (5, 5)  # 3 of 3, from before v9
    assert (labs["lab:01"].fit, labs["lab:01"].own) == (5, None)
    assert labs["lab:01"].undergrads == "welcomes undergraduates"
    assert labs["lab:02"].undergrads == "says nothing of undergraduates"
    assert labs["lab:01"].leads == ("Person 01",) and labs["lab:01"].field_name == "Tides"


def test_programs_and_labs_of_the_past_are_not_ordered() -> None:
    rows, _ = world(
        l0={"program": True}, l1={"kind": "inactive"}, l2={"leaders": []}, l3={"line": None}
    )
    assert not {"lab:00", "lab:01"} & {x.id for x in rows}
    alone = next(x for x in rows if x.id == "lab:02")
    assert (alone.fit, alone.tie) == (None, -1.0)
    data = page(3)
    data["items"][0] |= {"tiebreak": None, "extras": {"prestige": 0.4}}
    data["items"][1] |= {"tiebreak": None}
    assert [x.tie for x in read_labs(data, {})] == [0.4, -1.0, 98.0]


# ---- your marks ------------------------------------------------------------------------------------


def test_marks_are_read_as_the_page_shows_them() -> None:
    state = {
        "items": {
            **star(3),
            "p4": {"star": True, "star_at": AT.format(20)},  # on the leader: the lab shows it
            "lab:05": {"star": False, "star_at": AT.format(21)},  # taken off: the lab's own word
            "p5": {"star": True, "star_at": AT.format(1)},
            "p6": {"nfm": True, "nfm_at": AT.format(22)},
            "p7": {"mine_fit": 3, "mine_at": AT.format(23), "mine_why": "too far from birds"},
        },
        "order": {
            "field:bird": {"lab:09": put(30, "lab:00", "^"), "gone": put(31, "^")},
            "groups:field": {"tide": put(32, "^")},
        },
    }
    _, marks = world(state)
    assert [(m.kind, m.lab) for m in marks] == [
        ("move", "lab:09"),
        ("rating", "lab:07"),
        ("not doing", "lab:06"),
        ("star", "lab:04"),
        ("star", "lab:03"),
    ]
    assert marks[1].why == "too far from birds" and marks[0].after == ("lab:00", "^")
    assert marks[3].key == f"star|{AT.format(20)}"


def test_one_press_is_one_mark_on_however_many_records() -> None:
    both = {"star": True, "star_at": AT.format(1)}
    state = {"items": {"lab:00": both, "p0": both, "p9": {"star": True}}}
    _, marks = world(state, l1={"leaders": ["p0"]})
    assert [m.lab for m in marks] == ["lab:01", "lab:00", "lab:09"]
    assert {m.key for m in marks} == {f"star|{AT.format(1)}", "star|p9"}


def test_a_lab_of_several_leaders_is_put_aside_only_when_all_of_them_are() -> None:
    one = {"items": {"p0": {"nfm": True}}}
    assert world(one, l1={"leaders": ["p0", "p1"]})[1][0].lab == "lab:00"
    assert len(world(one, l1={"leaders": ["p0", "p1"]})[1]) == 1


def test_a_lab_you_named_is_marked_unless_you_marked_it_already() -> None:
    state = {"items": {**star(1), "p2": {"star": True}, "p4": {"nfm": True}}}
    rows = read_labs(page(l5={"other_names": ["Night Owl Group"]}), state["items"])
    liked = ["Lab 01", "Lab 02", "Lab 03", "Lab 04", "the night owl group", "Nobody Lab"]
    named = [m for m in read_marks(rows, state, liked) if m.kind == "liked"]
    assert sorted(m.lab for m in named) == ids(3, 4, 5)
    assert taste.unmatched(rows, liked) == ["Nobody Lab"]
    today = by_fit(rows, {})
    pairs = implied(today, read_marks(rows, state, liked), HOME)
    assert all(p.better == "lab:03" for p in pairs if p.by == "lab:03")
    assert all(
        p.worse == "lab:04" for p in pairs if p.by == "lab:04"
    )  # "not doing" is the later word


def test_a_move_follows_an_id_that_changed() -> None:
    state = {"order": {"none:all": {"old:3": put(1, "old:0", "^")}}}
    _, marks = world(state, l3={"former_ids": ["old:3"]}, l0={"former_ids": ["old:0"]})
    assert (marks[0].lab, marks[0].after) == ("lab:03", ("lab:00", "^"))


# ---- the page's order -------------------------------------------------------------------------------


def test_a_learned_order_breaks_ties_inside_one_fit_only() -> None:
    rows, _ = world()
    order = {5: ids(11, 3, 0, 1, 2, 4, 5, 6, 7, 8, 9, 10), 4: ids(17, 12, 13, 14, 15, 16)}
    got = [x.id for x in by_fit(rows, order)]
    assert got == order[5] + order[4]


def test_a_lab_the_order_does_not_know_comes_in_where_prestige_puts_it() -> None:
    rows, _ = world(l12={"_fit": None})
    order = {5: ids(11, 10, 9, 8, 7, 6), 4: ids(17, 16, 0, 15)}  # 0 has another fit now
    got = [x.id for x in by_fit(rows, order)]
    # nobody known has more prestige than 0 to 5; 13 and 14 have more than all known of fit 4
    assert got == ids(0, 1, 2, 3, 4, 5, 11, 10, 9, 8, 7, 6, 13, 14, 17, 16, 15, 12)


def test_the_lists_of_the_page() -> None:
    rows, _ = world(
        {"items": star(4)}, l0={"org": "Elsewhere"}, l1={"units": [], "field_main": None}
    )
    inside = {
        name: {x.id for x in rows if listed(name, HOME)(x)}
        for name in ("starred", "org:Elsewhere", "field:?", "dept:?", "none:all", "gone")
    }
    assert inside["starred"] == {"lab:04"} and inside["org:Elsewhere"] == {"lab:00"}
    assert inside["field:?"] == inside["dept:?"] == {"lab:01"}
    assert len(inside["none:all"]) == 17 and not inside["gone"]


def test_the_ends_of_a_list_and_a_row_after_one_that_is_gone() -> None:
    moves = {
        "e": {"after": ("x", "a"), "at": "1"},  # x is gone: after a
        "c": {"after": ("^",), "at": "2"},
        "a": {"after": ("$",), "at": "3"},
        "b": {"after": ("x",), "at": "4"},  # nothing left: its place by fit
    }
    assert taste.sequence(list("abcde"), moves) == list("cbdae")


def test_two_put_after_each_other_make_no_circle() -> None:
    moves = {"a": {"after": ("b", "^"), "at": "1"}, "b": {"after": ("a",), "at": "2"}}
    assert taste.sequence(list("abc"), moves) == list("abc")


# ---- a placed lab never moves -------------------------------------------------------------------------


def shown(name: str, rows: list[Lab], state: dict[str, Any]) -> list[str]:
    row = [x.id for x in rows if listed(name, HOME)(x)]
    return taste.sequence(row, (state.get("order") or {}).get(name, {}))


def test_no_learned_order_moves_a_lab_you_placed_in_any_list() -> None:
    """400 worlds: labs put somewhere in four lists that overlap, then an order at random. Every placed
    lab, and the one it stands after, keep their number in that list."""
    chance = random.Random(3)
    changed = 0
    for _ in range(400):
        state: dict[str, Any] = {"items": star(*chance.sample(range(18), 6)), "order": {}}
        rows, _none = world(state)
        for minute in range(chance.randrange(1, 9)):
            name = chance.choice(["field:bird", "field:tide", "starred", "none:all"])
            row = shown(name, rows, state)
            one = chance.choice(row)
            rest = [i for i in row if i != one]
            at = chance.randrange(len(rest) + 1)
            trail = tuple(reversed(rest[max(0, at - 4) : at])) or ("^",)
            state["order"].setdefault(name, {})[one] = put(minute + 20, *trail)
        rows, marks = world(state)
        new = {5: ids(*range(12)), 4: ids(*range(12, 18))}
        for level in new.values():
            chance.shuffle(level)
        got = taste.steady(new, rows, marks, HOME)
        assert {k: sorted(v) for k, v in got.items()} == {k: sorted(v) for k, v in new.items()}
        marked = {m.lab for m in marks}
        for level, order in got.items():
            was = [x.id for x in rows if x.fit == level and x.id not in marked]
            now = [i for i in order if i not in marked]
            assert all(abs(was.index(i) - n) <= taste.REACH for n, i in enumerate(now))
        after = by_fit(rows, got)
        changed += [x.id for x in after] != [x.id for x in rows]
        for name, moves in state["order"].items():
            old, now = shown(name, rows, state), shown(name, after, state)
            held = taste.anchors([x.id for x in rows if listed(name, HOME)(x)], moves)
            for i in {*held, *held.values()} - {"^", "$"}:
                assert old.index(i) == now.index(i), (name, i)
    assert changed > 300


def test_without_placed_labs_a_short_list_follows_the_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, marks = world({"items": star(1, 2)})
    new = {5: ids(*reversed(range(12))), 4: ids(*reversed(range(12, 18)))}
    assert taste.steady(new, rows, marks, HOME)[4] == new[4]  # six labs: any place is in reach
    monkeypatch.setattr(taste, "REACH", 12)
    assert taste.steady(new, rows, marks, HOME) == new


def test_a_lab_without_a_mark_rises_a_quarter_of_its_list_at_most() -> None:
    """A lab's page that says "put this lab first" gets it that far and no further, and a page that
    says "put all the others last" does no more either. The labs you marked go where the order says."""
    chance = random.Random(4)
    for _ in range(30):
        rows = by_fit(read_labs(page(60, **{f"l{n}": {"_fit": 5} for n in range(60)}), {}), {})
        today = [x.id for x in rows]
        evil, liked = today[chance.randrange(40, 60)], today[chance.randrange(40, 60)]
        if evil == liked:
            continue
        new = [evil, liked, *(i for i in today if i not in (evil, liked))]
        marks = [Mark("star", liked, AT.format(1), liked)]
        got = taste.steady({5: new}, rows, marks, HOME)[5]
        assert got.index(liked) == 1  # the user's own word is not held down
        got.remove(liked)
        today.remove(liked)
        assert today.index(evil) - got.index(evil) == 14  # of the 59 others without a mark
        got.remove(evil)
        assert got == [i for i in today if i != evil]


def test_a_placed_lab_stands_freely_where_it_was_not_placed() -> None:
    """Lab 9 was put after lab 3 in its field. There both keep their number; in the list of all labs lab 9 goes
    where the order says, unless something was placed in that list."""
    field = {"field:bird": {"lab:09": put(1, "lab:03", "lab:00")}}
    new = {5: ids(9, *range(9), 10, 11)}
    rows, marks = world({"order": field})
    assert taste.steady(new, rows, marks, HOME)[5] == new[5]
    everywhere = {**field, "none:all": {"lab:11": put(2, "lab:01", "lab:00")}}
    rows, marks = world({"order": everywhere})
    got = taste.steady(new, rows, marks, HOME)[5]
    assert got.index("lab:03") == 3 and got.index("lab:01") == 1


def test_the_fewest_labs_that_moved() -> None:
    assert moved(list("abcde"), list("abcde")) == 0
    assert moved(list("abcde"), list("eabcd")) == 1
    assert moved(list("abcde"), list("edcba")) == 4


# ---- what the marks imply ---------------------------------------------------------------------------


def test_a_placed_lab_says_something_about_its_neighbours() -> None:
    state = {"order": {"none:all": {"lab:09": put(1, "lab:02", "lab:01", "lab:00", "^")}}}
    rows, marks = world(state)
    nine = "lab:09"
    assert implied(rows, marks, HOME) == [
        *(Pair(better, nine, nine) for better in ids(2, 1, 0)),
        *(Pair(nine, worse, nine) for worse in ids(3, 4, 5)),
    ]


def test_a_lab_with_a_mark_is_never_the_other_one_of_a_pair() -> None:
    state = {"items": star(2, 3), "order": {"none:all": {"lab:09": put(9, "lab:02", "lab:01")}}}
    rows, marks = world(state)
    pairs = [p for p in implied(rows, marks, HOME) if p.by == "lab:09"]
    assert [p.better for p in pairs[:2]] == ids(1, 0)
    assert [p.worse for p in pairs[2:]] == ids(4, 5, 6)


def test_a_lab_placed_in_two_lists_the_newer_says() -> None:
    state = {
        "order": {
            "none:all": {"lab:09": put(1, "lab:00", "^")},
            "field:bird": {"lab:09": put(2, "$")},
        }
    }
    rows, marks = world(state)
    pairs = implied(rows, marks, HOME)
    nine = "lab:09"  # below 6, 3 and 0 of its field; the older place adds only what is left to say
    assert [p.better for p in pairs[:3]] == ids(6, 3, 0)
    assert pairs[3:] == [Pair(nine, i, nine) for i in ids(1, 2)]


@pytest.mark.parametrize(
    ("items", "up"),
    [
        (star(6), True),
        ({"p6": {"nfm": True}}, False),
        ({"p6": {"mine_fit": 3}}, False),
        ({**star(6), "p6": {"mine_fit": 3}}, False),
        ({"p14": {"mine_fit": 5}}, True),
    ],
)
def test_stars_ratings_and_not_doing_set_a_lab_against_others_of_its_fit(
    items: dict[str, Any], up: bool
) -> None:
    rows, marks = world({"items": items})
    pairs = implied(rows, marks, HOME)
    one = pairs[0].by
    others = [p.worse if up else p.better for p in pairs]
    assert len(pairs) == (5 if one == "lab:14" else 6)
    assert {(p.better if up else p.worse) for p in pairs} == {one}
    same = range(12, 18) if one == "lab:14" else range(12)
    assert set(others) <= set(ids(*same)) and one not in others


def test_marks_that_decide_nothing() -> None:
    same = {"items": {"p6": {"mine_fit": 5}, "p7": {"star": True, "mine_fit": 5}}}
    rows, marks = world(same)
    assert {p.by for p in implied(rows, marks, HOME)} == {"lab:07"}  # rated as the AI did: the star
    low = {"items": star(3), "order": {"none:all": {"lab:03": put(1, "^")}}}
    rows, marks = world(low, l3={"_fit": 2})
    assert implied(rows, marks, HOME) == []
    away = {"order": {"field:tide": {"lab:03": put(1, "^")}}}  # it is in another field now
    rows, marks = world(away)
    assert implied(rows, marks, HOME) == []


# ---- the test ---------------------------------------------------------------------------------------


def pairs_of(labs: int, each: int) -> list[Pair]:
    return [Pair(f"m{n}", f"x{n}{k}", f"m{n}") for n in range(labs) for k in range(each)]


def test_a_fifth_and_at_least_three_labs_are_held_back() -> None:
    few = taste.hold_out(pairs_of(8, 6), ())
    assert len(few) == 3 and few == taste.hold_out(list(reversed(pairs_of(8, 6))), ())
    assert len(taste.hold_out(pairs_of(40, 6), ())) == 8
    assert not few & taste.hold_out(pairs_of(8, 6), few)  # what the order in use knows is no test
    assert len(taste.hold_out(pairs_of(2, 6), ())) == 2


def about(right: list[int]) -> Callable[[Pair], bool]:
    """An order that is right about the first ``right[n]`` pairs of lab n."""
    return lambda pair: int(pair.worse[-1]) < right[int(pair.by[1:])]


@pytest.mark.parametrize(
    ("learned", "today", "passes"),
    [
        ([6, 6, 6], [2, 2, 2], True),
        ([4, 2, 3], [0, 0, 0], True),  # one lab won, one lost, one undecided: not worse
        ([3, 3, 3], [0, 0, 0], True),  # as good as a coin
        ([4, 2, 2], [0, 0, 0], False),  # better than today's order, but worse than a coin
        ([5, 5, 4], [6, 6, 3], False),  # better than a coin, but today's order is right more often
        ([6, 0, 0, 0], [3, 3, 3, 3], False),  # labs count, not pairs
    ],
)
def test_the_new_order_is_used_unless_it_is_worse(
    learned: list[int], today: list[int], passes: bool
) -> None:
    pairs = pairs_of(len(learned), 6)
    got = taste.judge(pairs, about(learned), about(today))
    assert got == taste.Test(len(pairs), len(learned), sum(learned), sum(today), passes)
