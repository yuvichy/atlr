"""Deterministic parsers of saved listing pages (Handshake job search, CCRF database)."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.listings import (
    LISTING_ADAPTERS,
    attach_listed_people,
    ccrf_search,
    handshake_jobs,
)
from atelier.collectors.public import Source
from atelier.models import DeadlineKind, Opportunity, OppType, make_opportunity

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "saved"
TODAY = date(2026, 12, 17)
HANDSHAKE = Source(
    name="Handshake (UChicago)",
    url="https://uchicago.joinhandshake.com/stu/postings",
    kind=OppType.POSITION,
    gated=True,
    selector_hint=None,
    automation="manual",
    fetch="browser",
    login="handshake",
    adapter="handshake_jobs",
    fields=("physics",),
)
CCRF = Source(
    name="CCRF research opportunity database",
    url="https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search",
    kind=OppType.POSITION,
    gated=False,
    selector_hint=None,
    automation="manual",
    fetch="browser",
    adapter="ccrf_search",
)
PAGE1 = "https://uchicago.joinhandshake.com/job-search/90000001?page=1&per_page=25"
PAGE2 = "https://uchicago.joinhandshake.com/job-search/90000012?page=2&per_page=25"
RESULTS = f"{CCRF.url}?type[]=mentor&page=0"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_adapters_are_registered_by_name() -> None:
    assert LISTING_ADAPTERS == {"handshake_jobs": handshake_jobs, "ccrf_search": ccrf_search}


def test_handshake_job_search_gives_titles_employers_links_pay_and_the_open_deadline() -> None:
    items = handshake_jobs({PAGE1: fixture("handshake_job_search.html")}, HANDSHAKE, TODAY)
    by_url = {i.source_urls[0]: i for i in items}
    assert list(by_url) == [
        "https://uchicago.joinhandshake.com/jobs/90000001",
        "https://uchicago.joinhandshake.com/jobs/90000012",
        "https://uchicago.joinhandshake.com/jobs/90000002",
    ]
    analyst = by_url["https://uchicago.joinhandshake.com/jobs/90000001"]
    assert analyst.title == "Copperline | Example Analyst Intern (Example Career Office)"
    assert (analyst.deadline, analyst.deadline_kind) == (date(2027, 1, 25), DeadlineKind.REAL)
    assert analyst.evidence_quote == "Apply by January 25, 2027"
    assert analyst.type is OppType.POSITION and analyst.needs_login and analyst.paid is True
    assert analyst.sources == (HANDSHAKE.name,) and analyst.fields == ("physics",)
    lab = by_url["https://uchicago.joinhandshake.com/jobs/90000012"]
    assert lab.title == "Example Beamline Research Internship (Example National Laboratory)"
    assert lab.deadline is None and lab.deadline_kind is DeadlineKind.NONE
    # No logo: the employer comes from the card's first line; "Unpaid" means not paid.
    contest = by_url["https://uchicago.joinhandshake.com/jobs/90000002"]
    assert contest.title == "Example Puzzle Hunt (Example College)"
    assert contest.paid is False


def test_handshake_postings_are_deduplicated_across_pages_by_id() -> None:
    pages = {
        PAGE1: fixture("handshake_job_search.html"),
        PAGE2: fixture("handshake_job_search_page2.html"),
    }
    items = handshake_jobs(pages, HANDSHAKE, TODAY)
    ids = [i.source_urls[0].rsplit("/", 1)[1] for i in items]
    assert ids == ["90000001", "90000012", "90000002", "90000006"]
    lab = items[1]
    assert lab.deadline == date(2027, 2, 17)  # from page 2's open posting


def test_handshake_open_posting_alone_is_an_item() -> None:
    html = (
        '<div data-hook="right-content"><a href="/e/9" aria-label="">x</a>'
        '<a href="https://uchicago.joinhandshake.com/jobs/42"><h1>Lab Assistant</h1></a>'
        "<div>Posted today</div></div>"
    )
    (item,) = handshake_jobs({"https://uchicago.joinhandshake.com/jobs/42": html}, HANDSHAKE, TODAY)
    assert item.title == "Lab Assistant" and item.paid is None and item.deadline is None


def test_handshake_page_without_postings_gives_nothing() -> None:
    odd = (
        '<div data-hook="job-result-card | x"><div role="region"></div></div>'  # no id
        '<div data-hook="job-result-card | 7"></div>'  # no region
        '<div data-hook="job-result-card | 8"><div role="region" aria-labelledby="t"></div></div>'
        '<div data-hook="job-result-card | 9"><div role="region"></div></div>'  # no label
        '<div data-hook="right-content"><a href="/somewhere"><h1>Not a job</h1></a></div>'
        '<div data-hook="right-content"></div>'
    )
    assert handshake_jobs({PAGE1: odd, PAGE2: "<p>Sign in</p>"}, HANDSHAKE, TODAY) == []


def test_ccrf_results_give_opportunities_funding_and_mentors() -> None:
    items = ccrf_search({RESULTS: fixture("ccrf_results.html")}, CCRF, TODAY)
    assert [(i.type, i.title) for i in items] == [
        (OppType.POSITION, "Field Assistants for an Example River Study"),
        (OppType.LAB, "Odalys V. Brenning"),
        (OppType.FUNDING, "Ashgrove Summer Research Fellowship"),
    ]
    mentor = items[1]
    assert mentor.source_urls == ("https://ccrf.uchicago.edu/content/odalys-brenning",)
    assert mentor.contact_name == "Odalys V. Brenning"
    assert mentor.contact_url == mentor.source_urls[0]
    funding = items[2]
    assert (funding.deadline, funding.deadline_kind) == (date(2027, 2, 16), DeadlineKind.REAL)
    assert items[0].contact_name is None and items[0].deadline is None


def test_ccrf_entries_are_deduplicated_across_result_pages() -> None:
    html = fixture("ccrf_results.html")
    pages = {RESULTS: html, f"{CCRF.url}?page=1": html}
    assert len(ccrf_search(pages, replace(CCRF, general=True), TODAY)) == 3


def test_ccrf_search_form_alone_gives_no_items() -> None:
    assert ccrf_search({CCRF.url: fixture("ccrf_form_only.html")}, CCRF, TODAY) == []
    row = '<div class="view-id-research_opportunity_search"><div class="view-content">'
    no_node = row + '<div class="views-row"><h2><a href="/x">X</a></h2></div></div></div>'
    assert ccrf_search({CCRF.url: no_node}, CCRF, TODAY) == []


def test_ccrf_rows_with_non_web_links_are_dropped() -> None:
    row = (
        '<div class="view-id-research_opportunity_search"><div class="view-content">'
        '<div class="views-row"><div class="node node-mentor"><h2>'
        '<a href="javascript:alert(1)">Trap</a></h2></div></div>'
        '<div class="views-row"><div class="node node-mentor"><h2>'
        '<a href="mailto:someone@uchicago.edu">Mail</a></h2></div></div></div></div>'
    )
    assert ccrf_search({CCRF.url: row}, CCRF, TODAY) == []


def person(name: str, url: str, *, directory: bool, source: str) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=(url,),
        contact_name=name,
        contact_url=url,
        sources=(source,),
    )
    return replace(item, in_directory=directory)


def test_listed_mentors_join_the_one_directory_person_of_that_name() -> None:
    listed_pi = person(
        "R. Tamsin Oyelle",
        "https://bsd.uchicago.edu/oyelle",
        directory=True,
        source="BSD",
    )
    mentor = person(
        "R. Tamsin Oyelle (Tam)",
        "https://ccrf.uchicago.edu/content/tamsin-oyelle",
        directory=False,
        source=CCRF.name,
    )
    stranger = person(
        "New Mentor", "https://ccrf.uchicago.edu/new", directory=False, source=CCRF.name
    )
    ai_person = person("R. Tamsin Oyelle", "https://x.uchicago.edu/", directory=False, source="AI")
    twin_a = person("Jerry Lee", "https://a.uchicago.edu/sam", directory=True, source="A")
    twin_b = person("Jerry Lee", "https://b.uchicago.edu/sam", directory=True, source="B")
    sam = person("Jerry Lee", "https://ccrf.uchicago.edu/sam", directory=False, source=CCRF.name)
    nameless = person("Dr.", "https://bsd.uchicago.edu/dr", directory=True, source="BSD")
    job = make_opportunity(type=OppType.POSITION, title="R. Tamsin Oyelle", today=TODAY)
    items = [listed_pi, mentor, stranger, ai_person, twin_a, twin_b, sam, nameless, job]
    out = attach_listed_people(items, {CCRF.name})
    merged = out[0]
    assert merged.id == listed_pi.id and merged.contact_url == listed_pi.contact_url
    assert merged.source_urls == (listed_pi.source_urls[0], mentor.source_urls[0])
    assert merged.sources == ("BSD", CCRF.name)
    # The new mentor, the AI's person, and a mentor whose name two directory people share stay.
    assert out[1:] == [stranger, ai_person, twin_a, twin_b, sam, nameless, job]


CNS_ROSTER = "https://cns.uchicago.edu/program/faculty"


def roster_person(title: str, url: str = CNS_ROSTER, **kw: object) -> Opportunity:
    """A person the AI read off a roster page: no contact page, only the roster URL."""
    item = make_opportunity(
        type=OppType.LAB, title=title, today=TODAY, source_urls=(url,), sources=("CNS",)
    )
    return replace(item, origin="ai", **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "title",
    [
        "Rhun Wogrir Quyskaisk (Neurobiology)",
        "Quyskaisk Lab – Signaling in the Example Organ (Rhun Wogrir Quyskaisk)",
        "Quyskaisk Lab - Rhun Wogrir Quyskaisk (Neurobiology)",
        "Quyskaisk Lab (Rhun Wogrir Quyskaisk)",
        "Rhun Wogrir Quyskaisk Lab",
        "Rhun Wogrir Quyskaisk Research Group (Neurology)",
    ],
)
def test_ai_roster_people_join_the_one_directory_person_of_that_name(title: str) -> None:
    quyskaisk = person(
        "Rhun Wogrir Quyskaisk",
        "https://profiles.uchicago.edu/9000004",
        directory=True,
        source="BSD",
    )
    out = attach_listed_people([quyskaisk, roster_person(title)], set())
    assert len(out) == 1
    assert out[0].id == quyskaisk.id and out[0].contact_url == quyskaisk.contact_url
    assert out[0].source_urls == (quyskaisk.source_urls[0], CNS_ROSTER)
    assert out[0].sources == ("BSD", "CNS")
    # stars and notes saved on the duplicate follow the person (never via former_ids, which
    # would carry a dismissal of the duplicate onto the person)
    assert out[0].merged_ids == (roster_person(title).id,)
    assert out[0].former_ids == ()


def test_a_folded_roster_person_hands_over_its_own_older_ids() -> None:
    quyskaisk = person(
        "Rhun Wogrir Quyskaisk",
        "https://profiles.uchicago.edu/9000004",
        directory=True,
        source="BSD",
    )
    quyskaisk = replace(quyskaisk, merged_ids=("earlier",))
    dup = roster_person("Rhun Wogrir Quyskaisk (Neurobiology)", former_ids=("f1",))
    dup = replace(dup, merged_ids=("m1", quyskaisk.id))
    [out] = attach_listed_people([quyskaisk, dup], set())
    assert out.merged_ids == ("earlier", dup.id, "f1", "m1")


def test_ai_roster_people_stay_unless_one_directory_person_matches() -> None:
    directory_pi = person(
        "Lowri Lusk", "https://profiles.uchicago.edu/90142", directory=True, source="BSD"
    )
    twin_a = person("Jerry Lee", "https://a.uchicago.edu/sam", directory=True, source="A")
    twin_b = person("Jerry Lee", "https://b.uchicago.edu/sam", directory=True, source="B")
    kept = [
        roster_person("Jerry Lee (Dept A)"),  # two directory people share the name
        roster_person("Lusk Lab – Ilse Tsai (Dept A)"),  # surname alone never matches
        roster_person("Lusk Lab"),
        # a title naming two directory people is not read as either
        roster_person("Lowri Lusk Lab – Jerry Lee (Dept A)"),
        roster_person(
            "Lowri Lusk", contact_url="https://lowrilab.uchicago.edu/"
        ),  # has its own page
        replace(roster_person("Lowri Lusk (Dept A)"), origin="parser"),  # not AI-read
    ]
    out = attach_listed_people([directory_pi, twin_a, twin_b, *kept], set())
    assert out == [directory_pi, twin_a, twin_b, *kept]
