import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors.faculty import (
    MAX_EXTRA_PAGES,
    collect_faculty,
    dedupe_authors,
    is_person_name,
    link_publications,
    name_resolver,
    normalized_name,
    split_name_tail,
)
from atelier.collectors.public import Source
from atelier.models import (
    Coverage,
    Opportunity,
    OppType,
    canonical_url,
    make_id,
    make_opportunity,
    opportunity_id,
)
from atelier.state import carry_over

TODAY = date(2026, 12, 17)
HINT = "li.mix.faculty :: span :: a"
PHYS = Source("Physics", "https://physics.example.edu/people/", OppType.LAB, False, HINT, "auto")
CS = Source(
    "Computer Science",
    "https://cs.example.edu/faculty/",
    OppType.LAB,
    False,
    "div.card :: .card__title :: a.card__url",
    "auto",
    ("computer science",),
)
CATALOG = Source(
    "Computational Neuroscience",
    "http://catalog.example.edu/cns/",
    OppType.LAB,
    False,
    "#text ul li :: li",
    "auto",
    ("computational neuroscience",),
)
FEED = Source(
    "Chicago Quantum Exchange",
    "https://quantum.example.org/api/v1/people/grouped/47",
    OppType.LAB,
    False,
    None,
    "auto",
    ("quantum",),
    adapter="cqe_json",
)


def li_page(*people: tuple[str, str | None]) -> str:
    cards = "".join(
        f'<li class="mix faculty"><a href="{url}"><span>{name}</span></a></li>'
        if url is not None
        else f'<li class="mix faculty"><span>{name}</span></li>'
        for name, url in people
    )
    return f"<html><body><ul>{cards}</ul></body></html>"


def card_page(*people: tuple[str, str]) -> str:
    cards = "".join(
        f'<div class="card"><h3 class="card__title">{name}</h3>'
        f'<a class="card__url" href="{url}">Profile</a></div>'
        for name, url in people
    )
    return f"<html><body>{cards}</body></html>"


class Site:
    """Fake web: url -> body (str) or status code (int). robots.txt is 404 unless given."""

    def __init__(self, pages: dict[str, str | int], robots: dict[str, str] | None = None) -> None:
        self.pages = pages
        self.robots = robots or {}
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        if request.url.path == "/robots.txt":
            body = self.robots.get(request.url.host)
            return httpx.Response(404 if body is None else 200, text=body or "")
        page = self.pages.get(url, 404)
        if isinstance(page, int):
            return httpx.Response(page)
        return httpx.Response(200, text=page)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def sweep(
    sources: list[Source], pages: dict[str, str | int], **kw: dict[str, str]
) -> tuple[list[Opportunity], list[Coverage]]:
    return collect_faculty(Site(pages, **kw).client(), sources, TODAY, delay=0)


def by_name(items: list[Opportunity]) -> dict[str, Opportunity]:
    return {i.title: i for i in items}


# ---- normalized names --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Azra Example", "azra example"),
        ("  Azra\n   EXAMPLE ", "azra example"),
        ("Prof. Azra Example", "azra example"),
        ("Dr. Azra B. Example", "azra example"),
        ("Professor Azra Example, PhD", "azra example"),
        ("Azra B. C. Example Jr.", "azra example"),
        ("Zélie Ñandú-Exämple", "zelie nandu example"),
        ("Rowena (Wena) Example", "rowena example"),
        ("A. Maelle Example", "a maelle example"),
        ("Example", "example"),
        ("Dr.", ""),
        ("Brukolt Skader, MBBS", "brukolt skader"),
        ("Merrit W Rusound, MD PhD", "merrit rusound"),
        ("Azra Example, MD, MPH", "azra example"),
        ("Azra Example, DDS, MSc", "azra example"),
        ("Anwen Do", "anwen do"),  # "Do" is a surname, never a degree
    ],
)
def test_normalized_name(raw: str, expected: str) -> None:
    assert normalized_name(raw) == expected


# ---- the sweep ---------------------------------------------------------------------------


def test_every_card_becomes_a_directory_lab_keyed_by_its_profile_url() -> None:
    page = li_page(
        ("Azra  Example", "/people/azra/"), ("Zach\n Sample", "https://physics.example.edu/b")
    )
    items, coverage = sweep([replace(PHYS, fields=("physics",))], {PHYS.url: page})
    azra, ben = items
    assert azra.title == "Azra Example" and ben.title == "Zach Sample"
    assert azra.type is OppType.LAB
    assert azra.contact_name == "Azra Example"
    assert azra.contact_url == "https://physics.example.edu/people/azra/"
    assert azra.id == make_id("Azra Example", key_url="https://physics.example.edu/people/azra")
    assert azra.source_urls == ("https://physics.example.edu/people/azra/",)
    assert azra.departments == ("Physics",) and azra.sources == ("Physics",)
    assert azra.fields == ("physics",)
    assert azra.in_directory and azra.origin == "directory"
    assert azra.first_seen == azra.last_checked == TODAY
    assert coverage == [Coverage("Physics", PHYS.url, "ok", 2, "")]


def test_person_on_two_directories_is_one_record_with_both_departments() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(
            ("Azra Example", "https://cs.example.edu/people/azra/"),  # same profile URL as CS
            # same name as CS, other URL on the same host (CS links Zach's Physics site)
            ("Zach Q. Sample", "https://physics.example.edu/people/ben"),
            ("Cy Only", "https://physics.example.edu/cy"),
        ),
        CS.url: card_page(
            ("Azra Example", "https://CS.example.edu/people/azra"),
            ("Dr. Zach Sample", "https://physics.example.edu/people/zach-sample/"),
        ),
    }
    items, coverage = sweep([PHYS, CS], pages)
    assert [i.title for i in items] == ["Azra Example", "Zach Q. Sample", "Cy Only"]
    found = by_name(items)
    azra, ben = found["Azra Example"], found["Zach Q. Sample"]
    assert azra.departments == ("Physics", "Computer Science")
    assert azra.fields == ("computer science",)
    assert azra.sources == ("Physics", "Computer Science")
    assert ben.departments == ("Physics", "Computer Science")
    # the first directory's profile is the key; every profile is kept as a source URL
    assert ben.contact_url == "https://physics.example.edu/people/ben"
    assert ben.id == make_id("x", key_url="https://physics.example.edu/people/ben")
    assert ben.source_urls == (
        "https://physics.example.edu/people/ben",
        "https://physics.example.edu/people/zach-sample/",
    )
    assert found["Cy Only"].departments == ("Physics",)
    assert [(c.unit, c.status, c.people) for c in coverage] == [
        ("Physics", "ok", 3),
        ("Computer Science", "ok", 2),
    ]


NEURO = Source(
    "Neuroscience Institute",
    "https://neuro.example.edu/faculty",
    OppType.LAB,
    False,
    HINT,
    "auto",
)
PSYCH = Source("Psychology", "https://psych.example.edu/people/", OppType.LAB, False, HINT, "auto")


@pytest.mark.parametrize("order", ["secondary first", "own first"])
def test_contact_page_comes_from_the_persons_own_department_directory(order: str) -> None:
    """A secondary listing (Neuroscience Institute) links Psychology's site with a guessed slug
    that 404s; Psychology's own directory has the real page. Whatever the registry order, the
    own-site link is the contact page, the id and the first source URL."""
    guessed = "https://psych.example.edu/directory/Gaudry-reamegraim"
    real = "https://psych.example.edu/directory/gaudry-p-reamegraim"
    pages: dict[str, str | int] = {
        NEURO.url: li_page(("Gaudry Reamegraim", guessed), ("Nina Neuro", "/people/napreath")),
        PSYCH.url: li_page(("Gaudry P. Reamegraim", real)),
    }
    sources = [NEURO, PSYCH] if order == "secondary first" else [PSYCH, NEURO]
    items, _ = sweep(sources, pages)
    gaudry = next(i for i in items if i.contact_url == real)
    assert gaudry.title == "Gaudry P. Reamegraim" and gaudry.contact_name == "Gaudry P. Reamegraim"
    assert gaudry.id == make_id("x", key_url=real)
    assert gaudry.source_urls == (real, guessed)
    assert set(gaudry.departments) == {"Neuroscience Institute", "Psychology"}
    nina = next(i for i in items if i.title == "Nina Neuro")
    assert nina.contact_url == "https://neuro.example.edu/people/napreath"


def test_without_an_own_site_link_the_first_linked_card_still_wins() -> None:
    """CQE-style listings link other sites only: registry order decides, as before."""
    pages: dict[str, str | int] = {
        NEURO.url: li_page(("Azra Example", "https://labs.example.org/azra")),
        PSYCH.url: li_page(("Azra Example", "https://labs.example.org/azra-example")),
    }
    items, _ = sweep([NEURO, PSYCH], pages)
    assert [i.contact_url for i in items] == ["https://labs.example.org/azra"]


def test_www_prefix_does_not_hide_an_own_site_link() -> None:
    pages: dict[str, str | int] = {
        NEURO.url: li_page(("Azra Example", "https://psych.example.edu/a")),
        PSYCH.url: li_page(("Azra Example", "https://www.psych.example.edu/azra")),
    }
    items, _ = sweep([NEURO, PSYCH], pages)
    assert [i.contact_url for i in items] == ["https://www.psych.example.edu/azra"]


def test_same_name_twice_on_one_directory_is_two_people_and_never_name_merged() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(
            ("Azra Example", "/a1"), ("Azra Example", "/a2"), ("Azra Example", "/a1")
        ),
        CS.url: card_page(("Azra Example", "https://cs.example.edu/azra")),
    }
    items, coverage = sweep([PHYS, CS], pages)
    assert sorted(i.contact_url or "" for i in items) == [
        "https://cs.example.edu/azra",
        "https://physics.example.edu/a1",
        "https://physics.example.edu/a2",
    ]
    assert coverage[0].people == 2


def test_failed_directory_gives_failed_coverage_row_and_others_continue() -> None:
    pages: dict[str, str | int] = {PHYS.url: 500, CS.url: card_page(("Azra Example", "/azra"))}
    items, coverage = sweep([PHYS, CS], pages)
    assert [i.title for i in items] == ["Azra Example"]
    assert coverage[0].unit == "Physics" and coverage[0].status == "failed"
    assert coverage[0].people == 0 and "HTTP 500" in coverage[0].note
    assert coverage[1] == Coverage("Computer Science", CS.url, "ok", 1, "")


def test_robots_blocked_directory_is_failed_and_not_fetched() -> None:
    site = Site(
        {PHYS.url: li_page(("Azra Example", "/a"))},
        robots={"physics.example.edu": "User-agent: *\nDisallow: /people/"},
    )
    items, coverage = collect_faculty(site.client(), [PHYS], TODAY, delay=0)
    assert items == []
    assert coverage[0].status == "failed" and "robots.txt" in coverage[0].note
    assert PHYS.url not in site.requests


@pytest.mark.parametrize("hint", ["li ::", "li", "a :: b :: c :: d", "li[ :: span :: a"])
def test_bad_selector_hint_gives_failed_row(hint: str) -> None:
    items, coverage = sweep([replace(PHYS, selector_hint=hint)], {PHYS.url: li_page(("A B", "/a"))})
    assert items == [] and coverage[0].status == "failed"
    assert "selector" in coverage[0].note


def test_empty_directory_reported_empty() -> None:
    items, coverage = sweep([PHYS], {PHYS.url: "<html><body><p>Redesigned!</p></body></html>"})
    assert items == []
    assert coverage == [Coverage("Physics", PHYS.url, "empty", 0, "no person cards matched")]


def test_pagination_pages_are_swept() -> None:
    paged = replace(PHYS, pages=(f"{PHYS.url}?page=1", f"{PHYS.url}?page=2"))
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("Azra Example", "/a")),
        f"{PHYS.url}?page=1": li_page(("Zach Sample", "/b")),
        f"{PHYS.url}?page=2": li_page(),
    }
    items, coverage = sweep([paged], pages)
    assert [i.title for i in items] == ["Azra Example", "Zach Sample"]
    assert coverage == [Coverage("Physics", PHYS.url, "ok", 2, "swept 3 pages")]


def test_a_full_last_page_is_followed_until_a_page_adds_nobody() -> None:
    """Economics lists pages 1-3; when the last listed page is as full as the first, the
    sweep follows ``page=N+1`` until a page is empty or repeats people."""
    paged = replace(PHYS, pages=(f"{PHYS.url}?page=1",))
    two = li_page(("Azra Example", "/a"), ("Zach Sample", "/b"))
    pages: dict[str, str | int] = {
        PHYS.url: two,
        f"{PHYS.url}?page=1": li_page(("Cy Example", "/c"), ("Di Example", "/d")),
        f"{PHYS.url}?page=2": li_page(("Ed Example", "/e"), ("Flo Example", "/f")),
        f"{PHYS.url}?page=3": two,  # past the end, the site repeats the first page
    }
    site = Site(pages)
    items, coverage = collect_faculty(site.client(), [paged], TODAY, delay=0)
    assert len(items) == 6
    assert coverage == [
        Coverage("Physics", PHYS.url, "ok", 6, "swept 4 pages (followed past the listed pages)")
    ]
    assert f"{PHYS.url}?page=4" not in site.requests
    pages[f"{PHYS.url}?page=3"] = 404  # or answers 404: the end, not a failure
    items, coverage = sweep([paged], pages)
    assert len(items) == 6 and coverage[0].status == "ok"


def test_following_pages_stops_at_the_cap_and_says_so() -> None:
    paged = replace(PHYS, pages=(f"{PHYS.url}?page=1",))
    pages: dict[str, str | int] = {
        f"{PHYS.url}?page={n}" if n else PHYS.url: li_page((f"P{n} Example", f"/p{n}"))
        for n in range(40)
    }
    items, coverage = sweep([paged], pages)
    assert len(items) == 2 + MAX_EXTRA_PAGES
    assert coverage[0].status == "ok"
    assert coverage[0].note.endswith(f"stopped after {MAX_EXTRA_PAGES} more pages; check by hand")


def test_a_full_last_page_without_a_page_number_is_flagged() -> None:
    paged = replace(PHYS, pages=(f"{PHYS.url}more",))
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("Azra Example", "/a")),
        f"{PHYS.url}more": li_page(("Zach Sample", "/b")),
    }
    _, coverage = sweep([paged], pages)
    assert coverage[0].status == "ok"
    assert coverage[0].note == "swept 2 pages; the last page was full, more may exist"


def test_failed_page_of_a_paginated_list_keeps_the_others_but_reports_failure() -> None:
    paged = replace(PHYS, pages=(f"{PHYS.url}?page=1",))
    pages: dict[str, str | int] = {PHYS.url: li_page(("Azra Example", "/a"))}
    items, coverage = sweep([paged], pages)
    assert [i.title for i in items] == ["Azra Example"]
    assert coverage[0].status == "failed" and coverage[0].people == 1
    assert "page=1" in coverage[0].note and "HTTP 404" in coverage[0].note


def test_cards_without_usable_link_are_name_only_people_scoped_by_the_listing() -> None:
    page = li_page(
        ("Azra Example", None),
        ("Zach Sample", "#"),
        ("Cy Mail", "mailto:cy@example.edu"),
        ("Di Self", "/people/#top"),  # the listing page itself
    )
    page = page.replace(
        "</ul>", '<li class="mix faculty"><a href="/x"><span> </span></a></li></ul>'
    )
    items, coverage = sweep([PHYS], {PHYS.url: page})
    assert [i.title for i in items] == ["Azra Example", "Zach Sample", "Cy Mail", "Di Self"]
    assert all(i.contact_url is None for i in items)
    azra = items[0]
    assert azra.contact_url is None and azra.contact_name == "Azra Example"
    assert azra.source_urls == (PHYS.url,)
    assert azra.id == opportunity_id(OppType.LAB, "Azra Example", scope=canonical_url(PHYS.url))
    assert coverage[0].people == 4


def test_name_only_catalog_list_merges_by_name_and_dedups() -> None:
    catalog = (
        '<html><body><div id="text"><ul><li>Azra B. Example, Neurobiology, Statistics</li>'
        "<li>Azra Example, Neurobiology</li><li>Zed Lone, Psychology</li></ul></div></body></html>"
    )
    pages: dict[str, str | int] = {
        CATALOG.url: catalog,
        PHYS.url: li_page(("Azra Example", "/azra")),
    }
    # the departments overlap ("neuroscience"): a name-only card has no link to compare
    items, coverage = sweep([CATALOG, replace(PHYS, fields=("neuroscience",))], pages)
    found = by_name(items)
    assert set(found) == {"Azra Example", "Zed Lone"}
    azra = found["Azra Example"]  # the linked record wins the key and the display name
    assert azra.contact_url == "https://physics.example.edu/azra"
    assert azra.id == make_id("Azra Example", key_url="https://physics.example.edu/azra")
    assert azra.departments == ("Computational Neuroscience", "Physics")
    assert azra.source_urls == ("https://physics.example.edu/azra",)
    zed = found["Zed Lone"]
    assert zed.contact_url is None and zed.source_urls == (CATALOG.url,)
    assert zed.id == opportunity_id(OppType.LAB, "Zed Lone", scope=canonical_url(CATALOG.url))
    assert coverage[0] == Coverage("Computational Neuroscience", CATALOG.url, "ok", 2, "")


CHEM = Source(
    "Chemistry",
    "https://chemistry.example.edu/people/",
    OppType.LAB,
    False,
    HINT,
    "auto",
    ("chemistry",),
)
MED = Source(
    "Medicine: Cardiology",
    "https://medicine.example.edu/cardiology/faculty",
    OppType.LAB,
    False,
    HINT,
    "auto",
    ("cardiology", "biomedical data science"),
)


def test_same_name_on_unrelated_directories_is_two_people() -> None:
    """Wenxi Tsai in Chemistry and Wenxi Tsai in Medicine: other path family, no shared field
    ("science" alone is not a shared department)."""
    pages: dict[str, str | int] = {
        CHEM.url: li_page(("Wenxi Tsai", "/people/profile/wenxi-tsai/")),
        MED.url: li_page(("Wenxi Tsai, PhD", "/faculty/wenxi-tsai-phd")),
        CATALOG.url: '<div id="text"><ul><li>Wenxi Tsai, Chemistry</li></ul></div>',
    }
    items, _ = sweep([CHEM, MED, replace(CATALOG, fields=("computer science",))], pages)
    assert sorted((i.departments, i.contact_url) for i in items) == [
        (("Chemistry",), "https://chemistry.example.edu/people/profile/wenxi-tsai/"),
        (("Computational Neuroscience",), None),
        (("Medicine: Cardiology",), "https://medicine.example.edu/faculty/wenxi-tsai-phd"),
    ]


def test_same_name_merges_on_a_shared_host_or_department() -> None:
    kicp = replace(PHYS, name="KICP", url="https://kicp.example.edu/people/", fields=("cosmo",))
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("Azra Example", "/people/profile/azra/"), ("Bo Ng", "/bo")),
        kicp.url: li_page(("Azra Example", "/people/profile/azra-example/")),
        CHEM.url: li_page(("Bo Ng", "https://bo-lab.example.org/")),
    }
    physics = replace(PHYS, fields=("physics", "chemistry"))
    items, _ = sweep([physics, kicp, CHEM], pages)
    assert sorted(i.departments for i in items) == [
        ("KICP",),  # Azra: a shared page template on two hosts is no evidence
        ("Physics",),
        ("Physics", "Chemistry"),  # Bo: the departments share "chemistry"
    ]
    pages = {  # PME's directory and CQE's link: one host, other paths
        PHYS.url: li_page(("Cy Example", "/directory/cy-example")),
        CHEM.url: li_page(("Cy Example", "https://physics.example.edu/faculty/cy-example")),
    }
    (cy,) = sweep([PHYS, CHEM], pages)[0]
    assert cy.departments == ("Physics", "Chemistry")


def test_same_path_on_two_department_hosts_is_two_people() -> None:
    """Chemistry and Philosophy both publish /faculty/<name>: not one person."""
    phil = replace(
        PHYS, name="Philosophy", url="https://prepiond.example.edu/people/", fields=("philosophy",)
    )
    pages: dict[str, str | int] = {
        CHEM.url: li_page(("Wenxi Tsai", "/faculty/wenxi-tsai")),
        phil.url: li_page(("Wenxi Tsai", "/faculty/wenxi-tsai")),
    }
    items, _ = sweep([CHEM, phil], pages)
    assert sorted(i.departments for i in items) == [("Chemistry",), ("Philosophy",)]


def test_a_name_listed_with_and_without_a_link_on_one_directory_is_one_person() -> None:
    items, _ = sweep([PHYS], {PHYS.url: li_page(("Azra Example", "/a"), ("Azra Example", None))})
    assert [i.contact_url for i in items] == ["https://physics.example.edu/a"]


def test_manual_gated_and_hintless_sources_are_skipped_rows_and_never_fetched() -> None:
    sources = [
        replace(PHYS, name="DSI", automation="manual", note="bot challenge; check by hand"),
        replace(PHYS, name="Login", gated=True),
        replace(PHYS, name="No hint", selector_hint=None),
        Source(
            "Argonne TULI", "https://lab.example.gov/tuli", OppType.FUNDING, False, None, "manual"
        ),
        Source("Portal", "https://jobs.example.edu/", OppType.POSITION, True, None, "manual"),
        Source("Auto page", "https://news.example.edu/", OppType.EVENT, False, "h3", "auto"),
    ]
    site = Site({})
    items, coverage = collect_faculty(site.client(), sources, TODAY, delay=0)
    assert items == [] and site.requests == []
    assert [(c.unit, c.status) for c in coverage] == [
        ("DSI", "skipped"),
        ("Login", "skipped"),
        ("No hint", "skipped"),
        ("Argonne TULI", "skipped"),
        ("Portal", "skipped"),
    ]
    notes = [c.note for c in coverage]
    assert notes[0] == "bot challenge; check by hand"
    assert "login" in notes[1] and "selector" in notes[2]
    assert "check by hand" in notes[3] and "login" in notes[4]


def test_sweep_uses_the_polite_fetcher_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr("atelier.collectors.fetch.time.sleep", slept.append)
    pages: dict[str, str | int] = {PHYS.url: li_page(("A B", "/a")), CS.url: card_page()}
    collect_faculty(Site(pages).client(), [PHYS, CS], TODAY, delay=0.5)
    assert slept and set(slept) == {0.5}


# ---- Chicago Quantum Exchange feed -------------------------------------------------------


def feed_person(
    name: str, group: str, positions: str, href: str | None = None
) -> dict[str, object]:
    person: dict[str, object] = {"name": name, "group": group, "positions": positions}
    if href is not None:
        person["link"] = {"href": href, "text": "Learn more"}
    person["tags"] = ["Quantum Sensing"]
    return person


UC = "The University of Chicago"


def test_cqe_feed_keeps_uchicago_people_and_records_joint_appointments() -> None:
    feed = {
        "options": {},
        "items": [
            feed_person("Azra Example", UC, "Professor, UChicago", "https://pme.Example.edu/azra"),
            feed_person("Zach Sample", UC, "Professor, UChicago; Senior Scientist, Argonne"),
            feed_person("Cy Joint", "Argonne National Laboratory", "Scientist, Argonne; UChicago"),
            feed_person(
                "Di Fermi",
                "Fermi National Accelerator Laboratory",
                "Scientist, Fermilab; Professor, University of Chicago",
            ),
            feed_person("Ed Elsewhere", "Purdue University", "Professor, Purdue"),
            feed_person("Fa Lab", "Argonne National Laboratory", "Scientist, Argonne"),
            {"name": "Gi Bare", "group": UC},
        ],
    }
    items, coverage = sweep([FEED], {FEED.url: json.dumps(feed)})
    found = by_name(items)
    assert list(found) == ["Azra Example", "Zach Sample", "Cy Joint", "Di Fermi", "Gi Bare"]
    azra = found["Azra Example"]
    assert azra.contact_url == "https://pme.Example.edu/azra"
    assert azra.departments == ("Chicago Quantum Exchange",)
    assert azra.fields == ("quantum", "Quantum Sensing")
    assert found["Zach Sample"].departments == ("Chicago Quantum Exchange (Argonne)",)
    assert found["Zach Sample"].contact_url is None
    assert found["Cy Joint"].departments == ("Chicago Quantum Exchange (Argonne)",)
    assert found["Di Fermi"].departments == ("Chicago Quantum Exchange (Fermilab)",)
    assert found["Gi Bare"].fields == ("quantum",)
    assert coverage == [Coverage("Chicago Quantum Exchange", FEED.url, "ok", 5, "")]


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps([1, 2]),
        json.dumps({"people": []}),
        json.dumps({"items": [1]}),
        json.dumps({"items": [{"group": UC}]}),
        json.dumps({"items": [{"name": "A B", "group": 3}]}),
        json.dumps({"items": [{"name": "A B", "group": UC, "link": "x"}]}),
        json.dumps({"items": [{"name": "A B", "group": UC, "link": {"href": 1}}]}),
        json.dumps({"items": [{"name": "A B", "group": UC, "tags": "x"}]}),
    ],
)
def test_cqe_feed_shape_change_is_a_failed_row_not_a_crash(body: str) -> None:
    items, coverage = sweep([FEED, PHYS], {FEED.url: body, PHYS.url: li_page(("A B", "/a"))})
    assert coverage[0].status == "failed" and "feed" in coverage[0].note
    assert [i.title for i in items] == ["A B"]


def test_cqe_feed_without_uchicago_people_is_empty() -> None:
    feed = {"items": [feed_person("Ed Elsewhere", "Purdue University", "Professor")]}
    items, coverage = sweep([FEED], {FEED.url: json.dumps(feed)})
    assert items == [] and coverage[0].status == "empty"


# ---- linking OpenAlex authors ------------------------------------------------------------


def directory_person(name: str, url: str, dept: str = "Physics") -> Opportunity:
    items, _ = sweep([replace(PHYS, name=dept)], {PHYS.url: li_page((name, url))})
    return items[0]


def author(name: str, aid: str, works: tuple[str, ...] = ("A paper",)) -> Opportunity:
    from atelier.models import make_opportunity

    return make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=(f"https://openalex.org/{aid}",),
        fields=("quantum sensing",),
        recent_works=works,
        sources=("OpenAlex: quantum sensing",),
        origin="openalex",
    )


def test_openalex_author_linked_by_unique_name() -> None:
    person = directory_person("Azra B. Example", "/azra")
    linked = link_publications(
        [person],
        [
            author("Azra Example", "A1", ("P1 quantum sensing", "P2")),
            author("Azra  Example", "A2", ("P3 quantum sensing",)),
        ],
    )
    assert len(linked) == 1
    (azra,) = linked
    assert azra.id == person.id and azra.contact_url == person.contact_url
    assert azra.in_directory and azra.departments == ("Physics",)
    assert azra.recent_works == ("P1 quantum sensing", "P2", "P3 quantum sensing")
    assert azra.fields == ("quantum sensing",)
    assert azra.source_urls == (
        "https://physics.example.edu/azra",
        "https://openalex.org/A1",
        "https://openalex.org/A2",
    )
    assert azra.sources == ("Physics", "OpenAlex: quantum sensing")


def test_linking_keeps_the_folded_variant_ids_as_merged_ids() -> None:
    """The author's own id and the ids of name variants folded into it are merged ids (the
    person may already have had a record, so carry_over's URL match cannot carry them): their
    stars and notes follow, a not-for-me on one of them never hides the person."""
    person = directory_person("Azra Example", "/azra")
    a1, a2 = author("Azra Example", "A1"), author("Azra Example", "A2")
    (azra,) = link_publications([person], [a1, a2])
    assert azra.merged_ids == (a1.id, a2.id)
    assert azra.former_ids == ()


def test_initials_link_to_the_one_directory_person_they_can_name_with_a_shared_work() -> None:
    person = directory_person("Elias Zorn", "/zorn")
    full = author("Elias Zorn", "A1", ("Trial results",))
    initials = author("E.E. Zorn", "A7", ("Old paper", "Trial Results"))
    (zorn,) = link_publications([person], [initials, full])
    assert zorn.id == person.id
    assert {"https://openalex.org/A1", "https://openalex.org/A7"} <= set(zorn.source_urls)


def test_initials_link_to_a_directory_person_whose_own_works_they_share() -> None:
    person = replace(directory_person("Elias Zorn", "/zorn"), recent_works=("Trial",))
    (zorn,) = link_publications([person], [author("E. Zorn", "A7", ("Trial",))])
    assert zorn.id == person.id and "https://openalex.org/A7" in zorn.source_urls


def test_initials_link_to_a_directory_person_through_two_shared_coauthors() -> None:
    person = directory_person("Elias Zorn", "/zorn")
    full, initials = author("Elias Zorn", "A1", ("P1",)), author("E. Zorn", "A7", ("P2",))
    two = {"https://openalex.org/A50", "https://openalex.org/A51"}
    coauthors = {full.source_urls[0]: two, initials.source_urls[0]: set(two)}
    (zorn,) = link_publications([person], [full, initials], coauthors=coauthors)
    assert "https://openalex.org/A7" in zorn.source_urls


def test_one_shared_coauthor_is_not_enough_to_fold_initials() -> None:
    """A big lab's PI co-authors with many people: one shared coauthor is weak evidence."""
    person = directory_person("Elias Zorn", "/zorn")
    full, initials = author("Elias Zorn", "A1", ("P1",)), author("E. Zorn", "A7", ("P2",))
    coauthors = {
        full.source_urls[0]: {"https://openalex.org/A50", "https://openalex.org/A52"},
        initials.source_urls[0]: {"https://openalex.org/A50", "https://openalex.org/A53"},
    }
    out = link_publications([person], [full, initials], coauthors=coauthors)
    assert [o.title for o in out] == ["Elias Zorn", "E. Zorn"]
    assert "https://openalex.org/A7" not in out[0].source_urls


def test_initials_never_fold_without_a_shared_work_or_coauthor() -> None:
    """A student "M. Tse" is not professor "Melisende Tse" just because the surname and initial fit;
    being listed together on one work means two people."""
    person = directory_person("Melisende Tse", "/ming")
    full = author("Melisende Tse", "A1", ("Paper one",))
    student = author("M. Tse", "A2", ("Student paper",))
    out = link_publications([person], [full, student])
    assert [o.title for o in out] == ["Melisende Tse", "M. Tse"]
    assert "https://openalex.org/A2" not in out[0].source_urls and not out[1].in_directory
    alone = link_publications([person], [student])  # no works on the person at all
    assert alone[1] == replace(student, in_directory=False)
    together = author("M. Tse", "A3", ("Paper one",))
    coauthors = {full.source_urls[0]: {together.source_urls[0]}}
    coauthors[together.source_urls[0]] = {full.source_urls[0]}
    out = link_publications([person], [full, together], coauthors=coauthors)
    assert [o.title for o in out] == ["Melisende Tse", "M. Tse"]
    assert dedupe_authors([full, student]) == [full, student]


def test_initials_never_link_when_two_full_names_fit() -> None:
    one = directory_person("Elias Zorn", "/zorn")
    two = directory_person("Emeric Zorn", "/emma", dept="Chemistry")
    initials = author("E. Zorn", "A7")
    out = link_publications([one, two], [initials])
    assert out == [one, two, replace(initials, in_directory=False)]


def test_name_resolver_expands_initials_only_when_unambiguous() -> None:
    resolve = name_resolver(["elias zorn", "e zorn", "azra example", "anna example", "zed"])
    assert resolve("E. E. Zorn") == "elias zorn"
    assert resolve("Elias Zorn") == "elias zorn"
    assert resolve("A. Example") == "a example"  # Azra or Anna: never guessed
    assert resolve("Z. Unknown") == "z unknown"
    assert resolve("Zed") == "zed"
    assert resolve("Dr.") == ""


def test_dedupe_folds_name_variants_into_one_record() -> None:
    full = author("Elias E. Zorn", "A5", ("P1",))
    short = author("E.E. Zorn", "A3", ("P2", "P3"))
    split = author("Elias Zorn", "A9", ("P1", "P3"))
    other = author("Azra Example", "A4")
    out = dedupe_authors([short, other, full, split])
    assert [o.title for o in out] == ["Elias E. Zorn", "Azra Example"]
    zorn = out[0]
    # the full-name record with the smallest OpenAlex URL names the person (stable ids)
    assert zorn.id == full.id
    assert zorn.merged_ids == (split.id, short.id)
    assert zorn.source_urls == (
        "https://openalex.org/A5",
        "https://openalex.org/A9",
        "https://openalex.org/A3",
    )
    assert zorn.recent_works == ("P1", "P3", "P2")
    assert out[1] == other


def test_dedupe_keeps_last_runs_id_when_a_new_variant_appears() -> None:
    """A new OpenAlex variant with a smaller URL must not re-key the person: the member whose
    id was last run's id stays the head, so carry_over matches by id and a not-for-me on the
    person is kept."""
    old = author("Azra Example", "A5")
    (last_run,) = dedupe_authors([old])
    new = author("Azra Example", "A1")
    (azra,) = dedupe_authors([new, old], previous_ids={last_run.id})
    assert azra.id == old.id and azra.merged_ids == (new.id,)
    (unpinned,) = dedupe_authors([new, old])
    assert unpinned.id == new.id  # without last run's ids: the smallest URL, as before
    out = carry_over([last_run], [azra], TODAY, dismissed={old.id}, unavailable=set())
    assert [(o.id, o.status.value) for o in out] == [(old.id, "dismissed")]
    person = directory_person("Azra Example", "/azra")
    linked = link_publications([person], [new, old], previous_ids={old.id})
    assert set(linked[0].merged_ids) == {new.id, old.id}


def test_dedupe_resolves_initials_against_known_names_and_keeps_junk_apart() -> None:
    short = author("E. Zorn", "A3")
    anon = [author("Anonymous", "A1"), author("Anonymous", "A2"), author("Dr.", "A6")]
    out = dedupe_authors([short, *anon], known_keys=["elias zorn", "emeric zorn"])
    assert out == [short, *anon]  # two known full names fit: never guessed; junk never merges
    out = dedupe_authors([short, author("Elias Zorn", "A8")], known_keys=["elias zorn"])
    assert len(out) == 1 and out[0].title == "Elias Zorn"


def test_ambiguous_name_not_linked() -> None:
    one = directory_person("Azra Example", "/azra")
    two = directory_person("Azra Example", "/other-azra", dept="Chemistry")
    oa = author("Azra Example", "A1")
    out = link_publications([one, two], [oa])
    assert out == [one, two, replace(oa, in_directory=False)]


def test_unmatched_openalex_author_kept_as_found_via_publications() -> None:
    person = directory_person("Azra Example", "/azra")
    oa = replace(author("Zed Outsider", "A9"), in_directory=True)
    out = link_publications([person], [oa])
    assert out[0] == person
    assert out[1].title == "Zed Outsider" and out[1].in_directory is False
    assert out[1].id == oa.id and out[1].origin == "openalex"


# ---- the repo registry -------------------------------------------------------------------


def test_repo_registry_gives_a_coverage_row_for_every_unit() -> None:
    from pathlib import Path

    from atelier.collectors.public import load_sources

    registry = load_sources(Path(__file__).parent.parent / "fixtures" / "registry" / "sources.toml")
    site = Site({})
    items, coverage = collect_faculty(site.client(), registry, TODAY, delay=0)
    rows = {c.unit: c for c in coverage}
    labs = [s for s in registry if s.kind is OppType.LAB]
    assert [c.unit for c in coverage[: len(labs)]] == [s.name for s in labs]
    assert set(rows) == {s.name for s in labs} | {
        s.name
        for s in registry
        if s.kind is not OppType.LAB and (s.gated or s.automation == "manual")
    }
    for unit in (
        "Example Neurobiology",
        "Example Business School",
        "Example National Lab internship",
    ):
        assert rows[unit].status == "skipped" and rows[unit].note
    dsi = rows["Example Data Institute"]  # a manual capture, nothing fetched
    assert dsi.status == "ok" and dsi.people == 3 and "manual capture dated 2026-10-07" in dsi.note
    # nothing is reachable in the fake web: every fetched directory fails, none crashes
    assert rows["Example Computer Science"].status == "failed"
    assert rows["Example Quantum Network"].status == "failed"
    assert {i.title for i in items} >= {"Odalys Quarnwell", "Keturah Vossmere"}
    assert all(i.departments == ("Example Data Institute",) for i in items)
    assert not any("data.example.edu" in u for u in site.requests)
    assert not any("neurobiology.example.edu" in u for u in site.requests)


# ---- fix round 1: malformed links and empty name keys ------------------------------------


def test_malformed_href_is_a_name_only_person_and_other_directories_continue() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("Azra Example", "http://[bad/x"), ("Zach Sample", "/ben")),
        CS.url: card_page(("Cy Other", "/cy")),
    }
    items, coverage = sweep([PHYS, CS], pages)
    found = by_name(items)
    assert set(found) == {"Azra Example", "Zach Sample", "Cy Other"}
    assert found["Azra Example"].contact_url is None
    assert [(c.unit, c.status, c.people) for c in coverage] == [
        ("Physics", "ok", 2),
        ("Computer Science", "ok", 1),
    ]


def test_malformed_feed_link_is_a_name_only_person() -> None:
    feed = {"items": [feed_person("Azra Example", UC, "Professor, UChicago", "http://[bad/x")]}
    items, coverage = sweep([FEED], {FEED.url: json.dumps(feed)})
    assert [i.title for i in items] == ["Azra Example"] and items[0].contact_url is None
    assert coverage[0].status == "ok"


def test_unexpected_value_error_in_a_directory_is_a_failed_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from atelier.collectors import faculty

    def boom(*args: object) -> list[object]:
        raise ValueError("surprise")

    monkeypatch.setattr(faculty, "_html_cards", boom)
    items, coverage = sweep([PHYS], {PHYS.url: li_page(("A B", "/a"))})
    assert items == [] and coverage[0].status == "failed" and "surprise" in coverage[0].note


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Søren Ørsted", "søren ørsted"),
        ("王伟", "王伟"),
        ("Łukasz Example", "łukasz example"),
    ],
)
def test_normalized_name_keeps_letters_nfkd_cannot_decompose(raw: str, expected: str) -> None:
    assert normalized_name(raw) == expected


def test_different_non_latin_names_are_not_merged() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("王伟", "/wang")),
        CS.url: card_page(("李娜", "https://cs.example.edu/li")),
    }
    items, _ = sweep([PHYS, CS], pages)
    assert sorted(i.title for i in items) == sorted(["王伟", "李娜"])


def test_names_with_empty_key_are_not_people_and_never_link() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(("Dr.", "/one"), ("Prof.", None), ("Azra Example", "/azra")),
        CS.url: card_page(("Dr.", "https://cs.example.edu/two")),
    }
    items, coverage = sweep([PHYS, CS], pages)
    assert [i.title for i in items] == ["Azra Example"]  # a bare title is not a person
    assert coverage[0].people == 1
    linked = items[0]
    out = link_publications([linked], [author("Dr.", "A1")])
    assert out[0] == linked and out[1].in_directory is False


def test_re_keyed_own_site_record_keeps_tracking_through_former_ids() -> None:
    """Earlier runs keyed Gaudry by the guessed page; carry_over matches the new record by the
    shared URL and records the old id, so the user's tracking follows him."""
    guessed = "https://psych.example.edu/directory/Gaudry-reamegraim"
    real = "https://psych.example.edu/directory/gaudry-p-reamegraim"
    old = make_opportunity(
        type=OppType.LAB,
        title="Gaudry Reamegraim",
        today=TODAY,
        source_urls=(guessed, real),
        contact_url=guessed,
    )
    pages: dict[str, str | int] = {
        NEURO.url: li_page(("Gaudry Reamegraim", guessed)),
        PSYCH.url: li_page(("Gaudry P. Reamegraim", real)),
    }
    (new,), _ = sweep([NEURO, PSYCH], pages)
    (out,) = carry_over([old], [new], TODAY, dismissed=set(), unavailable=set())
    assert out.id == new.id != old.id and out.former_ids == (old.id,)


# ---- browser sources ---------------------------------------------------------------------------


def test_browser_directories_are_swept_from_rendered_pages_with_rows() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    rendered = replace(PHYS, name="Rendered", automation="manual", fetch="browser")
    ai_dir = replace(rendered, name="AI dir", url="https://ai.example.edu/", selector_hint=None)
    challenged = replace(rendered, name="Challenged", url="https://c.example.edu/")
    login = Source(
        "Jobs",
        "https://jobs.example.edu/",
        OppType.POSITION,
        True,
        None,
        "manual",
        fetch="browser",
        login="handshake",
    )
    program = replace(
        login, name="Program", url="https://prog.example.edu/", gated=False, login=None
    )
    off = replace(rendered, name="Not attempted", url="https://off.example.edu/")
    pages = BrowserPages(
        [
            BrowserResult(
                "Rendered",
                "ok",
                "read in Chrome (1 page)",
                {rendered.url: li_page(("Ailsa Leung", "/people/ann"))},
            ),
            BrowserResult("AI dir", "ok", "read in Chrome (1 page)", {ai_dir.url: "<p>x</p>"}),
            BrowserResult("Challenged", "failed", "bot check did not clear; needs a manual visit"),
            BrowserResult(
                "Jobs", "needs_human", "needs login: run `atelier browser-login handshake`"
            ),
            BrowserResult("Program", "ok", "read in Chrome (1 page)", {program.url: "<p>y</p>"}),
        ]
    )
    site = Site({})
    items, rows = collect_faculty(
        site.client(),
        [rendered, ai_dir, challenged, off, login, program],
        TODAY,
        delay=0,
        browser=pages,
    )
    assert site.requests == []  # nothing over HTTP
    assert [i.title for i in items] == ["Ailsa Leung"]
    assert items[0].contact_url == "https://physics.example.edu/people/ann"
    got = {r.unit: (r.status, r.people, r.note) for r in rows}
    assert got["Rendered"] == ("ok", 1, "")
    assert got["AI dir"] == ("ok", 0, "read in Chrome (1 page); items extracted by the AI step")
    assert got["Challenged"] == ("failed", 0, "bot check did not clear; needs a manual visit")
    assert got["Not attempted"][0] == "skipped"
    assert got["Jobs"] == ("skipped", 0, "needs login: run `atelier browser-login handshake`")
    assert got["Program"][0] == "ok"
    assert [r.unit for r in rows][-2:] == ["Jobs", "Program"]  # non-directories come last


def test_people_from_a_wayback_snapshot_are_marked_unless_also_listed_live() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    taken = date(2026, 11, 2)
    archived = replace(PHYS, name="Archived", automation="manual", fetch="browser")
    live = replace(PHYS, name="Live", url="https://live.example.edu/people/")
    pages = BrowserPages(
        [
            BrowserResult(
                "Archived",
                "ok",
                "read in Chrome (1 page)",
                {
                    archived.url: li_page(
                        ("Ailsa Leung", "/people/ann"), ("Bo Cheung", "/people/bo")
                    )
                },
                {archived.url: taken},
            )
        ]
    )
    site = Site({live.url: li_page(("Bo Cheung", "https://physics.example.edu/people/bo"))})
    items, _ = collect_faculty(site.client(), [archived, live], TODAY, delay=0, browser=pages)
    marks = {i.title: i.source_snapshot for i in items}
    assert marks == {"Ailsa Leung": taken, "Bo Cheung": None}


def test_folded_variants_are_not_carried_and_their_dismissal_never_hides_the_person() -> None:
    full, split, short = (
        author("Elias E. Zorn", "A5"),
        author("Elias Zorn", "A9"),
        author("E.E. Zorn", "A3"),
    )
    (zorn,) = dedupe_authors([full, split, short])
    out = carry_over([full, split, short], [zorn], TODAY, dismissed={short.id}, unavailable=set())
    assert [o.id for o in out] == [full.id]
    assert out[0].status.value == "active" and out[0].merged_ids == (split.id, short.id)


# ---- manual rosters (a directory the crawler cannot read) ----------------------------------

ROSTER_HEAD = 'captured = 2026-12-20\nnote = "by hand"\n'


def roster_source(tmp_path: Path, body: str) -> Source:
    path = tmp_path / "roster.toml"
    path.write_text(body)
    return replace(
        Source(
            "Blocked Institute",
            "https://blocked.example.edu/people/",
            OppType.LAB,
            False,
            None,
            "manual",
            ("data science",),
            adapter="manual_roster",
        ),
        roster=path,
    )


def test_manual_roster_makes_people_without_fetching(tmp_path: Path) -> None:
    source = roster_source(
        tmp_path,
        ROSTER_HEAD
        + """
[[person]]
name = "  Azra   Example "
title = "Professor"
department = "Statistics"
profile_url = "https://blocked.example.edu/people/azra-example/"
interests = ["causal inference", "Statistics"]

[[person]]
name = "Azra Example"
profile_url = "https://blocked.example.edu/people/azra-example/"

[[person]]
name = "Bo Nolink"
profile_url = ""
""",
    )
    site = Site({})
    items, coverage = collect_faculty(site.client(), [source], TODAY, delay=0)
    assert site.requests == []
    assert coverage == [
        Coverage(
            "Blocked Institute",
            source.url,
            "ok",
            2,
            "manual capture dated 2026-12-20; by hand",
        )
    ]
    people = by_name(items)
    azra = people["Azra Example"]
    assert azra.contact_url == "https://blocked.example.edu/people/azra-example/"
    assert azra.fields == ("data science", "Statistics", "causal inference")
    assert azra.departments == ("Blocked Institute",) and azra.source_snapshot == date(2026, 12, 20)
    assert people["Bo Nolink"].contact_url is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("this is [not toml", "cannot read roster"),
        ('captured = "yesterday"\n[[person]]\nname = "A"\n', "captured date"),
        ("captured = 2026-12-20\n", "captured date"),
        (ROSTER_HEAD + "person = [1]\n", "not a table"),
        (ROSTER_HEAD + "[[person]]\ntitle = 'x'\n", "no name"),
        (ROSTER_HEAD + "[[person]]\nname = 3\n", "name is not a string"),
        (
            ROSTER_HEAD + '[[person]]\nname = "A"\nprofile_url = "http://127.0.0.1/a"\n',
            "not a public https URL",
        ),
        (ROSTER_HEAD + '[[person]]\nname = "A"\ninterests = "ml"\n', "list of strings"),
    ],
)
def test_manual_roster_bad_file_is_a_failed_directory(
    tmp_path: Path, body: str, message: str
) -> None:
    items, coverage = collect_faculty(
        Site({}).client(), [roster_source(tmp_path, body)], TODAY, delay=0
    )
    assert items == [] and coverage[0].status == "failed" and message in coverage[0].note


def test_manual_roster_empty_or_missing_file(tmp_path: Path) -> None:
    empty = roster_source(tmp_path, ROSTER_HEAD + "person = []\n")
    _, coverage = collect_faculty(Site({}).client(), [empty], TODAY, delay=0)
    assert coverage[0].status == "empty"
    plain = replace(empty, note=None, roster=None)
    _, coverage = collect_faculty(Site({}).client(), [plain], TODAY, delay=0)
    assert coverage[0].status == "failed" and "no roster file" in coverage[0].note
    gone = replace(empty, roster=tmp_path / "missing.toml")
    _, coverage = collect_faculty(Site({}).client(), [gone], TODAY, delay=0)
    assert coverage[0].status == "failed" and "cannot read roster" in coverage[0].note


def test_manual_roster_without_note(tmp_path: Path) -> None:
    source = roster_source(tmp_path, 'captured = 2026-12-20\n[[person]]\nname = "A B"\n')
    _, coverage = collect_faculty(Site({}).client(), [source], TODAY, delay=0)
    assert coverage[0].note == "manual capture dated 2026-12-20"


def test_same_name_authors_without_topic_evidence_are_different_people() -> None:
    """Two "Orrin Cheung"s: a trigger-electronics author and a materials author."""
    physics = author("Orrin Cheung", "A1", ("Neural trigger for collider detectors",))
    materials = author("Orrin Cheung", "A2", ("Perovskite film growth kinetics",))
    out = dedupe_authors([physics, materials])
    assert [o.id for o in out] == [physics.id, materials.id]
    assert all(not o.merged_ids for o in out)


def test_same_name_authors_merge_on_a_shared_work_coauthor_or_topic_words() -> None:
    one = author("Bo Kobayashi", "A1", ("Robust Federated Learning",))
    shared_title = author("Bo Kobayashi", "A2", ("robust  federated learning",))
    assert len(dedupe_authors([one, shared_title])) == 1
    shared_coauthor = author("Bo Kobayashi", "A3", ("Something else",))
    links = {one.source_urls[0]: {"https://openalex.org/A90"}}
    links[shared_coauthor.source_urls[0]] = {"https://openalex.org/A90"}
    assert len(dedupe_authors([one, shared_coauthor], coauthors=links)) == 1
    topical = author("Bo Kobayashi", "A4", ("Federated learning benchmarks for robustness",))
    assert len(dedupe_authors([one, topical])) == 1  # shared field, "federated" + "learning"
    other_field = replace(topical, fields=("optics",))
    assert len(dedupe_authors([one, other_field])) == 2  # the same words, no shared topic


def test_same_name_authors_listed_on_one_work_stay_apart() -> None:
    one = author("Bo Kobayashi", "A1", ("Shared paper",))
    two = author("Bo Kobayashi", "A2", ("Shared paper",))
    links = {one.source_urls[0]: {two.source_urls[0]}, two.source_urls[0]: {one.source_urls[0]}}
    assert len(dedupe_authors([one, two], coauthors=links)) == 2


def test_only_the_best_matching_same_name_author_joins_the_directory_person() -> None:
    person = replace(
        directory_person("Orrin Cheung", "/orrin", "Physics"),
        fields=("detector electronics", "collider trigger"),
    )
    materials = replace(
        author("Orrin Cheung", "A1", ("Perovskite film growth kinetics",)), fields=("materials",)
    )
    physics = replace(
        author("Orrin Cheung", "A2", ("Neural trigger for collider detectors",)),
        fields=("collider trigger",),
    )
    out = link_publications([person], [materials, physics])
    assert out[0].id == person.id
    assert "https://openalex.org/A2" in out[0].source_urls
    assert "https://openalex.org/A1" not in out[0].source_urls
    assert [o.in_directory for o in out] == [True, False]
    assert out[1].source_urls == materials.source_urls


# ---- names that are not people, and name tails ---------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "SWiP Partial Faculty List of faculty open to undergraduate researchers",
        "Astronomy & Astrophysics student work groups (open meetings)",
        "Student Research Directory",
        "PME CASE members",
        "Computational Neuroscience Program",
        "Nymyv Group",
        "Aurick",
        "one two three four five six seven",
        "",
        "123 456",
        "azra example",
    ],
)
def test_text_that_is_not_a_person_is_rejected(name: str) -> None:
    assert not is_person_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "Azra Example",
        "Joran Dounist",
        "Azra B. Example",
        "Prorn van der Waals",
        "Tamsin Hale Quarry, PhD, LCSW, ABCD-X, QRS-C",
        "Dragana \u0106examplovi\u0107",
        "\u738b\u4f1f",
        "Prof. Azra Example (Physics)",
    ],
)
def test_person_names_are_accepted(name: str) -> None:
    assert is_person_name(name)


def test_name_tail_becomes_a_topic_hint() -> None:
    assert split_name_tail("Rosamund Laill, MD MPH \u2013 Example Imaging & AI") == (
        "Rosamund Laill, MD MPH",
        ("Example Imaging & AI",),
    )
    assert split_name_tail("Azra Example - Quantum sensing (Physics)") == (
        "Azra Example",
        ("Quantum sensing",),
    )
    assert split_name_tail("Azra Example \u2014 ") == ("Azra Example", ())
    assert split_name_tail("Azra Example") == ("Azra Example", ())
    assert split_name_tail("Azra  Example-Smith") == ("Azra Example-Smith", ())  # no spaced dash


def test_lab_first_entry_is_turned_around() -> None:
    assert split_name_tail("XYZQ Lab \u2013 Nikodem Prekazyr (Dept B)") == (
        "Nikodem Prekazyr",
        ("XYZQ Lab", "Dept B"),
    )
    assert split_name_tail("Quyskaisk Lab \u2013 Example Organ research") is None
    assert split_name_tail("Student Research Directory") is None


def test_directory_parsers_drop_non_people_and_keep_the_tail_as_a_field() -> None:
    pages: dict[str, str | int] = {
        PHYS.url: li_page(
            ("Rosamund Laill \u2013 Example Imaging", "/laill"),
            ("Student Research Directory", "/dir"),
            ("SWiP Partial Faculty List", None),
        ),
    }
    items, coverage = sweep([PHYS], pages)
    assert [i.title for i in items] == ["Rosamund Laill"]
    assert "Example Imaging" in items[0].fields
    assert coverage[0].people == 1


def test_cqe_feed_and_roster_skip_non_people_and_keep_name_tails(tmp_path: Path) -> None:
    feed = {
        "items": [
            feed_person("Azra Example - Quantum sensing", UC, "Professor, UChicago"),
            feed_person("PME CASE members", UC, "Professor, UChicago"),
        ]
    }
    items, _ = sweep([FEED], {FEED.url: json.dumps(feed)})
    assert [i.title for i in items] == ["Azra Example"]
    assert "Quantum sensing" in items[0].fields
    source = roster_source(
        tmp_path,
        ROSTER_HEAD
        + '\n[[person]]\nname = "Student Research Directory"\n'
        + '\n[[person]]\nname = "Bo Nolink - Causal inference"\n',
    )
    got, _ = sweep([source], {})
    assert [i.title for i in got] == ["Bo Nolink"] and "Causal inference" in got[0].fields


def test_titles_only_names_with_an_empty_key_never_merge() -> None:
    pages: dict[str, str | int] = {PHYS.url: li_page(("Prof. Dr.", None), ("Dr. Prof.", None))}
    items, _ = sweep([PHYS], pages)
    assert len(items) == 2  # two cards, distinct: an empty key never joins them


def test_same_name_authors_attach_to_the_directory_person_only_with_evidence() -> None:
    person = directory_person("Bo Kobayashi", "/bokobayashi")
    one = author("Bo Kobayashi", "A1", ("Robust federated learning",))
    two = author("Bo Kobayashi", "A2", ("Robust federated learning",))  # same work: the same person
    (li,) = link_publications([person], [one, two])
    assert {"https://openalex.org/A1", "https://openalex.org/A2"} <= set(li.source_urls)
    three = replace(two, source_urls=("https://openalex.org/A3",))
    links = {one.source_urls[0]: {three.source_urls[0]}, three.source_urls[0]: {one.source_urls[0]}}
    out = link_publications([person], [one, three], coauthors=links)
    assert len(out) == 2 and not out[1].in_directory


def test_proven_initials_author_joins_beside_the_best_full_name_author() -> None:
    person = replace(directory_person("Elias Zorn", "/zorn"), recent_works=("Trial",))
    full = author("Elias Zorn", "A1", ("Unrelated oncology paper", "Another one", "Third"))
    initials = author("E. Zorn", "A7", ("Trial",))  # shares the person's own work
    out = link_publications([person], [full, initials])
    (zorn,) = out
    assert {"https://openalex.org/A1", "https://openalex.org/A7"} <= set(zorn.source_urls)


@pytest.mark.xfail(
    strict=True,
    reason="Needs from integration (faculty.py has no package owner): _attach must merge "
    "extras with models.merge_extras so a directory person keeps the OpenAlex freshness",
)
def test_a_directory_person_keeps_the_linked_authors_freshness() -> None:
    from atelier.collectors.faculty import _attach
    from atelier.models import DatedWork, Enrichment

    today = date(2026, 12, 21)
    person = make_opportunity(type=OppType.LAB, title="Pat Example", today=today)
    seen = Enrichment(
        last_work_date=date(2026, 5, 1),
        recent_works_dated=(DatedWork("A paper", date(2026, 5, 1)),),
    )
    author = replace(
        make_opportunity(type=OppType.LAB, title="Pat Example", today=today), extras=seen
    )
    got = _attach(person, author).extras
    assert got is not None and got.last_work_date == date(2026, 5, 1)
