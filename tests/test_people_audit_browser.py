"""The People audit's UI fixes (P6), in headless Chromium against a small synthetic world.

The world is built for the audit's failure shapes: fit ties that the undergrad signal used to
break before activity, a rated person with no profile, an unrated core person, one person read
twice (a directory record and its OpenAlex copy sharing a lab link), co-directors who share a lab
name but not a link, and two different people with one common name. Every name is a placeholder.
"""

import json
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from me_api_mock import MeApi
from site_demo import lab_profile, person, program
from test_me_ui_browser import open_me
from v6_helpers import V2_KEY, Loaded, launch, open_url, patch_items, press, ready, write

from atelier.fit import config_json, load_fit
from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]

ROWS = """() => Array.from(document.querySelectorAll('.panel:not([hidden]) tbody tr[data-nav]'))
  .map(t => ({key: t.dataset.key, lab: t.dataset.lab || '', cls: t.className,
              name: (t.querySelector('td.name') || {textContent: ''}).textContent.trim(),
              fit: (t.querySelector('td.relevance') || {textContent: ''}).textContent.trim(),
              work: (t.querySelector('td.research') || {textContent: ''}).textContent.trim(),
              text: t.textContent.replace(/\\s+/g, ' ').trim()}))"""

# ---- the world ---------------------------------------------------------------------------------

UG_OPEN = "Ugo Openfield"  # fit 4, welcomes undergrads, low tiebreak
TOP_WORK = "Tara Topwork"  # fit 4, high tiebreak
MID_WORK = "Milo Midwork"  # fit 4, middle tiebreak
UNPROFILED = "Una Noprofile"  # fit 4 from evidence, no profile
RULE_CORE = "Rhea Rulecore"  # unrated, rule tier core
THREE = "Theo Threefit"  # fit 3
LOW = "Lou Lowfit"  # fit 2

VALE = "Hesketh Vane"  # directory copy
VALE_OA = "Hesketh Q. Vane"  # OpenAlex copy, same lab link
TWO_UNITS = "Corisande Fell"  # two directory records, different units, one lab link, one address
KESTRIN = "Kestrin Mo"  # three records, one lab link
NICK = "Kris Holbeck"  # directory
NICK_OA = "Kristopher Holbeck"  # OpenAlex, unverified, starred
NAMED_PI = "Avery Quill"  # a one-PI named lab
CODIR_A = "Brynmor Ashby"  # co-director, own page as lab link
CODIR_B = "Bo Tavener"  # co-director, the lab's page
COMMON_A = "Lee Park"  # two different people with one name: different lab links, and a
COMMON_B = "Lee Park"  # bare OpenAlex copy that could be either of them
NAMESAKE = "Jo Rivers"  # two different people, two units, no lab links, two addresses
INBOX = "Ruadh Holt"  # two different people, no lab links, one shared office inbox
STRAY = "Vera Stray"  # an unverified copy and a directory record that share nothing
POSTDOC = "Pat Postdoc"  # a trainee who lists the shared lab as their lab

DEPARTED = "Dex Departed"  # moved, with a note
UNSOURCED = "Una Unsourced"  # moved, a note with no link
SOURCED = "Sid Sourced"  # moved, the source in extras.departure_source
UMA = "Uma Twofold"  # an unverified OpenAlex record and a directory record, different lab links
ROUTE_IN = "Campus summer lab"  # uchicago.edu, dated, open
ROUTE_FIELD = "Machine learning REU"  # dated, open, matches the field
ROUTE_UNDATED = "Undated REU"  # no date
ROUTE_PAST = "Closed fellowship"  # passed
ROUTE_OFF = "Pottery residency"  # dated, open, unrelated
PARTNER = "Nia Partnerson"  # TTIC faculty: partner, listed with core
INCOMING = "Ivo Incomer"  # starts next year: incoming, listed with core
TRAINEE = "Tess Trainee"  # a postdoc: trainee, in the not-current group
NAMED_LAB = "Example Systems Lab (ESL)"
SHARED_LINE = "Topic F, stated by the lab"
SHARED_LAB = "Sedge Lab"
SHARED_OWN = "Topic F, as the lab's own site puts it."  # on the lab's own site


def _p(name: str, summary: str, **kw: Any) -> Any:
    return lab_profile(name, summary, ("machine learning",), **kw)


def world() -> list[Opportunity]:
    cs = ("Computer Science",)
    out = [
        person(
            UG_OPEN,
            "cs",
            0.5,
            departments=cs,
            profile=_p(
                UG_OPEN,
                "Battery electrolytes.",
                undergrad_policy="welcomes",
                undergrad_quote="We welcome undergraduates.",
                undergrad_quote_url="https://ugo.example.edu",
            ),
        ),
        person(TOP_WORK, "cs", 0.5, departments=cs, profile=_p(TOP_WORK, "Interpretability.")),
        person(MID_WORK, "cs", 0.5, departments=cs, profile=_p(MID_WORK, "Learning theory.")),
        person(UNPROFILED, "stat", 0.5, departments=("Statistics",)),
        person(RULE_CORE, "cs", 0.5, departments=cs, profile=_p(RULE_CORE, "Robot learning.")),
        person(THREE, "cs", 0.5, departments=cs, profile=_p(THREE, "Data systems.")),
        person(LOW, "bio", 0.5, departments=("Biology",), profile=_p(LOW, "Cells.")),
        person(VALE, "cs", 0.5, departments=cs, profile=_p(VALE, "Topic A.")),
        person(VALE_OA, "x", 0.5, departments=(), in_directory=False),
        person(
            TWO_UNITS,
            "cam",
            0.5,
            departments=("Dept A",),
            profile=_p(TWO_UNITS, "Topic B."),
        ),
        person(TWO_UNITS, "dsi", 0.5, departments=("Dept B", "Dept C")),
        person(KESTRIN, "dsi", 0.5, departments=("Statistics",), profile=_p(KESTRIN, "Topic C.")),
        person(KESTRIN, "cam", 0.5, departments=("Applied Math",)),
        person(KESTRIN, "x", 0.5, departments=(), in_directory=False),
        person(NICK, "cs", 0.5, departments=cs, profile=_p(NICK, "Topic D.")),
        person(NICK_OA, "x", 0.5, departments=(), in_directory=False),
        person(NAMED_PI, "cs", 0.5, departments=cs, profile=_p(NAMED_PI, "Topic E.")),
        person(CODIR_A, "cs", 0.5, departments=cs, profile=_p(CODIR_A, "Topic F.")),
        person(CODIR_B, "cs", 0.5, departments=cs, profile=_p(CODIR_B, "Topic G.")),
        person(PARTNER, "ttic", 0.5, departments=("TTIC",), profile=_p(PARTNER, "Reward hacking.")),
        person(INCOMING, "cs", 0.5, departments=cs, profile=_p(INCOMING, "Robot hands.")),
        person(TRAINEE, "kicp", 0.5, departments=("KICP",), profile=_p(TRAINEE, "Dark energy.")),
        person(
            COMMON_A, "physics", 0.5, departments=("Physics",), profile=_p(COMMON_A, "Dark matter.")
        ),
        person(
            COMMON_B,
            "econ",
            0.5,
            departments=("Economics",),
            profile=_p(COMMON_B, "Labor markets."),
        ),
    ]
    out.append(person(UMA, "x", 0.5, departments=(), in_directory=False))
    out.append(person(COMMON_A, "x", 0.5, departments=(), in_directory=False))
    for unit, line in (("physics", "Neutrinos."), ("econ", "Trade.")):
        out.append(
            person(NAMESAKE, unit, 0.5, departments=(unit.title(),), profile=_p(NAMESAKE, line))
        )
    for unit, line in (("physics", "Lasers."), ("chem", "Polymers.")):
        out.append(person(INBOX, unit, 0.5, departments=(unit.title(),), profile=_p(INBOX, line)))
    out.append(person(STRAY, "x", 0.5, departments=(), in_directory=False))
    out.append(
        person(STRAY, "math", 0.5, departments=("Mathematics",), profile=_p(STRAY, "Knots."))
    )
    out.append(
        person(POSTDOC, "cs", 0.5, departments=("Computer Science",), profile=_p(POSTDOC, "GANs."))
    )
    for who in (UNSOURCED, SOURCED):
        out.append(person(who, "chem", 0.5, departments=("Chemistry",), profile=_p(who, "Ions.")))
    out.append(person(UMA, "math", 0.5, departments=("Mathematics",), profile=_p(UMA, "Graphs.")))
    out.append(
        person(
            DEPARTED, "chem", 0.5, departments=("Chemistry",), profile=_p(DEPARTED, "Catalysis.")
        )
    )
    for title, day in (
        (ROUTE_IN, date(2027, 1, 29)),
        (ROUTE_FIELD, date(2027, 2, 5)),
        (ROUTE_UNDATED, None),
        (ROUTE_PAST, date(2026, 11, 1)),
        (ROUTE_OFF, date(2027, 2, 1)),
    ):
        out.append(
            program(
                title,
                OppType.FUNDING,
                deadline=day,
                deadline_kind=DeadlineKind.REAL if day else DeadlineKind.NONE,
            )
        )
    return out


# title -> (fit, tiebreak, ai_role, extra fields); a title shared by copies is set per position
FITS: dict[str, tuple[int | None, float, str]] = {
    UG_OPEN: (4, 0.1, "builds_ai"),
    TOP_WORK: (4, 0.9, "builds_ai"),
    MID_WORK: (4, 0.5, "builds_ai"),
    UNPROFILED: (4, 0.7, "builds_ai"),
    RULE_CORE: (None, 0.0, ""),
    THREE: (3, 0.5, "uses_ai"),
    LOW: (2, 0.5, "uses_ai"),
    VALE: (5, 0.5, "builds_ai"),
    VALE_OA: (4, 0.5, "builds_ai"),
    TWO_UNITS: (3, 0.5, "uses_ai"),
    KESTRIN: (4, 0.5, "builds_ai"),
    NICK: (4, 0.5, "builds_ai"),
    NICK_OA: (5, 0.5, "builds_ai"),
    NAMED_PI: (5, 0.95, "builds_ai"),
    CODIR_A: (5, 0.6, "builds_ai"),
    CODIR_B: (5, 0.6, "builds_ai"),
    COMMON_A: (3, 0.4, "uses_ai"),
    NAMESAKE: (3, 0.4, "uses_ai"),
    INBOX: (3, 0.4, "uses_ai"),
    STRAY: (3, 0.4, "uses_ai"),
}

LABS: dict[str, tuple[str, str]] = {
    VALE: ("https://vane.example.io/", ""),
    VALE_OA: ("https://vane.example.io", ""),
    KESTRIN: ("https://kmo.example.io/", ""),
    NICK: ("https://www.tlab.example.edu/", "TLab"),
    NICK_OA: ("https://www.tlab.example.edu/", "TLab"),
    NAMED_PI: ("https://esl.example.edu/", NAMED_LAB),
    CODIR_A: ("https://ashby.example.edu/", SHARED_LAB),
    CODIR_B: ("https://sedgelab.example.edu/", SHARED_LAB),
    POSTDOC: ("https://sedgelab.example.edu/", SHARED_LAB),
    TWO_UNITS: ("https://fell-group.example.edu", ""),
}


def crawl(url: str, name: str) -> dict[str, Any]:
    return {
        "lab_url": url,
        "lab_name": name or None,
        "lab_check": "verified",
        "signal": "not_mentioned",
        "status": "ok",
        "pages": 2,
        "members": 4,
        "undergrads": 0,
        "alumni_undergrads": 0,
        "evidence": "",
        "evidence_kind": None,
        "source_url": url,
        "flags": [],
        "about": "",
        "title": name,
    }


def shape(items: list[dict[str, Any]]) -> None:
    seen: dict[str, int] = {}
    pid = {i["title"]: i["id"] for i in items}
    uma_oa = next(i["source_urls"][0] for i in items if i["title"] == UMA and not i.get("profile"))
    for item in items:
        if item["title"] == ROUTE_IN:
            item["source_urls"] = ["https://college.uchicago.edu/campus-summer-lab"]
        if item["title"] == ROUTE_FIELD:
            item["fields"] = ["machine learning", "research"]
        if item["title"] == ROUTE_OFF:
            item["fields"] = ["ceramics", "research"]
        if item["type"] != "lab":
            continue
        t = item["title"]
        n = seen.get(t, 0)
        seen[t] = n + 1
        item["faculty_status"] = "core"
        if t in FITS:
            fit, tb, role = FITS[t]
            if t == TWO_UNITS and not item.get("profile"):
                fit = 4  # the bare copy's rating; the informed copy's 3 is the one kept
            if fit is not None:
                item["evidence"] = {
                    "fit": fit,
                    "why": f"why {t}",
                    "ai_role": role,
                    "ai_evidence": f"evidence of {t}",
                    "insufficient": False,
                }
            item["tiebreak"] = tb
        if t == RULE_CORE:
            item["fit_tier"] = "core"
        elif t == LOW:
            item["fit_tier"] = "maybe"
            # an address only AI research found, and three units
            item["contact_email"] = None
            item["profile"]["email"] = None
            item["contacts"] = {"research_email": "lou@example.edu"}
            item["departments"] = ["Biology", "Neuroscience", "Data Science Institute"]
        else:
            item.setdefault("fit_tier", "maybe")
        if t in (CODIR_A, CODIR_B):
            prof = item["profile"]
            prof["one_liner_key"] = "k"
            prof["one_liner"] = "Stub line from paper titles" if t == CODIR_A else SHARED_LINE
            if t == CODIR_A:
                prof["checked"] = "2000-01-01"
                prof["summary"] = None
                item["evidence"]["fit"] = 5
            else:
                item["evidence"]["fit"] = 4
        if t == PARTNER:
            item["faculty_status"] = "partner"
        if t == INCOMING:
            item["faculty_status"] = "incoming"
            item["status_note"] = "incoming Jul 2027"
        if t == TRAINEE:
            item["faculty_status"] = "trainee"
            item["status_note"] = "postdoctoral fellow"
        if t in (PARTNER, INCOMING, TRAINEE):
            item["evidence"] = {"fit": 3, "why": "w", "ai_role": "uses_ai", "insufficient": False}
        if t == MID_WORK:  # a scraped alumni roster where an undergrad quote would be
            item["profile"]["undergrad_quote"] = (
                "Brennow is pursuing a PhD at Example University. Ysolde: Ysolde is pursuing a PhD."
            )
            item["profile"]["one_liner_key"] = "k"
            item["profile"]["one_liner"] = "Learning theory for deep networks"
        if t == UNPROFILED:
            item["contact_email"] = None
        if t == NAMED_PI:
            item["lab_url"] = LABS[NAMED_PI][0]  # the lab link the site chose is the crawled one
        if t == TOP_WORK:
            item["extras"] = {
                "recent_works_dated": [
                    {"title": "Probing circuits in transformers", "date": "2026-10-03"},
                    {"title": "Sparse features at scale", "date": "2025-06-20"},
                ],
                "last_work_date": "2026-10-03",
                "works_24mo": 7,
                "grants": [
                    {
                        "title": "Interpretable agents",
                        "fiscal_year": 2026,
                        "url": "https://g.example.gov/1",
                    }
                ],
                "funding_routes": [
                    pid[ROUTE_UNDATED],
                    pid[ROUTE_PAST],
                    pid[ROUTE_OFF],
                    pid[ROUTE_FIELD],
                    pid[ROUTE_IN],
                ],
                "awards": [{"text": "A best paper award", "url": "https://a.example.org"}],
            }
            item["evidence"]["fields"] = ["Machine Learning"]
        if t == TWO_UNITS and not item.get("profile"):
            item["contact_email"] = "fell@example.edu"  # the informed copy's address
        if t == POSTDOC:
            item["faculty_status"] = "trainee"
            item["status_note"] = "postdoctoral fellow"
        if t == NAMESAKE:
            unit = item["departments"][0].lower()
            item["lab_url"] = None
            item["profile"]["lab_url"] = None
            item["profile"]["email"] = f"jo.rivers.{unit}@example.edu"
        if t == INBOX:
            item["lab_url"] = None
            item["profile"]["lab_url"] = None
            item["profile"]["email"] = "office@example.edu"  # an inbox names no one person
        if t == STRAY:
            if item.get("profile"):
                item["lab_crawl"] = crawl("https://stray-math.example.edu/", "")
            else:
                item["faculty_status"] = "unverified"
                item["origin"] = "openalex"
                item["lab_crawl"] = crawl("https://stray-elsewhere.example.org/", "")
        if t == UNSOURCED:
            item["faculty_status"] = "moved"
            item["status_note"] = "Left for industry"
        if t == SOURCED:
            item["faculty_status"] = "moved"
            item["status_note"] = "Moved to Example Institute"
            item["extras"] = {"departure_source": "https://news.example.org/sid"}
        if t == UMA:
            if item.get("profile"):
                item["lab_crawl"] = crawl("https://uma-math.example.edu/", "")
                # the directory record lists the copy's OpenAlex id: one person, two lab links
                item["source_urls"] = item["source_urls"] + [uma_oa]
            else:
                item["faculty_status"] = "unverified"
                item["origin"] = "openalex"
                item["lab_crawl"] = crawl("https://uma-elsewhere.example.org/", "")
        if t == DEPARTED:
            item["faculty_status"] = "moved"
            item["status_note"] = "Joined Example University in 2025 https://news.example.edu/dex"
        if t == UNPROFILED:
            item["evidence"]["ai_evidence"] = "Topic H, from the evidence"
        if t == CODIR_A:
            item["evidence"]["ai_evidence"] = "Topic F, from the evidence"
        if t in LABS and not (t == TWO_UNITS and not item.get("profile")):
            url, name = LABS[t]
            item["lab_crawl"] = crawl(url, name)
            if t == CODIR_B:
                item["lab_crawl"]["about"] = SHARED_OWN
        if t in (VALE_OA, NICK_OA) or (t == KESTRIN and n == 2):
            item["origin"] = "openalex"
            item["in_directory"] = False
        if t == NICK_OA:
            item["faculty_status"] = "unverified"
        if t == COMMON_A and not item.get("profile"):
            item["origin"] = "openalex"  # the bare copy: no lab link, no profile
        elif t == COMMON_A:
            physics = "Physics" in item["departments"]
            item["lab_crawl"] = crawl(
                "https://parklab-physics.example.edu/"
                if physics
                else "https://leepark.example.org/",
                "",
            )
            if not physics:
                item["evidence"] = {
                    "fit": 2,
                    "why": "why",
                    "ai_role": "uses_ai",
                    "ai_evidence": "labor",
                    "insufficient": False,
                }


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("people-audit") / "site"
    config = load_fit(ROOT / "fit.example.toml")
    write(out, world(), fit=config_json(config))
    patch_items(out, shape)
    return out


def load(browser: Any, site: Path, **kw: Any) -> Loaded:
    run = open_url(browser, (site / "index.html").as_uri(), **kw)
    ready(run.page)
    return run


def rows(page: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = page.evaluate(ROWS)
    return out


def names(page: Any) -> list[str]:
    return [r["name"] for r in rows(page)]


def search(page: Any, text: str) -> list[dict[str, str]]:
    page.fill("#search", text)
    page.wait_for_timeout(250)
    return rows(page)


# ---- 1. ranking --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def research(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The Research page, for the tests that locked what the ledger undid (DESIGN 55)."""
    return F.write_research(tmp_path_factory.mktemp("research") / "site").as_uri()


def test_fit_ties_sort_by_tiebreak_not_by_the_undergrad_signal(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        got = names(run.page)
        tied = [n for n in got if n in (UG_OPEN, TOP_WORK, MID_WORK, UNPROFILED)]
        assert tied == [TOP_WORK, UNPROFILED, MID_WORK, UG_OPEN]
        assert not run.errors
    finally:
        run.context.close()


def test_a_rated_person_without_a_profile_is_listed_with_the_ratings_words(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        listed = {r["name"]: r for r in rows(run.page)}
        assert UNPROFILED in listed  # not folded into "not profiled yet"
        assert listed[UNPROFILED]["work"] == "Topic H, from the evidence"
        # the line is the rater's words: the panel says so, and nothing shows on hover (D079)
        cell = run.page.locator(f'tr:has(td.name:text-is("{UNPROFILED}")) td.research')
        assert cell.get_attribute("title") is None
        open_panel(run.page, UNPROFILED)
        assert "From the fit rating (AI)" in run.page.inner_text("#detail")
    finally:
        run.context.close()


def test_an_unrated_core_person_sits_between_fit_4_and_fit_3(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        got = names(run.page)
        assert RULE_CORE in got  # unrated people are not hidden by "Any AI"
        assert got.index(UG_OPEN) < got.index(RULE_CORE) < got.index(THREE)
    finally:
        run.context.close()


# ---- 2. one person, one row --------------------------------------------------------------------


def ids_of(site: Path, title: str) -> list[str]:
    payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
    return [i["id"] for i in payload["items"] if i["title"] == title]


def person_rows(found: list[dict[str, str]]) -> list[dict[str, str]]:
    return [r for r in found if r["name"] and not r["lab"] and "fold-row" not in r["cls"]]


@pytest.mark.parametrize(
    ("query", "name"),
    [("Vane", VALE), ("Kestrin Mo", KESTRIN), ("Fell", TWO_UNITS), ("Holbeck", NICK)],
)
def test_copies_of_one_person_are_one_row_and_never_a_lab(
    browser: Any, site: Path, query: str, name: str
) -> None:
    run = load(browser, site)
    try:
        found = search(run.page, query)
        people = person_rows(found)
        assert [r["name"] for r in people] == [name]
        assert not [r for r in found if r["lab"]]
        assert "professors" not in " ".join(r["text"] for r in found)
        assert not run.errors
    finally:
        run.context.close()


def any_ai(page: Any) -> None:
    page.click("#ai-role")
    page.locator('#menu .opt[data-value="any"]').click()


def test_two_people_with_one_name_and_different_labs_stay_apart(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        any_ai(page)
        found = person_rows(search(page, "Lee Park"))
        # a bare OpenAlex copy that could be either of them joins neither, so it never chains
        # the two into one row (A ~ copy ~ C)
        assert [r["name"] for r in found] == [COMMON_A] * 3
        assert not [r for r in found if "Physics" in r["text"] and "Economics" in r["text"]]
    finally:
        run.context.close()


def test_two_people_with_one_name_and_no_shared_identifier_stay_apart(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        any_ai(page)
        found = person_rows(search(page, NAMESAKE))
        assert [r["name"] for r in found] == [NAMESAKE, NAMESAKE]
        assert not [r for r in found if "Physics" in r["text"] and "Econ" in r["text"]]
        found = person_rows(search(page, INBOX))
        assert [r["name"] for r in found] == [INBOX, INBOX]
    finally:
        run.context.close()


def saved(page: Any) -> dict[str, Any]:
    raw = page.evaluate(f"() => localStorage.getItem({json.dumps(V2_KEY)})")
    out: dict[str, Any] = json.loads(raw)["items"]
    return out


def test_a_fold_on_screen_never_rewrites_the_saved_records(browser: Any, site: Path) -> None:
    (copy,) = ids_of(site, NICK_OA)
    (lead,) = ids_of(site, NICK)
    rec = {"star": True, "star_at": "2026-12-16T12:00:00Z", "note": "copy note", "nfm": True}
    state = {"version": 2, "items": {copy: rec}, "manual": []}
    run = load(browser, site, state=state)
    try:
        page = run.page
        page.wait_for_timeout(300)
        got = saved(page)
        # loading moved nothing: the copy keeps its own record, not-doing included
        assert got[copy]["nfm"] is True and got[copy]["note"] == "copy note"
        assert lead not in got
        (row,) = person_rows(search(page, "Holbeck"))
        assert row["text"].startswith("x")  # yet the row reads as starred
        # editing the person (x unstars) is what folds the copy's record into the row's
        page.click(f'tr[data-key="{row["key"]}"] td.name')
        press(page, "x")
        page.wait_for_timeout(300)
        got = saved(page)
        assert copy not in got
        assert got[lead]["note"] == "copy note" and not got[lead].get("star")
        assert not run.errors
    finally:
        run.context.close()


def test_editing_a_folded_person_keeps_done_and_due_and_remembers_the_copy(
    browser: Any, site: Path
) -> None:
    (copy,) = ids_of(site, NICK_OA)
    (lead,) = ids_of(site, NICK)
    own = {
        "star": True,
        "star_at": "2026-12-01T12:00:00Z",
        "done": True,
        "done_at": "2026-12-02T12:00:00Z",
        "due": "2027-01-10",
    }
    state = {"version": 2, "items": {lead: own, copy: {"note": "copy note"}}, "manual": []}
    run = load(browser, site, state=state)
    try:
        page = run.page
        (row,) = person_rows(search(page, "Holbeck"))
        page.click(f'tr[data-key="{row["key"]}"] td.name')
        press(page, "x")
        page.wait_for_timeout(300)
        got = saved(page)
        # the row's own done and target date survive the fold of the copy's record
        assert got[lead]["done"] is True and got[lead]["done_at"] == own["done_at"]
        assert got[lead]["due"] == "2027-01-10"
        assert got[lead]["note"] == "copy note"
        # the copy's id is remembered, so an unfold can give the record back
        assert got[lead]["moved_from"] == [copy]
        assert copy not in got
        # while the two are still one row, loading again gives nothing back
        page.reload()
        ready(page)
        page.wait_for_timeout(300)
        got = saved(page)
        assert copy not in got and got[lead]["moved_from"] == [copy]
        assert not run.errors
    finally:
        run.context.close()


def test_starred_first_keeps_a_labs_unstarred_professor_below_the_pin(
    browser: Any, site: Path
) -> None:
    (a,) = ids_of(site, CODIR_A)
    (low,) = ids_of(site, LOW)
    star = {"star": True, "star_at": "2026-12-01T12:00:00Z"}
    state = {"version": 2, "items": {a: star, low: dict(star)}, "manual": []}
    run = load(browser, site, state=state)
    try:
        page = run.page
        press(page, "g")
        got = rows(page)
        at = {r["name"]: n for n, r in enumerate(got)}
        # the starred lab and the starred fit-2 person are both above the pin's rule
        assert at[SHARED_LAB] < at[LOW]
        assert "pin-end" in got[at[LOW]]["cls"]
        assert not run.errors
    finally:
        run.context.close()


def test_a_star_on_a_copy_carries_over_and_the_panel_names_the_copies(
    browser: Any, site: Path
) -> None:
    (copy,) = ids_of(site, NICK_OA)
    state = {
        "version": 2,
        "items": {copy: {"star": True, "star_at": "2026-12-16T12:00:00Z"}},
        "manual": [],
    }
    run = load(browser, site, state=state)
    try:
        page = run.page
        (row,) = person_rows(search(page, "Holbeck"))
        assert row["text"].startswith("x")  # the star is on the one row
        page.click(f'tr[data-key="{row["key"]}"] td.name')
        press(page, "Enter")
        page.wait_for_selector("#detail .d-title")
        assert "also listed" in page.locator("#detail").inner_text().lower()
    finally:
        run.context.close()


# ---- 3. labs -----------------------------------------------------------------------------------


def test_d004_co_directors_are_one_lab_and_its_row_says_the_labs_own_words(
    browser: Any, research: str
) -> None:
    """Ledger D004, turned round: the row said its best professor's line. It says what the lab does,
    in the lab's own words; a leader's line stands in only when the lab has none."""
    run = open_url(browser, research)
    ready(run.page)
    lab = run.page.locator(f"#panel-people tr[data-key='{F.LABS['two_leaders']}']")
    assert lab.count() == 1 and "Ilse Varnhagen +1" in lab.inner_text()
    assert lab.locator("td.research").inner_text() == next(
        x["works_on"] for x in F.payload()["labs"] if x["id"] == F.LABS["two_leaders"]
    )
    run.context.close()


def test_d004_data_written_before_labs_were_records_says_it_too(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        labs = [r for r in rows(run.page) if r["lab"]]
        assert [r["name"] for r in labs] == [SHARED_LAB]
        # D004 (DESIGN 56): the lab's line is its own site's words, not its best professor's line
        # (this test used to lock the professor's), and never a stub line from a paper's title
        assert SHARED_OWN in labs[0]["work"] and SHARED_LINE not in labs[0]["work"]
        assert "2 professors" in labs[0]["work"]
    finally:
        run.context.close()


def test_a_named_lab_is_shown_first_in_the_dept_cell(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        dept = run.page.locator(f'tr:has(td.name:text-is("{NAMED_PI}")) td.dept').inner_text()
        assert dept.startswith("ESL")
        assert "Computer Science" in dept or "CS" in dept
    finally:
        run.context.close()


def test_labs_first_lists_named_labs_as_rows_and_is_remembered(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        press(page, "g")
        got = rows(page)
        labs = [r["name"] for r in got if r["lab"]]
        assert labs[:2] == [f"{NAMED_LAB} — {NAMED_PI}", SHARED_LAB]
        assert f"TLab — {NICK}" in labs  # a one-professor lab names its professor
        # a lab stands where its best professor would: a fit-5 person with no named lab stays
        # above a fit-4 lab
        at = {r["name"]: n for n, r in enumerate(got)}
        assert at[VALE] < at[f"TLab — {NICK}"]
        assert "labs first" in page.locator("#labs").inner_text()
        assert page.locator("#labs").get_attribute("aria-pressed") == "true"
        # item 27: a click on its name opens a lab to its professors, as Enter does
        page.click(f'tr[data-lab] td.name:text-is("{labs[0]}")')
        assert NAMED_PI in names(page)
        page.reload()
        ready(page)
        assert [r["name"] for r in rows(page) if r["lab"]][:1] == labs[:1]
        press(page, "g")
        assert [r["name"] for r in rows(page) if r["lab"]] == [SHARED_LAB]
        assert not run.errors
    finally:
        run.context.close()


# ---- 4. starred first --------------------------------------------------------------------------


def test_d038_a_star_does_not_change_the_order_and_p_shows_the_starred(
    browser: Any, research: str
) -> None:
    """Ledger D038, turned round on 2026-12-22: starred rows were pinned on top
    and the choice was saved. Starred is a section of its own; the table keeps its order."""
    low = F.LABS["neuro_6"]  # the lowest fit of its field
    run = open_url(
        browser, research, state={"version": 2, "items": {low: {"star": True}}, "manual": []}
    )
    page = run.page
    ready(page)
    keys = "[...document.querySelectorAll('#panel-people tr.prow')].map((r) => r.dataset.key)"
    order = page.evaluate(keys)
    assert order[0] == "star:" + low
    neuro = [F.LABS[f"neuro_{n}"] for n in range(1, 7)]
    assert [k for k in order if k in neuro][-1] == low
    assert not page.locator("#pin").is_visible()
    press(page, "p")
    assert page.evaluate(keys) == ["star:" + low]
    page.reload()  # what is listed is never saved
    ready(page)
    assert page.evaluate(keys) == order
    run.context.close()


def test_the_pin_toggle_is_not_on_starred(browser: Any, site: Path) -> None:
    run = open_url(browser, (site / "index.html").as_uri() + "#starred")
    try:
        page = run.page
        page.wait_for_selector("#panel-starred:not([hidden])")
        assert page.locator("#pin").is_hidden()
        assert page.locator("#labs").is_hidden()
    finally:
        run.context.close()


# ---- 5. x and d on any row ---------------------------------------------------------------------


def puts(api: MeApi) -> list[dict[str, Any]]:
    return [e for e in api.log if e["method"] == "PUT"]


def test_x_and_d_on_a_lab_row_act_on_every_professor_in_one_save(browser: Any, site: Path) -> None:
    api = MeApi()
    run = open_me(browser, site, api, tab="people")
    try:
        page = run.page
        page.click(f'tr[data-lab] td.name:text-is("{SHARED_LAB}")')
        before = len(puts(api))
        press(page, "x")
        assert page.locator("#msg").inner_text() == ""  # D082
        page.wait_for_function(
            "() => document.getElementById('sr-say').textContent.includes('Starred Sedge Lab (2 professors)')"
        )
        page.wait_for_timeout(1500)  # the save is debounced: one PUT for the lab
        sent = puts(api)[before:]
        assert len(sent) == 1
        body = json.loads(sent[0]["body"])
        members = ids_of(site, CODIR_A) + ids_of(site, CODIR_B)
        assert all(body["items"][m]["star"] is True for m in members)
        # a trainee who lists the lab is not one of its professors, and is not starred
        assert ids_of(site, POSTDOC)[0] not in body["items"]
        page.click(f'tr[data-lab] td.name:text-is("{SHARED_LAB}")')
        press(page, "d")
        assert "Sedge Lab (2 professors)" in page.locator("#msg").inner_text()
        page.wait_for_timeout(1500)
        body = json.loads(puts(api)[-1]["body"])
        assert all(body["items"][m]["nfm"] is True for m in members)
        # a fold row has no single thing to star: it says so instead of doing nothing
        page.click("tr.nd-fold td")
        press(page, "x")
        assert "group" in page.locator("#msg").inner_text()
        press(page, "d")
        assert "group" in page.locator("#msg").inner_text()
        assert not run.errors
    finally:
        run.context.close()


def test_x_on_a_lab_keeps_the_star_date_of_a_professor_already_starred(
    browser: Any, site: Path
) -> None:
    (a,) = ids_of(site, CODIR_A)
    (b,) = ids_of(site, CODIR_B)
    state = {
        "version": 2,
        "items": {a: {"star": True, "star_at": "2026-12-01T12:00:00Z"}},
        "manual": [],
    }
    run = load(browser, site, state=state)
    try:
        page = run.page
        page.click(f'tr[data-lab] td.name:text-is("{SHARED_LAB}")')
        press(page, "x")
        page.wait_for_timeout(300)
        got = saved(page)
        assert got[a]["star_at"] == "2026-12-01T12:00:00Z"
        assert got[b]["star"] is True
    finally:
        run.context.close()


# A division home page is not a lab: two unrelated professors whose unverified lab link is the
# same department page are drawn under one lab row, and x or d there must not star or hide them.
HOME_A = "Cal Homeward"
HOME_B = "Lena Elsewise"
HOME_URL = "https://division.example.edu"


def _home_page_site(root: Path) -> Path:
    out = root / "site"
    config = load_fit(ROOT / "fit.example.toml")
    people = [
        person(HOME_A, "ling", 0.5, departments=("Linguistics",), profile=_p(HOME_A, "Syntax.")),
        person(HOME_B, "ling", 0.5, departments=("Linguistics",), profile=_p(HOME_B, "Tone.")),
    ]
    write(out, people, fit=config_json(config))

    def unnamed(items: list[dict[str, Any]]) -> None:
        for item in items:
            if item["type"] != "lab":
                continue
            item["faculty_status"] = "core"
            item["fit_tier"] = "maybe"
            item["lab_name"] = None
            c = crawl(HOME_URL, "")
            c["lab_check"] = "unverified"
            item["lab_crawl"] = c

    patch_items(out, unnamed)
    return out


def test_x_and_d_on_an_unnamed_lab_row_act_on_nobody(browser: Any, tmp_path: Path) -> None:
    site = _home_page_site(tmp_path)
    run = load(browser, site)
    try:
        page = run.page
        page.click("tr[data-lab] td.name")
        press(page, "x")
        assert "no name of its own" in page.locator("#msg").inner_text()
        press(page, "d")
        assert "no name of its own" in page.locator("#msg").inner_text()
        page.wait_for_timeout(300)
        raw = page.evaluate(f"() => localStorage.getItem({json.dumps(V2_KEY)})")
        got = json.loads(raw)["items"] if raw else {}
        for pid in ids_of(site, HOME_A) + ids_of(site, HOME_B):
            rec = got.get(pid, {})
            assert not rec.get("star")
            assert not rec.get("nfm")
        assert not run.errors
    finally:
        run.context.close()


# ---- 6. arrows inside the details panel --------------------------------------------------------

IN_DETAIL = "() => !!document.activeElement.closest('#detail')"
ACTIVE = "() => document.activeElement.textContent.trim()"


def test_arrows_move_inside_the_panel_esc_goes_back_and_j_changes_the_row(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        page.click(f'tr:has(td.name:text-is("{TOP_WORK}")) td.name')
        for _ in range(12):  # D080: → stops at the row's last cell, never in the panel
            press(page, "ArrowRight")
            assert not page.evaluate(IN_DETAIL)
        page.click(f'tr:has(td.name:text-is("{TOP_WORK}")) td.name')
        press(page, "Enter")  # Enter goes inside
        page.wait_for_selector("#detail .d-title")
        assert page.evaluate(IN_DETAIL)
        assert "j k" in page.locator("#keys").inner_text()  # the panel's own hints
        seen = []
        for _ in range(4):
            press(page, "ArrowDown")
            assert page.evaluate(IN_DETAIL)  # ↓ stays in the panel
            seen.append(page.evaluate(ACTIVE))
        assert len(set(seen)) >= 3  # and moves through its controls
        press(page, "ArrowUp")
        assert page.evaluate(ACTIVE) == seen[-2]
        press(page, "j")  # the next row, with the panel still open
        assert page.evaluate(IN_DETAIL)
        title = page.locator("#detail .d-title").inner_text()
        assert TOP_WORK not in title
        press(page, "k")
        assert TOP_WORK in page.locator("#detail .d-title").inner_text()
        # D080 ("Yes, let it follow"): ← from the leftmost item goes back to the row, the panel stays
        # open, and Esc closes it from there too. (It was: only Esc leaves.)
        press(page, "ArrowLeft")
        assert not page.evaluate(IN_DETAIL) and page.is_visible("#detail")
        press(page, "Escape")
        assert not page.is_visible("#detail")
        sel = page.locator(".panel:not([hidden]) tr[aria-selected='true'] td.name").inner_text()
        assert sel == TOP_WORK  # back on the same table row
        assert "j k" not in page.locator("#keys").inner_text()
        assert not run.errors
    finally:
        run.context.close()


# ---- 7. the details panel ----------------------------------------------------------------------


def dept_of(page: Any, name: str) -> str:
    cell = page.locator(f'tr:has(td.name:text-is("{name}")) td.dept').first
    mark: str = cell.evaluate("e => e.dataset.mark || ''")
    return mark


def test_new_statuses_have_their_words_and_their_groups(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        got = rows(page)
        fold = next(n for n, r in enumerate(got) if "not current" in r["text"])
        at = {r["name"]: n for n, r in enumerate(got)}
        assert at[PARTNER] < fold and at[INCOMING] < fold  # listed with core
        assert TRAINEE not in at  # folded with the not-current people
        assert dept_of(page, PARTNER) == "TTIC"
        assert dept_of(page, INCOMING) == "incoming Jul 2027"
        page.click("tr[data-key='fold:outside'] td")
        assert dept_of(page, TRAINEE) == "trainee"
    finally:
        run.context.close()


def open_panel(page: Any, name: str) -> None:
    page.click(f'tr:has(td.name:text-is("{name}")) td.name')
    press(page, "Enter")
    page.wait_for_selector("#detail .d-title")


def test_the_panel_puts_links_and_actions_first_and_folds_the_rest(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, NAMED_PI)
        acts = page.locator("#detail .d-acts")
        text = acts.inner_text()
        assert "ESL ↗" in text and "Faculty page ↗" in text and "x star" in text
        assert "drafted" in text and "not doing" in text
        assert "d on any row" not in text and "nothing yet" not in text
        box = page.evaluate(
            "() => { const d = document.querySelector('#detail').getBoundingClientRect();"
            " const a = document.querySelector('#detail .d-acts').getBoundingClientRect();"
            " return [a.bottom - d.top, d.height]; }"
        )
        assert box[0] <= 736, box  # the actions are on the first screen of the panel
        hs = page.locator("#detail h3.d-h").all_text_contents()
        assert hs.count("Why they fit") == 1 and "Relevance" not in hs
        assert hs.index("Why they fit") < hs.index("Undergrads") < hs.index("What they work on")
        assert re.search(r"fit\s+5 of 5", page.locator("#detail").inner_text())
        assert "Prestige" not in page.locator("#detail").inner_text()  # folded under More
        # the star button stars the row
        acts.locator('.act[data-act="star"]').click()
        assert "x starred" in page.locator("#detail .d-acts").inner_text()
    finally:
        run.context.close()


def test_more_opens_from_the_keyboard_and_stays_open(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, TOP_WORK)
        page.locator("#detail .d-more > summary").focus()
        press(page, "Enter")
        text = page.locator("#detail").inner_text()
        assert "Awards" in text and "A best paper award" in text
        press(page, "ArrowLeft", "ArrowDown")  # the next person keeps More open
        assert page.locator("#detail .d-more").get_attribute("open") is not None
    finally:
        run.context.close()


def test_papers_are_dated_and_funding_routes_are_only_the_relevant_ones(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, TOP_WORK)
        page.click("#detail .d-more > summary")
        text = page.locator("#detail").inner_text()
        assert "Probing circuits in transformers · Oct 2026" in text
        assert "last paper Oct 2026" in text and "7 papers in the last 2 years" in text
        assert "Interpretable agents · FY2026" in text
        routes = page.locator("#detail section", has=page.locator("h3", has_text="Ways to fund"))
        got = routes.inner_text()
        assert ROUTE_IN in got and ROUTE_FIELD in got
        assert ROUTE_UNDATED not in got and ROUTE_PAST not in got and ROUTE_OFF not in got
        assert got.index(ROUTE_IN) < got.index(ROUTE_FIELD)  # soonest first
    finally:
        run.context.close()


def test_a_stub_line_is_labelled_and_never_shows_its_placeholder_date(
    browser: Any, site: Path
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        page.fill("#search", CODIR_A)
        page.wait_for_timeout(250)
        open_panel(page, CODIR_A)
        page.click("#detail .d-more > summary")
        text = page.locator("#detail").inner_text()
        # D027 (DESIGN 56): rated, so the row says what they do, not a paper's title; the title of
        # an unrated person keeps its label (test_research_panel_browser.py)
        assert "From the fit rating (AI)" in text and "Stub line from paper titles" not in text
        assert "Profile checked" not in text and "2000" not in text
    finally:
        run.context.close()


def test_a_departure_shows_its_source(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        page.fill("#search", DEPARTED)
        page.wait_for_timeout(250)
        open_panel(page, DEPARTED)
        line = page.locator("#detail .departure")
        assert "Joined Example University in 2025" in line.inner_text()
        assert line.locator("a").get_attribute("href") == "https://news.example.edu/dex"
    finally:
        run.context.close()


@pytest.mark.parametrize(
    ("name", "href"), [(UNSOURCED, None), (SOURCED, "https://news.example.org/sid")]
)
def test_a_departure_without_its_own_source_says_so(
    browser: Any, site: Path, name: str, href: str | None
) -> None:
    run = load(browser, site)
    try:
        page = run.page
        page.fill("#search", name)
        page.wait_for_timeout(250)
        open_panel(page, name)
        line = page.locator("#detail .departure")
        if href is None:
            # their own profile page is not a source for leaving
            assert "(no source)" in line.inner_text()
            assert line.locator("a").count() == 0
        else:
            assert line.locator("a").get_attribute("href") == href
    finally:
        run.context.close()


# ---- 8. the Email list -------------------------------------------------------------------------


def open_email(browser: Any, site: Path, starred: list[str]) -> Loaded:
    items = {}
    for title in starred:
        for i in ids_of(site, title):
            items[i] = {"star": True, "star_at": "2026-12-16T12:00:00Z"}
    state = {"version": 2, "items": items, "manual": []}
    run = open_url(browser, (site / "index.html").as_uri() + "#email", state=state)
    run.page.wait_for_selector("#panel-email:not([hidden]) tbody tr")
    return run


def test_the_email_list_folds_people_you_cannot_email_yet(browser: Any, site: Path) -> None:
    run = open_email(browser, site, [TOP_WORK, NAMED_PI, TRAINEE, UNPROFILED])
    try:
        page = run.page
        got = rows(page)
        fold = next(n for n, r in enumerate(got) if "Can't email yet" in r["text"])
        listed = [r["name"] for r in got[:fold]]
        assert TOP_WORK in listed and NAMED_PI in listed
        # a trainee is not current faculty; the unprofiled person has no address
        assert TRAINEE not in listed and UNPROFILED not in listed
        assert "(2)" in got[fold]["text"]
        page.click("#panel-email tr.fold-row td")
        press(page, "Enter")
        assert TRAINEE in names(page)
        # no empty status column, one count, and the list's own keys
        assert page.locator("#panel-email th.h-status").count() == 0
        assert "people" not in page.locator("#lens-strip").inner_text()
        keys = page.locator("#keys").inner_text()
        assert "c copy address" in keys and "s sent" in keys
        assert not run.errors
    finally:
        run.context.close()


def test_someone_you_already_emailed_stays_in_their_group(browser: Any, site: Path) -> None:
    items = {}
    for i in ids_of(site, TRAINEE):
        items[i] = {"star": True, "level": "emailed", "dates": {"emailed": "2026-12-10"}}
    for i in ids_of(site, UNPROFILED) + ids_of(site, TOP_WORK):
        items[i] = {"star": True}
    state = {"version": 2, "items": items, "manual": []}
    run = open_url(browser, (site / "index.html").as_uri() + "#email", state=state)
    try:
        page = run.page
        page.wait_for_selector("#panel-email:not([hidden]) tbody tr")
        got = rows(page)
        fold = next(n for n, r in enumerate(got) if "Can't email yet" in r["text"])
        assert TRAINEE in [r["name"] for r in got[:fold]]  # a live conversation is never folded
        assert "(1)" in got[fold]["text"]
        assert "1 waiting" in page.locator("#lens-strip, #tb-count").all_inner_texts().__str__()
    finally:
        run.context.close()


def test_talking_points_quote_only_an_invitation(browser: Any, site: Path) -> None:
    run = open_email(browser, site, [UG_OPEN, MID_WORK])
    try:
        page = run.page
        page.click(f'#panel-email tr:has(td.name:text-is("{UG_OPEN}")) td.name')
        press(page, "Enter")
        page.wait_for_selector("#detail .d-title")
        assert "We welcome undergraduates." in page.locator("#detail .talking").inner_text()
        page.click(f'#panel-email tr:has(td.name:text-is("{MID_WORK}")) td.name')
        page.wait_for_selector(f'#detail .d-title:has-text("{MID_WORK}")')
        talk = page.locator("#detail .talking").inner_text()
        assert "Brennow is pursuing" not in talk  # a roster is not a talking point
        assert "Learning theory" in talk  # their own line instead
    finally:
        run.context.close()


def test_a_starred_unverified_copy_can_move_its_star_to_the_directory_record(
    browser: Any, site: Path
) -> None:
    payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
    copy = next(i["id"] for i in payload["items"] if i["title"] == UMA and not i.get("profile"))
    real = next(i["id"] for i in payload["items"] if i["title"] == UMA and i.get("profile"))
    stray = next(i["id"] for i in payload["items"] if i["title"] == STRAY and not i.get("profile"))
    rec = {"star": True, "star_at": "2026-12-16T12:00:00Z", "note": "asked about spring"}
    state = {"version": 2, "items": {copy: rec, stray: {"star": True}}, "manual": []}
    run = open_url(browser, (site / "index.html").as_uri() + "#email", state=state)
    try:
        page = run.page
        page.wait_for_selector("#panel-email:not([hidden]) tbody tr")
        page.click("#panel-email tr.fold-row td")
        press(page, "Enter")
        # nothing ties this copy to the directory record of that name: no swap is offered
        page.click(f'#panel-email tr[data-key="{stray}"] td.name')
        press(page, "Enter")
        page.wait_for_selector(f'#detail .d-title:has-text("{STRAY}")')
        assert page.locator('#detail .act[data-act="use-record"]').count() == 0
        page.click(f'#panel-email tr[data-key="{copy}"] td.name')
        page.wait_for_selector(f'#detail .d-title:has-text("{UMA}")')
        button = page.locator('#detail .act[data-act="use-record"]')
        text = button.inner_text()
        assert "use the directory record" in text and "Mathematics" in text
        button.click()
        assert "moved to the directory record" in page.locator("#msg").inner_text()
        assert page.locator(f'#panel-email tr[data-key="{real}"]').count() == 1
        assert page.locator(f'#panel-email tr[data-key="{copy}"]').count() == 0
        # the whole record moves: the note goes with the star, and the copy keeps nothing
        page.wait_for_timeout(300)
        got = saved(page)
        assert copy not in got
        assert got[real]["star"] is True and got[real]["note"] == "asked about spring"
    finally:
        run.context.close()


# ---- 9. chrome ---------------------------------------------------------------------------------


def test_the_help_sheet_names_r_and_d_right_and_the_new_keys(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        press(page, "?")
        text = page.inner_text("#help-box")
        # P2: n, r and d are a line each ("Rate | r | the row 1–5 ...")
        rate = page.inner_text("#help-box dl > div:has(> dd.k > .press:text-is('r'))")
        assert "Rate" in rate and "the row 1–5" in rate and "0–3" not in text
        assert "g G" in text and "it opens on labs" in text  # D015
        assert "In the details" in text and "j k" in text
    finally:
        run.context.close()


def test_one_word_fit_and_the_count_on_the_toolbar_line(browser: Any, site: Path) -> None:
    for width in (1280, 1440, 1920):
        run = load(browser, site, width=width)
        try:
            page = run.page
            assert page.inner_text("#tier").startswith("fit: ")
            # the strip held only the count: the count moves up and the line goes (at 1280 it
            # keeps its own line when the toolbar has no room; since P7's 224px sidebar,
            # DESIGN.md 39, so does 1440)
            if width in (1280, 1440) and page.locator("#lens-strip").is_visible():
                assert page.inner_text("#lens-strip .strip-count").endswith(" folded")
                assert page.locator("#tb-count").is_hidden()
                continue
            assert not page.locator("#lens-strip").is_visible()
            count = page.inner_text("#tb-count")
            # people, not rows: a lab row holds two of them
            rows_n = len(page.locator("#panel-people tbody tr[data-nav]:not(.fold-row)").all())
            labs = len(page.locator("#panel-people tbody tr[data-lab]").all())
            # narrower, the folded part gives way before anything scrolls
            # folded: the not-current people (two trainees, three departures, two
            # unverified copies)
            full = f"{rows_n + labs} shown · 7 folded"
            assert count == full if width == 1920 else count in (full, f"{rows_n + labs} shown")
            # the dagger note is not a line under the toolbar
            assert not page.locator("#mark-legend").is_visible()
            bar = page.locator("#toolbar").bounding_box()
            assert bar is not None
            assert (
                page.evaluate("document.querySelector('#toolbar').scrollWidth") <= bar["width"] + 1
            )
        finally:
            run.context.close()


def test_the_dagger_note_is_in_the_panel_of_a_researched_address(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        open_panel(page, LOW)
        assert "† email from AI research, not an official address" in page.inner_text(
            "#detail .d-acts"
        )
    finally:
        run.context.close()


def test_headers_spell_out_the_codes(browser: Any, site: Path) -> None:
    run = load(browser, site)
    try:
        page = run.page
        # DESIGN 51: the header is the words themselves, not a code with the words under it
        assert page.inner_text("#panel-people th.h-ug") == "undergrads"
        assert page.inner_text("#panel-people th.h-links") == "lab page email"
    finally:
        run.context.close()


def test_departments_are_whole_units_and_a_count_and_wide_columns_above(
    browser: Any, site: Path
) -> None:
    cell = (
        "() => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        f".find(t => t.querySelector('td.name')?.textContent === {json.dumps(LOW)});"
        " const td = r.querySelector('td.dept'); return [td.textContent, td.getAttribute('aria-label')]; }"
    )
    run = load(browser, site, width=1280)
    try:
        text, label = run.page.evaluate(cell)
        # DESIGN 51: "+2" says there are more; the cell's name and the panel have them
        assert text == "Biology +2" and "Neuroscience" in (label or "")
    finally:
        run.context.close()
    run = load(browser, site, width=1920)
    try:
        page = run.page
        text, _ = page.evaluate(cell)
        assert text.startswith("Biology, Neuro")
        widths = page.evaluate(
            "() => Object.fromEntries(['dept','signal'].map(k =>"
            " [k, document.querySelector('#panel-people col.c-' + k)?.width]))"
        )
        assert widths["dept"] == "330"
    finally:
        run.context.close()
