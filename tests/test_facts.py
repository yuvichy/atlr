"""Dated recent work and citations (``atelier.enrich.facts``, DESIGN 59). OpenAlex is a fake that
answers from invented authors and works; every name and title is made up; no network."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from research_fixture import LABS, PEOPLE, payload

from atelier.collectors import openalex as oa
from atelier.enrich import facts
from atelier.models import (
    Contacts,
    DatedWork,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    make_opportunity,
)
from atelier.profile import Researchers
from atelier.research_contract import problems
from atelier.researchers import mark_research

TODAY = date(2026, 12, 22)
HOME = {"id": "https://openalex.org/I40347166", "lineage": ["https://openalex.org/I40347166"]}
AWAY = {"id": "https://openalex.org/I999", "lineage": []}
NEURAL = ("Neural dynamics and brain function", "Memory and Neural Mechanisms")


def topic(name: str, field: str = "Neuroscience") -> dict[str, Any]:
    inner = {"display_name": field}
    return {"display_name": name, "subfield": inner, "field": inner}


def author(aid: str, name: str, *topics: str, works: int = 50, at: Any = HOME) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{aid}",
        "display_name": name,
        "works_count": works,
        "last_known_institutions": [at],
        "topics": [topic(t) for t in topics],
        "cited_by_count": works * 10,
        "summary_stats": {"h_index": works // 5},
        "counts_by_year": [{"year": 2026, "works_count": 2}],
    }


def work(wid: str, title: str, day: str, *ships: tuple[str, str, Any]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "doi": f"https://doi.org/10.1/{wid.lower()}",
        "display_name": title,
        "publication_date": day,
        "authorships": [
            {
                "author": {"id": f"https://openalex.org/{aid}", "display_name": name},
                "institutions": [at],
            }
            for aid, name, at in ships
        ],
    }


class OpenAlex:
    """The /authors and /works lists, filtered as OpenAlex would. ``fail`` may answer instead."""

    def __init__(self, authors: list[Any], works: list[Any]) -> None:
        self.authors, self.works = authors, works
        self.asked: list[tuple[str, dict[str, str]]] = []
        self.fail: Callable[[str, dict[str, str]], httpx.Response | None] = lambda _p, _f: None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        parts = urlsplit(str(request.url))
        query = parse_qs(parts.query)
        flt = dict(f.split(":", 1) for f in query["filter"][0].split(","))
        self.asked.append((parts.path, flt))
        failed = self.fail(parts.path, flt)
        if failed is not None:
            return failed
        rows: list[Any]
        if "display_name.search" in flt:
            wanted = [set(n.split()) for n in flt["display_name.search"].split("|")]
            rows = [
                a
                for a in self.authors
                if not isinstance(a, dict)
                or any(w <= set(str(a["display_name"]).lower().split()) for w in wanted)
            ]
        elif "ids.openalex" in flt:
            ids = {f"https://openalex.org/{i}" for i in flt["ids.openalex"].split("|")}
            rows = [a for a in self.authors if isinstance(a, dict) and a["id"] in ids]
        elif "raw_author_name.search" in flt:
            rows = self.works
        else:
            ids = {f"https://openalex.org/{i}" for i in flt["author.id"].split("|")}
            rows = [w for w in self.works if not isinstance(w, dict) or _by(w, ids)]
        return httpx.Response(200, json={"meta": {"count": len(rows)}, "results": rows})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def count(self, key: str) -> int:
        return sum(key in flt for _, flt in self.asked)


def _by(row: dict[str, Any], ids: set[str]) -> bool:
    ships = row.get("authorships")
    if not isinstance(ships, list) or len(ships) >= oa.AUTHORS_LISTED:
        return True
    return any(isinstance(s, dict) and (s.get("author") or {}).get("id") in ids for s in ships)


def person(name: str, *departments: str, **fields: Any) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=f"https://neuro.example.edu/{name.lower().replace(' ', '-')}",
    )
    known = {"departments": departments or ("Neuroscience Institute",), "in_directory": True}
    return replace(item, **{**known, **fields})


def look(
    world: OpenAlex, people: list[Opportunity], **options: Any
) -> tuple[list[Opportunity], facts.FactsReport, list[str]]:
    warnings: list[str] = []
    order = options.pop("order", people)
    out, report = facts.look_up_works(
        world.client(), people, TODAY, order=order, warnings=warnings, **options
    )
    return out, report, warnings


def extras(item: Opportunity) -> Enrichment:
    assert item.extras is not None
    return item.extras


# ---- what a lookup finds ------------------------------------------------------------------


def test_a_person_found_by_name_gets_dated_works_with_their_pages() -> None:
    ship = ("A1", "Wren Q. Halloway", HOME)
    world = OpenAlex(
        [author("A1", "Wren Q. Halloway", *NEURAL)],
        [
            work("W1", "Tides of memory", "2026-11-04", ship),
            work("W2", "Tides  of Memory", "2026-06-01", ship),  # its preprint
            work("W3", "Only the year is known", "2026-01-01", ship),
            work("W4", "A quiet cortex", "2025-10-02", ship),
        ],
    )
    (out,), report, warnings = look(world, [person("Wren Halloway")])
    got = extras(out)
    assert got.recent_works_dated == (
        DatedWork("Tides of memory", date(2026, 11, 4), "https://doi.org/10.1/w1"),
        DatedWork("A quiet cortex", date(2025, 10, 2), "https://doi.org/10.1/w4"),
    )
    assert got.last_work_date == date(2026, 11, 4) and got.works_24mo == 3
    assert got.works_checked == TODAY
    assert (got.citations, got.h_index, got.citations_checked) == (500, 10, TODAY)
    assert (report.asked, report.dated, report.left) == (1, 1, 0) and warnings == []
    assert out.source_urls == person("Wren Halloway").source_urls  # never written as their link


def test_a_namesakes_papers_in_the_same_record_are_left_out() -> None:
    world = OpenAlex(
        [author("A1", "Wren Halloway", *NEURAL)],
        [
            work("W1", "Corn yields abroad", "2026-12-01", ("A1", "Wren Halloway", AWAY)),
            work("W2", "Tides of memory", "2026-11-04", ("A1", "Wren Halloway", HOME)),
        ],
    )
    (out,), _, _ = look(world, [person("Wren Halloway")])
    assert [w.title for w in extras(out).recent_works_dated] == ["Tides of memory"]
    assert extras(out).works_24mo == 1


def test_only_works_from_elsewhere_leave_a_person_unknown() -> None:
    away = work("W1", "Corn yields abroad", "2026-12-01", ("A1", "Wren Halloway", AWAY))
    world = OpenAlex([author("A1", "Wren Halloway", *NEURAL)], [away])
    (out,), report, _ = look(world, [person("Wren Halloway")])
    assert out.extras is None and report.unknown == 1


def test_a_detector_paper_is_taken_on_the_records_word() -> None:
    """A list names 100 authors of a work at most, so the person may not be among them."""
    many = [(f"B{n}", f"Person {n}", AWAY) for n in range(oa.AUTHORS_LISTED)]
    world = OpenAlex(
        [author("A1", "Wren Halloway", *NEURAL)], [work("W1", "All of us", "2026-12-01", *many)]
    )
    (out,), _, _ = look(world, [person("Wren Halloway")])
    assert [w.title for w in extras(out).recent_works_dated] == ["All of us"]


def test_a_linked_author_is_used_and_never_alone() -> None:
    """The linked record was three papers of somebody with hundreds, who then looked idle."""
    world = OpenAlex(
        [
            author("A1", "Wren Halloway", *NEURAL, works=3),
            author("A2", "Wren B. Halloway", *NEURAL, works=280),
        ],
        [work("W1", "Tides of memory", "2026-11-04", ("A2", "Wren B. Halloway", HOME))],
    )
    linked = person("Wren Halloway", "Office", source_urls=("https://openalex.org/A1",))
    (out,), _, _ = look(world, [linked])
    assert [w.title for w in extras(out).recent_works_dated] == ["Tides of memory"]
    assert extras(out).citations == 2830


def test_an_empty_list_is_believed_only_when_nobody_here_has_that_name() -> None:
    """D046: somebody can come out idle, and nobody does by mistake."""
    idle = person("Wren Halloway")
    world = OpenAlex([author("A1", "Wren Halloway", *NEURAL)], [])
    (out,), report, _ = look(world, [idle])
    assert (extras(out).works_24mo, extras(out).works_checked) == (0, TODAY)
    assert report.quiet == 1
    # the same person under a longer first name, in a record no search for "Wren" returns
    other = work("W1", "Tides of memory", "2026-11-04", ("A9", "Wrenford Halloway", HOME))
    world = OpenAlex([author("A1", "Wren Halloway", *NEURAL)], [other])
    world.works.append(work("W2", "Odd", "2026-11-04", ("A8", "Zed Halloway", HOME)))
    (out,), report, _ = look(world, [idle])
    assert out.extras is None and report.unknown == 1


def test_D046_inactive_can_happen() -> None:
    """Nobody could ever be marked inactive: no date was collected, so nobody was known to be."""
    world, people = crowd(2)
    world.works = world.works[:1]
    world.authors[1]["counts_by_year"] = [{"year": 2019, "works_count": 4}]
    out, _, _ = look(world, people)
    marked = mark_research(out, {}, Researchers(), TODAY)
    assert [i.research_active for i in marked] == [True, False]
    assert marked[1].research_evidence[0].startswith("no OpenAlex work since 2024")


@pytest.mark.parametrize(
    ("ships", "here"),
    [
        ([("A9", "Wrenford Halloway", HOME)], True),
        ([("A9", "Wrenford Halloway", AWAY)], False),
        ([("A9", "Ingrid Halloway", HOME)], False),
        ([("A9", "Wren Solheim", HOME)], False),
        ([("A9", "Halloway", HOME)], False),
    ],
)
def test_who_counts_as_the_same_name_here(ships: list[Any], here: bool) -> None:
    world = OpenAlex([], [work("W1", "A paper", "2026-11-04", *ships), "junk"])
    world.works.append({"authorships": "x"})
    world.works.append({"authorships": ["x", {"author": "x", "institutions": [HOME]}]})
    assert oa.published_here_as(world.client(), "Wren Halloway", TODAY) is here


def test_a_name_that_cannot_be_checked_counts_as_published() -> None:
    world = OpenAlex([], [work(f"W{n}", "A paper", "2026-11-04") for n in range(oa.SEARCH_PAGE)])
    assert oa.published_here_as(world.client(), "Wren Halloway", TODAY)
    assert oa.published_here_as(world.client(), "Halloway", TODAY)
    assert len(world.asked) == 1


def test_odd_records_are_skipped() -> None:
    ship = ("A1", "Wren Halloway", HOME)
    good = work("W1", "Tides of memory", "2026-11-04", ship)
    bare = dict(work("W5", "No doi", "2026-11-03", ship), doi=None)
    world = OpenAlex(
        [
            "junk",
            {"id": "x", "display_name": "Wren Halloway"},
            author("A1", "Wren Halloway", *NEURAL),
        ],
        [
            "junk",
            dict(good, display_name=None),
            dict(good, display_name="No page", doi=None, id=None),
            dict(good, display_name="No authors", authorships=None),
            dict(good, display_name="No day", publication_date=None),
            dict(good, display_name="Not a day", publication_date="soon"),
            good,
            bare,
        ],
    )
    (out,), _, _ = look(world, [person("Wren Halloway")])
    assert [w.url for w in extras(out).recent_works_dated] == [
        "https://doi.org/10.1/w1",
        "https://openalex.org/W5",
    ]
    assert extras(out).works_24mo == 4


# ---- whose author record ------------------------------------------------------------------


def pick(item: Opportunity, *records: dict[str, Any], rivals: Any = ()) -> tuple[list[str], bool]:
    got = facts.pick_authors(item, records, rivals)
    return [u.rsplit("/", 1)[-1] for u in got.urls], got.sure


def test_a_namesake_in_another_subject_is_not_taken() -> None:
    wren = person("Wren Halloway")
    corn = author("A2", "Wren Halloway", "Corn Yields and Soil", works=900)
    corn["topics"] = [topic("Corn Yields and Soil", "Agronomy"), "junk", {"display_name": 3}]
    assert pick(wren, corn, author("A1", "Wren Halloway", *NEURAL)) == (["A1"], True)
    assert pick(wren, corn) == ([], True)
    assert pick(wren) == ([], True)
    assert pick(wren, dict(corn, topics=None)) == ([], True)


def test_one_person_split_over_records_is_put_together() -> None:
    wren = person("Wren Halloway")
    main = author("A1", "Wren Halloway", *NEURAL, works=100)
    half = author("A2", "Wren Halloway", NEURAL[1], works=4)
    assert pick(wren, main, half) == (["A1", "A2"], True)


def test_two_large_records_with_nothing_in_common_give_no_citations() -> None:
    wren = person("Wren Halloway", "Neuroscience Institute", "Genomics", "Memory")
    one = author("A1", "Wren Halloway", *NEURAL, works=100)
    two = author("A2", "Wren Halloway", "Genomics of Sleep", "Neuroscience of Sleep", works=90)
    assert pick(wren, one, two) == (["A1", "A2"], False)
    assert pick(wren, one, dict(two, works_count=None)) == (["A1", "A2"], True)
    ships = (("A1", "Wren Halloway", HOME),)
    world = OpenAlex([one, two], [work("W1", "Tides of memory", "2026-11-04", *ships)])
    (out,), _, _ = look(world, [wren])
    assert extras(out).recent_works_dated and extras(out).citations is None
    assert extras(out).citations_checked is None
    world.works = []  # and nobody is called idle on such a record
    (out,), report, _ = look(world, [wren])
    assert report.unknown == 1 and out.extras is None


def test_a_name_two_people_share_goes_to_the_one_it_fits() -> None:
    neuro, law = person("Wren Halloway"), person("Wren Halloway", "Law School")
    law = replace(law, id="law")
    record = author("A1", "Wren Halloway", *NEURAL)
    assert pick(neuro, record, rivals=[law]) == (["A1"], True)
    assert pick(law, record, rivals=[neuro]) == ([], True)
    twin = replace(neuro, id="twin")
    assert pick(neuro, record, rivals=[twin]) == ([], True)
    # a second record on no UChicago page is never in the way of the one who is on a page
    ghost = replace(neuro, id="ghost", in_directory=False)
    ships = ("A1", "Wren Halloway", HOME)
    world = OpenAlex([record], [work("W1", "Tides of memory", "2026-11-04", ships)])
    out, _, _ = look(world, [neuro, ghost])
    assert extras(out[0]).recent_works_dated and out[1].extras is None


def test_what_is_known_of_a_person_counts_their_profile_and_title() -> None:
    about = LabProfile(
        lab_url=None,
        summary="Listens to sleeping hippocampal neurons.",
        own_words=None,
        own_words_url=None,
        tags=("memory",),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=TODAY,
    )
    contacts = Contacts(title="Professor of Neurobiology")
    wren = person("Wren Halloway", "Office", profile=about, contacts=contacts)
    assert {"hippoca", "memory", "neurobi"} <= facts._known_words(wren)
    assert "profess" not in facts._known_words(wren)


@pytest.mark.parametrize(
    ("name", "shown", "same"),
    [
        ("Rebecca Quist", "Becky Quist", True),
        ("Suo Tarn", "Suo‐Fen Tarn", False),
        ("Suo-Fen Tarn", "Suo‐Fen Tarn", True),
        ("Wren Halloway", "W. Halloway", False),
        ("Wren Halloway", "Wren Solheim", False),
    ],
)
def test_which_names_are_one(name: str, shown: str, same: bool) -> None:
    record = author("A1", shown, *NEURAL)
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": [record]}))
    )
    assert bool(oa.authors_named(client, [name])[name]) is same


def test_names_are_searched_for_together_and_short_forms_with_them() -> None:
    world = OpenAlex([], [])
    names = [f"Bill Person{n}" for n in range(oa.NAMES_PER_SEARCH + 1)] + ["J. Doe", "Cher"]
    got = oa.authors_named(world.client(), names)
    assert set(got) == set(names) and len(world.asked) == 2
    asked = world.asked[0][1]["display_name.search"].split("|")
    assert "bill person0" in asked and "william person0" in asked
    assert not any("doe" in str(flt) or "cher" in str(flt) for _, flt in world.asked)


def test_a_full_page_of_authors_is_followed_by_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oa, "SEARCH_PAGE", 1)
    world = OpenAlex([author("A1", "Wren Halloway", *NEURAL)], [])
    oa.authors_named(world.client(), ["Wren Halloway"])
    assert len(world.asked) == oa.MAX_SEARCH_PAGES


def test_someone_last_seen_elsewhere_is_not_ours() -> None:
    gone = author("A1", "Wren Halloway", *NEURAL, at=AWAY)
    lost = dict(author("A2", "Wren Halloway", *NEURAL), last_known_institutions=None)
    world = OpenAlex([gone, lost], [])
    assert oa.authors_named(world.client(), ["Wren Halloway"]) == {"Wren Halloway": []}


# ---- order, budget, failures --------------------------------------------------------------


def test_marked_people_come_first_then_the_best_rated_then_leaders() -> None:
    """D152: the people starred were among those with nothing."""
    high = person("High Score", score=9.0)
    leads, four, five = person("Leads A Lab"), person("Fit Four"), person("Fit Five")
    star = person("Starred One", former_ids=("old-star",), score=0.0)
    event = make_opportunity(type=OppType.EVENT, title="A talk", today=TODAY)
    order = facts.lookup_order(
        [high, leads, four, five, star, event],
        marked={"old-star"},
        fits={four.id: 4, five.id: 5, high.id: 3, leads.id: None},
        leaders={leads.id},
    )
    assert [i.title for i in order] == [
        "Starred One",
        "Fit Five",
        "Fit Four",
        "Leads A Lab",
        "High Score",
    ]


def test_the_budget_takes_the_first_who_are_due() -> None:
    fresh = person("Fresh One", extras=Enrichment(works_checked=date(2026, 12, 1)))
    due = person("Due One", extras=Enrichment(works_checked=date(2026, 11, 22)))
    never = person("Never One")
    world = OpenAlex([], [])
    _, report, _ = look(world, [fresh, never, due], order=[fresh, due, never], budget=1)
    assert (report.asked, report.unknown, report.left) == (1, 1, 1)
    assert "due one" in world.asked[0][1]["display_name.search"]
    _, report, _ = look(OpenAlex([], []), [never], budget=0)
    assert report.asked == 0 and report.left == 1


def crowd(n: int) -> tuple[OpenAlex, list[Opportunity]]:
    people = [person(f"Wren Person{i}") for i in range(n)]
    authors = [author(f"A{i}", f"Wren Person{i}", *NEURAL) for i in range(n)]
    works = [
        work(f"W{i}", f"Paper {i}", "2026-11-04", (f"A{i}", f"Wren Person{i}", HOME))
        for i in range(n)
    ]
    return OpenAlex(authors, works), people


def test_every_round_is_saved_and_a_rate_limit_stops_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(facts, "CHUNK", 2)
    world, people = crowd(5)
    world.fail = lambda path, flt: httpx.Response(429) if flt.get("author.id") == "A3" else None
    saved: list[int] = []
    out, report, warnings = look(
        world,
        people,
        save=lambda items: saved.append(
            sum(i.extras is not None and i.extras.works_checked is not None for i in items)
        ),
    )
    assert saved == [2, 3]
    assert (report.dated, report.left) == (3, 2)
    assert [bool(i.extras and i.extras.works_checked) for i in out] == [True] * 3 + [False] * 2
    assert len(warnings) == 1 and "HTTP 429" in warnings[0] and "3 with a dated work" in warnings[0]


def test_one_failed_person_is_left_for_next_time_and_three_in_a_row_stop() -> None:
    world, people = crowd(5)
    world.fail = lambda path, flt: httpx.Response(503) if flt.get("author.id") == "A1" else None
    _, report, warnings = look(world, people)
    assert (report.dated, report.left, report.stopped) == (4, 1, None) and warnings == []
    world, people = crowd(5)
    world.fail = lambda path, flt: httpx.Response(503) if "author.id" in flt else None
    _, report, warnings = look(world, people)
    assert world.count("author.id") == 3 and report.left == 5
    assert "HTTP 503" in warnings[0]


def test_a_failed_name_search_stops_the_round() -> None:
    world, people = crowd(1)

    def down(_path: str, _flt: dict[str, str]) -> httpx.Response:
        raise httpx.ConnectError("https://api.openalex.org/authors?api_key=SECRET is down")

    world.fail = down
    out, report, warnings = look(world, people)
    assert out == people and report.stopped is not None
    assert "SECRET" not in warnings[0]
    world.fail = lambda _p, _f: httpx.Response(200, content=b"<html>")
    assert "invalid JSON" in str(look(world, people)[1].stopped)


# ---- keeping it ---------------------------------------------------------------------------


def test_a_full_run_that_finds_nothing_keeps_what_the_last_one_knew() -> None:
    """The cause: each full run built every person anew, and the runs OpenAlex refused left them
    empty."""
    grant = Grant("NIH", "Tides", 10, date(2028, 1, 1), "https://reporter.nih.gov/x")
    ended = replace(grant, title="Over", end=date(2026, 12, 21))
    old = Enrichment(
        h_index=9,
        citations=90,
        citations_checked=date(2026, 12, 1),
        grants=(grant, ended),
        grants_checked=True,
        grants_checked_on=date(2026, 12, 2),
        recent_works_dated=(DatedWork("Tides", date(2026, 11, 4), "https://doi.org/1"),),
        last_work_date=date(2026, 11, 4),
        works_24mo=1,
        works_checked=date(2026, 12, 3),
        prestige=0.9,
    )
    before = person("Wren Halloway", extras=old)
    now = replace(person("Wren Halloway"), id="new", former_ids=(before.id,))
    newer = Enrichment(
        citations=95, recent_works_dated=(DatedWork("Tides", date(2026, 11, 4)),), h_index=8
    )
    other = person("Ilse Varnhagen")
    event = make_opportunity(type=OppType.EVENT, title="A talk", today=TODAY)
    got = facts.keep_facts([now, replace(now, extras=newer), other, event], [before, other], TODAY)
    assert extras(got[0]) == replace(old, grants=(grant,), prestige=None)
    assert (extras(got[1]).citations, extras(got[1]).h_index) == (95, 8)
    assert extras(got[1]).recent_works_dated == old.recent_works_dated  # with its page
    assert extras(got[1]).works_checked == date(2026, 12, 3)
    assert got[2] is other and got[3] is event


def test_the_looked_up_count_is_not_replaced_by_the_yearly_one() -> None:
    link = "https://openalex.org/A1"
    stats = {link: oa.AuthorStat(10, 100, ((2025, 40), (2026, 40)))}
    linked = person("Wren Halloway", source_urls=(link,))
    looked = replace(linked, extras=Enrichment(works_24mo=3, works_checked=TODAY))
    guessed, kept = oa.apply_author_stats([linked, looked], stats, today=TODAY)
    assert extras(guessed).works_24mo == 80 and extras(kept).works_24mo == 3
    assert extras(kept).last_work_year == 2026 and extras(kept).citations_checked == TODAY


# ---- what the page and the export read ----------------------------------------------------


def looked_up(day: str | None, *works: tuple[str, str, str | None], **more: Any) -> dict[str, Any]:
    return {
        "works_checked": day,
        "recent_works_dated": [{"title": t, "date": d, "url": u} for t, d, u in works],
        **more,
    }


def test_people_and_labs_get_their_dated_work_and_the_days() -> None:
    data = payload()
    people = {i["id"]: i for i in data["items"]}
    solo, duo_a, duo_b = (people[PEOPLE[h]] for h in ("solo", "duo_a", "duo_b"))
    solo["extras"] = looked_up(
        "2026-12-20",
        ("Tides", "2026-11-09", "https://doi.org/1"),
        ("No page", "2026-11-08", None),
        ("Too old", "2024-01-05", "https://doi.org/2"),
        citations=0,
        citations_checked="2026-12-19",
    )
    solo["profile"] = {"checked": "2026-12-01", "stub": False, "awards": []}
    duo_a["extras"] = looked_up("2026-12-18", grants=[], grants_checked_on="2026-12-18")
    duo_a["profile"] = {"checked": "2000-01-01", "stub": True}
    duo_b["extras"] = looked_up(None, grants=[{"title": "G"}], grants_checked_on="2026-12-16")
    facts.fill_facts(data, TODAY)
    assert problems(data) == []
    assert solo["recent"] == [{"date": "2026-11-09", "what": "Tides", "url": "https://doi.org/1"}]
    assert solo["checked_facts"] == {
        "recent": "2026-12-20",
        "citations": "2026-12-19",
        "awards": "2026-12-01",
    }
    assert duo_a["checked_facts"] == {"recent": "2026-12-18", "grants": "2026-12-18"}
    labs = {lab["id"]: lab for lab in data["labs"]}
    one, two = labs[LABS["one_leader"]], labs[LABS["two_leaders"]]
    # the lab's own news stays, between its leader's
    assert [r["date"] for r in one["recent"]] == ["2026-11-09", "2026-11-04", "2026-06-01"]
    assert one["checked_facts"]["recent"] == "2026-12-20"
    # one of two leaders was looked up and has nothing: that says nothing about the lab
    assert two["checked_facts"].get("recent") != "2026-12-18"
    assert two["checked_facts"]["grants"] == "2026-12-16"  # one has a grant: known
    again = json.loads(json.dumps(data))
    facts.fill_facts(again, TODAY)
    assert again == data


def test_a_payload_without_labs_gets_the_persons_facts_too() -> None:
    data = payload()
    del data["labs"]
    for item in data["items"]:
        item.pop("recent", None)
        item.pop("checked_facts", None)
    facts.fill_facts(data, TODAY)
    people = [i for i in data["items"] if i["type"] == "lab"]
    assert all(i["recent"] == [] and i["checked_facts"] == {} for i in people)
