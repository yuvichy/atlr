"""People with no profile summary: OpenAlex overview and home-page text, cached, then rated."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from atelier.collectors.fetch import Fetcher
from atelier.collectors.openalex import author_overview
from atelier.enrich.thin import (
    MAX_PAGE_TEXT,
    RECHECK_DAYS,
    RECHECK_EMPTY_DAYS,
    enrich_thin,
    extra_for,
    load_cache,
    person_text,
    save_cache,
    thin_people,
    waiting,
)
from atelier.models import LabProfile, Opportunity, OppType, SourceFailure, make_opportunity

TODAY = date(2026, 12, 19)
AUTHOR = "https://openalex.org/A123"


def person(
    name: str, pid: str, *, urls: tuple[str, ...] = (), summary: str | None = None, **kw: Any
) -> Opportunity:
    item = make_opportunity(
        id=pid, type=OppType.LAB, title=name, today=TODAY, contact_name=name, source_urls=urls,
        contact_url=kw.pop("contact_url", None),
    )  # fmt: skip
    profile = None
    if summary is not None or "lab_url" in kw:
        profile = LabProfile(
            lab_url=kw.pop("lab_url", None), summary=summary, own_words=None, own_words_url=None,
            tags=(), undergrad_quote=None, undergrad_quote_url=None, undergrad_policy="not_mentioned",
            strict_rule_quote=None, strict_rule_url=None, checked=TODAY,
        )  # fmt: skip
    return replace(item, profile=profile, **kw)


def openalex(
    seen: list[str], *, topics: Any = None, works: Any = None, status: int = 200
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        q = parse_qs(url.query)
        seen.append(url.path + "?" + q.get("filter", [""])[0].split(",")[0])
        if status != 200:
            return httpx.Response(status)
        if url.path == "/authors":
            if "search" in q:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": AUTHOR,
                                "display_name": "Jamie Q. Example",
                                "topics": topics or [],
                            },
                            {
                                "id": "https://openalex.org/A9",
                                "display_name": "Other Person",
                                "topics": [],
                            },
                        ]
                    },
                )
            return httpx.Response(
                200, json={"results": [{"id": AUTHOR, "display_name": "x", "topics": topics or []}]}
            )
        return httpx.Response(200, json={"results": works or []})

    return httpx.Client(transport=httpx.MockTransport(handler))


def fetcher(pages: dict[str, str]) -> Fetcher:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(404)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        return httpx.Response(404)

    return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), 0, sleep=lambda s: None)


TOPICS = [{"display_name": "Science of Science"}, {"display_name": "Computational Social Science"}]
WORKS = [{"title": "Survey finds AI seldom declines a request", "publication_year": 2025}]


def test_overview_by_author_url_gives_topics_and_top_works() -> None:
    seen: list[str] = []
    topics, works = author_overview(
        openalex(seen, topics=TOPICS, works=WORKS), "Jamie Example", [AUTHOR], since_year=2022
    )
    assert topics == ("Science of Science", "Computational Social Science")
    assert works == ("Survey finds AI seldom declines a request",)
    assert seen == ["/authors?ids.openalex:A123", "/works?author.id:A123"]


def test_overview_by_name_keeps_only_the_same_person_and_no_name_is_nothing() -> None:
    seen: list[str] = []
    client = openalex(seen, topics=TOPICS, works=WORKS)
    assert author_overview(client, "Jamie Example", [], since_year=2022)[0] == (
        "Science of Science",
        "Computational Social Science",
    )
    assert author_overview(client, "Cher", [], since_year=2022) == ((), ())


def test_overview_with_no_matching_author_is_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert author_overview(client, "A B", [AUTHOR], since_year=2022) == ((), ())


@pytest.mark.parametrize("status", [429, 500])
def test_overview_failures_raise(status: int) -> None:
    client = openalex([], status=status)
    with pytest.raises(SourceFailure):
        author_overview(client, "Jamie Example", [AUTHOR], since_year=2022)


def test_overview_works_failure_modes() -> None:
    def make(kind: str) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            if urlsplit(str(request.url)).path == "/authors":
                return httpx.Response(
                    200, json={"results": [{"id": AUTHOR, "display_name": "x", "topics": "bad"}]}
                )
            if kind == "down":
                raise httpx.ConnectError("down")
            if kind == "429":
                return httpx.Response(429)
            if kind == "500":
                return httpx.Response(500)
            return httpx.Response(200, text="not json")

        return httpx.Client(transport=httpx.MockTransport(handler))

    for kind in ("down", "429", "500", "junk"):
        with pytest.raises(SourceFailure):
            author_overview(make(kind), "A B", [AUTHOR], since_year=2022)


def test_only_active_labs_without_a_summary_are_thin() -> None:
    people = [
        person("Thin One", "t1"),
        person("Rich One", "r1", summary="Studies things."),
        person("Blank Summary", "t2", summary="  "),
        person("Inactive", "t3", research_active=False),
    ]
    prog = replace(person("Program", "p"), type=OppType.FUNDING)
    assert [i.id for i in thin_people([*people, prog])] == ["t1", "t2"]


def test_enrich_uses_openalex_and_the_home_page_and_caches(tmp_path: Path) -> None:
    item = person("Jamie Example", "e1", urls=(AUTHOR,), lab_url="https://lanternlab.example.org/")
    seen: list[str] = []
    pages = {
        "https://lanternlab.example.org/": "<html><body><p>Lantern Lab studies the science of science. mail me a@b.com</p></body></html>"
    }
    warnings: list[str] = []
    cache, report = enrich_thin(
        [item],
        {},
        openalex=openalex(seen, topics=TOPICS, works=WORKS),
        fetcher=fetcher(pages),
        today=TODAY,
        warnings=warnings,
    )
    e = cache["e1"]
    assert (
        e["topics"][0] == "Science of Science"
        and e["works"]
        and "science of science" in e["page_text"]
    )
    assert "a@b.com" not in e["page_text"]
    assert report.found == 1 and report.empty == [] and not warnings
    extra = extra_for(cache, item)
    assert extra is not None and extra["works"] == WORKS_TITLES
    path = tmp_path / "d" / "thin.json"
    save_cache(path, cache)
    assert load_cache(path) == cache
    again, rep2 = enrich_thin(
        [item], cache, openalex=openalex(seen), fetcher=fetcher({}), today=TODAY, warnings=warnings
    )
    assert rep2.looked_at == 0 and again == cache  # cached: nothing asked


WORKS_TITLES = ["Survey finds AI seldom declines a request"]


def test_nothing_found_is_reported_by_name_and_rechecked_sooner() -> None:
    item = person("Quiet Person", "q1")
    cache, report = enrich_thin(
        [item], {}, openalex=openalex([]), fetcher=fetcher({}), today=TODAY, warnings=[]
    )
    assert report.empty == ["Quiet Person"] and report.found == 0
    assert extra_for(cache, item) is None and extra_for(cache, person("No Body", "nobody")) is None
    day = date.fromordinal(TODAY.toordinal() + RECHECK_EMPTY_DAYS)
    _, later = enrich_thin(
        [item], cache, openalex=openalex([]), fetcher=fetcher({}), today=day, warnings=[]
    )
    assert later.looked_at == 1


def test_found_entries_are_rechecked_after_their_longer_period() -> None:
    item = person("Found One", "f1", urls=(AUTHOR,))
    cache, _ = enrich_thin(
        [item],
        {},
        openalex=openalex([], topics=TOPICS),
        fetcher=fetcher({}),
        today=TODAY,
        warnings=[],
    )
    soon = date.fromordinal(TODAY.toordinal() + RECHECK_EMPTY_DAYS)
    assert (
        enrich_thin(
            [item], cache, openalex=openalex([]), fetcher=fetcher({}), today=soon, warnings=[]
        )[1].looked_at
        == 0
    )
    late = date.fromordinal(TODAY.toordinal() + RECHECK_DAYS)
    assert (
        enrich_thin(
            [item], cache, openalex=openalex([]), fetcher=fetcher({}), today=late, warnings=[]
        )[1].looked_at
        == 1
    )
    broken = {"f1": {"checked": "garbage"}}
    assert (
        enrich_thin(
            [item], broken, openalex=openalex([]), fetcher=fetcher({}), today=TODAY, warnings=[]
        )[1].looked_at
        == 1
    )


def test_a_failed_lookup_is_not_cached_and_a_rate_limit_stops_the_rest() -> None:
    items = [person("A One", "a", urls=(AUTHOR,)), person("B Two", "b", urls=(AUTHOR,))]
    warnings: list[str] = []
    seen: list[str] = []
    cache, report = enrich_thin(
        items,
        {},
        openalex=openalex(seen, status=429),
        fetcher=fetcher({}),
        today=TODAY,
        warnings=warnings,
    )
    assert cache == {} and report.stopped and len(seen) == 1
    assert "stopped after the rate limit" in warnings[0]
    cache, report = enrich_thin(
        items[:1],
        {},
        openalex=openalex([], status=500),
        fetcher=fetcher({}),
        today=TODAY,
        warnings=warnings,
    )
    assert cache == {} and not report.stopped


def test_a_failed_lookup_with_page_text_is_still_kept() -> None:
    item = person("A One", "a", urls=(AUTHOR,), contact_url="https://x.example.edu/a")
    pages = {"https://x.example.edu/a": "<p>A One works on tidal modelling.</p>"}
    cache, _ = enrich_thin(
        [item],
        {},
        openalex=openalex([], status=500),
        fetcher=fetcher(pages),
        today=TODAY,
        warnings=[],
    )
    assert "tidal modelling" in cache["a"]["page_text"] and cache["a"]["topics"] == []


def test_the_budget_caps_a_run_and_log_is_called() -> None:
    items = [person(f"Name{c} Last{c}", c) for c in "abc"]
    logs: list[str] = []
    _, report = enrich_thin(
        items,
        {},
        openalex=openalex([]),
        fetcher=fetcher({}),
        today=TODAY,
        warnings=[],
        budget=2,
        log=logs.append,
    )
    assert report.looked_at == 2 and len(logs) == 2


def test_load_cache_ignores_damage(tmp_path: Path) -> None:
    assert load_cache(tmp_path / "none.json") == {}
    path = tmp_path / "c.json"
    path.write_text('{"version": 1, "entries": {"a": {"topics": []}, "b": 3}}')
    assert set(load_cache(path)) == {"a"}
    path.write_text('{"version": 1, "entries": 3}')
    assert load_cache(path) == {}


def test_overview_ignores_records_whose_id_is_not_an_author_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        bad = "https://openalex.org/W999,from_publication_date:1900"
        return httpx.Response(200, json={"results": [{"id": bad, "topics": []}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert author_overview(client, "A B", [AUTHOR], since_year=2022) == ((), ())


# -- profile pages: the person's own text, not the site's navigation ---------------------------

NAV = "Menu Visit Apply Give News Calendar Courses Degrees Resources Contact Search " * 30


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("Brumalt Quillon Fihult", True),
        ("Fihult, Azra Quillon", True),
        ("Brumalt Quillon Fihult Jr.", True),
        ("Azra Quillon Smith", False),
        ("", False),
        ("Q", False),
    ],
)
def test_person_text_starts_at_their_name_or_is_empty(name: str, found: bool) -> None:
    text = NAV + "Home / People / Brumalt Quillon Fihult About Her work is on tidepool folklore."
    got = person_text(text, name)
    if found:
        assert got.startswith("Fihult") and "tidepool" in got and len(got) <= MAX_PAGE_TEXT
    else:
        assert got == ""


def test_a_profile_page_that_never_names_them_is_a_program_page_and_dropped() -> None:
    item = person("Brumalt Quillon Fihult", "s1", contact_url="https://people.example.edu/p/s")
    other = person("Bo Cheung", "b1", contact_url="https://people.example.edu/p/b")
    page = f"<p>{NAV}</p><p>Brumalt Quillon Fihult</p><p>About: lantern-guild ledgers.</p>"
    pages = {
        "https://people.example.edu/p/s": page,
        "https://people.example.edu/p/b": f"<p>{NAV}</p>",
    }
    cache, report = enrich_thin(
        [item, other], {}, openalex=openalex([]), fetcher=fetcher(pages), today=TODAY, warnings=[]
    )
    assert cache["s1"]["page_text"].startswith("Brumalt Quillon Fihult") or cache["s1"][
        "page_text"
    ].startswith("Fihult")
    assert "lantern" in cache["s1"]["page_text"]
    assert cache["b1"]["page_text"] == "" and report.empty == ["Bo Cheung"]


def test_a_lab_page_keeps_its_opening_text_without_naming_them() -> None:
    item = person("Jamie Example", "e1", lab_url="https://lab.example.org/")
    pages = {"https://lab.example.org/": "<p>The lab studies tidal energy.</p>"}
    cache, _ = enrich_thin(
        [item], {}, openalex=openalex([]), fetcher=fetcher(pages), today=TODAY, warnings=[]
    )
    assert "tidal" in cache["e1"]["page_text"]


def test_old_navigation_only_page_text_is_ignored_and_looked_up_again() -> None:
    item = person("Brumalt Quillon Fihult", "s1", contact_url="https://people.example.edu/p/s")
    old = {"s1": {"topics": [], "works": [], "page_text": NAV[:1500], "checked": TODAY.isoformat()}}
    assert extra_for(old, item) is None
    with_topics = {"s1": {**old["s1"], "topics": ["Lantern-guild history"]}}
    extra = extra_for(with_topics, item)
    assert (
        extra is not None
        and extra["page_text"] == ""
        and extra["topics"] == ["Lantern-guild history"]
    )
    page = "<p>Brumalt Quillon Fihult studies lantern-guild ledgers.</p>"
    cache, report = enrich_thin(
        [item], old, openalex=openalex([]),
        fetcher=fetcher({"https://people.example.edu/p/s": page}), today=TODAY, warnings=[],
    )  # fmt: skip
    assert report.looked_at == 1 and "lantern" in cache["s1"]["page_text"]
    _, again = enrich_thin(
        [item], cache, openalex=openalex([]), fetcher=fetcher({}), today=TODAY, warnings=[]
    )
    assert again.looked_at == 0


def test_waiting_lists_thin_people_never_looked_up() -> None:
    items = [person("A One", "a"), person("B Two", "b"), person("Rich", "r", summary="Studies x.")]
    cache = {"a": {"topics": [], "works": [], "page_text": "", "checked": TODAY.isoformat()}}
    assert [i.id for i in waiting(items, cache)] == ["b"]
