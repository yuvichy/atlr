"""Program pages: AI items listed under a listing get their own page from the listing's links,
and own pages are read for a missing deadline and eligibility tags. Fixtures are invented pages in
the shape of department and program pages."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.programs import follow_program_pages, link_own_pages
from atelier.collectors.public import Source
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    make_id,
    make_opportunity,
)
from atelier.normalize import refresh_deadline

FIX = Path(__file__).parent.parent / "fixtures"
TODAY = date(2026, 12, 17)
PHYS_LISTING = "https://physics.uchicago.edu/academics/undergraduate-programs/internships/"
PHYS = Source("Physics summer internships", PHYS_LISTING, OppType.FUNDING, False, None, "auto")
CQE_LISTING = (
    "https://chicagoquantum.org/education-and-training/undergraduate-and-graduate-education"
)
CQE = Source("CQE education", CQE_LISTING, OppType.POSITION, False, None, "auto")
REU_PAGE = "https://physics.uchicago.edu/research-experiences-for-undergraduates/"
QSI_LINK = "https://chicagoquantum.org/education-and-training/quantum-summer-initiative-fellowship"
TRAINING_PAGE = "https://neuroscience.uchicago.edu/training-data-and-theory-early-brain-researchers"
CS_SUMMER = "https://computerscience.uchicago.edu/academics/undergraduate/summer-research/"


def listed(title: str, source: Source, **kw: object) -> Opportunity:
    """An AI item with no page of its own: listed under, and scoped by, the listing."""
    item = make_opportunity(
        type=OppType.FUNDING,
        title=title,
        today=TODAY,
        source_urls=(source.url,),
        id=make_id(title, scope=source.url.rstrip("/")),
        sources=(source.name,),
        origin="ai",
    )
    return replace(item, **kw)  # type: ignore[arg-type]


def page(name: str) -> str:
    return (FIX / name).read_text()


# ---- link_own_pages ---------------------------------------------------------------------------


def test_listing_links_give_ai_items_their_own_pages() -> None:
    reu = listed("UChicago REU", PHYS)
    kestrel = listed("Kestrel Summer Scholars", PHYS)
    wexley = listed("Wexley Prize", PHYS)  # not a link on the page
    spreadsheet = listed("Research Openings Beyond Campus", PHYS)
    out = link_own_pages(
        [reu, kestrel, wexley, spreadsheet], [page("physics_internships.html")], PHYS
    )
    by_title = {i.title: i for i in out}
    linked = by_title["UChicago REU"]
    assert linked.source_urls == (REU_PAGE,)
    assert linked.id == make_id("UChicago REU", key_url=REU_PAGE)
    assert linked.former_ids == (reu.id,)  # tracking under the listing-scoped id follows
    # the page links it over http: the own page is its https address
    assert by_title["Kestrel Summer Scholars"].source_urls == (
        "https://physics.uchicago.edu/about/prizes-and-fellowships/kestrel-summer-scholars/",
    )
    assert by_title["Wexley Prize"] is wexley
    # a Google spreadsheet is not a uchicago.edu page: never an own page
    assert by_title["Research Openings Beyond Campus"] is spreadsheet


def test_links_on_the_sources_own_site_count_too() -> None:
    qsi = listed("QSI Undergraduate Fellowship", CQE)
    [out] = link_own_pages([qsi], [page("cqe_education.html")], CQE)
    assert out.source_urls == (QSI_LINK,)


@pytest.mark.parametrize(
    "html",
    [
        # two different links named like the item: ambiguous, never guessed
        (
            '<a href="https://x.uchicago.edu/a">Summer Lab</a><a href="https://x.uchicago.edu/b">'
            "Summer Lab</a>"
        ),
        # a link back to the listing itself, a non-web link and a broken one
        (
            f'<a href="{PHYS_LISTING}">Summer Lab</a><a href="mailto:a@uchicago.edu">Summer Lab</a>'
            '<a href="https://[bad">Summer Lab</a>'
        ),
    ],
)
def test_ambiguous_or_useless_links_are_ignored(html: str) -> None:
    item = listed("Summer Lab", PHYS)
    assert link_own_pages([item], [html], PHYS) == [item]


def test_items_with_their_own_page_events_and_shared_targets_are_left_alone() -> None:
    own = replace(listed("UChicago REU", PHYS), source_urls=("https://physics.uchicago.edu/x",))
    talk = replace(listed("UChicago MRSEC", PHYS), type=OppType.EVENT)
    html = (
        '<a href="https://a.uchicago.edu/p">Summer Fellowship</a>'
        '<a href="https://a.uchicago.edu/p">Summer Fellowship Program</a>'
    )
    one = listed("Summer Fellowship", PHYS)
    two = listed("Summer Fellowship Program", PHYS)
    out = link_own_pages([own, talk, one, two], [page("physics_internships.html"), html], PHYS)
    assert out == [own, talk, one, two]  # one page for two items is a listing, not an own page


# ---- follow_program_pages ---------------------------------------------------------------------


class Pages:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.fetched: list[str] = []

    def __call__(self, url: str) -> str:
        self.fetched.append(url)
        if url not in self.pages:
            raise SourceFailure(f"HTTP 404 for {url}")
        return self.pages[url]


def program(title: str, url: str, **kw: object) -> Opportunity:
    item = make_opportunity(
        type=OppType.FUNDING, title=title, today=TODAY, source_urls=(url,), key_url=url
    )
    return replace(item, **kw)  # type: ignore[arg-type]


def follow(
    items: list[Opportunity], pages: Pages, **kw: object
) -> tuple[list[Opportunity], list[str]]:
    warnings: list[str] = []
    args: dict[str, object] = {
        "listing_urls": {PHYS_LISTING},
        "blocked_hosts": frozenset(),
        "source_hosts": frozenset({"chicagoquantum.org"}),
    }
    args.update(kw)
    out = follow_program_pages(items, pages, TODAY, warnings=warnings, **args)  # type: ignore[arg-type]
    return out, warnings


def test_own_pages_fill_a_missing_deadline_and_eligibility() -> None:
    # a carried placeholder counts as missing too
    qsi = program(
        "QSI Undergraduate Fellowship",
        QSI_LINK,
        deadline=date(2026, 12, 31),
        deadline_kind=DeadlineKind.PLACEHOLDER,
    )
    training = program(
        "TRAINING IN DATA AND THEORY FOR EARLY BRAIN RESEARCHERS",
        TRAINING_PAGE,
        deadline=date(2027, 3, 4),
        deadline_kind=DeadlineKind.REAL,
        evidence_quote="deadline to apply is March 4th, 2027",
    )
    pages = Pages(
        {QSI_LINK: page("quantum_summer_fellowship.html"), TRAINING_PAGE: page("dept_program.html")}
    )
    (qsi_out, training_out), warnings = follow([qsi, training], pages)
    assert warnings == []
    assert qsi_out.deadline == date(2027, 2, 2)
    assert qsi_out.deadline_kind is DeadlineKind.REAL
    assert qsi_out.evidence_quote is not None and "February 2, 2027" in qsi_out.evidence_quote
    assert "preferred: 2nd–3rd years" in qsi_out.restrictions
    assert training_out.deadline == date(2027, 3, 4)  # an existing deadline is kept
    assert training_out.evidence_quote == "deadline to apply is March 4th, 2027"
    assert training_out.restrictions[:2] == (
        "1st–3rd years",
        "faculty mentor submits the application",
    )


def test_a_page_about_something_else_is_not_read_for_the_item() -> None:
    # the AI cited the CS summer-research page (many programs) for the Data Science Summer Lab
    dsi = program("Data Science Summer Lab", CS_SUMMER)
    pages = Pages({CS_SUMMER: page("cs_summer_research.html")})
    (out,), _ = follow([dsi], pages)
    assert out == dsi and pages.fetched == [CS_SUMMER]


def test_an_acronym_title_matches_its_spelled_out_page() -> None:
    reu = program("UChicago REU", REU_PAGE)
    (out,), _ = follow([reu], Pages({REU_PAGE: page("physics_reu.html")}))
    assert out.deadline is None  # the page names only last cycle's deadline
    assert out.restrictions == ("US citizens or permanent residents",)


def test_skipped_items_never_cost_a_request() -> None:
    lab = program("Azra Lab Group", "https://cs.uchicago.edu/azra", type=OppType.LAB)
    talk = program("A Talk", "https://cs.uchicago.edu/t", type=OppType.EVENT)
    gone = program("Gone Grant Program", "https://cs.uchicago.edu/g", status=Status.DISMISSED)
    listing_only = program("Listed Grant", PHYS_LISTING)
    walled = program("Commons Summer Scholars", "https://ccrf.uchicago.edu/commons")
    mail = program("Inbox Grant", "inbox:abc")
    pages = Pages({})
    out, warnings = follow(
        [lab, talk, gone, listing_only, walled, mail],
        pages,
        blocked_hosts=frozenset({"ccrf.uchicago.edu"}),
    )
    assert out == [lab, talk, gone, listing_only, walled, mail]
    assert pages.fetched == [] and warnings == []


def test_failures_are_counted_once_and_the_budget_prefers_undated_items() -> None:
    dated = program(
        "Dated Grant Program",
        "https://a.uchicago.edu/d",
        deadline=date(2027, 3, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    undated = [program(f"Undated Grant {n} Fund", f"https://a.uchicago.edu/{n}") for n in range(3)]
    pages = Pages({"https://a.uchicago.edu/0": "<html><body><h1>Other</h1></body></html>"})
    out, warnings = follow([dated, *undated], pages, budget=2)
    assert out == [dated, *undated]
    assert pages.fetched == ["https://a.uchicago.edu/0", "https://a.uchicago.edu/1"]
    assert warnings == [
        "program pages: 1 page could not be read",
        "program pages: 2 pages not read (budget)",
    ]


def test_a_title_of_filler_words_names_no_page() -> None:
    url = "https://a.uchicago.edu/p"
    item = program("The Program", url)
    (out,), _ = follow([item], Pages({url: "<title>The Program</title>Apply by May 1, 2027."}))
    assert out == item


def test_a_page_with_only_a_title_tag_still_identifies_the_program() -> None:
    url = "https://a.uchicago.edu/s"
    html = "<html><head><title>Tarwyk Prize | Physics</title></head><body>Apply by May 1, 2027.</body></html>"
    (out,), _ = follow([program("Tarwyk Prize", url)], Pages({url: html}))
    assert out.deadline == date(2027, 5, 1) and out.deadline_kind is DeadlineKind.REAL


# ---- review fixes: main content, application cues, upcoming dates, hosts, claims -------------

TARWYK = "https://physics.uchicago.edu/tarwyk"


def read_one(html: str, **kw: object) -> Opportunity:
    item = program("Tarwyk Prize", TARWYK, **kw)
    (out,), _ = follow([item], Pages({TARWYK: html}))
    return out


@pytest.mark.parametrize(
    "html",
    [
        # another program's deadline in a sidebar, with and without a <main> element
        (
            "<main><h1>Tarwyk Prize</h1><p>Awarded in spring.</p></main>"
            "<aside>Other Grant: apply by January 5, 2027.</aside>"
        ),
        (
            "<body><nav>Apply by January 5, 2027</nav><h1>Tarwyk Prize</h1><p>Awarded in spring.</p>"
            "<aside>Other Grant: apply by January 5, 2027.</aside>"
            "<footer>Applications close January 9, 2027.</footer></body>"
        ),
        # only last year's date
        "<main><h1>Tarwyk Prize</h1><p>Apply by January 5, 2026.</p></main>",
        # a due date that is not an application deadline
        "<main><h1>Tarwyk Prize</h1><p>Final reports due by May 1, 2027.</p></main>",
        # a hub page naming the program but listing several deadlines
        (
            "<main><h1>Tarwyk Prize and other summer programs</h1>"
            "<p>Tarwyk Prize: apply by March 1, 2027.</p><p>Other Award: apply by April 1, 2027.</p>"
            "<p>Open to sophomores.</p></main>"
        ),
    ],
)
def test_no_date_is_taken_from_other_programs_past_cycles_or_reports(html: str) -> None:
    out = read_one(html)
    assert out.deadline is None and out.deadline_kind is DeadlineKind.NONE
    assert out.status is Status.ACTIVE


def test_a_hub_page_adds_no_eligibility_either() -> None:
    html = (
        "<main><h1>Tarwyk Prize and other summer programs</h1>"
        "<p>Tarwyk Prize: apply by March 1, 2027.</p><p>Other Award: apply by April 1, 2027.</p>"
        "<p>Open to sophomores.</p></main>"
    )
    assert read_one(html).restrictions == ()


def test_a_bare_deadline_is_unconfirmed_and_an_application_cue_is_real() -> None:
    bare = read_one("<main><h1>Tarwyk Prize</h1><p>Deadline: March 1, 2027.</p></main>")
    assert bare.deadline == date(2027, 3, 1) and bare.deadline_kind is DeadlineKind.UNCONFIRMED
    cue = read_one("<main><h1>Tarwyk Prize</h1><p>Application Deadline: March 1, 2027</p></main>")
    assert cue.deadline_kind is DeadlineKind.REAL
    # the same date stated twice is still one date
    twice = read_one(
        "<main><h1>Tarwyk Prize</h1><p>Apply by March 1, 2027.</p>"
        "<p>Applications close March 1, 2027.</p></main>"
    )
    assert twice.deadline == date(2027, 3, 1) and twice.deadline_kind is DeadlineKind.REAL


def test_a_page_date_that_disagrees_with_a_confirmed_one_becomes_a_claim() -> None:
    confirmed = {
        "deadline": date(2027, 1, 29),
        "deadline_kind": DeadlineKind.REAL,
        "evidence_quote": "Application Deadline: January 29, 2027",
        "sources": ("Career Advancement research key dates",),
    }
    html = "<main><h1>Tarwyk Prize</h1><p>Application deadline: February 2, 2027.</p></main>"
    out = read_one(html, **confirmed)
    # the program's own page is trusted over the listing; both stay, unconfirmed
    assert out.deadline == date(2027, 2, 2) and out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert [(c.source, c.deadline) for c in out.deadline_claims] == [
        ("Career Advancement research key dates", date(2027, 1, 29)),
        ("program pages", date(2027, 2, 2)),
    ]
    agree = read_one(
        "<main><h1>Tarwyk Prize</h1><p>Application deadline: January 29, 2027.</p></main>",
        **confirmed,
    )
    assert agree.deadline_kind is DeadlineKind.REAL and agree.deadline_claims == ()


def test_an_agreeing_page_leaves_the_listing_in_charge_of_its_date() -> None:
    listing = {
        "deadline": date(2027, 1, 29),
        "deadline_kind": DeadlineKind.REAL,
        "evidence_quote": "Application Deadline: January 29, 2027",
        "sources": ("Physics prizes",),
    }
    html = "<main><h1>Tarwyk Prize</h1><p>Application deadline: January 29, 2027.</p></main>"
    item = read_one(html, **listing)
    extended = replace(item, deadline=date(2027, 3, 1), evidence_quote="Deadline: March 1, 2027")
    out = refresh_deadline(item, extended, TODAY)
    assert (out.deadline, out.deadline_kind) == (date(2027, 3, 1), DeadlineKind.REAL)
    assert out.deadline_claims == ()
    dropped = replace(item, deadline=None, deadline_kind=DeadlineKind.NONE, evidence_quote=None)
    out = refresh_deadline(item, dropped, TODAY)
    assert (out.deadline, out.deadline_kind) == (None, DeadlineKind.NONE)


def test_a_date_that_fills_a_missing_deadline_records_its_claim() -> None:
    html = "<main><h1>Tarwyk Prize</h1><p>Application deadline: February 2, 2027.</p></main>"
    out = read_one(html, sources=("Physics prizes",))
    assert (out.deadline, out.deadline_kind) == (date(2027, 2, 2), DeadlineKind.REAL)
    assert out.deadline_claims == (
        DeadlineClaim(
            date(2027, 2, 2), DeadlineKind.REAL, out.evidence_quote, TARWYK, "program pages"
        ),
    )


def test_own_pages_must_be_https_on_uchicago_or_a_source_host() -> None:
    plain = program("Tarwyk Prize", "http://physics.uchicago.edu/tarwyk")
    elsewhere = program("Tarwyk Prize", "https://example.com/tarwyk")
    cqe = program("QSI Undergraduate Fellowship", QSI_LINK)
    pages = Pages({QSI_LINK: page("quantum_summer_fellowship.html")})
    out, _ = follow([plain, elsewhere, cqe], pages, source_hosts=frozenset({"chicagoquantum.org"}))
    assert pages.fetched == [QSI_LINK]
    assert out[:2] == [plain, elsewhere] and out[2].deadline == date(2027, 2, 2)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.com\\.uchicago.edu/tarwyk",  # browsers open evil.com
        "https://user@physics.uchicago.edu/tarwyk",
        "https://physics.uchicago.edu:8443/tarwyk",
        "https://physics.uchicago.edu%2f.evil.com/tarwyk",
        "https://phys ics.uchicago.edu/tarwyk",
    ],
)
def test_own_pages_use_the_strict_https_host_check(url: str) -> None:
    item = program("Tarwyk Prize", url)
    pages = Pages({url: "<main><h1>Tarwyk Prize</h1><p>Apply by March 1, 2027.</p></main>"})
    out, _ = follow([item], pages)
    assert pages.fetched == [] and out == [item]
