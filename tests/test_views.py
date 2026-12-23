"""Saved views (``atelier.views``, DESIGN 59) on the invented world of ``research_fixture``."""

from pathlib import Path
from typing import Any

import pytest
from research_fixture import LABS, PEOPLE, payload

from atelier.fields import load_fields
from atelier.views import BUILT_IN, View, load_views, select, undergrads_of

FIELDS = load_fields()
EXAMPLE = Path(__file__).parents[1] / "views.example.toml"


def load(tmp_path: Path, text: str) -> tuple[list[View], list[str]]:
    path = tmp_path / "views.toml"
    path.write_text(text, encoding="utf-8")
    warnings: list[str] = []
    return load_views(path, FIELDS, warnings=warnings)[len(BUILT_IN) :], warnings


# ---- the file -----------------------------------------------------------------------------


def test_no_file_gives_the_built_in_views(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert load_views(tmp_path / "none.toml", FIELDS, warnings=warnings) == list(BUILT_IN)
    assert warnings == []
    assert not any("best" in v.name.lower() for v in BUILT_IN)


def test_the_example_file_is_valid() -> None:
    warnings: list[str] = []
    views = load_views(EXAMPLE, FIELDS, warnings=warnings)
    assert warnings == [] and len(views) > len(BUILT_IN)
    for view in views:
        select(payload(), view)


def test_a_view_is_read_with_its_filters(tmp_path: Path) -> None:
    views, warnings = load(
        tmp_path,
        """
        [[view]]
        name = "Mine"
        see = "everything"
        group = "dept"
        sort = "recent"
        rows = 3
        where = { field = "ai", org = ["UChicago", "TTIC"], ai = "builds", undergrads = "open", art_software = "studio or media art" }
        """,
    )
    where = {
        "field": ["ai"],
        "org": ["UChicago", "TTIC"],
        "undergrads": ["open"],
        "ai": "builds",
        "art_software": "studio or media art",
    }
    assert warnings == [] and views == [View("Mine", "everything", "dept", "recent", 3, where)]


@pytest.mark.parametrize(
    ("table", "why"),
    [
        ("see = 'labs'", "needs a name"),
        ("name = 'X'\nsee = 'nothing'", "see is one of labs"),
        ("name = 'X'\nrows = 0", "rows is a whole number"),
        ("name = 'X'\nrows = true", "rows is a whole number"),
        ("name = 'X'\ncolor = 'blue'", "unknown: color"),
        ("name = 'Labs by field'", "is taken"),
        ("name = 'X'\nwhere = 3", "where is a table"),
        ("name = 'X'\nwhere = { fit = 5 }", "where has fit"),
        ("name = 'X'\nwhere = { field = ['ai', 'magic'] }", "where.field has magic"),
        ("name = 'X'\nwhere = { org = [] }", "where.org is a value or a list"),
        ("name = 'X'\nwhere = { ai = 3 }", "where.ai is a role"),
        ("name = 'X'\nwhere = { art_software = false }", "where.art_software is true or"),
    ],
)
def test_a_bad_view_is_left_out_and_says_why(tmp_path: Path, table: str, why: str) -> None:
    views, warnings = load(tmp_path, f"[[view]]\n{table}\n[[view]]\nname = 'Good'\n")
    assert [v.name for v in views] == ["Good"]
    assert len(warnings) == 1 and "view 1 left out" in warnings[0] and why in warnings[0]


@pytest.mark.parametrize("text", ["[[view", "view = 3"])
def test_a_file_that_cannot_be_read_is_not_used(tmp_path: Path, text: str) -> None:
    views, warnings = load(tmp_path, text)
    assert views == [] and "not used until it is mended" in warnings[0]


def test_best_in_field_opens_sorted_by_fit_and_says_so(tmp_path: Path) -> None:
    (view,), warnings = load(tmp_path, "[[view]]\nname = 'Top'\nsort = 'best'\n")
    assert "sorted by fit" in warnings[0]
    assert select(payload(), view) == select(payload(), View("Same"))


# ---- what it lists ------------------------------------------------------------------------


def test_the_opening_view_lists_every_lab_the_university_first() -> None:
    data = payload()
    got = select(data, BUILT_IN[0])
    assert sorted(got) == sorted(LABS.values())
    orgs = [next(x["org"] for x in data["labs"] if x["id"] == i) for i in got]
    assert orgs == sorted(orgs, key=lambda o: ["UChicago", *data["partners"]].index(o))
    # fields in their order: the AI labs, the best fit first
    assert got[0] == LABS["one_leader"]


def test_everything_folds_leaders_into_their_labs_and_loses_nobody() -> None:
    data = payload()
    got = select(data, BUILT_IN[1])
    assert len(got) == len(set(got))
    led = {p for lab in data["labs"] for p in lab["leaders"]}
    assert set(got) == set(LABS.values()) | (set(PEOPLE.values()) - led)
    home = {r["id"]: r["field_main"] for r in (*data["labs"], *data["items"]) if "org" in r}
    ai = [i for i in got if home[i] == "ai"][:6]
    assert [i.startswith("lab:") for i in ai] == [True, True, False, False, False, False]


def test_people_set_aside_come_last_and_not_at_all_with_a_number() -> None:
    aside = {PEOPLE[h] for h in ("listed", "listed_2", "retired", "emeritus")}
    got = select(payload(), View("P", see="people"))
    assert set(got[-4:]) == aside and len(got) == len(PEOPLE)
    some = select(payload(), View("P", see="people", rows=2))
    assert not aside & set(some) and len(some) < len(PEOPLE)


def test_a_number_is_labs_and_people_in_each_group() -> None:
    data = payload()
    got = select(data, View("Two", see="everything", rows=2))
    labs = {lab["id"]: lab for lab in data["labs"]}
    neuro = [i for i in got if i in labs and labs[i]["field_main"] == "neuro"]
    assert neuro == [LABS["neuro_1"], LABS["neuro_3"]]  # fit 5, then 4 and first by name
    flat = select(data, View("Flat", see="everything", group="none", rows=3))
    assert len([i for i in flat if i not in labs or labs[i]["org"] == "UChicago"]) >= 3


def test_everyone_a_to_z() -> None:
    data = payload()
    names = {i["id"]: i["title"] for i in data["items"]}
    got = [
        names[i] for i in select(data, View("A", see="people", group="none", sort="name", rows=99))
    ]
    home = got[:-6]
    assert home == sorted(home, key=str.casefold)


def test_departments_stand_where_their_best_row_does() -> None:
    data = payload()
    labs = {lab["id"]: lab for lab in data["labs"]}
    got = [labs[i]["units"] for i in select(data, View("D", group="dept"))]
    first = [u[0] if u else "" for u in got]
    assert first[0] == "Computer Science"
    home = first[: -sum(lab["org"] != "UChicago" for lab in data["labs"])]
    runs = [u for n, u in enumerate(home) if n == 0 or home[n - 1] != u]
    assert len(runs) == len(set(runs))  # every department once


def test_sorts() -> None:
    data = payload()
    labs = {lab["id"]: lab for lab in data["labs"]}
    marks = [
        (labs[i]["undergrads"] or {}).get("code")
        for i in select(data, View("U", group="none", sort="undergrads"))
        if labs[i]["org"] == "UChicago"
    ]
    assert marks == sorted(marks, key=["open", "has", "had", "–", "no", None].index)
    labs[LABS["quantum"]]["recent"] = [{"date": "2026-12-01", "what": "x", "url": "https://x"}]
    got = select(data, View("R", group="none", sort="recent"))
    assert got[:2] == [LABS["quantum"], LABS["one_leader"]]


@pytest.mark.parametrize(
    ("where", "see", "expected"),
    [
        ({"field": ["art"]}, "labs", {LABS["studio"]}),
        ({"field": ["art"]}, "people", {PEOPLE[h] for h in ("artist", "nolab_artist", "film")}),
        ({"org": ["MBL"]}, "everything", {LABS["mbl"]}),
        ({"undergrads": ["no"]}, "labs", {LABS["same_name_a"]}),
        ({"undergrads": ["open"]}, "people", set()),
        ({"art_software": True}, "labs", {LABS["studio"]}),
        ({"art_software": "tools for artists"}, "people", {PEOPLE["nolab_artist"]}),
        ({"art_software": True, "field": ["film"]}, "people", {PEOPLE["film"]}),
        (
            {"ai": "builds"},
            "labs",
            {LABS[h] for h in ("one_leader", "two_leaders", "at_ttic", "ttic")},
        ),
    ],
)
def test_filters_all_hold(where: dict[str, Any], see: Any, expected: set[str]) -> None:
    assert set(select(payload(), View("W", see=see, where=where))) == expected


def test_a_leader_whose_lab_is_filtered_out_keeps_a_row() -> None:
    got = select(payload(), View("A", see="everything", where={"art_software": True}))
    assert set(got) == {LABS["studio"], PEOPLE["nolab_artist"], PEOPLE["film"]}


def test_stars_are_not_facts() -> None:
    with pytest.raises(ValueError, match="lists your stars"):
        select(payload(), View("Mine", see="starred"))


def test_nobody_looked_gives_no_undergraduate_mark() -> None:
    assert undergrads_of({}) is None
