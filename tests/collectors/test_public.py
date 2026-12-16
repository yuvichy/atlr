import inspect
import logging
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import httpx
import pytest
from linear_timing import assert_linear, repeat_to

from atelier.collectors import fetch, public
from atelier.collectors.fetch import make_client, page_text
from atelier.collectors.public import (
    APPROVALS_FILE,
    Source,
    collect_public,
    enrich_contacts,
    load_approvals,
    load_sources,
)
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    canonical_url,
    make_id,
)
from atelier.normalize import merge_duplicates

FIX = Path(__file__).parent.parent / "fixtures"
ROOT = Path(__file__).parent.parent.parent
TODAY = date(2026, 12, 16)
NEURO_URL = "https://neuroscience.uchicago.edu/research-opportunities"

NEURO = Source("Neuro opportunities", NEURO_URL, OppType.FUNDING, False, "h3.show-hidden", "auto")
CS_DIR = Source(
    "CS faculty",
    "https://computerscience.uchicago.edu/people/uchicago-faculty/full-time-faculty/",
    OppType.LAB,
    False,
    "div.card--person :: .card__title :: a.card__url",
    "auto",
)
PHYS_DIR = Source(
    "Physics people",
    "https://physics.uchicago.edu/people/",
    OppType.LAB,
    False,
    "li.mix.faculty :: span :: a",
    "auto",
)
PME_DIR = Source(
    "PME directory",
    "https://pme.uchicago.edu/faculty-research/faculty-directory",
    OppType.LAB,
    False,
    "div.card-spotlight.person :: a.card-spotlight__title :: a.card-spotlight__title",
    "auto",
)
NEURO_DIR = Source(
    "Neuro faculty",
    "https://neuroscience.uchicago.edu/faculty",
    OppType.LAB,
    False,
    'div.views-row :: h3.faculty-title :: a[title="View Bio"]',
    "auto",
)

PAGES: dict[str, str] = {
    NEURO_URL: "dept_opportunities.html",
    CS_DIR.url: "cs_faculty.html",
    "https://computerscience.uchicago.edu/people/azra-example/": "cs_profile_example.html",
    "https://computerscience.uchicago.edu/people/zach-sample/": "cs_profile_sample.html",
    PHYS_DIR.url: "physics_people.html",
    "https://physics.uchicago.edu/people/profile/doug-placeholder/": "physics_profile_placeholder.html",
    PME_DIR.url: "pme_directory.html",
    NEURO_DIR.url: "dept_faculty.html",
}


class Recorder:
    def __init__(
        self,
        pages: dict[str, str] | None = None,
        robots: dict[str, str] | None = None,
        failing: tuple[str, ...] = (),
        redirects: dict[str, str] | None = None,
    ) -> None:
        self.redirects = redirects or {}
        self.pages = PAGES if pages is None else pages
        self.robots = robots or {}
        self.failing = failing
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if request.url.path == "/robots.txt":
            body = self.robots.get(request.url.host)
            return httpx.Response(404 if body is None else 200, text=body or "")
        if url in self.redirects:
            return httpx.Response(301, headers={"location": self.redirects[url]})
        if url in self.failing:
            return httpx.Response(500)
        name = self.pages.get(url)
        if name is None:
            return httpx.Response(404)
        return httpx.Response(200, text=(FIX / name).read_text())

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def lab(title: str) -> Opportunity:
    return Opportunity(
        id=make_id(title),
        type=OppType.LAB,
        title=title,
        source_urls=("https://openalex.org/A1",),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
        fields=("machine learning",),
        restrictions=(),
        paid=None,
        score=0.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=TODAY,
        last_checked=TODAY,
        needs_login=False,
        new=False,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=("Deep learning for graphs",),
        why_match="",
    )


# ---- load_sources -------------------------------------------------------------------


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "sources.toml"
    path.write_text(body)
    return path


def test_load_sources_parses_entries(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
[[source]]
name = "A"
url = "https://a.uchicago.edu/x"
kind = "funding"
selector_hint = "h3"

[[source]]
name = "B"
url = "https://b.uchicago.edu/"
kind = "position"
gated = true
automation = "manual"
fields = ["physics", "quantum computing"]
general = true
""",
    )
    a, b = load_sources(path)
    assert a == Source("A", "https://a.uchicago.edu/x", OppType.FUNDING, False, "h3", "auto")
    assert a.fields == () and a.general is False
    assert b == Source(
        "B",
        "https://b.uchicago.edu/",
        OppType.POSITION,
        True,
        None,
        "manual",
        ("physics", "quantum computing"),
        True,
    )


def test_load_sources_parses_directory_options(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
[[source]]
name = "Paged"
url = "https://psych.example.edu/people"
kind = "lab"
selector_hint = "div.row :: h2 a :: h2 a"
pages = ["https://psych.example.edu/people?page=1"]

[[source]]
name = "Feed"
url = "https://quantum.example.edu/api/people"
kind = "lab"
adapter = "cqe_json"

[[source]]
name = "Catalog"
url = "http://catalog.example.edu/cns/"
kind = "lab"
allow_http = true
selector_hint = "ul li :: li"
pages = ["http://catalog.example.edu/cns/2"]

[[source]]
name = "Blocked"
url = "https://dsi.example.edu/people/"
kind = "lab"
automation = "manual"
note = "bot challenge; check by hand"
""",
    )
    paged, feed, catalog, blocked = load_sources(path)
    assert paged.pages == ("https://psych.example.edu/people?page=1",)
    assert paged.adapter is None and paged.note is None
    assert feed.adapter == "cqe_json" and feed.selector_hint is None and feed.pages == ()
    assert catalog.url == "http://catalog.example.edu/cns/"
    assert catalog.pages == ("http://catalog.example.edu/cns/2",)
    assert blocked.note == "bot challenge; check by hand"


def test_load_sources_fixture_registry_is_valid() -> None:
    sources = load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    assert len({s.name for s in sources}) == len(sources)
    assert any(s.gated and s.automation == "manual" for s in sources)
    assert any(s.kind is OppType.LAB and s.selector_hint for s in sources)
    by_name = {s.name: s for s in sources}
    assert "chemistry" in by_name["Example Institute research opportunities"].fields
    assert by_name["Example summer research"].general
    dates = by_name["Example College key dates"]
    assert dates.layout == "table" and dates.selector_hint == "table.other-table"
    assert dates.general and dates.automation == "auto"
    grants = by_name["Example research grants"]
    assert grants.fetch == "browser" and grants.general and not grants.robots_override
    approved = {s.name for s in sources if s.override_approved}
    assert approved == {s.name for s in sources if s.robots_override}
    assert approved == {
        "Example research database",
        "Example summer research",
        "Example careers portal",
        "Example Neurobiology",
    }


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ('url = "https://a/"\nkind = "event"', "name"),
        ('name = "A"\nkind = "event"', "url"),
        ('name = "A"\nurl = "https://a/"', "kind"),
        ('name = "A"\nurl = "https://a/"\nkind = "bogus"', "kind"),
        ('name = "A"\nurl = "ftp://a/"\nkind = "event"', "url"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\ngated = "yes"', "gated"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nautomation = "x"', "automation"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nselector_hint = 3', "selector_hint"),
        ('name = ""\nurl = "https://a/"\nkind = "event"', "name"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nfields = "physics"', "fields"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nfields = ["ok", ""]', "fields"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nfields = [1]', "fields"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\ngeneral = 1', "general"),
        ('name = "A"\nurl = "http://a/"\nkind = "lab"', "url"),
        ('name = "A"\nurl = "http://a/"\nkind = "lab"\nallow_http = 1', "allow_http"),
        ('name = "A"\nurl = "https://a/"\nkind = "lab"\npages = "https://a/2"', "pages"),
        ('name = "A"\nurl = "https://a/"\nkind = "lab"\npages = ["http://a/2"]', "pages"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\npages = ["https://a/2"]', "pages"),
        ('name = "A"\nurl = "https://a/"\nkind = "lab"\nadapter = "nope"', "adapter"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nadapter = "cqe_json"', "adapter"),
        (
            (
                'name = "A"\nurl = "https://a/"\nkind = "lab"\nadapter = "cqe_json"\n'
                'selector_hint = "a :: b"'
            ),
            "adapter",
        ),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nnote = ""', "note"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nlayout = "grid"', "layout"),
        ('name = "A"\nurl = "https://a/"\nkind = "event"\nlayout = "table"', "layout"),
        (
            'name = "A"\nurl = "https://a/"\nkind = "lab"\nlayout = "table"\nselector_hint = "t"',
            "layout",
        ),
    ],
)
def test_load_sources_rejects_bad_entry(tmp_path: Path, entry: str, message: str) -> None:
    path = write(tmp_path, f"[[source]]\n{entry}\n")
    with pytest.raises(ValueError, match=message):
        load_sources(path)


def test_load_sources_rejects_duplicate_names(tmp_path: Path) -> None:
    entry = '[[source]]\nname = "A"\nurl = "https://a/"\nkind = "event"\n'
    with pytest.raises(ValueError, match="duplicate"):
        load_sources(write(tmp_path, entry + entry))


def test_load_sources_rejects_missing_table(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="source"):
        load_sources(write(tmp_path, 'title = "x"\n'))


def test_load_sources_rejects_non_table_entry(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="table"):
        load_sources(write(tmp_path, "source = [1]\n"))


def test_load_sources_rejects_invalid_toml(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="TOML"):
        load_sources(write(tmp_path, "[[source\n"))


# ---- collect_public -----------------------------------------------------------------


def test_parses_fixture_page_into_items() -> None:
    rec = Recorder()
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert failed == []
    titles = [i.title for i in items]
    assert titles == [
        "TRAINING IN DATA AND THEORY FOR EARLY BRAIN RESEARCHERS",
        "SUMMER BENCH INTERNSHIP IN NEUROBIOLOGY",
        "Summer Research Exchange in Lyon",
        "Open Lab Afternoons",
    ]
    training, fenwick, lyon, tours = items
    assert training.type is OppType.FUNDING
    assert training.id == make_id(training.title, key_url=training.source_urls[0])
    assert training.source_urls == (
        "https://neuroscience.uchicago.edu/training-data-and-theory-early-brain-researchers",
    )
    assert training.deadline == date(2027, 3, 4)
    assert training.deadline_kind is DeadlineKind.REAL
    assert training.evidence_quote is not None and "March 4th, 2027" in training.evidence_quote
    assert fenwick.deadline == date(2027, 3, 4)
    # the program dates ("June 8 to August 24, 2027") must not be mistaken for the deadline
    assert lyon.deadline == date(2027, 1, 27)
    assert lyon.evidence_quote is not None and "January 27, 2027" in lyon.evidence_quote
    assert tours.deadline is None
    assert tours.deadline_kind is DeadlineKind.NONE
    assert tours.evidence_quote is None
    assert tours.source_urls == (NEURO_URL,)
    # page-less items are scoped by their listing, so equal titles elsewhere stay apart
    assert tours.id == make_id("Open Lab Afternoons", scope=canonical_url(NEURO_URL))
    assert {i.sources for i in items} == {(NEURO.name,)}
    for item in items:
        assert item.score == 0.0 and not item.maybe and item.status is Status.ACTIVE
        assert item.first_seen == item.last_checked == TODAY
        assert not item.needs_login and item.contact_email is None


def test_parsed_items_carry_eligibility_tags_from_their_text() -> None:
    page = (FIX / "dept_opportunities_snapshot.html").read_text()
    items = public._parse_items(page, NEURO, "h3.show-hidden", TODAY)
    by_title = {i.title: i for i in items}
    bench = by_title["SUMMER BENCH INTERNSHIP IN NEUROBIOLOGY"]
    assert bench.restrictions == ("2nd–3rd years", "neuroscience majors", "faculty mentor needed")
    assert by_title["QUANTITATIVE METHODS SUMMER FELLOWSHIP"].deadline == date(2027, 2, 11)


KEY_DATES_URL = (
    "https://careeradvancement.uchicago.edu/careers-in/research/research-programs/"
    "research-key-dates-and-deadlines/"
)
KEY_DATES = Source(
    "Career Advancement research key dates",
    KEY_DATES_URL,
    OppType.FUNDING,
    False,
    "table.other-table",
    "auto",
    general=True,
    layout="table",
)
CA = "https://careeradvancement.uchicago.edu"


def test_key_dates_table_gives_one_item_per_program_with_its_deadline() -> None:
    page = (FIX / "careeradv_key_dates.html").read_text()
    items = public._parse_items(page, KEY_DATES, "table.other-table", date(2026, 12, 17))
    by_title = {i.title: i for i in items}
    assert list(by_title) == [
        "Quantitative Cell Biology Summer Fellowship",
        "Example Summer Inquiry Grants",
        "Business Research Program",
        "Math Summer Research",
        "Partner Labs (Example North, Example South): Example North",
        "Partner Labs (Example North, Example South): Example South",
        "Example Engineering Research Grant",
        "Example Scholars Program",
        "Example Undergraduate Research Fellowship",
        "Example Summer Experience Grant",
    ]
    commons = by_title["Example Summer Inquiry Grants"]
    # the priority deadline is the earliest upcoming date in the deadline cell
    assert commons.deadline == date(2027, 2, 10) and commons.deadline_kind is DeadlineKind.REAL
    assert commons.evidence_quote == (
        "Example Summer Inquiry Grants, Application Deadline: Priority Deadline: February 10, 2027"
    )
    assert commons.source_urls == ("https://research.example.edu/summer-scholars",)
    assert commons.id == make_id(commons.title, key_url=commons.source_urls[0])
    assert commons.general and commons.sources == (KEY_DATES.name,)
    north = by_title["Partner Labs (Example North, Example South): Example North"]
    assert north.source_urls == (f"{CA}/careers-in/research/partner-labs/example-north/",)
    assert north.deadline == date(2027, 2, 5)
    # the winter cycle is the next one (the fall cycle closed on December 6)
    assert by_title["Business Research Program"].deadline == date(2027, 2, 4)
    # a passed deadline stays (the item is archived as past)
    assert by_title["Math Summer Research"].deadline == date(2026, 11, 12)
    # link-less rows are grouped under the heading above their table: the next cycle wins
    # (the drop-in hours table has no deadline column and gives nothing)
    fenwick = by_title["Example Summer Experience Grant"]
    assert fenwick.deadline == date(2027, 3, 3)
    assert fenwick.evidence_quote == "Cycle 1, Application Deadline: March 3, 2027"
    assert fenwick.source_urls == (KEY_DATES_URL,)
    assert fenwick.id == make_id(fenwick.title, scope=canonical_url(KEY_DATES_URL))


@pytest.mark.parametrize(
    ("html", "titles"),
    [
        # no deadline column: the table is not a key-dates table
        (
            (
                "<table class='t'><tr><th>Program</th><th>Opens</th></tr>"
                "<tr><td>A</td><td>May 1, 2027</td></tr></table>"
            ),
            [],
        ),
        # a row without a name, or without dates ("Rolling"), and a header-less table
        (
            (
                "<table class='t'><tr><th>Program</th><th>Deadline</th></tr>"
                "<tr><td></td><td>May 1, 2027</td></tr><tr><td>B</td><td>Rolling</td></tr></table>"
                "<table class='t'><tr><td>C</td><td>May 2, 2027</td></tr></table>"
            ),
            ["B"],
        ),
        # a link-less row with no heading above keeps its own label; bad dates are skipped
        (
            (
                "<table class='t'><tr><th>Cycle</th><th>Deadline</th></tr>"
                "<tr><td>Cycle 9</td><td>Febtember 30, 2027 / February 30, 2027</td></tr></table>"
            ),
            ["Cycle 9"],
        ),
    ],
)
def test_key_dates_table_edge_cases(html: str, titles: list[str]) -> None:
    source = replace(KEY_DATES, selector_hint="table.t")
    if not titles:
        with pytest.raises(SourceFailure):
            public._parse_items(html, source, "table.t", TODAY)
        return
    items = public._parse_items(html, source, "table.t", TODAY)
    assert [i.title for i in items] == titles
    assert all(i.deadline is None and i.deadline_kind is DeadlineKind.NONE for i in items)


def test_key_dates_table_with_a_bad_selector_is_a_parse_failure() -> None:
    with pytest.raises(SourceFailure, match="cannot parse"):
        public._parse_items("<table></table>", KEY_DATES, "table[", TODAY)


def test_applications_open_until_is_a_deadline() -> None:
    text = page_text((FIX / "quantum_summer_fellowship.html").read_text())
    found = public.parse_deadline(text, date(2026, 12, 17))
    assert found is not None
    assert found[0] == date(2027, 2, 2) and found[2] is DeadlineKind.REAL
    assert "until February 2, 2027" in found[1]


def test_request_uses_generic_user_agent_and_no_personal_details() -> None:
    rec = Recorder()
    collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert rec.requests
    for request in rec.requests:
        assert request.headers["user-agent"] == "research-atelier/0.1"
        assert "@" not in "".join(f"{k}{v}" for k, v in request.headers.items())


def test_make_client_has_generic_user_agent() -> None:
    with make_client() as client:
        assert client.headers["user-agent"] == "research-atelier/0.1"


def test_failed_source_listed_not_fatal() -> None:
    boom = replace(NEURO, name="Broken", url="https://broken.uchicago.edu/x")
    rec = Recorder(failing=(boom.url,))
    items, failed, _ = collect_public(rec.client(), [boom, NEURO], TODAY, delay=0)
    assert failed == ["Broken"]
    assert len(items) == 4


def test_network_error_is_a_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ConnectError("down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(client, [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_page_without_matches_is_a_parse_failure() -> None:
    rec = Recorder(pages={NEURO_URL: "cs_faculty.html"})
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_invalid_selector_is_a_parse_failure() -> None:
    bad = replace(NEURO, selector_hint="h3[[")
    items, failed, _ = collect_public(Recorder().client(), [bad], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_skipped_sources_are_reported_with_reasons() -> None:
    rec = Recorder()
    sources = [
        replace(NEURO, name="no hint", selector_hint=None),
        replace(NEURO, name="manual", automation="manual"),
        replace(NEURO, name="manual, no hint", automation="manual", selector_hint=None),
        replace(NEURO, name="gated", gated=True, automation="manual"),
        replace(NEURO, name="gated auto", gated=True),
        CS_DIR,  # faculty directories belong to enrich_contacts, not to this collector
    ]
    items, failed, skipped = collect_public(rec.client(), sources, TODAY, delay=0)
    assert items == [] and failed == []
    assert skipped == [
        ("no hint", "needs_ai"),
        ("manual", "manual"),
        ("manual, no hint", "manual"),
        ("gated", "gated"),
        ("gated auto", "gated"),
    ]
    assert rec.requests == []


def test_fixture_registry_reports_every_non_directory_source() -> None:
    sources = load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    opportunities = "https://institute.example.edu/research-opportunities"
    rec = Recorder(pages={opportunities: "dept_opportunities.html"})
    items, failed, skipped = collect_public(rec.client(), sources, TODAY, delay=0)
    reported = {n for n, _ in skipped} | set(failed) | {i.sources[0] for i in items}
    assert reported == {s.name for s in sources if s.kind is not OppType.LAB}
    assert any(i.sources[0] == "Example Institute research opportunities" for i in items)
    assert dict(skipped)["Example careers portal"] == "gated"
    assert dict(skipped)["Example summer research"] == "manual"
    assert dict(skipped)["Example Physics internships"] == "needs_ai"


def test_robots_disallowed_source_skipped_and_reported(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder(robots={"neuroscience.uchicago.edu": "User-agent: *\nDisallow: /research\n"})
    with caplog.at_level(logging.INFO, logger="atelier.collectors.public"):
        items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]
    assert [r.url.path for r in rec.requests] == ["/robots.txt"]  # the page was never fetched
    assert any("robots.txt disallows" in r.getMessage() for r in caplog.records)


def test_fetch_failure_logged_differently_from_robots(caplog: pytest.LogCaptureFixture) -> None:
    rec = Recorder(failing=(NEURO_URL,))
    with caplog.at_level(logging.INFO, logger="atelier.collectors.public"):
        collect_public(rec.client(), [NEURO], TODAY, delay=0)
    messages = [r.getMessage() for r in caplog.records]
    assert any("fetch failed" in m for m in messages)
    assert not any("robots.txt disallows" in m for m in messages)


def test_robots_fetched_once_per_host() -> None:
    rec = Recorder()
    other = replace(NEURO, name="again", url=NEURO_URL)
    collect_public(rec.client(), [NEURO, other], TODAY, delay=0)
    assert [r.url.path for r in rec.requests].count("/robots.txt") == 1


def test_unavailable_robots_is_conservative(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(client, [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_robots_network_error_is_conservative() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(client, [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_rate_limit_sleeps_between_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    other = replace(NEURO, name="again")
    collect_public(Recorder().client(), [NEURO, other], TODAY, delay=1.5)
    assert sleeps and set(sleeps) == {1.5}


def test_every_parsed_item_is_returned_and_merge_dedups() -> None:
    other = replace(NEURO, name="again")
    items, _, _ = collect_public(Recorder().client(), [NEURO, other], TODAY, delay=0)
    assert len(items) == 8  # no dedup here: the second copy keeps its URL and source name
    merged = merge_duplicates(items)
    assert len(merged) == 4
    assert all(m.sources == (NEURO.name, "again") for m in merged)


# ---- enrich_contacts ----------------------------------------------------------------


def test_enrich_contacts_adds_public_email_and_page() -> None:
    rec = Recorder()
    out = enrich_contacts(rec.client(), [lab("Azra Example")], [CS_DIR, PHYS_DIR], delay=0)
    (item,) = out
    assert item.contact_name == "Azra Example"
    assert item.contact_url == "https://computerscience.uchicago.edu/people/azra-example/"
    assert item.contact_email == "azra.example@example.edu"
    assert item.in_directory is True
    # re-keyed by the contact page (id contract), so an AI record of the same person merges
    assert item.id == make_id("Azra Example", key_url=item.contact_url)
    assert item.recent_works == ("Deep learning for graphs",)  # nothing else changes
    assert item.source_urls == ("https://openalex.org/A1",)


def test_unmatched_person_is_not_in_directory() -> None:
    (item,) = enrich_contacts(Recorder().client(), [lab("Nobody Known")], [CS_DIR], delay=0)
    assert item.in_directory is False and item.contact_url is None


def test_enrich_contacts_email_from_directory_card() -> None:
    (item,) = enrich_contacts(Recorder().client(), [lab("Eve Testcase")], [PME_DIR], delay=0)
    assert item.contact_url == "https://pme.uchicago.edu/directory/eve-testcase"
    assert item.contact_email == "eve.testcase@example.edu"


def test_enrich_contacts_matches_across_accents_and_case() -> None:
    (item,) = enrich_contacts(
        Recorder().client(), [lab("zelie example-muller")], [NEURO_DIR], delay=0
    )
    assert item.contact_name == "Zélie Example-Müller"
    assert item.contact_url == "https://profiles.uchicago.edu/profiles/display/91000001"
    assert item.contact_email is None  # off-host profile pages are not fetched


def test_missing_contact_leaves_item_without_contact() -> None:
    item = lab("Nobody Atall")
    out = enrich_contacts(Recorder().client(), [item], [CS_DIR, PHYS_DIR, PME_DIR], delay=0)
    assert out == [item]
    assert out[0].contact_email is None and out[0].contact_url is None


def test_page_without_email_keeps_url_only() -> None:
    (item,) = enrich_contacts(Recorder().client(), [lab("Doug Placeholder")], [PHYS_DIR], delay=0)
    assert item.contact_url == "https://physics.uchicago.edu/people/profile/doug-placeholder/"
    assert item.contact_email is None


def test_unrelated_email_on_profile_is_not_used() -> None:
    (item,) = enrich_contacts(Recorder().client(), [lab("Zach Sample")], [CS_DIR], delay=0)
    assert item.contact_url == "https://computerscience.uchicago.edu/people/zach-sample/"
    assert item.contact_email is None  # info@cs.example.edu is a department address, not his


def test_ambiguous_name_is_not_guessed() -> None:
    item = lab("Carol Dupe")
    assert enrich_contacts(Recorder().client(), [item], [CS_DIR], delay=0) == [item]


def test_card_without_link_is_ignored() -> None:
    item = lab("No Link Person")
    assert enrich_contacts(Recorder().client(), [item], [CS_DIR], delay=0) == [item]


def test_non_lab_and_already_contacted_items_unchanged() -> None:
    funding = replace(lab("Azra Example"), type=OppType.FUNDING)
    done = replace(lab("Azra Example"), contact_name="Someone")
    rec = Recorder()
    assert enrich_contacts(rec.client(), [funding, done], [CS_DIR], delay=0) == [funding, done]
    assert rec.requests == []


def test_failing_directory_does_not_drop_items() -> None:
    item = lab("Azra Example")
    rec = Recorder(failing=(CS_DIR.url,))
    assert enrich_contacts(rec.client(), [item], [CS_DIR, PHYS_DIR], delay=0) == [item]


def test_directory_blocked_by_robots_is_skipped() -> None:
    item = lab("Azra Example")
    rec = Recorder(robots={"computerscience.uchicago.edu": "User-agent: *\nDisallow: /\n"})
    assert enrich_contacts(rec.client(), [item], [CS_DIR], delay=0) == [item]


def test_profile_fetch_failure_keeps_url_without_email() -> None:
    profile = "https://computerscience.uchicago.edu/people/azra-example/"
    rec = Recorder(failing=(profile,))
    (item,) = enrich_contacts(rec.client(), [lab("Azra Example")], [CS_DIR], delay=0)
    assert item.contact_url == profile and item.contact_email is None


def test_directory_without_hint_or_manual_is_ignored() -> None:
    item = lab("Azra Example")
    rec = Recorder()
    sources = [replace(CS_DIR, selector_hint=None), replace(CS_DIR, automation="manual")]
    assert enrich_contacts(rec.client(), [item], sources, delay=0) == [item]
    assert rec.requests == []


def test_malformed_directory_hint_is_ignored() -> None:
    item = lab("Azra Example")
    bad = replace(CS_DIR, selector_hint="only one part")
    assert enrich_contacts(Recorder().client(), [item], [bad], delay=0) == [item]


def test_enrich_needs_an_explicit_registry() -> None:
    # no default path that assumes a source checkout; the CLI passes the loaded registry
    assert not hasattr(public, "DEFAULT_SOURCES_PATH")
    sources = inspect.signature(enrich_contacts).parameters["sources"]
    assert sources.default is inspect.Parameter.empty


def test_enrich_with_fixture_registry() -> None:
    # the registry's HTML directory, pointed at the captured page (its links stay on its host)
    registry = [
        replace(s, url=CS_DIR.url, pages=()) if s.selector_hint and s.kind is OppType.LAB else s
        for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    ]
    out = enrich_contacts(Recorder().client(), [lab("Azra Example")], registry, delay=0)
    assert out[0].contact_email == "azra.example@example.edu" and out[0].in_directory


# ---- edge cases ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "The deadline is Smarch 12, 2027.",
        "The deadline is February 30, 2027.",
        "Applications are open; the program runs June 7 to August 6, 2027.",
    ],
)
def test_unclear_or_invalid_dates_give_no_deadline(body: str) -> None:
    html = f'<main><h3 class="x">Prog</h3><p>{body}</p></main>'
    page = {NEURO_URL: html}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=page[str(request.url)])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(
        client, [replace(NEURO, selector_hint="h3.x")], TODAY, delay=0
    )
    assert failed == []
    assert items[0].deadline is None and items[0].deadline_kind is DeadlineKind.NONE


def test_parsed_items_inherit_source_fields_and_general() -> None:
    src = replace(NEURO, fields=("neuroscience", "computational neuroscience"), general=True)
    items, _, _ = collect_public(Recorder().client(), [src], TODAY, delay=0)
    assert items and all(i.fields == src.fields and i.general for i in items)


def test_link_shared_by_two_headings_is_not_an_item_key() -> None:
    html = (
        '<h3 class="x">Alpha</h3><p><a href="/apply">Apply</a></p>'
        '<h3 class="x">Beta</h3><p><a href="/apply">Apply</a></p>'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, _, _ = collect_public(client, [replace(NEURO, selector_hint="h3.x")], TODAY, delay=0)
    scope = canonical_url(NEURO_URL)
    assert [i.id for i in items] == [make_id("Alpha", scope=scope), make_id("Beta", scope=scope)]


def test_event_ids_include_the_event_date() -> None:
    html = (
        '<h3 class="x">Weekly Seminar</h3><p><a href="/sem">x</a> Deadline: January 5, 2027</p>'
        '<h3 class="x">Weekly Seminar</h3><p><a href="/sem">x</a> Deadline: January 12, 2027</p>'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    src = replace(NEURO, kind=OppType.EVENT, selector_hint="h3.x")
    items, _, _ = collect_public(client, [src], TODAY, delay=0)
    assert [i.id for i in items] == [
        make_id("Weekly Seminar", date=date(2027, 1, 5), scope=canonical_url(NEURO_URL)),
        make_id("Weekly Seminar", date=date(2027, 1, 12), scope=canonical_url(NEURO_URL)),
    ]


def test_empty_headings_are_ignored() -> None:
    html = '<h3 class="x"> </h3><p>skip</p><h3 class="x">Real</h3><p>body</p>'

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, _, _ = collect_public(client, [replace(NEURO, selector_hint="h3.x")], TODAY, delay=0)
    assert [i.title for i in items] == ["Real"]


def test_invalid_directory_selector_is_ignored() -> None:
    item = lab("Azra Example")
    bad = replace(CS_DIR, selector_hint="div[[ :: a :: b")
    assert enrich_contacts(Recorder().client(), [item], [bad], delay=0) == [item]


def test_profile_blocked_by_robots_keeps_url_without_email() -> None:
    robots = {"computerscience.uchicago.edu": "User-agent: *\nDisallow: /people/azra\n"}
    rec = Recorder(robots=robots)
    (item,) = enrich_contacts(rec.client(), [lab("Azra Example")], [CS_DIR], delay=0)
    assert item.contact_url is not None and item.contact_email is None


# ---- review fixes: robots wildcards, redirects, email checks ------------------------------


@pytest.mark.parametrize(
    ("robots", "path", "expected"),
    [
        ("User-agent: *\nDisallow: /*?x=", "/page?x=1", False),
        ("User-agent: *\nDisallow: /*?x=", "/page?y=1", True),
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.pdf?dl=1", True),
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.html", True),
        ("User-agent: *\nDisallow: /private", "/private/x", False),
        ("User-agent: *\nDisallow:", "/anything", True),
        ("User-agent: *\nDisallow: /a\nAllow: /a/open", "/a/open/x", True),
        ("User-agent: *\nDisallow: /a/open\nAllow: /a", "/a/open/x", False),
        ("User-agent: *\nDisallow: /a\nAllow: /a", "/a", True),  # Allow wins ties
        ("User-agent: *\nDisallow: /\n\nUser-agent: research-atelier\nAllow: /", "/x", True),
        ("User-agent: other\nDisallow: /", "/x", True),
        (
            "# comment\nUser-agent: *\nDisallow: /x # trailing\nSitemap: https://a/s.xml",
            "/x",
            False,
        ),
        ("User-agent: *\nDisallow: /\nbogus line", "/x", False),
        ("Disallow: /x\nUser-agent: *", "/x", True),  # rule before any group is ignored
    ],
)
def test_robots_matcher(robots: str, path: str, expected: bool) -> None:
    assert fetch._Robots.parse(robots).allows(path) is expected


def test_wildcard_robots_rule_blocks_collection() -> None:
    rec = Recorder(
        robots={"neuroscience.uchicago.edu": "User-agent: *\nDisallow: /*opportunities$\n"}
    )
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_redirect_to_disallowed_path_is_blocked(caplog: pytest.LogCaptureFixture) -> None:
    target = "https://neuroscience.uchicago.edu/secret/page"
    rec = Recorder(
        robots={"neuroscience.uchicago.edu": "User-agent: *\nDisallow: /secret\n"},
        redirects={NEURO_URL: target},
    )
    with caplog.at_level(logging.INFO, logger="atelier.collectors.public"):
        items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]
    assert target not in [str(r.url) for r in rec.requests]
    assert any("robots.txt disallows" in r.getMessage() for r in caplog.records)


def test_cross_host_redirect_checks_target_hosts_robots() -> None:
    target = "https://other.uchicago.edu/x"
    rec = Recorder(
        robots={"other.uchicago.edu": "User-agent: *\nDisallow: /\n"},
        redirects={NEURO_URL: target},
    )
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]
    assert any(str(r.url) == "https://other.uchicago.edu/robots.txt" for r in rec.requests)
    assert target not in [str(r.url) for r in rec.requests]


def test_allowed_redirect_is_followed() -> None:
    moved = "https://neuroscience.uchicago.edu/moved"
    rec = Recorder(pages={**PAGES, moved: "dept_opportunities.html"}, redirects={NEURO_URL: moved})
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert failed == [] and len(items) == 4


def test_redirect_loop_is_a_failure() -> None:
    other = "https://neuroscience.uchicago.edu/b"
    rec = Recorder(redirects={NEURO_URL: other, other: NEURO_URL})
    items, failed, _ = collect_public(rec.client(), [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_robots_txt_redirect_is_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://neuroscience.uchicago.edu/robots.txt":
            return httpx.Response(301, headers={"location": "https://www.uchicago.edu/robots.txt"})
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        return httpx.Response(200, text=(FIX / "dept_opportunities.html").read_text())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(client, [NEURO], TODAY, delay=0)
    assert items == [] and failed == [NEURO.name]


def test_card_email_must_match_the_person() -> None:
    (item,) = enrich_contacts(Recorder().client(), [lab("Gina Deptmail")], [PME_DIR], delay=0)
    assert item.contact_url == "https://pme.uchicago.edu/directory/gina-deptmail"
    assert item.contact_email is None  # admin@... is a department address


def test_same_name_with_unrelated_text_gets_page_but_no_email() -> None:
    other = replace(lab("Azra Example"), fields=("astrophysics",), recent_works=("Dark halos",))
    (item,) = enrich_contacts(Recorder().client(), [other], [CS_DIR], delay=0)
    assert item.contact_name == "Azra Example"
    assert item.contact_url == "https://computerscience.uchicago.edu/people/azra-example/"
    assert item.contact_email is None


def test_card_email_needs_corroboration_too() -> None:
    other = replace(lab("Eve Testcase"), fields=("astrophysics",), recent_works=("Dark halos",))
    (item,) = enrich_contacts(Recorder().client(), [other], [PME_DIR], delay=0)
    assert item.contact_url is not None and item.contact_email is None


def test_corroboration_by_recent_work_title_word() -> None:
    other = replace(lab("Azra Example"), fields=(), recent_works=("Robotics for the home",))
    (item,) = enrich_contacts(Recorder().client(), [other], [CS_DIR], delay=0)
    assert item.contact_email == "azra.example@example.edu"


def test_no_keywords_means_no_email() -> None:
    other = replace(lab("Azra Example"), fields=(), recent_works=())
    (item,) = enrich_contacts(Recorder().client(), [other], [CS_DIR], delay=0)
    assert item.contact_url is not None and item.contact_email is None


# ---- review fix round 2: generic words must not corroborate ------------------------------

CHEMISTRY = "Department of Chemistry, University of Chicago. Research interests: lab"


def test_generic_words_do_not_corroborate_example_from_review() -> None:
    item = replace(
        lab("Azra Example"),
        fields=("Computer Science Education",),
        recent_works=("Research University Laboratory Overview",),
    )
    keywords = public._keywords(item)
    assert not public._corroborates(keywords, CHEMISTRY)
    assert keywords == {"computer science education", "computer"}


@pytest.mark.parametrize("keyword", ["quantum", "neuron"])
def test_topical_keyword_still_corroborates(keyword: str) -> None:
    item = replace(lab("Azra Example"), fields=(keyword,), recent_works=())
    assert public._corroborates(public._keywords(item), f"Studies of the {keyword} and more")


def test_topical_title_word_corroborates() -> None:
    item = replace(lab("Azra Example"), fields=(), recent_works=("Neuroplasticity in the cortex",))
    assert public._corroborates(public._keywords(item), "He studies neuroplasticity.")


def test_only_generic_keywords_gives_name_and_url_but_no_email() -> None:
    other = replace(
        lab("Azra Example"),
        fields=("Research", "Science"),
        recent_works=("A New Approach: Overview of Methods and Applications",),
    )
    assert public._keywords(other) == set()
    (item,) = enrich_contacts(Recorder().client(), [other], [CS_DIR], delay=0)
    assert item.contact_name == "Azra Example" and item.contact_url is not None
    assert item.contact_email is None


# ---- stricter deadline regex (6b) ------------------------------------------------------------


def parse_one(body: str) -> Opportunity:
    html = f'<main><h3 class="x">Prog</h3><p>{body}</p></main>'

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(
        client, [replace(NEURO, selector_hint="h3.x")], TODAY, delay=0
    )
    assert failed == [] and len(items) == 1
    return items[0]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Deadline: February 23rd, 2027.", date(2027, 2, 23)),
        ("The deadline to apply is February 23rd, 2027.", date(2027, 2, 23)),
        ("Applications are due by January 5, 2027.", date(2027, 1, 5)),
        ("Please apply by Jan. 5, 2027 at noon.", date(2027, 1, 5)),
        ("The deadline is on March 2, 2027.", date(2027, 3, 2)),
        ("Applications close March 2, 2027.", date(2027, 3, 2)),
        ("Due: March 2, 2027", date(2027, 3, 2)),
    ],
)
def test_deadline_with_only_linking_words_is_real(body: str, expected: date) -> None:
    item = parse_one(body)
    assert item.deadline == expected and item.deadline_kind is DeadlineKind.REAL


@pytest.mark.parametrize(
    "body",
    [
        "Deadline: rolling; program runs June 15, 2027.",
        "Deadline: rolling, the program begins June 15, 2027.",
        "Applications due before the event held June 15, 2027.",
        "Deadline varies by track from June 15, 2027.",
        "This work is overdue since March 3, 2027.",
        "A residue of March 3, 2027 remains.",
        "Deadline: March 1 (extended to March 15, 2027).",
        "Deadline: see the long explanation on the department website, March 15, 2027.",
    ],
)
def test_non_deadline_dates_are_not_attached(body: str) -> None:
    item = parse_one(body)
    assert item.deadline is None and item.deadline_kind is DeadlineKind.NONE


def test_other_words_in_the_gap_give_unconfirmed() -> None:
    item = parse_one("Applications due for the fellowship March 1, 2027.")
    assert item.deadline == date(2027, 3, 1)
    assert item.deadline_kind is DeadlineKind.UNCONFIRMED
    assert item.evidence_quote == "due for the fellowship March 1, 2027"


def test_several_deadlines_keep_the_earliest() -> None:
    item = parse_one("Final deadline: February 1, 2027. Priority deadline: January 5, 2027.")
    assert item.deadline == date(2027, 1, 5) and item.deadline_kind is DeadlineKind.REAL
    assert item.evidence_quote == "deadline: January 5, 2027"


def test_same_title_on_two_listings_without_own_pages_gives_two_records() -> None:
    html = '<main><h3 class="x">Summer Research Program</h3><p>No link here.</p></main>'
    first = replace(
        NEURO, name="Physics list", url="https://physics.uchicago.edu/list", selector_hint="h3.x"
    )
    second = replace(
        NEURO, name="Neuro list", url="https://neuroscience.uchicago.edu/list", selector_hint="h3.x"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, _ = collect_public(client, [first, second], TODAY, delay=0)
    assert failed == [] and len(items) == 2
    assert len(merge_duplicates(items)) == 2


def test_past_cycle_deadline_loses_to_the_current_one() -> None:
    item = parse_one("Deadline: Jan 5, 2026 (last cycle); Deadline: Jan 5, 2027")
    assert item.deadline == date(2027, 1, 5) and item.deadline_kind is DeadlineKind.REAL


def test_all_past_deadlines_keep_the_latest() -> None:
    item = parse_one("Deadline: Jan 5, 2025 (old); Deadline: Jan 5, 2026 (last cycle)")
    assert item.deadline == date(2026, 1, 5)


@pytest.mark.parametrize(
    "chunk",
    ["due ", "deadline jan 1 ", "applications ", "apply ", " ", "due jan. ", "due 1", "is on "],
)
def test_deadline_parsing_is_linear_on_hostile_text(chunk: str) -> None:
    def make(size: int) -> Callable[[], object]:
        text = repeat_to(chunk, size)
        return lambda: (
            public.parse_deadline(text, TODAY),
            public.parse_deadline("due jan" + text, TODAY),
        )

    assert_linear(make, 200_000)


# ---- browser sources ---------------------------------------------------------------------------

BROWSER_ENTRY = (
    'name = "B"\nurl = "https://b.example.edu/"\nkind = "funding"\nautomation = "manual"\n'
)


@pytest.fixture
def code_approves(monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], None]:
    """Give a (name, url) the code-side robots_override approval for one test."""

    def approve(name: str, url: str) -> None:
        digests = public.APPROVED_OVERRIDE_DIGESTS | {public.override_digest(name, url)}
        monkeypatch.setattr(public, "APPROVED_OVERRIDE_DIGESTS", digests)

    return approve


def test_load_sources_parses_browser_options(
    tmp_path: Path, code_approves: Callable[[str, str], None]
) -> None:
    code_approves("Approved page", "https://b.example.edu/")
    (tmp_path / APPROVALS_FILE).write_text('robots_override = ["Approved page"]\n')
    path = write(
        tmp_path,
        f'[[source]]\n{BROWSER_ENTRY.replace('"B"', '"Approved page"')}fetch = "browser"\n'
        'robots_override = true\npages = ["https://b.example.edu/2"]\n'
        '[[source]]\nname = "H"\nurl = "https://h.example.edu/"\nkind = "position"\n'
        'gated = true\nautomation = "manual"\nfetch = "browser"\nlogin = "handshake"\n'
        '[[source]]\nname = "P"\nurl = "https://p.example.edu/"\nkind = "event"\n',
    )
    b, h, p = load_sources(path)
    assert (b.fetch, b.robots_override, b.login, b.pages) == (
        "browser",
        True,
        None,
        ("https://b.example.edu/2",),
    )
    assert (h.fetch, h.login, h.gated) == ("browser", "handshake", True)
    assert (p.fetch, p.robots_override, p.login) == ("http", False, None)


def test_robots_override_is_refused_outside_the_approved_sources(
    tmp_path: Path, code_approves: Callable[[str, str], None]
) -> None:
    code_approves("B", "https://b.example.edu/")
    path = write(
        tmp_path, f'[[source]]\n{BROWSER_ENTRY}fetch = "browser"\nrobots_override = true\n'
    )
    with pytest.raises(ValueError, match="robots_override is only allowed on the sources"):
        load_sources(path)  # no approvals.toml: nothing is approved
    (tmp_path / APPROVALS_FILE).write_text('robots_override = ["Another"]\n')
    with pytest.raises(ValueError, match=r"approved in approvals\.toml: Another"):
        load_sources(path)
    (tmp_path / APPROVALS_FILE).write_text('robots_override = ["B"]\n')
    [source] = load_sources(path)
    assert source.robots_override and source.override_approved


def test_robots_override_also_needs_the_code_side_approval(
    tmp_path: Path, code_approves: Callable[[str, str], None]
) -> None:
    # approvals.toml alone (the data folder) cannot switch robots.txt off: the code must list
    # the digest of the source's name and URL too, so a repointed URL is refused as well
    (tmp_path / APPROVALS_FILE).write_text('robots_override = ["B"]\n')
    path = write(
        tmp_path, f'[[source]]\n{BROWSER_ENTRY}fetch = "browser"\nrobots_override = true\n'
    )
    with pytest.raises(ValueError, match="APPROVED_OVERRIDE_DIGESTS"):
        load_sources(path)
    code_approves("B", "https://elsewhere.example.edu/")
    with pytest.raises(ValueError, match="APPROVED_OVERRIDE_DIGESTS"):
        load_sources(path)
    code_approves("B", "https://b.example.edu/")
    [source] = load_sources(path)
    assert source.robots_override and source.override_approved


def test_override_digest_binds_the_name_to_the_url() -> None:
    digest = public.override_digest("B", "https://b.example.edu/")
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert digest != public.override_digest("B", "https://c.example.edu/")
    assert digest != public.override_digest("B\nhttps://b.example.edu/", "")


def test_the_shipped_override_approvals_are_digests_only() -> None:
    # the user's approved sources, by digest only: their names never appear in the public code,
    # and no invented fixture source is approved outside the tests (conftest adds those)
    code = inspect.getsource(public)
    block = code.split("APPROVED_OVERRIDE_DIGESTS: frozenset[str] = ", 1)[1].split("\n)\n", 1)[0]
    shipped = set(re.findall(r'"([0-9a-f]{64})"', block))
    assert len(shipped) == 5 and shipped <= public.APPROVED_OVERRIDE_DIGESTS
    fixture = load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    assert not shipped & {public.override_digest(s.name, s.url) for s in fixture}


def test_load_approvals(tmp_path: Path) -> None:
    path = tmp_path / APPROVALS_FILE
    assert load_approvals(path) == frozenset()  # absent: nothing approved
    path.write_text("# nothing yet\n")
    assert load_approvals(path) == frozenset()
    path.write_text('robots_override = ["A", "B"]\n')
    assert load_approvals(path) == {"A", "B"}


@pytest.mark.parametrize(
    "body", ["robots_override = [", 'robots_override = "A"', 'robots_override = ["A", ""]']
)
def test_bad_approvals_are_rejected(tmp_path: Path, body: str) -> None:
    path = tmp_path / APPROVALS_FILE
    path.write_text(body)
    with pytest.raises(ValueError, match="approvals.toml"):
        load_approvals(path)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ('fetch = "selenium"', "fetch must be one of"),
        ('fetch = "browser"\nautomation = "auto"', "keeps automation"),
        ("robots_override = true", "robots_override"),
        ('fetch = "browser"\nrobots_override = "yes"', "robots_override"),
        ('login = "handshake"', "login must be one of"),
        ('fetch = "browser"\nlogin = "myspace"', "login must be one of"),
        ('fetch = "browser"\ngated = true', "needs login"),
        ('pages = ["https://b.example.edu/2"]', "pages"),
    ],
)
def test_bad_browser_options_are_rejected(tmp_path: Path, extra: str, message: str) -> None:
    entry = BROWSER_ENTRY
    if "automation" in extra:
        entry = entry.replace('automation = "manual"\n', "")
    path = write(tmp_path, f"[[source]]\n{entry}{extra}\n")
    with pytest.raises(ValueError, match=message):
        load_sources(path)


def test_collect_public_reads_browser_pages_and_never_fetches_them() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    parsed = replace(NEURO, name="Rendered", automation="manual", fetch="browser")
    hintless = replace(parsed, name="Hintless", url="https://h.example.edu/", selector_hint=None)
    unread = replace(parsed, name="Unread", url="https://u.example.edu/")
    pages = BrowserPages(
        [
            BrowserResult(
                parsed.name,
                "ok",
                "read",
                {parsed.url: (FIX / "dept_opportunities.html").read_text()},
            ),
            BrowserResult(hintless.name, "ok", "read", {hintless.url: "<p>x</p>"}),
            BrowserResult(unread.name, "failed", "bot check did not clear"),
        ]
    )
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    items, failed, skipped = collect_public(
        client, [parsed, hintless, unread], TODAY, delay=0, browser=pages
    )
    assert items and all(i.sources == ("Rendered",) for i in items)
    assert failed == []
    assert skipped == [("Hintless", "needs_ai"), ("Unread", "manual")]
    assert requested == []


def test_items_from_a_wayback_snapshot_are_dated_by_it_and_unconfirmed() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    taken = date(2026, 10, 30)
    source = replace(
        NEURO, name="Archived", automation="manual", fetch="browser", selector_hint="h3"
    )
    html = "<main><h3>Prog</h3><p>Deadline: November 15, 2026</p></main>"
    live = replace(source, name="Live", url="https://live.example.edu/")
    pages = BrowserPages(
        [
            BrowserResult(source.name, "ok", "read", {source.url: html}, {source.url: taken}),
            BrowserResult(live.name, "ok", "read", {live.url: html}),
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(404)))
    items, failed, _ = collect_public(client, [source, live], TODAY, delay=0, browser=pages)
    archived, current = items
    assert failed == []
    # Parsed as of the snapshot: the November date was still ahead then.
    assert archived.deadline == date(2026, 11, 15)
    assert archived.deadline_kind is DeadlineKind.UNCONFIRMED
    assert archived.source_snapshot == taken
    assert (archived.first_seen, archived.last_checked) == (TODAY, TODAY)
    assert current.source_snapshot is None and current.deadline_kind is DeadlineKind.REAL


@pytest.mark.parametrize("adapter", ["handshake_jobs", "ccrf_search"])
def test_listing_adapters_are_allowed_on_browser_opportunity_sources(
    tmp_path: Path, adapter: str
) -> None:
    path = write(tmp_path, f'[[source]]\n{BROWSER_ENTRY}fetch = "browser"\nadapter = "{adapter}"\n')
    (source,) = load_sources(path)
    assert source.adapter == adapter


@pytest.mark.parametrize(
    "entry",
    [
        'name = "A"\nurl = "https://a/"\nkind = "position"\nadapter = "ccrf_search"',  # http
        'name = "A"\nurl = "https://a/"\nkind = "lab"\nadapter = "handshake_jobs"',
        f'{BROWSER_ENTRY}fetch = "browser"\nadapter = "cqe_json"',
        f'{BROWSER_ENTRY}fetch = "browser"\nadapter = "ccrf_search"\nselector_hint = "h3"',
    ],
)
def test_listing_adapters_are_refused_elsewhere(tmp_path: Path, entry: str) -> None:
    with pytest.raises(ValueError, match="adapter must be one of"):
        load_sources(write(tmp_path, f"[[source]]\n{entry}\n"))


def test_collect_public_parses_listing_pages_with_their_adapter() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    saved = FIX / "saved"
    ccrf = replace(
        NEURO,
        name="CCRF",
        url="https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search",
        kind=OppType.POSITION,
        automation="manual",
        fetch="browser",
        selector_hint=None,
        adapter="ccrf_search",
    )
    empty = replace(ccrf, name="Empty form", url="https://ccrf.uchicago.edu/empty")
    archived = replace(ccrf, name="Archived", url="https://ccrf.uchicago.edu/archived")
    results = (saved / "ccrf_results.html").read_text()
    pages = BrowserPages(
        [
            BrowserResult(ccrf.name, "ok", "saved", {f"{ccrf.url}?page=0": results}),
            BrowserResult(
                empty.name, "ok", "saved", {empty.url: (saved / "ccrf_form_only.html").read_text()}
            ),
            BrowserResult(
                archived.name,
                "ok",
                "wayback",
                {archived.url: results},
                {archived.url: date(2026, 12, 1)},
            ),
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(404)))
    items, failed, skipped = collect_public(
        client, [ccrf, empty, archived], TODAY, delay=0, browser=pages
    )
    assert failed == []
    assert skipped == [("Empty form", "needs_ai")]  # no rows: the AI step reads it instead
    live = [i for i in items if i.sources == ("CCRF",)]
    assert [i.type for i in live] == [OppType.POSITION, OppType.LAB, OppType.FUNDING]
    old = [i for i in items if i.sources == ("Archived",)]
    assert len(old) == 3 and all(i.source_snapshot == date(2026, 12, 1) for i in old)


def test_saved_copies_under_their_own_urls_are_each_parsed() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    source = replace(NEURO, name="Saved", automation="manual", fetch="browser", selector_hint="h3")
    broken = replace(source, name="Broken", url="https://broken.example.edu/")
    good = "<main><h3>Prog</h3><p>Deadline: January 5, 2027</p></main>"
    pages = BrowserPages(
        [
            BrowserResult(
                source.name,
                "ok",
                "from your saved copies",
                {f"{source.url}?page=1": good, f"{source.url}?page=2": "<p>nothing</p>"},
            ),
            BrowserResult(broken.name, "ok", "saved", {f"{broken.url}?q": "<p>nothing</p>"}),
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(404)))
    items, failed, _ = collect_public(client, [source, broken], TODAY, delay=0, browser=pages)
    (item,) = items
    assert item.title == "Prog" and item.deadline == date(2027, 1, 5)
    assert failed == ["Broken"]


def test_listing_items_from_saved_copies_are_dated_and_marked_saved() -> None:
    from atelier.collectors.browser import BrowserPages, BrowserResult

    ccrf = replace(
        NEURO,
        name="CCRF",
        url="https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search",
        kind=OppType.POSITION,
        automation="manual",
        fetch="browser",
        selector_hint=None,
        adapter="ccrf_search",
    )
    saved_url = f"{ccrf.url}?page=1"
    html = (FIX / "saved" / "ccrf_results.html").read_text()
    pages = BrowserPages(
        [
            BrowserResult(
                ccrf.name,
                "ok",
                "from your saved copy, 2026-12-16",
                {saved_url: html},
                {saved_url: date(2026, 12, 16)},
                frozenset({saved_url}),
            )
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(404)))
    items, _, _ = collect_public(client, [ccrf], TODAY, delay=0, browser=pages)
    assert len(items) == 3
    assert all(i.source_snapshot == date(2026, 12, 16) and i.saved_copy for i in items)
    funding = next(i for i in items if i.type is OppType.FUNDING)
    assert funding.deadline_kind is DeadlineKind.UNCONFIRMED


@pytest.mark.parametrize(
    "url",
    [
        "https://:secret@lab.example.edu/people",  # empty user name, password set
        "https://user@lab.example.edu/people",
        "https://user:secret@lab.example.edu/people",
    ],
)
def test_load_sources_rejects_credentials_in_a_source_url(tmp_path: Path, url: str) -> None:
    path = write(
        tmp_path,
        f"""
[[source]]
name = "Lab directory"
url = "{url}"
kind = "lab"
""",
    )
    with pytest.raises(ValueError, match="must not carry a user name or password"):
        load_sources(path)


def test_load_sources_rejects_credentials_in_a_page_url(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
[[source]]
name = "Lab directory"
url = "https://lab.example.edu/people"
kind = "lab"
pages = ["https://:secret@lab.example.edu/more"]
""",
    )
    with pytest.raises(ValueError, match="must not carry a user name or password"):
        load_sources(path)


# ---- manual_roster directories ---------------------------------------------------------------

ROSTER_ENTRY = (
    'name = "Blocked"\nurl = "https://dsi.example.edu/people/"\nkind = "lab"\n'
    'automation = "manual"\nadapter = "manual_roster"\n'
)


def test_load_sources_resolves_a_manual_roster_next_to_the_file(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(f'[[source]]\n{ROSTER_ENTRY}roster = "rosters/people.toml"\n')
    (source,) = load_sources(path)
    assert source.roster == (tmp_path / "rosters" / "people.toml").resolve()


@pytest.mark.parametrize(
    "extra",
    ['roster = "../outside.toml"', 'roster = "/etc/passwd"', 'roster = ""', "roster = 3", ""],
)
def test_load_sources_rejects_a_bad_roster(tmp_path: Path, extra: str) -> None:
    path = tmp_path / "sources.toml"
    path.write_text(f"[[source]]\n{ROSTER_ENTRY}{extra}\n")
    with pytest.raises(ValueError, match="roster"):
        load_sources(path)


def test_load_sources_roster_needs_the_adapter(tmp_path: Path) -> None:
    path = tmp_path / "sources.toml"
    path.write_text('[[source]]\nname = "A"\nurl = "https://a/"\nkind = "lab"\nroster = "r.toml"\n')
    with pytest.raises(ValueError, match="roster"):
        load_sources(path)


def test_fixture_manual_roster_is_a_public_capture() -> None:
    import tomllib

    from atelier.netguard import public_url

    roster = {
        s.name: s for s in load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    }["Example Data Institute"]
    assert roster.adapter == "manual_roster" and roster.roster is not None
    assert roster.roster.is_file()
    data = tomllib.loads(roster.roster.read_text())
    assert data["captured"].isoformat() == "2026-10-07" and len(data["person"]) == 3
    assert all(public_url(p["profile_url"], https_only=True) for p in data["person"])
    assert all(p["name"] and p["title"] and p["department"] for p in data["person"])


# ---- links on the heading (`links = "heading"`) and heading names -------------------

CARDS = """
<a class="card" href="/programs/mapmaking"><h2>Mapmaking Residency</h2><p>For anyone.</p></a>
<p><a class="name" href="https://lanternworks.example/insight">Lanternworks Insight Day</a>
   hosted with <a href="/about">our office</a></p>
<div class="bar"><button>Tidepool Grant</button></div>
<div>See the <a href="/committee">committee</a>. Deadline: February 1, 2027</div>
<h2><a href="mailto:hello@example.org">Kite Prize</a></h2>
<h2><a href="https://user:pw@lanternworks.example/x">Glass Prize</a></h2>
"""


def one_page(html: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=html)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_heading_links_come_from_in_on_or_around_the_heading_only() -> None:
    src = replace(NEURO, selector_hint="h2, a.name, div.bar", links="heading")
    items, failed, _ = collect_public(one_page(CARDS), [src], TODAY, delay=0)
    assert failed == []
    assert {i.title: i.source_urls[0] for i in items} == {
        "Mapmaking Residency": "https://neuroscience.uchicago.edu/programs/mapmaking",
        "Lanternworks Insight Day": "https://lanternworks.example/insight",
        "Tidepool Grant": NEURO_URL,  # a link in the text is about something else
        "Kite Prize": NEURO_URL,
        "Glass Prize": NEURO_URL,
    }
    card = items[0]
    assert card.id == make_id(card.title, key_url=card.source_urls[0])
    assert next(i for i in items if i.title == "Tidepool Grant").deadline == date(2027, 2, 1)


def test_by_default_a_link_in_the_text_is_the_items_page() -> None:
    src = replace(NEURO, selector_hint="div.bar")
    items, _, _ = collect_public(one_page(CARDS), [src], TODAY, delay=0)
    assert items[0].source_urls == ("https://neuroscience.uchicago.edu/committee",)


def test_a_colon_or_bar_that_ends_a_heading_is_not_part_of_the_name() -> None:
    html = "<p><strong>Tidepool Grant:</strong> small sums</p><p><strong>Kite Prize | </strong></p>"
    html += "<p><strong>:</strong> nothing named</p>"
    src = replace(NEURO, selector_hint="p > strong")
    items, _, _ = collect_public(one_page(html), [src], TODAY, delay=0)
    assert [i.title for i in items] == ["Tidepool Grant", "Kite Prize"]


def test_load_sources_reads_links(tmp_path: Path) -> None:
    entry = '[[source]]\nname = "A"\nurl = "https://a/"\nkind = "event"\nselector_hint = "h2"\n'
    assert load_sources(write(tmp_path, entry))[0].links == "site"
    assert load_sources(write(tmp_path, entry + 'links = "heading"\n'))[0].links == "heading"


@pytest.mark.parametrize(
    "extra",
    [
        'kind = "event"\nselector_hint = "h2"\nlinks = "any"',
        'kind = "event"\nlinks = "heading"',
        'kind = "event"\nselector_hint = "table"\nlayout = "table"\nlinks = "heading"',
        'kind = "lab"\nselector_hint = "a :: b"\nlinks = "heading"',
    ],
)
def test_load_sources_rejects_links_where_no_heading_is_read(tmp_path: Path, extra: str) -> None:
    path = write(tmp_path, f'[[source]]\nname = "A"\nurl = "https://a/"\n{extra}\n')
    with pytest.raises(ValueError, match="links"):
        load_sources(path)


def test_a_note_after_a_bar_leaves_the_name_and_gives_the_date() -> None:
    html = (
        "<h3>Kite Design Contest | May 16, 2027 - Register by February 28, 2027</h3><p>Fly.</p>"
        "<h3>Lantern Hackathon | Spring Quarter</h3><p>Applications are due January 9, 2027.</p>"
        "<h3>Cardiff | Caerdydd</h3><h3>| January 3, 2027</h3>"
    )
    src = replace(NEURO, kind=OppType.EVENT, selector_hint="h3")
    items, _, _ = collect_public(one_page(html), [src], TODAY, delay=0)
    assert [(i.title, i.description, i.deadline) for i in items] == [
        (
            "Kite Design Contest",
            "May 16, 2027 - Register by February 28, 2027",
            date(2027, 2, 28),
        ),
        ("Lantern Hackathon", "Spring Quarter", date(2027, 1, 9)),
        ("Cardiff | Caerdydd", None, None),
        ("| January 3, 2027", None, None),
    ]
    assert items[0].evidence_quote == "Register by February 28, 2027"
    assert items[0].deadline_kind is DeadlineKind.REAL


def test_a_form_on_the_heading_is_where_to_apply_not_the_programs_page() -> None:
    html = (
        '<p><a href="https://uchicago.joinhandshake.com/jobs/7/share_preview">Kite Contest</a></p>'
        '<p><a href="https://lanternworks.wufoo.com/forms/z1/">Lantern Case Day</a></p>'
        '<p><a href="https://notjoinhandshake.com/kites">Glass Contest</a></p>'
    )
    src = replace(NEURO, selector_hint="p > a", links="heading")
    items, _, _ = collect_public(one_page(html), [src], TODAY, delay=0)
    kite, lantern, glass = items
    assert kite.source_urls == (NEURO_URL,) and lantern.source_urls == (NEURO_URL,)
    assert kite.apply_url == "https://uchicago.joinhandshake.com/jobs/7/share_preview"
    assert lantern.apply_url == "https://lanternworks.wufoo.com/forms/z1/"
    assert kite.apply_source == "page" and kite.id != lantern.id
    assert glass.source_urls == ("https://notjoinhandshake.com/kites",) and glass.apply_url is None
