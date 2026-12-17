"""Open the generated site in headless Chromium and check it is safe, correct and keyboard-first.

Run with ``uv run pytest -m browser``. Needs ``uv run playwright install chromium``; the tests
skip with a reason when the browser cannot start. Every outside URL is answered by a local
route, so nothing leaves the machine. The demo pages run with a pinned clock (``CLOCK``) and a
stubbed ``navigator.clipboard`` that records what was copied.

The UI (v6) is one spreadsheet per view: People, Deadlines, Starred (plus New and Coverage),
a details panel on the right that follows the cursor, and a lens strip. These tests keep every
behaviour the earlier builds had: hostile data stays inert, labels never make an unconfirmed
date look real, tracking is dated and undoable, the saved state survives unreadable copies,
re-keyed items, a second tab and the local server. The design's own checks (geometry, columns,
colour) are in ``test_site_v6.py``.
"""

import json
import mimetypes
import re
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from site_fixtures import CLOCK, COMMONS, CS_AWARD, SUMMER, TALK, ids, write_demo2, write_demo3
from v6_helpers import (
    CLIPBOARD_STUB,
    LENS_KEY,
    RED,
    V2_KEY,
    Loaded,
    click_more,
    detail,
    details,
    go_col,
    go_to,
    iso_days_ago,
    launch,
    msg,
    names,
    open_url,
    patch_items,
    press,
    programs_shown,
    ready,
    redo,
    row,
    seed,
    sel,
    stored,
    stored_items,
    undo,
    write,
)

from atelier.models import (
    Coverage,
    DeadlineClaim,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.site import SCRIPTS

pytestmark = pytest.mark.browser

TODAY = date(2026, 12, 17)
XSS_TITLE = "<img src=x onerror=alert(1)>"
SCRIPT_TITLE = "Closing </script><script>alert(2)</script> \u202eevil\u202c title"
V1_KEY = "atelier.status.v1"
UI_KEY = "atelier.ui.v1"
DIRTY_KEY = "atelier.status.v2.dirty"
UNREADABLE = '{"version": 2, "items": {"x": {"level": "famous"}}}'


def _unused_port() -> int:
    """A loopback port nothing listens on. The routed pages below must never use the live
    server's 8765: a keepalive save sent while a context closes can slip past the route and
    reached the real ``atelier serve`` (logged there as ``PUT /api/state 428``, 2026-12-19)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port


SERVER = f"http://127.0.0.1:{_unused_port()}"
assert not SERVER.endswith(":8765")


def item(title: str, **kw: Any) -> Opportunity:
    changes = {
        k: kw.pop(k)
        for k in (
            "score",
            "maybe",
            "status",
            "new",
            "stale",
            "why_match",
            "profile",
            "source_snapshot",
            "saved_copy",
            "link_status",
            "deadline_claims",
        )
        if k in kw
    }
    args: dict[str, Any] = {
        "type": OppType.FUNDING,
        "title": title,
        "today": TODAY,
        "source_urls": ("https://college.uchicago.edu/research/x",),
    }
    args.update(kw)
    return replace(make_opportunity(**args), **changes)


def evil_profile() -> LabProfile:
    return LabProfile(
        lab_url="javascript:alert(5)",
        summary=XSS_TITLE + " studies things. More.",
        own_words="<script>alert(6)</script>",
        own_words_url="javascript:alert(7)",
        tags=("<b>bold</b>",),
        undergrad_quote="Undergrads \u202eok",
        undergrad_quote_url="data:text/html,<script>alert(8)</script>",
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=date(2026, 12, 1),
        email='x"><img src=x onerror=alert(9)>@example.edu',
    )


def hostile_items() -> list[Opportunity]:
    return [
        item(XSS_TITLE, score=9.0, deadline=date(2027, 1, 10), deadline_kind=DeadlineKind.REAL),
        item(
            "Evil Prof",
            type=OppType.LAB,
            contact_url="javascript:alert(1)",
            source_urls=("javascript:alert(3)",),
            score=0.8,
            profile=evil_profile(),
        ),
        item(SCRIPT_TITLE, score=7.0, deadline=date(2027, 2, 1), deadline_kind=DeadlineKind.REAL),
        item(
            "Email the lab",
            type=OppType.POSITION,
            deadline=date(2027, 1, 28),
            deadline_kind=DeadlineKind.PLACEHOLDER,
            score=6.0,
        ),
        item(
            "Old placeholder",
            type=OppType.POSITION,
            deadline=date(2026, 11, 1),
            deadline_kind=DeadlineKind.PLACEHOLDER,
            score=5.5,
        ),
        item("Missed it", deadline=date(2026, 12, 1), deadline_kind=DeadlineKind.REAL, score=5.2),
        item("Inbox only", source_urls=("inbox:msg-123",), score=5.0),
        item("Outside form", source_urls=("https://forms.gle/abc",), score=4.0),
        item(
            "Archived fellowship",
            deadline=date(2026, 10, 1),
            deadline_kind=DeadlineKind.REAL,
            status=Status.PAST,
        ),
        item("Unconfirmed, no date", deadline_kind=DeadlineKind.UNCONFIRMED, score=3.0),
    ]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def open_items(browser: Any, out: Path, items: list[Opportunity], **kw: Any) -> tuple[Loaded, Path]:
    site_kw = {k: kw.pop(k) for k in ("coverage", "failed", "warnings", "needs_check", "health")}
    site_kw = {k: v for k, v in site_kw.items() if v is not None}
    index = write(out, items, **site_kw)
    return open_url(browser, index.as_uri(), **kw), index


@pytest.fixture
def hostile(browser: Any, tmp_path: Path) -> Iterator[Loaded]:
    loaded, _ = open_items(
        browser,
        tmp_path,
        hostile_items(),
        coverage=[Coverage("Bad unit", "javascript:alert(10)", "failed", 0, "boom")],
        failed=["openalex: timeout"],
        warnings=["state backup made"],
        needs_check=[
            ("Handshake", "https://uchicago.joinhandshake.com"),
            ("Bad link", "javascript:alert(4)"),
        ],
        health=None,
    )
    ready(loaded.page)
    yield loaded
    loaded.context.close()


@pytest.fixture
def demo(browser: Any, tmp_path: Path) -> Iterator[Loaded]:
    loaded = open_url(browser, write_demo2(tmp_path / "site").as_uri())
    ready(loaded.page)
    yield loaded
    assert loaded.errors == []
    assert loaded.dialogs == []
    loaded.context.close()


@pytest.fixture
def opened(browser: Any) -> Iterator[Callable[..., Loaded]]:
    """Open a site written by the test; every page must end without errors or dialogs."""
    pages: list[Loaded] = []

    def go(out: Path, items: list[Opportunity], change: Any = None, **kw: Any) -> Loaded:
        index = write(out, items, **{k: kw.pop(k) for k in list(kw) if k in SITE_KW})
        if change is not None:
            patch_items(out, change)
        loaded = open_url(browser, index.as_uri(), **kw)
        ready(loaded.page)
        pages.append(loaded)
        return loaded

    yield go
    for loaded in pages:
        assert loaded.errors == []
        assert loaded.dialogs == []
        loaded.context.close()


SITE_KW = ("coverage", "failed", "warnings", "needs_check", "health")


def status_of(page: Any, title: str) -> str:
    cell = row(page, title).locator("td.status")
    return cell.inner_text().strip() if cell.count() else ""


def to_lenses(page: Any) -> None:
    """The smart-filter chips and the + new / edit links live on the New page's strip (reachable
    by its hash, not in the sidebar); People and Starred have no chips any more."""
    page.set_viewport_size({"width": 1920, "height": 900})  # wide: no editor link is squeezed out
    page.evaluate("location.hash = '#new'")
    page.wait_for_selector('#lens-strip .chip[data-lens=""]')


def by_title(items: list[Opportunity]) -> dict[str, Opportunity]:
    return {i.title: i for i in items}


# ---- security (hostile values) ----------------------------------------------------------------


def test_hostile_values_do_not_execute(hostile: Loaded) -> None:
    page = hostile.page
    details(page)  # the panel on Evil Prof, the only person
    assert page.locator("#detail .d-title").inner_text().endswith("Evil Prof")
    press(page, "3")
    page.wait_for_timeout(100)
    assert hostile.dialogs == []
    assert page.locator("img").count() == 0
    assert page.locator("#main b, #detail b").count() == 0
    # only theme.js, data.js and the page's own scripts
    assert page.locator("script").count() == 2 + len(SCRIPTS)
    assert row(page, XSS_TITLE).count() == 1
    assert hostile.errors == []


def test_app_ran_under_csp_from_file_url(hostile: Loaded) -> None:
    # D195: how old the data is, to the hour
    text = hostile.page.locator("#updated").text_content() or ""
    assert re.fullmatch(r"updated today \d{1,2}:\d\d [AP]M", text), text
    assert "Dec 17, 2026" in (hostile.page.locator("#updated").get_attribute("aria-label") or "")


def test_only_safe_links_become_anchors(hostile: Loaded) -> None:
    page = hostile.page
    details(page)
    evil = row(page, "Evil Prof")
    assert evil.locator("a").count() == 0  # no lab, page or email link: all unsafe
    for view in ("1", "2", "5"):
        press(page, view)
        anchors = page.eval_on_selector_all(
            "a", "els => els.map(a => [new URL(a.href).protocol, a.rel, a.target, a.textContent])"
        )
        for protocol, rel, target, _ in anchors:
            assert protocol in ("https:", "http:")
            assert rel == "noopener noreferrer"
            assert target == "_blank"
        texts = {a[3] for a in anchors}
        assert not {"Bad link", "Bad unit"} & texts
    press(page, "1")
    assert page.locator("a[href^='mailto:'], [data-address]").count() == 0
    assert page.locator("#detail .nolink", has_text="<img").count() == 1
    press(page, "3")
    assert row(page, "Inbox only").locator("a").count() == 0


def test_csp_blocks_inline_script(hostile: Loaded) -> None:
    page = hostile.page
    ran = page.evaluate(
        """() => { const s = document.createElement('script');
                   s.textContent = 'window.__inline = 1';
                   document.body.appendChild(s); return window.__inline === 1; }"""
    )
    assert ran is False
    page.wait_for_timeout(100)
    assert any("Content Security Policy" in e for e in hostile.errors)


def test_bidi_and_script_close_are_neutralised(hostile: Loaded) -> None:
    press(hostile.page, "3")
    body = hostile.page.locator("body").text_content() or ""
    assert "\u202e" not in body
    assert "Closing </script><script>alert(2)</script> evil title" in body


def test_hostile_saved_status_is_ignored(hostile: Loaded) -> None:
    page = hostile.page
    for value in (
        '{"version": 2, "items": {"x": "not an object"}}',
        "not json",
        '{"version": 2, "items": {"__proto__": {"level": "emailed"}}}',
        '{"version": 2, "items": {"x": {"follow": "<script>"}}}',
        '{"version": 2, "items": {"x": {"star": "yes"}}}',
        '{"version": 2, "items": {}, "lenses": [{"id": "a", "name": "", "topics": []}]}',
    ):
        page.evaluate(
            "([k, v]) => { localStorage.clear(); localStorage.setItem(k, v); }", [V2_KEY, value]
        )
        page.reload()
        ready(page)
        assert "could not be read" in msg(page), value
        assert page.locator("td.status[class*='lvl-']").count() == 0
    page.evaluate(f"localStorage.clear(); localStorage.setItem('{V1_KEY}', '{{\"x\": \"no\"}}')")
    page.reload()
    assert "could not be read" in msg(page)
    assert page.evaluate("({}).level") is None
    page.evaluate(
        f"localStorage.clear(); localStorage.setItem('{UI_KEY}', '{{\"followDays\": \"x\"}}')"
    )
    page.reload()  # a bad preference is ignored silently
    ready(page)
    assert hostile.errors == []


# ---- labels -----------------------------------------------------------------------------------


def test_placeholder_unconfirmed_and_past_dates_never_look_real(hostile: Loaded) -> None:
    page = hostile.page
    press(page, "3")
    placeholder = row(page, "Email the lab")
    assert placeholder.locator("td.date").inner_text() == "not announced"
    assert placeholder.locator("td.left").inner_text() == ""
    # a placeholder is never overdue nor past, even when its date has gone by
    old = row(page, "Old placeholder")
    assert old.locator("td.date").inner_text() == "not announced"
    assert "is-grey" not in (old.get_attribute("class") or "")
    assert row(page, "Unconfirmed, no date").locator("td.date").inner_text() == "not announced"
    missed = row(page, "Missed it")
    assert missed.locator("td.left").inner_text() == "passed"
    assert "is-grey" in (missed.get_attribute("class") or "")
    assert missed.locator("td.left").evaluate("e => getComputedStyle(e).color") != RED
    # past and archived ones are greyed and last, never hidden
    assert programs_shown(page)[-2:] == ["Archived fellowship", "Missed it"] or set(
        programs_shown(page)[-2:]
    ) == {"Archived fellowship", "Missed it"}
    missed.locator("td.program").click()
    details(page)
    assert "apply by" in detail(page) and " · passed" in detail(page)


def test_issues_link_to_coverage(hostile: Loaded) -> None:
    page = hostile.page
    # the Coverage page has no sidebar entry any more: its issue count is a row on Settings
    # ("Data & refresh"), and Enter on it opens the report
    assert not page.locator("#issues").is_visible()
    press(page, ",")
    issues = page.locator('#panel-settings tr[data-key="coverage"]')
    # DESIGN 50: Coverage's words (a failed unit and a failed source, then the warning)
    assert "2 failed · 1 warning" in issues.inner_text()
    issues.locator("td").first.click()
    press(page, "Enter")
    assert page.locator("body").get_attribute("data-tab") == "coverage"
    body = page.locator("#panel-coverage").text_content() or ""
    assert "openalex: timeout" in body and "state backup made" in body
    assert page.locator("#panel-coverage a", has_text="Handshake").count() == 1
    assert page.locator("#panel-coverage a", has_text="Bad link").count() == 0


def test_no_issues_link_when_nothing_to_report(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    page = opened(tmp_path, [item("Plain")]).page
    assert not page.locator("#issues").is_visible()


def test_feed_health_is_shown_on_coverage_but_is_not_an_issue(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    line = "2 pages need a human click — run `atelier unblock`"
    shown = "2 pages need a human click — run `atlr unblock`"  # D200: the name you type
    page = opened(tmp_path, [item("Plain")], health=[line]).page
    assert not page.locator("#issues").is_visible()
    press(page, ",")
    # feed health is not an issue: the Settings row reads no issues
    assert "no issues" in page.locator('#panel-settings tr[data-key="coverage"]').inner_text()
    page.evaluate("location.hash = '#coverage'")
    heading = page.locator("#panel-coverage tr.grp", has_text="Waiting for you")
    assert heading.count() == 1 and heading.locator(".urgent").count() == 0
    assert shown in (page.locator("#panel-coverage").text_content() or "")


def test_items_from_an_archived_copy_say_so(opened: Callable[..., Loaded], tmp_path: Path) -> None:
    archived = item(
        "Archived fellowship",
        deadline=date(2027, 1, 9),
        deadline_kind=DeadlineKind.UNCONFIRMED,
        source_snapshot=date(2026, 11, 20),
    )
    page = opened(tmp_path, [archived, item("Live fellowship")], state=None).page
    press(page, "3")
    cell = row(page, "Archived fellowship").locator("td.program")
    assert cell.get_attribute("title") is None  # v7: no hover tooltips; the panel says it
    # the "?" became the dotted underline and then (v9) a "~" drawn before the date (.unc)
    assert row(page, "Archived fellowship").locator("td.date").inner_text() == "Jan 9"
    assert row(page, "Archived fellowship").locator("td.date .unc").count() == 1
    cell.click()
    details(page)
    text = detail(page)
    assert "From an archived copy of 2026-11-20 (unconfirmed)." in text
    assert text.count("archived copy") == 1  # v9: said in the Date block, not again in Marks


def test_items_from_a_saved_copy_say_so(opened: Callable[..., Loaded], tmp_path: Path) -> None:
    saved = item(
        "Saved fellowship",
        deadline=date(2027, 1, 9),
        deadline_kind=DeadlineKind.UNCONFIRMED,
        source_snapshot=date(2026, 12, 16),
        saved_copy=True,
    )
    page = opened(tmp_path, [saved], state=None).page
    press(page, "3")
    cell = row(page, "Saved fellowship").locator("td.program")
    assert cell.get_attribute("title") is None  # v7: no hover tooltips; the panel says it
    cell.click()
    details(page)
    text = detail(page)
    assert "From your saved copy, 2026-12-16 (unconfirmed)." in text
    assert "archived copy" not in text


def test_disagreeing_sources_from_the_model_are_listed(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    claims = (
        DeadlineClaim(
            date(2027, 1, 26),
            DeadlineKind.REAL,
            "Priority Deadline: January 26, 2027",
            "https://careeradvancement.uchicago.edu/key-dates/",
            "Career Advancement key dates",
        ),
        DeadlineClaim(
            date(2027, 1, 28),
            DeadlineKind.UNCONFIRMED,
            "Priority deadline: January 28, 2027",
            "https://ccrf.uchicago.edu/commons-summer",
            "ai-discovery",
        ),
    )
    commons = item(
        "Commons Summer",
        deadline=date(2027, 1, 26),
        deadline_kind=DeadlineKind.UNCONFIRMED,
        deadline_claims=claims,
    )
    page = opened(tmp_path, [commons], state=None).page
    press(page, "3")
    row(page, "Commons Summer").locator("td.program").click()
    details(page)
    text = detail(page)
    assert "Jan 26, 2027 · Career Advancement key dates" in text
    assert "Jan 28, 2027 (unconfirmed) · ai-discovery" in text
    hrefs = page.locator("#detail li.claim a").evaluate_all("as => as.map(a => a.href)")
    assert hrefs == [c.url for c in claims]


def wide(page: Any) -> None:
    """Below about 1700 who can apply has no column of its own: its words follow the title, as far as
    they fit (DESIGN 57, 61; ledger D103)."""
    page.set_viewport_size({"width": 1920, "height": 900})


def test_limits_read_only_and_preferences_read_as_stated(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    tags = (
        "2nd–3rd years",
        "preferred: biology majors",
        "not open to: 4th years",
        "open to international students",
        "US citizenship not required",
        "neuroscience majors",
    )
    commons = item("Commons Summer", restrictions=tags, deadline=date(2027, 2, 1))
    page = opened(tmp_path, [commons], state=None).page
    wide(page)
    press(page, "3")
    who = row(page, "Commons Summer").locator("td.who .tag").all_inner_texts()
    # the class-year limit is the year tag (and greys the row); the rest as the pipeline wrote
    # them, limits with "only:" and preferences, exclusions and openings as stated
    assert who == [
        "✕ only: 2nd–3rd years",
        "preferred: biology majors",
        "not open to: 4th years",
        "open to international students",
        "US citizenship not required",
        "only: neuroscience majors",
    ]
    assert "is-grey" in (row(page, "Commons Summer").get_attribute("class") or "")
    row(page, "Commons Summer").locator("td.program").click()
    details(page)
    items = page.locator("#detail .d-sec", has_text="Who can apply").locator("li").all_inner_texts()
    assert items == ["only: 2nd–3rd years", *tags[1:5], "only: neuroscience majors"]


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("Prioritizes first and second years… open to all", "✓ 1st-years eligible"),
        ("Encouraged to apply after second or third year", None),
        ("Open to rising juniors and seniors", None),
        ("Not open to first-year students", None),
        ("Faculty mentor needed for all applicants", None),
        ("Open to first-year students", "✓ 1st-years eligible"),
        ("First years welcome", "✓ 1st-years eligible"),
        ("Open to all students except first-years", None),
        ("No first-year students", None),
        ("Selection on a first-come, first-served basis", None),
        ("first-years never eligible", None),
        ("first-year students should apply to Commons Start instead", None),
        ("Open to all students other than first-years", None),
    ],
)
def test_untagged_free_text_reads_as_stated_never_as_a_limit(
    opened: Callable[..., Loaded], tmp_path: Path, text: str, first: str | None
) -> None:
    # only the pipeline's tags become "✕" or "only:"; a listing's own words are shown as
    # stated, and nothing hides or greys the row (the student shoots their shot)
    program = item("Free text award", restrictions=(text,), deadline=date(2027, 2, 1))
    page = opened(tmp_path, [program], state=None).page
    wide(page)
    press(page, "3")
    r = row(page, "Free text award")
    who = r.locator("td.who .tag").all_inner_texts()
    if "mentor" in text:  # v7: the mentor rule has its own column instead of a tag
        assert who == ([first] if first else [])
        assert r.locator("td.mentor").inner_text() == "yes"
    else:
        assert who == ([first] if first else []) + [text]
    assert "is-grey" not in (r.get_attribute("class") or "")
    r.locator("td.program").click()
    details(page)
    lis = page.locator("#detail .d-sec", has_text="Who can apply").locator("li").all_inner_texts()
    assert lis == [text]


@pytest.mark.parametrize(
    ("tags", "who"),
    [
        (("1st–2nd years", "preferred: 1st–2nd years"), ["✓ 1st-years eligible"]),
        (("1st–3rd years", "1st–4th years"), ["✓ 1st-years eligible"]),
        (("3rd–4th years", "3rd years"), ["✕ only: 3rd–4th years"]),
        # readings that disagree on first-years are both shown, in either order
        (("3rd–4th years", "1st–4th years"), ["✕ only: 3rd–4th years", "only: 1st–4th years"]),
        (("1st–4th years", "3rd–4th years"), ["✓ 1st-years eligible", "only: 3rd–4th years"]),
        (
            ("preferred: 3rd–4th years", "preferred: 1st–2nd years"),
            ["✓ 1st-years eligible", "preferred: 3rd–4th years"],
        ),
        (
            ("preferred: 3rd–4th years", "not open to: 1st years"),
            ["✕ not 1st-years", "preferred: 3rd–4th years"],
        ),
    ],
)
def test_one_class_year_reading_is_shown_once(
    opened: Callable[..., Loaded], tmp_path: Path, tags: tuple[str, ...], who: list[str]
) -> None:
    program = item("Twice tagged award", restrictions=tags, deadline=date(2027, 2, 1))
    page = opened(tmp_path, [program], state=None).page
    wide(page)
    press(page, "3")
    assert row(page, "Twice tagged award").locator("td.who .tag").all_inner_texts() == who


@pytest.mark.parametrize(
    ("tags", "grey"),
    [
        (("3rd–4th years", "1st–4th years"), False),
        (("3rd–4th years", "preferred: 1st–2nd years"), False),
        (("3rd–4th years", "not open to: 1st years"), True),
        (("3rd–4th years",), True),
    ],
)
def test_a_row_is_never_greyed_when_a_reading_lets_first_years_in(
    opened: Callable[..., Loaded], tmp_path: Path, tags: tuple[str, ...], grey: bool
) -> None:
    program = item("Twice tagged award", restrictions=tags, deadline=date(2027, 2, 1))
    page = opened(tmp_path, [program], state=None).page
    press(page, "3")
    r = row(page, "Twice tagged award")
    assert ("is-grey" in (r.get_attribute("class") or "")) is grey


@pytest.mark.parametrize(
    ("tag", "shown", "grey"),
    [
        ("1st–4th years", "✓ 1st-years eligible", False),
        ("1st, 3rd years", "✓ 1st-years eligible", False),
        ("3rd–4th years", "✕ only: 3rd–4th years", True),
        ("not open to: 4th years", "✓ 1st-years eligible", False),
        ("not open to: 1st years", "✕ not 1st-years", True),
        ("preferred: 1st–2nd years", "✓ 1st-years eligible", False),
        ("preferred: 3rd–4th years", "preferred: 3rd–4th years", False),
    ],
)
def test_class_year_tags_decide_first_year_eligibility(
    opened: Callable[..., Loaded], tmp_path: Path, tag: str, shown: str, grey: bool
) -> None:
    program = item(
        "Tagged award",
        restrictions=(tag,),
        deadline=date(2026, 12, 20),
        deadline_kind=DeadlineKind.REAL,
    )
    state = {"version": 2, "items": {program.id: {"star": True}}, "manual": []}
    page = opened(tmp_path, [program], state=state).page
    wide(page)
    press(page, "3")
    r = row(page, "Tagged award").last  # its place in the table (D038: a star stands twice)
    assert r.locator("td.who .tag").first.inner_text() == shown
    assert ("is-grey" in (r.get_attribute("class") or "")) is grey
    # (the per-row red "closing soon" pill, shown only when you can apply, is gone: date group
    # headers replaced it and group the row by date alone, so only the grey is checked)


def test_disagreeing_sources_are_listed_in_the_panel(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    fellowship = item(
        "Two-date fellowship", deadline=date(2027, 2, 1), deadline_kind=DeadlineKind.REAL
    )

    def claims(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] == "Two-date fellowship":
                i["deadline_claims"] = [
                    {
                        "deadline": "2027-02-01",
                        "kind": "real",
                        "source": "College page",
                        "url": "https://college.uchicago.edu/a",
                        "quote": "Apply by Feb 1",
                    },
                    {
                        "deadline": "2027-02-15",
                        "kind": "unconfirmed",
                        "source": "Department page",
                        "url": "javascript:alert(1)",
                        "quote": "<b>Feb 15</b>",
                    },
                ]

    page = opened(tmp_path, [fellowship], change=claims).page
    press(page, "3")
    row(page, "Two-date fellowship").locator("td.program").click()
    details(page)
    assert "Official sources disagree; the earliest date is shown as the safe one:" in detail(page)
    lines = page.locator("#detail li.claim").all_inner_texts()
    assert lines[0].startswith("Feb 1, 2027 · College page · source page")
    assert "Apply by Feb 1" in lines[0]
    assert lines[1].startswith("Feb 15, 2027 (unconfirmed) · Department page")
    assert page.locator("#detail li.claim a").count() == 1  # the javascript: one stays text
    assert page.locator("#detail b").count() == 0


def test_link_check_marks_show_in_the_table_and_the_panel(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    profile = replace(
        evil_profile(),
        lab_url="https://lab.example.edu/",
        email="prof@example.edu",
        summary="Studies protein folding.",
        tags=("biophysics",),
    )
    people = [
        item(
            "Broken Prof",
            type=OppType.LAB,
            contact_url="https://dept.example.edu/broken",
            profile=profile,
            link_status=(
                ("https://lab.example.edu/", "broken"),
                ("https://dept.example.edu/broken", "suspect"),
            ),
        ),
        item(
            "Blocked Prof",
            type=OppType.LAB,
            contact_url="https://dept.example.edu/blocked",
            profile=replace(profile, lab_url=None),
            link_status=(("https://dept.example.edu/blocked", "bot_blocked"),),
        ),
        item(
            "Moved Prof",
            type=OppType.LAB,
            contact_url="https://dept.example.edu/moved",
            profile=replace(profile, lab_url=None),
            link_status=(("https://dept.example.edu/moved", "wrong_landing"),),
        ),
    ]
    page = opened(tmp_path, people, state=None).page
    lab = row(page, "Broken Prof").locator("a.slot-lab, .slot-lab a")
    assert "lk-broken" in (lab.get_attribute("class") or "")
    assert "line-through" in lab.evaluate("e => getComputedStyle(e).textDecorationLine")
    assert lab.get_attribute("aria-label") == "lab, broken (failed on two checks)"
    assert lab.get_attribute("title") is None
    suspect = row(page, "Broken Prof").locator(".slot-page a")
    assert suspect.locator(".lk-mark").inner_text() == "?"
    blocked = row(page, "Blocked Prof").locator(".slot-page a")
    assert blocked.locator(".lk-mark").inner_text() == "*"
    assert "may need a browser" in (blocked.get_attribute("aria-label") or "")
    assert row(page, "Moved Prof").locator(".slot-page a .lk-mark").inner_text() == "?"
    go_to(page, "Blocked Prof")
    details(page)
    assert "(may need a browser)" in (page.locator("#detail .lk-note").first.inner_text())
    go_to(page, "Broken Prof")
    assert page.locator("#detail a.lk-broken").count() == 1


def test_only_strict_email_addresses_are_offered_to_copy(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    """Nothing rides along with a scraped address (?bcc=, &body=, %0A, spaces), and none is a mail link
    (DESIGN 62)."""
    people = []
    for n, email in enumerate(
        [
            "okafor@example.edu",
            "okafor@example.edu?bcc=spy@evil.example",
            "a@b.edu&body=hi",
            "a b@c.edu",
            "a@b.edu%0Abcc:x@y.z",
            "a@b.edu#x",
        ]
    ):
        profile = replace(evil_profile(), email=email, lab_url="https://lab.example.edu/")
        people.append(
            item(
                f"Prof {n}",
                type=OppType.LAB,
                score=0.9 - n / 100,
                profile=profile,
                source_urls=(f"https://x.edu/{n}",),
            )
        )
    page = opened(tmp_path, people, state=None).page
    offered = page.eval_on_selector_all("[data-address]", "bs => bs.map(b => b.dataset.address)")
    assert offered == ["okafor@example.edu"]
    go_to(page, "Prof 1")
    details(page)
    assert page.locator("#detail .nolink", has_text="@").inner_text() == (
        "okafor@example.edu?bcc=spy@evil.example"
    )
    assert page.locator("a[href^='mailto:'], #detail [data-address]").count() == 0


# ---- the default view, not profiled yet -------------------------------------------------------


def unprofiled(page: Any) -> list[str]:
    result: list[str] = page.evaluate(
        """() => (window.ATELIER_DATA.items || []).filter(i => i.type === 'lab' && !i.profile)
          .map(i => i.title)"""
    )
    return result


def test_not_profiled_yet_is_one_folded_row_that_enter_opens(demo: Loaded) -> None:
    page = demo.page
    folded = unprofiled(page)
    assert len(folded) >= 4
    fold = page.locator("#panel-people tr.fold-row")
    assert (
        fold.inner_text()
        == f"▸ {len(folded)} not profiled yet · research unknown · Enter lists them"
    )
    assert not set(folded) & set(names(page))
    # the fold sits after everyone else and before the greyed rows
    keys = page.locator("#panel-people tbody tr[data-nav]").evaluate_all(
        "rs => rs.map(r => r.dataset.key)"
    )
    assert keys[-1] == "fold:unprofiled"
    details(page)  # open beside the list, it follows the cursor onto the fold
    go_to_fold(page)
    assert "atlr profile" in detail(page)
    press(page, "Enter")
    assert fold.inner_text().startswith(f"▾ {len(folded)} not profiled yet")
    assert set(folded) <= set(names(page))
    assert sel(page)["key"] == "fold:unprofiled"
    undo(page)
    assert not set(folded) & set(names(page))
    # a search lists them inline
    page.locator("#search").fill("Gerlinde")
    assert names(page) == ["Gerlinde Nair"]
    assert page.locator("#panel-people tr.fold-row", has_text="not profiled yet").count() == 0


def go_to_fold(page: Any) -> None:
    press(page, "Home")
    for _ in range(80):
        if sel(page)["key"] == "fold:unprofiled":
            return
        press(page, "ArrowDown")
    raise AssertionError("no fold row")


def test_tracked_or_not_for_me_unprofiled_people_are_never_folded_away(demo: Loaded) -> None:
    page = demo.page
    i = ids()
    seed(
        page,
        {
            "version": 2,
            "items": {
                i["Gerlinde Nair"]: {"star": True, "star_at": iso_days_ago(1)},
                i["Halvard Tanabe"]: {"nfm": True},
                i["Jorund Whitfield"]: {"note": "met at the fair"},
            },
        },
    )
    ready(page)
    shown = names(page)
    assert {"Gerlinde Nair", "Jorund Whitfield"} <= set(shown)
    # v18: not doing is never in the "not profiled" fold: it has its own, at the foot
    assert "Halvard Tanabe" not in shown
    page.click("#panel-people tr.nd-fold td")
    assert "Halvard Tanabe" in names(page)
    # v20: "starred first" is on by default for people, and saved in prefs
    assert names(page)[0] == "Gerlinde Nair"  # starred: pinned to the top
    assert "is-grey" in (row(page, "Halvard Tanabe").get_attribute("class") or "")
    fold = page.locator("#panel-people tr[data-key='fold:unprofiled']").inner_text()
    assert fold.startswith(f"▸ {len(unprofiled(page)) - 3} not profiled yet")


def test_unprofiled_people_stay_under_a_lens(demo: Loaded) -> None:
    page = demo.page
    # People has no chips or [ ] keys now; a focus set on the New page still applies there
    to_lenses(page)
    press(page, "]")
    page.evaluate("location.hash = '#people'")
    assert page.locator("#panel-people tr.fold-row").count() == 1
    page.evaluate("location.hash = '#new'")
    press(page, "]", "]", "]")
    page.evaluate("location.hash = '#people'")
    assert page.locator("#panel-people tr.fold-row").count() == 1


# ---- tracking ---------------------------------------------------------------------------------


def test_status_cycles_with_dates_wraps_to_blank_and_undo_restores(demo: Loaded) -> None:
    page = demo.page
    maya = ids()["Madoc Okafor"]
    go_to(page, "Madoc Okafor")
    press(page, "s")
    assert status_of(page, "Madoc Okafor") == "drafted today"
    assert stored_items(page)[maya]["dates"]["interested"].startswith("2026-12-17T18:00:00")
    press(page, "s", "s")
    assert status_of(page, "Madoc Okafor") == "✓ replied today"
    assert set(stored_items(page)[maya]["dates"]) == {"interested", "emailed", "replied"}
    page.reload()
    ready(page)
    assert status_of(page, "Madoc Okafor") == "✓ replied today"
    go_to(page, "Madoc Okafor")
    press(page, "s")  # the fourth stage (meeting) comes after replied
    assert stored_items(page)[maya]["level"] == "meeting"
    press(page, "s")  # wraps to blank: no stale dates left
    assert maya not in stored_items(page)
    # (the status column is only drawn while someone has a status, and the lab's word moved to
    # the undergrads column, so a blank status is simply no record)
    undo(page)
    assert set(stored_items(page)[maya]["dates"]) == {
        "interested",
        "emailed",
        "replied",
        "meeting",
    }
    details(page)
    assert (
        "drafted Dec 17, 2026 · sent Dec 17, 2026 · replied Dec 17, 2026 · meeting Dec 17, 2026"
    ) in detail(page)


def test_enter_on_the_status_cell_and_the_panel_buttons_set_it(demo: Loaded) -> None:
    page = demo.page
    go_to(page, "Madoc Okafor")
    press(page, "s")  # the status column is drawn once someone has a status
    go_to(page, "Azra Lindqvist")
    go_col(page, "status")
    press(page, "Enter")
    assert status_of(page, "Azra Lindqvist") == "drafted today"
    details(page)
    page.locator('#detail [data-act="set-status"][data-value="replied"]').click()
    assert stored_items(page)[ids()["Azra Lindqvist"]]["level"] == "replied"
    assert page.locator('#detail [data-act="set-status"].on').inner_text() == "replied"
    page.locator('#detail [data-act="set-status"][data-value=""]').click()
    assert ids()["Azra Lindqvist"] not in stored_items(page)


def test_application_status_cycles_on_deadlines(demo: Loaded) -> None:
    page = demo.page
    press(page, "3")
    go_to(page, COMMONS)
    # v8: on the To do page an application moves not started → working → submitted → result
    # P4 (DESIGN.md 36): with one stage among the programs the stage column is left out and
    # the words follow the title, whole
    for want in ("working", "submitted", "result"):
        press(page, "s")
        assert page.locator("#panel-deadlines th[data-col=status]").count() == 0
        cell = page.locator(
            "#panel-deadlines td.program", has=page.locator(".pt", has_text=COMMONS)
        )
        stage = cell.locator(".ps").inner_text()
        assert stage.lstrip(" ·").startswith(want)
    press(page, "s")
    assert ids()[COMMONS] not in stored_items(page)
    undo(page)
    assert stored_items(page)[ids()[COMMONS]]["app"] == "decision"


def test_not_doing_stays_at_the_foot_under_every_sort_and_survives_reload(demo: Loaded) -> None:
    page = demo.page
    # the status column (and its header) is drawn once someone has a status
    seed(page, {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "emailed"}}})
    ready(page)
    go_to(page, "Azra Lindqvist")
    press(page, "d")
    page.click("#panel-people tr.nd-fold td")  # v18: listed under the Not doing fold

    def last_two() -> list[str | None]:
        keys: list[str | None] = page.evaluate(
            "() => [...document.querySelectorAll('#panel-people tbody tr[data-nav]')]"
            ".slice(-2).map(r => r.dataset.key)"
        )
        return keys

    assert last_two()[0] == "fold:notdoing" and names(page)[-1] == "Azra Lindqvist"
    for key in ("name", "dept", "status"):
        page.click(f"#panel-people th.h-{key}")
        assert names(page)[-1] == "Azra Lindqvist", key
        page.click(f"#panel-people th.h-{key}")
        assert names(page)[-1] == "Azra Lindqvist", key
    page.reload()
    ready(page)
    assert "Azra Lindqvist" not in names(page)
    assert page.locator("#panel-people tr.nd-fold").count() == 1
    press(page, "3")
    go_to(page, COMMONS)
    press(page, "d")
    later = page.evaluate(
        "() => { const out = []; let p = document.querySelector('#panel-deadlines tr.grp-later');"
        " for (p = p.nextElementSibling; p && !p.classList.contains('grp'); "
        "p = p.nextElementSibling) { const t = p.querySelector('td.program');"
        " if (t) out.push(t.textContent); } return out; }"
    )
    assert COMMONS not in later
    assert page.locator("#panel-deadlines tr.nd-fold td").inner_text().startswith("▸ Not doing (1)")


def test_inline_note_saves_on_enter_and_esc_and_is_searchable(demo: Loaded) -> None:
    page = demo.page
    maya = ids()["Madoc Okafor"]
    go_to(page, "Madoc Okafor")
    press(page, "n")
    assert page.evaluate("document.activeElement.id") == "note-editor"
    page.keyboard.type("first line")
    press(page, "Shift+Enter")
    page.keyboard.type("zebra second")
    press(page, "Enter")
    assert stored_items(page)[maya]["note"] == "first line\nzebra second"
    assert "Note saved." in msg(page)
    assert sel(page)["focus"]
    assert row(page, "Madoc Okafor").locator("td.notes").inner_text() == "✎"
    press(page, "n")
    page.keyboard.type(" more")
    press(page, "Escape")
    assert stored_items(page)[maya]["note"] == "first line\nzebra second more"
    page.locator("#search").fill("zebra")
    assert names(page) == ["Madoc Okafor"]
    page.locator("#search").fill("")
    press(page, "Enter")
    go_to(page, "Madoc Okafor")
    details(page)
    assert "first line\nzebra second more" in page.locator("#detail .note-full").inner_text()


def test_undo_and_redo_status_not_for_me_note_and_star(demo: Loaded) -> None:
    page = demo.page
    maya = ids()["Madoc Okafor"]
    go_to(page, "Madoc Okafor")
    press(page, "s", "d")
    page.click("#panel-people tr.nd-fold td")  # v18: d folded her into Not doing
    go_to(page, "Madoc Okafor")
    press(page, "x")
    go_to(page, "Madoc Okafor")
    press(page, "n")
    page.keyboard.type("hi")
    press(page, "Enter")
    rec = stored_items(page)[maya]
    assert rec["level"] == "interested" and rec["nfm"] and rec["star"] and rec["note"] == "hi"
    undo(page)
    assert "note" not in stored_items(page)[maya]
    assert msg(page) == "Undid: note."
    undo(page)
    assert "star" not in stored_items(page)[maya]
    undo(page)
    assert "nfm" not in stored_items(page)[maya]
    undo(page)
    assert maya not in stored_items(page)
    undo(page)
    assert msg(page) == "Nothing to undo."
    redo(page)
    redo(page)
    assert stored_items(page)[maya]["nfm"] is True
    assert msg(page) == "Redid: not doing."


def test_undo_covers_search_sort_lens_and_pin(demo: Loaded) -> None:
    page = demo.page
    page.locator("#search").fill("quantum")
    press(page, "Enter")
    few = len(names(page))
    page.click("#panel-people th.h-dept")
    press(page, "p")
    assert "[ ] starred first" in page.inner_text("#pin")
    undo(page)
    assert "[x] starred first" in page.inner_text("#pin")  # v20: on by default
    undo(page)
    assert "department" not in page.inner_text("#sort")
    assert len(names(page)) == few
    undo(page)
    assert page.locator("#search").input_value() == ""


def test_undo_covers_the_focus_on_new(demo: Loaded) -> None:
    page = demo.page
    page.evaluate("location.hash = '#new'")  # the chip strip is only on New now
    page.wait_for_selector("#lens-strip .chip.on")
    press(page, "]")
    assert page.locator("#lens-strip .chip.on").get_attribute("data-lens") != ""
    undo(page)
    assert page.locator("#lens-strip .chip.on").get_attribute("data-lens") == ""


def test_letter_accelerators_and_text_fields_ignore_them(demo: Loaded) -> None:
    page = demo.page
    first = sel(page)["key"]
    press(page, "d")
    assert stored_items(page)[first]["nfm"] is True
    undo(page)
    assert stored_items(page) == {}
    press(page, "/")
    page.keyboard.type("x d n 2 s")
    assert page.locator("#search").input_value() == "x d n 2 s"
    assert stored_items(page) == {}
    assert page.evaluate("document.body.dataset.tab") == "people"
    page.locator("#search").fill("")
    press(page, "Escape", "n")
    assert page.evaluate("document.activeElement.id") == "note-editor"
    page.keyboard.type("e l x a 1")
    press(page, "Enter")
    assert stored_items(page)[first]["note"] == "e l x a 1"
    press(page, "3")
    assert page.evaluate("document.body.dataset.tab") == "deadlines"


# ---- copy -------------------------------------------------------------------------------------


def copied(page: Any) -> list[str]:
    result: list[str] = page.evaluate("window.__copied")
    return result


def test_cmd_c_copies_the_name_of_the_current_row(demo: Loaded) -> None:
    page = demo.page
    go_to(page, "Madoc Okafor")
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(50)
    assert copied(page)[-1] == "Madoc Okafor"
    assert msg(page) == "Copied the name."
    press(page, "3")
    go_to(page, COMMONS)
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(50)
    assert copied(page)[-1] == COMMONS


def test_cmd_c_on_chosen_programs_lists_date_and_link(demo: Loaded) -> None:
    page = demo.page
    press(page, "3")
    go_to(page, COMMONS)
    press(page, "Shift+ArrowDown")
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(50)
    first = copied(page)[-1].split("\n")[0]
    assert first.startswith(COMMONS + " — Deadline Feb 1, 2027 — https://")


def test_selected_text_is_left_to_the_browser(demo: Loaded) -> None:
    page = demo.page
    page.evaluate(
        """() => { const r = document.createRange();
          r.selectNodeContents(document.querySelector('#panel-people td.name'));
          getSelection().removeAllRanges(); getSelection().addRange(r); }"""
    )
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(50)
    assert copied(page) == []


def test_copy_falls_back_when_the_clipboard_api_refuses(browser: Any, tmp_path: Path) -> None:
    refuse = (
        "Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {"
        " writeText: () => Promise.reject(new Error('denied')) } });"
        " window.__fallback = []; document.addEventListener('copy', (e) =>"
        " setTimeout(() => window.__fallback.push(1)));"
    )
    loaded = open_url(browser, write_demo2(tmp_path / "site").as_uri(), init=refuse)
    page = loaded.page
    ready(page)
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(100)
    assert page.evaluate("window.__fallback.length") == 1
    assert "Copied" in msg(page)
    assert loaded.errors == []
    loaded.context.close()


# ---- entries of your own ----------------------------------------------------------------------


def add_entry(page: Any, title: str, kind: str = "person", url: str = "", note: str = "") -> None:
    click_more(page, "+ add entry")
    page.fill("#entry-title", title)
    page.check(f"input[name='entry-kind'][value='{kind}']")
    page.fill("#entry-url", url)
    page.fill("#entry-note", note)
    page.click("#entry-save")


def test_add_entry_dialog_with_arrows_and_enter_only(demo: Loaded) -> None:
    page = demo.page
    page.locator("#more").focus()
    # ⋯ menu: export, import…, appearance, then + add entry last
    press(page, "Enter", "End", "Enter")
    assert page.evaluate("document.activeElement.id") == "entry-title"
    page.keyboard.type("Summer grant from the zoo")
    press(page, "ArrowDown")
    assert page.evaluate("document.activeElement.name") == "entry-kind"
    press(page, "ArrowRight", "ArrowRight")  # person -> position -> funding
    assert page.evaluate("document.activeElement.value") == "funding"
    press(page, "ArrowDown")
    assert page.evaluate("document.activeElement.id") == "entry-due"  # DESIGN 57 (D135)
    page.keyboard.type("jan 5")
    assert page.inner_text("#entry-due-said") == "Tue, Jan 5"
    press(page, "ArrowDown")
    page.keyboard.type("https://zoo.example.org/grant")
    press(page, "ArrowDown")
    page.keyboard.type("line one")
    press(page, "Enter")
    page.keyboard.type("line two")
    press(page, "ArrowUp", "ArrowUp")
    assert page.evaluate("document.activeElement.id") == "entry-url"
    press(page, "ArrowDown", "ArrowDown", "ArrowDown")
    assert page.evaluate("document.activeElement.id") == "entry-save"
    press(page, "ArrowDown")
    assert page.evaluate("document.activeElement.id") == "entry-cancel"
    press(page, "ArrowUp", "Enter")
    assert page.locator("#entry").is_hidden()
    entry = stored(page)["manual"][0]
    assert (entry["title"], entry["kind"], entry["url"]) == (
        "Summer grant from the zoo",
        "funding",
        "https://zoo.example.org/grant",
    )
    assert stored_items(page)[entry["id"]]["note"] == "line one\nline two"
    assert stored_items(page)[entry["id"]]["due"] == "2027-01-05"
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    assert sel(page)["key"] == entry["id"]


def test_add_entry_rejects_unsafe_links_and_esc_cancels(demo: Loaded) -> None:
    page = demo.page
    add_entry(page, "Evil", url="javascript:alert(1)")
    assert page.locator("#entry").is_visible()
    assert "Links must be web" in page.inner_text("#entry-error")
    press(page, "Escape")
    assert page.locator("#entry").is_hidden()
    assert stored(page) is None or stored(page)["manual"] == []


def test_person_entry_edit_delete_and_undo(demo: Loaded) -> None:
    page = demo.page
    add_entry(page, "Dr. Rivera (career fair)", "person", "https://rivera.example.org", "met her")
    assert page.evaluate("document.body.dataset.tab") == "people"
    r = row(page, "Dr. Rivera (career fair)")
    assert r.locator("td.dept").inner_text() == "added by you"
    assert r.locator("td.research").inner_text() == "met her"
    details(page)
    assert "added by you Dec 17, 2026 · person" in detail(page)
    page.locator('#detail [data-act="edit-manual"]').click()
    page.fill("#entry-title", "Dr. Rivera")
    page.click("#entry-save")
    assert row(page, "Dr. Rivera").count() == 1
    page.locator('#detail [data-act="delete-manual"]').click()
    assert row(page, "Dr. Rivera").count() == 0
    assert stored(page)["manual"] == []
    undo(page)
    assert row(page, "Dr. Rivera").count() == 1


def test_imported_manual_entry_with_a_hostile_url_stays_inert(demo: Loaded, tmp_path: Path) -> None:
    page = demo.page
    f = tmp_path / "evil.json"
    f.write_text(
        json.dumps(
            {
                "format": "atelier-status",
                "version": 2,
                "items": {},
                "manual": [
                    {
                        "id": "manual:evil",
                        "title": XSS_TITLE,
                        "kind": "person",
                        "url": "javascript:alert(1)",
                        "added": "2026-12-01T10:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    import_file(page, f)
    r = row(page, XSS_TITLE)
    assert r.count() == 1
    assert r.locator("a").count() == 0
    assert page.locator("img").count() == 0


def test_a_saved_mail_link_is_an_address_to_copy_and_a_bad_escape_renders(
    demo: Loaded, tmp_path: Path
) -> None:
    """decodeURIComponent throws on a lone %E0; the page must fall back to the raw text
    instead of failing every render after the entry is saved. The link itself never opens (DESIGN 62)."""
    page = demo.page
    f = tmp_path / "bad-escape.json"
    f.write_text(
        json.dumps(
            {
                "format": "atelier-status",
                "version": 2,
                "items": {},
                "manual": [
                    {
                        "id": "manual:esc",
                        "title": "Escaped Person",
                        "kind": "person",
                        "url": "mailto:a%E0@x.edu",
                        "added": "2026-12-01T10:00:00Z",
                    },
                    {
                        "id": "manual:mail",
                        "title": "Mailed Person",
                        "kind": "person",
                        "url": "mailto:fake.person%40example.edu",
                        "added": "2026-12-01T10:00:00Z",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    import_file(page, f)
    assert row(page, "Escaped Person").locator(".cell-link").count() == 0
    mailed = row(page, "Mailed Person").locator("[data-address]")
    assert mailed.get_attribute("data-address") == "fake.person@example.edu"
    go_to(page, "Mailed Person")
    press(page, "l")
    assert msg(page) == "This row has no link."
    assert page.locator("a[href^='mailto:']").count() == 0
    page.reload()
    ready(page)
    assert row(page, "Escaped Person").count() == 1


@pytest.mark.parametrize("url", ["https:example.com", "mailto:?to=a@x.edu"])
def test_links_the_server_would_refuse_are_dropped(demo: Loaded, tmp_path: Path, url: str) -> None:
    """The browser's URL parser accepts a host-less https link and a mailto with no address,
    but the server refuses them; safeUrl must refuse them too, or every save would fail."""
    page = demo.page
    f = tmp_path / "hostless.json"
    entry = {
        "id": "manual:hostless",
        "title": "Hostless Person",
        "kind": "person",
        "url": url,
        "added": "2026-12-01T10:00:00Z",
    }
    f.write_text(
        json.dumps({"format": "atelier-status", "version": 2, "items": {}, "manual": [entry]}),
        encoding="utf-8",
    )
    import_file(page, f)
    assert row(page, "Hostless Person").locator("a.cell-link").count() == 0


def test_an_imported_unsafe_entry_url_is_dropped(demo: Loaded, tmp_path: Path) -> None:
    """The server refuses entry links the page would not open, so the page drops them
    on import instead of keeping a state it could never save."""
    page = demo.page
    f = tmp_path / "unsafe.json"
    f.write_text(
        json.dumps(
            {
                "format": "atelier-status",
                "version": 2,
                "items": {},
                "manual": [
                    {
                        "id": "manual:js",
                        "title": "Scripted",
                        "kind": "other",
                        "url": "javascript:alert(1)",
                        "added": "2026-12-01T10:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    import_file(page, f)
    assert stored(page)["manual"][0]["url"] == ""


# ---- export / import --------------------------------------------------------------------------


def import_file(page: Any, path: Path) -> None:
    """Choose a file, confirm the replace prompt with the keyboard, wait for the import."""
    page.set_input_files("#import-file", str(path))
    page.wait_for_selector("#menu .opt[data-value='replace']")
    assert page.evaluate("document.activeElement.dataset.value") == "replace"
    press(page, "Enter")
    page.wait_for_function(
        "() => document.getElementById('msg').textContent.startsWith('Imported')"
    )


def test_v1_statuses_migrate_to_v2_and_v1_is_left_alone(demo: Loaded) -> None:
    page = demo.page
    i = ids()
    v1 = {
        i["Madoc Okafor"]: ["interested", "emailed"],
        i["Edric Sorensen"]: ["interested", "replied", "notforme"],
        i["Azra Lindqvist"]: ["notforme"],
    }
    page.evaluate("localStorage.clear()")
    seed(page, v1, V1_KEY)
    ready(page)
    assert status_of(page, "Madoc Okafor") == "sent"
    # v1's "notforme" is v18's not doing: both fold into the Not doing section at the foot
    page.click("#panel-people tr.nd-fold td")
    assert status_of(page, "Edric Sorensen") == "✓ replied"
    assert set(names(page)[-2:]) == {"Edric Sorensen", "Azra Lindqvist"}
    assert stored_items(page) == {
        i["Madoc Okafor"]: {"level": "emailed"},
        i["Edric Sorensen"]: {"level": "replied", "nfm": True},
        i["Azra Lindqvist"]: {"nfm": True},
    }
    assert json.loads(page.evaluate(f"localStorage.getItem('{V1_KEY}')")) == v1
    go_to(page, "Madoc Okafor")
    press(page, "s")
    page.reload()
    ready(page)
    assert status_of(page, "Madoc Okafor") == "✓ replied today"  # once v2 exists it wins


def test_export_then_import_round_trips_everything(demo: Loaded, tmp_path: Path) -> None:
    page = demo.page
    maya = ids()["Madoc Okafor"]
    go_to(page, "Madoc Okafor")
    press(page, "s", "x")
    go_to(page, "Madoc Okafor")
    press(page, "n")
    page.keyboard.type("a note")
    press(page, "Enter")
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-name", "Robots")
    page.fill("#lens-interest", "robotics")
    page.press("#lens-name", "Enter")
    add_entry(page, "My own job", "position", "https://jobs.example.org/1")
    with page.expect_download() as info:
        click_more(page, "export")
    saved = tmp_path / "status.json"
    info.value.save_as(saved)
    body = json.loads(saved.read_text(encoding="utf-8"))
    assert body["format"] == "atelier-status" and body["version"] == 2
    rec = body["items"][maya]
    assert rec["level"] == "interested" and rec["note"] == "a note" and rec["star"] is True
    assert rec["star_at"].startswith("2026-12-17T18:00:00")
    assert [m["title"] for m in body["manual"]] == ["My own job"]
    assert body["lenses"][-1] == {
        "id": body["lenses"][-1]["id"],
        "name": "Robots",
        "interest": "robotics",
        "topics": ["robotics"],
    }
    assert "with your smart filters" in msg(page)
    page.evaluate("localStorage.clear()")
    page.reload()
    ready(page)
    assert stored(page) is None
    import_file(page, saved)
    assert stored(page)["items"] == body["items"]
    assert stored(page)["manual"] == body["manual"]
    assert stored(page)["lenses"] == body["lenses"]
    to_lenses(page)  # a reload stays on the page you were on; the chips are on New only
    assert "Robots" in page.inner_text("#lens-strip")
    undo(page)  # an import can be undone
    assert stored_items(page) == {}


def test_import_accepts_a_version_1_export(demo: Loaded, tmp_path: Path) -> None:
    page = demo.page
    old = tmp_path / "old.json"
    old.write_text(
        json.dumps(
            {
                "format": "atelier-status",
                "version": 1,
                "statuses": {ids()["Madoc Okafor"]: ["replied"]},
            }
        ),
        encoding="utf-8",
    )
    import_file(page, old)
    assert status_of(page, "Madoc Okafor") == "✓ replied"


def test_an_import_without_lenses_keeps_your_lenses(demo: Loaded, tmp_path: Path) -> None:
    page = demo.page
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-name", "Robots")
    page.fill("#lens-interest", "robotics")
    page.press("#lens-name", "Enter")
    f = tmp_path / "in.json"
    f.write_text(
        json.dumps({"format": "atelier-status", "version": 2, "items": {}}), encoding="utf-8"
    )
    with page.expect_download():
        import_file(page, f)
    to_lenses(page)
    assert "Robots" in page.inner_text("#lens-strip")
    assert stored(page)["lenses"][-1]["name"] == "Robots"


BAD_V2 = '{"format": "atelier-status", "version": 2, '


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"format": "other", "version": 2, "items": {}}',
        '{"format": "atelier-status", "version": 3, "items": {}}',
        '{"format": "atelier-status", "version": 1, "statuses": {"x": ["hacked"]}}',
        BAD_V2 + '"items": {"x": {"level": "hacked"}}}',
        BAD_V2 + '"items": {"x": {"dates": {"emailed": "2026-02-30T10:00:00Z"}}}}',
        BAD_V2 + '"items": {"x": {"dates": {"emailed": "2026-12-01T24:00:00Z"}}}}',
        BAD_V2 + '"items": {"x": {"dates": {"emailed": "2026-12-01T10:00:60Z"}}}}',
        BAD_V2 + '"items": {"x": {"dates": {"emailed": "2026-12-01T10:00:00+2400"}}}}',
        BAD_V2 + '"items": {"x": {"dates": {"emailed": "0000-01-01"}}}}',
        BAD_V2 + '"items": {"x": {"follow": "0000-01-01"}}}',
        BAD_V2 + '"items": {"x": {"nfm": true, "nfm_at": "2026-13-01"}}}',
        BAD_V2 + '"items": {"x": {"star": "yes"}}}',
        BAD_V2 + '"items": {"x": {"star": true, "star_at": "2026-02-30"}}}',
        BAD_V2 + '"items": {"x": {"note": 5}}}',
        BAD_V2 + '"items": {"x": {"follow": "someday"}}}',
        BAD_V2 + '"items": {"x": {"follow": "2027-02-30"}}}',
        BAD_V2 + '"items": {"__proto__": {"level": "emailed"}}}',
        BAD_V2 + '"items": {"x": {"__proto__": {"polluted": 1}}}}',
        BAD_V2 + '"items": {}, "__proto__": {"polluted": 1}}',
        BAD_V2 + '"items": {}, "manual": [{"id": "x", "title": "t", "kind": "person", '
        '"url": "", "added": "2026-12-01"}]}',
        BAD_V2 + '"items": [], "manual": []}',
        BAD_V2 + '"items": {}, "lenses": {"id": "a"}}',
        BAD_V2 + '"items": {}, "lenses": [{"id": "a", "name": "A", "topics": ["x"], "w": 1}]}',
        BAD_V2 + '"items": {}, "lenses": [{"id": "a", "name": " ", "topics": ["x"]}]}',
        BAD_V2 + '"items": {}, "lenses": [{"id": "a", "name": "A", "topics": "x"}]}',
        BAD_V2 + '"items": {}, "lenses": [{"id": "a", "name": "A", "topics": []},'
        ' {"id": "a", "name": "B", "topics": []}]}',
        BAD_V2 + '"items": {}, "lenses": [{"id": "__proto__", "name": "A", "topics": []}]}',
    ],
)
def test_import_with_a_bad_file_changes_nothing(demo: Loaded, tmp_path: Path, content: str) -> None:
    page = demo.page
    go_to(page, "Madoc Okafor")
    press(page, "s")
    before = stored(page)
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")
    page.set_input_files("#import-file", str(bad))
    page.wait_for_function(
        "() => document.getElementById('msg').textContent.includes('Import failed')"
    )
    assert "Nothing was changed" in msg(page)
    assert "error" in (page.locator("#msg").get_attribute("class") or "")
    assert stored(page) == before
    assert page.evaluate("({}).polluted === undefined && ({}).level === undefined")


def test_import_asks_first_and_downloads_the_current_state(demo: Loaded, tmp_path: Path) -> None:
    page = demo.page
    go_to(page, "Madoc Okafor")
    press(page, "s")
    f = tmp_path / "in.json"
    f.write_text(
        json.dumps(
            {
                "format": "atelier-status",
                "version": 2,
                "items": {ids()["Azra Lindqvist"]: {"level": "replied"}},
            }
        ),
        encoding="utf-8",
    )
    page.set_input_files("#import-file", str(f))
    page.wait_for_selector("#menu .opt[data-value='replace']")
    assert any("1 status" in t for t in page.locator("#menu .opt").all_text_contents())
    press(page, "ArrowDown", "Enter")  # cancel
    assert page.locator("#menu").is_hidden()
    assert stored_items(page)[ids()["Madoc Okafor"]]["level"] == "interested"
    page.set_input_files("#import-file", str(f))
    page.wait_for_selector("#menu .opt[data-value='replace']")
    with page.expect_download() as info:
        press(page, "Enter")
    backup = json.loads(Path(info.value.path()).read_text(encoding="utf-8"))
    assert backup["items"][ids()["Madoc Okafor"]]["level"] == "interested"
    page.wait_for_function(
        "() => document.getElementById('msg').textContent.startsWith('Imported')"
    )
    assert set(stored_items(page)) == {ids()["Azra Lindqvist"]}
    assert "saved first" in msg(page)


# ---- lenses in the saved state ----------------------------------------------------------------


def test_lenses_saved_by_an_earlier_build_are_taken_over_once(demo: Loaded) -> None:
    page = demo.page
    legacy = [{"id": "bio", "name": "Biology", "topics": ["neural circuits", "locomotion"]}]
    page.evaluate(
        "([k, v]) => { localStorage.clear(); localStorage.setItem(k, v); }",
        [LENS_KEY, json.dumps(legacy)],
    )
    page.reload()
    ready(page)
    to_lenses(page)
    assert [c for c in page.locator("#lens-strip .chip").all_inner_texts() if "Biology" in c]
    assert stored(page)["lenses"] == legacy
    assert json.loads(page.evaluate(f"localStorage.getItem('{LENS_KEY}')")) == legacy
    press(page, "]")
    assert " in Biology" in page.inner_text("#lens-strip")
    # once a lens list has been saved, the old key is never adopted again, even when the
    # saved state later has no lenses (another tab reset them, a file replaced the state)
    assert page.evaluate("localStorage.getItem('atelier.lenses.v1.adopted')") == "1"
    page.evaluate(
        "k => localStorage.setItem(k, JSON.stringify({version: 2, items: {}, manual: []}))",
        V2_KEY,
    )
    page.reload()
    ready(page)
    to_lenses(page)
    assert "Biology" not in page.inner_text("#lens-strip")
    assert "Quantum" in page.inner_text("#lens-strip")


def test_unreadable_legacy_lenses_fall_back_to_the_defaults(demo: Loaded) -> None:
    page = demo.page
    page.evaluate(f"localStorage.clear(); localStorage.setItem('{LENS_KEY}', 'nope')")
    page.reload()
    ready(page)
    assert "Saved smart filters could not be read" in msg(page)
    to_lenses(page)
    assert "Quantum" in page.inner_text("#lens-strip")


def test_deleting_a_lens_is_saved_and_undoable(demo: Loaded) -> None:
    page = demo.page
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="quantum"]')
    page.click('#lens-strip [data-act="edit-lens"]')
    assert page.inner_text("#lens-heading") == "Edit smart filter"
    page.click("#lens-delete")
    assert "Quantum" not in page.inner_text("#lens-strip")
    assert [lens["id"] for lens in stored(page)["lenses"]] == ["ml", "life", "humanities"]
    undo(page)
    to_lenses(page)
    assert "Quantum" in page.inner_text("#lens-strip")


# ---- follow-ups -------------------------------------------------------------------------------


def follow_state(**extra: Any) -> dict[str, Any]:
    i = ids()
    items: dict[str, Any] = {
        i["Madoc Okafor"]: {
            "level": "emailed",
            "dates": {"interested": iso_days_ago(20), "emailed": iso_days_ago(16)},
        },
        # v8: the default follow-up is 7 days after emailing, so 4 days is not yet due
        i["Edric Sorensen"]: {"level": "emailed", "dates": {"emailed": iso_days_ago(4)}},
        i["Azra Lindqvist"]: {
            "level": "replied",
            "dates": {"emailed": iso_days_ago(20), "replied": iso_days_ago(2)},
        },
        i["Rainier Ortega"]: {
            "level": "emailed",
            "dates": {"emailed": iso_days_ago(30)},
            "nfm": True,
        },
    }
    items.update(extra)
    return {"version": 2, "items": items}


def due_button(page: Any) -> Any:
    return page.locator('#lens-strip [data-act="due"]')


def test_a_due_follow_up_shows_quietly_in_the_status_and_the_strip(demo: Loaded) -> None:
    page = demo.page
    seed(page, follow_state())
    ready(page)
    assert status_of(page, "Madoc Okafor") == "↩ follow up"
    assert status_of(page, "Edric Sorensen").startswith("sent")  # 4 days: not yet
    page.click("#panel-people tr.nd-fold td")  # v18: not doing is folded at the foot
    assert status_of(page, "Rainier Ortega").startswith("sent")  # not doing: no reminder
    page.click("#panel-people tr.nd-fold td")
    cell = row(page, "Madoc Okafor").locator("td.status")
    assert cell.locator(".follow-due").evaluate("e => getComputedStyle(e).color") != RED
    assert due_button(page).inner_text() == "↩ 1 follow-up due"
    due_button(page).click()
    assert names(page) == ["Madoc Okafor"]
    assert "1 follow-ups due · esc clears" in page.inner_text("#lens-strip")
    details(page)
    assert "Due since Dec 8 · 7 days after emailing" in detail(page)
    details(page)
    press(page, "Escape")
    assert len(names(page)) > 5


def test_follow_up_controls_in_the_panel(demo: Loaded) -> None:
    page = demo.page
    seed(page, follow_state())
    ready(page)
    maya = ids()["Madoc Okafor"]
    go_to(page, "Madoc Okafor")
    details(page)
    page.locator('#detail [data-act="follow"][data-value="off"]').click()
    assert "No follow-up reminder for this person." in detail(page)
    assert stored_items(page)[maya]["follow"] == "off"
    assert due_button(page).count() == 0
    page.locator('#detail [data-act="follow"][data-value="default"]').click()
    assert "follow" not in stored_items(page)[maya]
    page.locator('#detail [data-act="follow"][data-value="14"]').click()
    assert "On Dec 31 · in 14d · your date" in detail(page)
    assert stored_items(page)[maya]["follow"] == "2026-12-31"
    undo(page)
    assert "follow" not in stored_items(page)[maya]
    # D083: back to where it began, the control of the details
    assert page.evaluate("document.activeElement.dataset.act") == "follow"
    press(page, "Shift+Tab")
    go_to(page, "Edric Sorensen")
    assert "On Dec 20 · in 3d" in detail(page)
    page.reload()
    ready(page)
    assert status_of(page, "Madoc Okafor") == "↩ follow up"


def test_follow_up_default_is_a_display_preference(demo: Loaded) -> None:
    page = demo.page
    seed(page, follow_state())
    ready(page)
    go_to(page, "Madoc Okafor")
    details(page)
    page.locator('#detail [data-act="follow-default"]').click()
    assert page.evaluate("document.activeElement.dataset.value") == "7"
    page.locator("#menu .opt[data-value='21']").click()
    assert due_button(page).count() == 0  # Madoc emailed 16 days ago: not due at 21
    assert json.loads(page.evaluate(f"localStorage.getItem('{UI_KEY}')"))["followDays"] == 21
    assert "followDays" not in json.dumps(stored(page))  # not tracking data, not exported
    undo(page)
    # D083: back on the button it was chosen from, not on the hidden menu
    assert page.evaluate("document.activeElement.dataset.act") == "follow-default"
    assert due_button(page).inner_text() == "↩ 1 follow-up due"
    page.locator('#detail [data-act="follow-default"]').click()
    page.locator("#menu .opt[data-value='0']").click()
    assert due_button(page).count() == 0
    page.reload()
    ready(page)
    assert due_button(page).count() == 0  # the preference persists
    seed(
        page,
        follow_state(
            **{
                ids()["Edric Sorensen"]: {
                    "level": "emailed",
                    "dates": {"emailed": iso_days_ago(9)},
                    "follow": "2026-12-16",
                }
            }
        ),
    )
    ready(page)
    assert due_button(page).inner_text() == "↩ 1 follow-up due"  # her own date still applies


def test_follow_up_due_from_the_demo3_state(browser: Any, tmp_path: Path) -> None:
    from site_fixtures import demo3_state

    loaded = open_url(browser, write_demo3(tmp_path / "site").as_uri(), state=demo3_state())
    ready(loaded.page)
    assert status_of(loaded.page, "Madoc Okafor") == "↩ follow up"
    assert loaded.errors == []
    loaded.context.close()


# ---- unreadable saved state -------------------------------------------------------------------


def stash_keys(page: Any) -> list[str]:
    keys: list[str] = page.evaluate(
        "Object.keys(localStorage).filter(k => k.startsWith('atelier.status.v2.unreadable-'))"
    )
    return keys


def test_unreadable_saved_state_is_kept_aside_and_saving_pauses(demo: Loaded) -> None:
    page = demo.page
    page.evaluate(
        "([k, v, d]) => { localStorage.setItem(k, v); localStorage.setItem(d, '1'); }",
        [V2_KEY, UNREADABLE, DIRTY_KEY],
    )
    page.reload()
    ready(page)
    keys = stash_keys(page)
    assert len(keys) == 1
    assert page.evaluate("k => localStorage.getItem(k)", keys[0]) == UNREADABLE
    assert page.evaluate(f"localStorage.getItem('{DIRTY_KEY}')") is None
    note = page.locator("#disk-note")
    assert note.is_visible() and "unreadable" in (note.text_content() or "")
    assert "kept aside" in msg(page)
    go_to(page, "Madoc Okafor")
    press(page, "s")  # shown, not saved
    assert status_of(page, "Madoc Okafor") == "drafted today"
    assert page.evaluate(f"localStorage.getItem('{V2_KEY}')") == UNREADABLE
    # the paused notice follows the action's own message on the next tick
    page.wait_for_function("() => document.getElementById('msg').textContent.includes('paused')")
    assert page.locator("#unreadable-export").is_visible()
    assert page.locator("#start-fresh").is_visible()
    assert page.locator("#retry-sync").is_hidden()
    with page.expect_download() as info:
        page.click("#unreadable-export")
    assert Path(info.value.path()).read_text(encoding="utf-8") == UNREADABLE
    page.click("#start-fresh")
    assert note.is_hidden()
    assert page.locator("#start-fresh").is_hidden()
    assert stored_items(page)[ids()["Madoc Okafor"]]["level"] == "interested"  # saving resumed
    assert stash_keys(page) == keys  # the kept copy stays until the user removes it


def test_unknown_record_fields_are_dropped_not_fatal(demo: Loaded) -> None:
    page = demo.page
    seed(
        page,
        {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "replied", "future": {"x": 1}}}},
    )
    ready(page)
    assert status_of(page, "Madoc Okafor") == "✓ replied"
    assert stash_keys(page) == []
    assert page.locator("#disk-note").is_hidden()
    go_to(page, "Azra Lindqvist")
    press(page, "s")  # the next save drops the unknown field
    assert stored_items(page)[ids()["Madoc Okafor"]] == {"level": "replied"}


def test_when_the_copy_cannot_be_kept_aside_export_comes_first(
    browser: Any, tmp_path: Path
) -> None:
    full = (
        "const _set = Storage.prototype.setItem;"
        " Storage.prototype.setItem = function (k, v) {"
        "   if (String(k).includes('.unreadable-')) throw new DOMException('full', 'QuotaExceededError');"
        "   return _set.call(this, k, v); };"
        " if (!sessionStorage.getItem('seeded')) { sessionStorage.setItem('seeded', '1');"
        f" localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(UNREADABLE)}); }}"
    )
    loaded = open_url(browser, write_demo2(tmp_path / "site").as_uri(), init=full)
    page = loaded.page
    page.reload()
    ready(page)
    assert "kept aside" not in msg(page)
    assert "export" in msg(page).lower()
    assert stash_keys(page) == []
    assert page.locator("#unreadable-export").is_visible()
    assert page.locator("#start-fresh").is_hidden()
    press(page, "s")
    assert page.evaluate(f"localStorage.getItem('{V2_KEY}')") == UNREADABLE  # still paused
    with page.expect_download() as info:
        page.click("#unreadable-export")
    assert Path(info.value.path()).read_text(encoding="utf-8") == UNREADABLE
    assert page.locator("#start-fresh").is_visible()
    loaded.context.close()


# ---- re-keyed items ---------------------------------------------------------------------------


def rekeyed_people() -> list[Opportunity]:
    azra = item(
        "Azra Rekeyed",
        type=OppType.LAB,
        contact_url="https://cs.uchicago.edu/people/azra",
        score=0.9,
        why_match="Matches your interests",
    )
    ben = item(
        "Zach Both",
        type=OppType.LAB,
        contact_url="https://cs.uchicago.edu/people/ben",
        score=0.8,
        why_match="Matches your interests",
    )
    return [replace(azra, former_ids=("a" * 16, "b" * 16)), replace(ben, former_ids=("c" * 16,))]


def test_tracking_follows_a_re_keyed_person(opened: Callable[..., Loaded], tmp_path: Path) -> None:
    azra, ben = rekeyed_people()
    emailed = iso_days_ago(5)  # v8: under the 7-day default follow-up
    starred = iso_days_ago(3)
    state = {
        "version": 2,
        "items": {
            "b" * 16: {
                "level": "emailed",
                "dates": {"emailed": emailed},
                "note": "Old",
                "star": True,
                "star_at": starred,
            },
            "c" * 16: {"level": "replied", "nfm": True, "note": "Said maybe in spring"},
            ben.id: {"level": "interested", "note": "New note", "follow": "2027-01-05"},
        },
        "manual": [],
    }
    page = opened(tmp_path, [azra, ben], state=state).page
    assert status_of(page, "Azra Rekeyed") == "sent 5d"
    assert row(page, "Azra Rekeyed").locator("td.star").inner_text() == "x"
    now = stored_items(page)
    assert "b" * 16 not in now and "c" * 16 not in now
    assert now[azra.id]["dates"]["emailed"] == emailed
    assert now[azra.id]["star"] is True and now[azra.id]["star_at"] == starred
    assert now[ben.id]["level"] == "replied"
    assert now[ben.id]["nfm"] is True
    assert now[ben.id]["note"] == "New note\nSaid maybe in spring"
    assert now[ben.id]["follow"] == "2027-01-05"
    page.reload()
    ready(page)
    assert stored_items(page) == now  # idempotent


def test_former_ids_that_are_current_ids_or_hostile_are_ignored(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    azra, ben = rekeyed_people()
    ben = replace(ben, former_ids=(azra.id, "__proto__", "x" * 300))
    state = {"version": 2, "items": {azra.id: {"level": "interested"}}, "manual": []}
    page = opened(tmp_path, [azra, ben], state=state).page
    assert status_of(page, "Azra Rekeyed").startswith("drafted")
    assert status_of(page, "Zach Both") == ""
    assert list(stored_items(page)) == [azra.id]


def test_a_merged_duplicate_hands_over_stars_and_notes_never_not_for_me(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    azra, ben = rekeyed_people()
    azra = replace(azra, former_ids=(), merged_ids=("d" * 16,))
    ben = replace(ben, former_ids=(), merged_ids=("e" * 16,))
    starred = iso_days_ago(3)
    state = {
        "version": 2,
        "items": {
            "d" * 16: {"nfm": True, "note": "Dup note", "star": True, "star_at": starred},
            "e" * 16: {"nfm": True, "level": "emailed"},
            ben.id: {"nfm": True, "note": "Mine"},
        },
        "manual": [],
    }
    page = opened(tmp_path, [azra, ben], state=state).page
    now = stored_items(page)
    assert "d" * 16 not in now and "e" * 16 not in now
    assert now[azra.id]["star"] is True and now[azra.id]["star_at"] == starred
    assert now[azra.id]["note"] == "Dup note"
    assert not now[azra.id].get("nfm") and not now[azra.id].get("nfm_at")
    assert row(page, "Azra Rekeyed").is_visible()
    # the person's own not-for-me stays
    assert now[ben.id]["nfm"] is True and now[ben.id]["level"] == "emailed"


def test_a_merge_can_be_undone_the_record_moves_back(
    opened: Callable[..., Loaded], tmp_path: Path
) -> None:
    azra, ben = rekeyed_people()
    dup = "d" * 16
    merged = replace(azra, former_ids=(), merged_ids=(dup,))
    starred = iso_days_ago(3)
    state = {
        "version": 2,
        "items": {dup: {"note": "Dup note", "star": True, "star_at": starred}},
        "manual": [],
    }
    page = opened(tmp_path / "one", [merged, ben], state=state).page
    first = stored_items(page)
    assert dup not in first and first[azra.id]["moved_from"] == [dup]

    # a later dataset lists the duplicate as its own person again, no longer merged
    own = replace(azra, id=dup, title="Dup Person", former_ids=(), merged_ids=(), source_urls=())
    state2 = {"version": 2, "items": first, "manual": []}
    page2 = opened(tmp_path / "two", [replace(azra, merged_ids=()), own, ben], state=state2).page
    now = stored_items(page2)
    assert now[dup]["note"] == "Dup note" and now[dup]["star"] is True
    assert "moved_from" not in now[dup] and "moved_from" not in now[azra.id]
    page2.reload()
    ready(page2)
    assert stored_items(page2) == now  # idempotent


# ---- two tabs in file mode --------------------------------------------------------------------


def test_a_second_tab_never_overwrites_the_first_tabs_changes(demo: Loaded) -> None:
    first = demo.page
    second = demo.context.new_page()
    second.clock.set_fixed_time(CLOCK)
    second.goto(first.url)
    ready(second)
    go_to(second, "Rainier Ortega")
    press(second, "s", "x")
    first.wait_for_function(
        "id => (JSON.parse(localStorage.getItem('atelier.status.v2')).items[id] || {}).level"
        " === 'interested'",
        arg=ids()["Rainier Ortega"],
    )
    assert "another tab" in msg(first)
    assert row(first, "Rainier Ortega").locator("td.star").inner_text() == "x"
    go_to(first, "Lena Fischbach")
    press(first, "s")
    saved = stored_items(first)
    assert saved[ids()["Rainier Ortega"]]["level"] == "interested"
    assert saved[ids()["Rainier Ortega"]]["star"] is True
    assert saved[ids()["Lena Fischbach"]]["level"] == "interested"
    second.wait_for_function(
        "id => (JSON.parse(localStorage.getItem('atelier.status.v2')).items[id] || {}).level"
        " === 'interested'",
        arg=ids()["Lena Fischbach"],
    )
    second.close()


def test_a_lens_made_in_another_tab_arrives(demo: Loaded) -> None:
    first = demo.page
    second = demo.context.new_page()
    second.goto(first.url)
    ready(second)
    to_lenses(second)
    second.click('#lens-strip [data-act="new-lens"]')
    second.fill("#lens-name", "Robots")
    second.fill("#lens-interest", "robotics")
    second.press("#lens-name", "Enter")
    to_lenses(first)
    first.wait_for_function(
        "() => document.getElementById('lens-strip').textContent.includes('Robots')"
    )
    second.close()


# ---- the extras ---------------------------------------------------------------------------------


def test_panel_shows_extras_and_jumps(demo: Loaded) -> None:
    page = demo.page
    go_to(page, "Madoc Okafor")
    details(page)
    page.click("#detail .d-more > summary")  # awards, routes and similar people are under More
    text = detail(page)
    for part in (
        "Associate Professor of Computer Science",
        "CAREER: Provable robustness for sequence models",
        "Sloan Research Fellowship",
        "Ways to fund a summer",
        "Upcoming talks",
        "Similar professors",
        "Collaborators",
        "Recent papers",
        "Certified robustness for transformers",
        "✓ welcomes undergraduates",
    ):
        assert part in text, part
    # only open, dated routes that are UChicago's own or match her field are listed (the
    # People audit): the CS award (machine learning) is; Commons (no field, not uchicago.edu) is not
    routes = page.locator("#detail section", has=page.locator("h3", has_text="Ways to fund"))
    assert COMMONS not in routes.inner_text()
    page.locator("#detail .jump", has_text=CS_AWARD).click()
    assert page.evaluate("document.body.dataset.tab") == "deadlines"
    assert sel(page)["name"] == CS_AWARD
    details(page)  # the details close on a new page and open again with i
    assert "A funding route for 1 person (0 starred)" in detail(page)  # P5: singular
    page.locator("#detail .jump", has_text="Madoc Okafor").click()
    assert page.evaluate("document.body.dataset.tab") == "people"
    assert sel(page)["name"] == "Madoc Okafor"


def test_absent_null_and_hostile_extras_stay_inert(browser: Any, tmp_path: Path) -> None:
    out = tmp_path / "site"
    write_demo2(out)

    def poison(items: list[dict[str, Any]]) -> None:
        for i in items:
            if i["title"] == "Azra Lindqvist":
                i["extras"] = {
                    "title": XSS_TITLE,
                    "similar": ["__proto__", 5, None],
                    "grants": [
                        {"title": "<b>x</b>", "url": "javascript:alert(1)", "amount": "1e999"}
                    ],
                    "awards": [{"text": SCRIPT_TITLE, "url": "data:text/html,x"}],
                    "funding_routes": "not a list",
                }

    patch_items(out, poison)
    loaded = open_url(browser, (out / "index.html").as_uri())
    page = loaded.page
    ready(page)
    for who in ("Azra Lindqvist", "Halvard Tanabe", "Kwame Asante"):
        page.locator("#search").fill(who.split()[0])
        press(page, "Enter")
        details(page)
        assert who in page.locator("#detail .d-title").inner_text()
        details(page)
    assert page.locator("img, #main b, #detail b").count() == 0
    assert loaded.errors == [] and loaded.dialogs == []
    loaded.context.close()


# ---- a whole session --------------------------------------------------------------------------


def test_no_console_errors_through_a_session(demo: Loaded) -> None:
    page = demo.page
    details(page)
    press(page, "ArrowDown", "ArrowDown", "ArrowRight", "Enter", "s", "x", "n")
    page.keyboard.type("hi")
    press(page, "Escape", "]", "e")
    press(page, "Escape", "Tab", "ArrowDown", "t", "Tab", "End", "Tab", "Tab", "?", "Escape", "/")
    page.keyboard.type("neuro")
    press(page, "Escape", "Home", "ArrowUp", "ArrowRight", "Enter", "ArrowDown")
    press(page, "ControlOrMeta+z", "ControlOrMeta+Shift+z", "ControlOrMeta+c")
    press(page, "Escape", "Escape", "3", "ArrowDown", "ArrowRight", "Enter", "1")
    page.locator("#sort").click()
    press(page, "ArrowDown", "Enter")
    page.wait_for_timeout(100)
    assert demo.errors == []


def test_unknown_or_missing_data_shows_a_message(browser: Any, tmp_path: Path) -> None:
    out = tmp_path / "site"
    write_demo2(out)
    (out / "data.js").unlink()
    loaded = open_url(browser, (out / "index.html").as_uri())
    # D195: "could not load" is not "empty": no count is made up, and there is a way out
    page = loaded.page
    assert page.locator("#updated").text_content() == "list not loaded"
    text = page.inner_text("#panel-people")
    assert "could not load its list" in text and "are safe" in text and "try again" in text
    assert page.locator("#count-people").text_content() == ""
    assert "Nothing" not in text and "0 people" not in page.inner_text("body")
    # the only error is the missing file (a 404 from the test origin, ERR_FILE on file://)
    assert loaded.errors and all(
        "data.js" in e or "ERR_FILE" in e or "status of 404" in e for e in loaded.errors
    )
    loaded.context.close()


# ---- the local server (stubbed with routes) ---------------------------------------------------


@dataclass
class Server:
    loaded: Loaded
    puts: list[Any]
    headers: list[dict[str, str]]


def serve(
    browser: Any,
    site: Path,
    get: Callable[[], tuple[int, str]],
    put_status: int | Callable[[], int] = 200,
    local: tuple[str, str] | None = None,
    put_body: str = "{}",
    held: list[Any] | None = None,
) -> Server:
    """Open the site at ``SERVER`` (never the live 8765) with every request answered by a route: files
    from ``site``, GET /api/state from ``get()``, PUT /api/state recorded."""
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, accept_downloads=True, reduced_motion="reduce"
    )
    puts: list[Any] = []
    headers: list[dict[str, str]] = []

    def handle(route: Any) -> None:
        req = route.request
        parts = urlsplit(req.url)
        if parts.netloc != urlsplit(SERVER).netloc:
            route.fulfill(status=200, content_type="text/html", body="<p>ok</p>")
        elif parts.path == "/api/state" and req.method == "GET" and held is not None:
            held.append(route)
        elif parts.path == "/api/state" and req.method == "GET":
            status, body = get()
            route.fulfill(status=status, content_type="application/json", body=body)
        elif parts.path == "/api/state" and req.method == "PUT":
            puts.append(json.loads(req.post_data or "null"))
            headers.append(req.headers)
            status = put_status() if callable(put_status) else put_status
            route.fulfill(status=status, content_type="text/plain", body=put_body)
        elif parts.path in ("/api/status", "/api/inbox"):
            route.fulfill(status=200, content_type="application/json", body="{}")
        elif parts.path == "/api/kits":
            route.fulfill(status=200, content_type="application/json", body='{"kits": []}')
        elif parts.path == "/api/apply":
            route.fulfill(status=200, content_type="application/json", body='{"apply": {}}')
        elif parts.path.startswith("/api/"):  # e.g. /api/smart_filters: not on this server
            route.fulfill(status=404, content_type="text/plain", body="not found\n")
        else:
            path = site / (parts.path.lstrip("/") or "index.html")
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            route.fulfill(status=200, content_type=ctype, body=path.read_bytes())

    context.route("**/*", handle)
    context.add_init_script(CLIPBOARD_STUB)
    if local is not None:
        context.add_init_script(
            "if (!sessionStorage.getItem('seeded')) { sessionStorage.setItem('seeded', '1');"
            f" localStorage.setItem({json.dumps(local[0])}, {json.dumps(local[1])}); }}"
        )
    page = context.new_page()
    loaded = Loaded(page, context)
    page.on("console", lambda m: loaded.errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: loaded.errors.append(str(e)))
    page.clock.set_fixed_time(CLOCK)
    page.goto(f"{SERVER}/index.html")
    return Server(loaded, puts, headers)


def wait_status(page: Any, title: str, text: str) -> None:
    page.wait_for_function(
        """([t, want]) => { const r = [...document.querySelectorAll('#panel-people tbody tr[data-nav]')]
          .find(r => r.querySelector('td.name') && r.querySelector('td.name').textContent === t);
          return r && r.querySelector('td.status') && r.querySelector('td.status').textContent.startsWith(want); }""",
        arg=[title, text],
    )


def test_server_state_is_loaded_and_changes_are_put(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    state = {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "replied"}}, "manual": []}
    srv = serve(browser, site, lambda: (200, json.dumps(state)))
    page = srv.loaded.page
    wait_status(page, "Madoc Okafor", "✓ replied")
    assert srv.puts == []  # loading does not write back
    go_to(page, "Madoc Okafor")
    press(page, "s", "x")  # two quick changes: one debounced PUT
    page.wait_for_timeout(700)
    assert len(srv.puts) == 1
    body = srv.puts[0]
    assert body["version"] == 2 and body["manual"] == []
    # replied is followed by the meeting stage (it wraps to blank only after that)
    assert body["items"][ids()["Madoc Okafor"]]["level"] == "meeting"
    assert body["items"][ids()["Madoc Okafor"]]["star"] is True
    assert stored(page)["items"] == body["items"]  # localStorage is a write-through cache
    assert page.locator("#disk-note").is_hidden()
    assert srv.loaded.errors == []
    srv.loaded.context.close()


def test_lenses_come_from_the_server_and_a_new_lens_is_put(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    state = {
        "version": 2,
        "items": {},
        "manual": [],
        "lenses": [{"id": "bio", "name": "Biology", "topics": ["locomotion"]}],
    }
    srv = serve(browser, site, lambda: (200, json.dumps(state)))
    page = srv.loaded.page
    to_lenses(page)
    page.wait_for_function(
        "() => document.getElementById('lens-strip').textContent.includes('Biology')"
    )
    assert "Quantum" not in page.inner_text("#lens-strip")
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-name", "Robots")
    page.fill("#lens-interest", "robotics")
    page.press("#lens-name", "Enter")
    page.wait_for_timeout(700)
    assert [lens["name"] for lens in srv.puts[-1]["lenses"]] == ["Biology", "Robots"]
    srv.loaded.context.close()


def test_legacy_lenses_reach_an_empty_server(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    legacy = [{"id": "bio", "name": "Biology", "topics": ["locomotion"]}]
    srv = serve(browser, site, lambda: (204, ""), local=(LENS_KEY, json.dumps(legacy)))
    page = srv.loaded.page
    page.wait_for_timeout(700)
    assert len(srv.puts) == 1
    assert srv.puts[0]["lenses"] == legacy
    to_lenses(page)
    assert "Biology" in page.inner_text("#lens-strip")
    assert page.evaluate("localStorage.getItem('atelier.lenses.v1.adopted')") == "1"
    srv.loaded.context.close()


@pytest.mark.parametrize(("status", "body"), [(204, ""), (200, "{}"), (200, "null")])
def test_empty_server_is_seeded_once_from_local_v1(
    browser: Any, tmp_path: Path, status: int, body: str
) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    v1 = json.dumps({ids()["Madoc Okafor"]: ["emailed"]})
    srv = serve(browser, site, lambda: (status, body), local=(V1_KEY, v1))
    page = srv.loaded.page
    page.wait_for_timeout(700)
    assert len(srv.puts) == 1
    assert srv.puts[0]["items"] == {ids()["Madoc Okafor"]: {"level": "emailed"}}
    wait_status(page, "Madoc Okafor", "sent")
    assert srv.loaded.errors == []
    srv.loaded.context.close()


@pytest.mark.parametrize(
    ("status", "body"),
    [(500, "oops"), (200, "not json"), (200, '{"version": 2, "items": {"__proto__": {}}}')],
)
def test_server_errors_show_a_notice_and_keep_the_local_copy(
    browser: Any, tmp_path: Path, status: int, body: str
) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    local = json.dumps({"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "emailed"}}})
    srv = serve(browser, site, lambda: (status, body), put_status=500, local=(V2_KEY, local))
    page = srv.loaded.page
    page.wait_for_selector("#disk-note:not([hidden])")
    assert (page.locator("#disk-note").text_content() or "").startswith("! not saved to disk")
    assert page.locator("#disk-note").evaluate("e => getComputedStyle(e).color") == RED
    wait_status(page, "Madoc Okafor", "sent")
    assert srv.puts == []  # an unreadable server copy is never overwritten on load
    assert page.locator("#retry-sync").is_hidden()  # only for an unreadable local copy
    go_to(page, "Madoc Okafor")
    press(page, "s")
    page.wait_for_timeout(700)
    assert len(srv.puts) == 1
    assert page.locator("#disk-note").is_visible()
    assert stored_items(page)[ids()["Madoc Okafor"]]["level"] == "replied"
    srv.loaded.context.close()


def test_failed_server_save_survives_a_reload_and_is_pushed(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    server_state = {
        "version": 2,
        "items": {ids()["Edric Sorensen"]: {"level": "replied"}},
        "manual": [],
    }
    put = {"status": 500}
    srv = serve(
        browser, site, lambda: (200, json.dumps(server_state)), put_status=lambda: put["status"]
    )
    page = srv.loaded.page
    wait_status(page, "Edric Sorensen", "✓ replied")
    go_to(page, "Madoc Okafor")
    press(page, "s")
    page.wait_for_selector("#disk-note:not([hidden])")
    assert len(srv.puts) == 1
    put["status"] = 200
    page.reload()
    page.wait_for_timeout(700)
    wait_status(page, "Madoc Okafor", "drafted")
    wait_status(page, "Edric Sorensen", "✓ replied")
    assert len(srv.puts) == 2
    pushed = srv.puts[-1]["items"]
    assert pushed[ids()["Madoc Okafor"]]["level"] == "interested"
    assert pushed[ids()["Edric Sorensen"]]["level"] == "replied"
    assert page.locator("#disk-note").is_hidden()
    assert page.evaluate(f"localStorage.getItem('{DIRTY_KEY}')") is None
    srv.loaded.context.close()


def test_reload_within_the_save_delay_keeps_the_change(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    server_state = {"version": 2, "items": {ids()["Edric Sorensen"]: {"level": "replied"}}}
    srv = serve(browser, site, lambda: (200, json.dumps(server_state)))
    page = srv.loaded.page
    wait_status(page, "Edric Sorensen", "✓ replied")
    go_to(page, "Madoc Okafor")
    press(page, "s")
    page.reload()  # immediately: the debounced PUT has not fired yet
    page.wait_for_timeout(700)
    wait_status(page, "Madoc Okafor", "drafted")
    assert srv.puts and srv.puts[-1]["items"][ids()["Madoc Okafor"]]["level"] == "interested"
    assert srv.loaded.errors == []
    srv.loaded.context.close()


def test_unreadable_local_state_is_never_pushed_to_the_server(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    srv = serve(browser, site, lambda: (204, ""), local=(V2_KEY, UNREADABLE))
    page = srv.loaded.page
    page.evaluate(f"localStorage.setItem('{DIRTY_KEY}', '1')")
    page.reload()
    ready(page)
    page.wait_for_timeout(500)
    press(page, "s")
    page.wait_for_timeout(700)
    assert srv.puts == []
    assert "unreadable" in (page.locator("#disk-note").text_content() or "")
    srv.loaded.context.close()


def test_a_readable_server_copy_replaces_an_unreadable_local_one(
    browser: Any, tmp_path: Path
) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    state = {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "replied"}}, "manual": []}
    srv = serve(browser, site, lambda: (200, json.dumps(state)), local=(V2_KEY, UNREADABLE))
    page = srv.loaded.page
    wait_status(page, "Madoc Okafor", "✓ replied")
    assert len(stash_keys(page)) == 1
    assert page.locator("#disk-note").is_hidden()
    go_to(page, "Azra Lindqvist")
    press(page, "s")
    page.wait_for_timeout(700)
    assert len(srv.puts) == 1
    assert srv.puts[0]["items"][ids()["Madoc Okafor"]]["level"] == "replied"
    srv.loaded.context.close()


def test_a_rejected_save_shows_the_servers_reason(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    srv = serve(
        browser, site, lambda: (204, ""), put_status=400, put_body="invalid state: bad lens\n"
    )
    page = srv.loaded.page
    ready(page)
    page.wait_for_timeout(300)
    press(page, "s")
    page.wait_for_selector("#disk-note:not([hidden])")
    note = page.locator("#disk-note")
    assert "bad lens" in (note.text_content() or "")
    assert "bad lens" in (note.get_attribute("aria-description") or "")
    srv.loaded.context.close()


def test_undo_history_is_cleared_when_the_server_copy_loads(browser: Any, tmp_path: Path) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    held: list[Any] = []
    state = {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "replied"}}, "manual": []}
    srv = serve(browser, site, lambda: (200, ""), held=held)
    page = srv.loaded.page
    ready(page)
    press(page, "p")  # an undo step that is not a state change
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(20)
    held[0].fulfill(status=200, content_type="application/json", body=json.dumps(state))
    wait_status(page, "Madoc Okafor", "✓ replied")
    undo(page)
    assert msg(page) == "Nothing to undo."
    assert srv.puts == []
    srv.loaded.context.close()


def test_start_fresh_waits_for_the_server_and_a_failed_read_offers_retry(
    browser: Any, tmp_path: Path
) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    held: list[Any] = []
    srv = serve(browser, site, lambda: (200, ""), local=(V2_KEY, UNREADABLE), held=held)
    page = srv.loaded.page
    ready(page)
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(20)
    assert page.locator("#start-fresh").is_hidden()  # the server has not answered yet
    assert page.locator("#retry-sync").is_hidden()
    assert page.locator("#unreadable-export").is_visible()
    held.pop().fulfill(status=500, body="boom")
    page.wait_for_selector("#retry-sync:not([hidden])")
    assert page.locator("#start-fresh").is_hidden()
    page.click("#retry-sync")
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(20)
    held.pop().fulfill(status=204, body="")
    page.wait_for_selector("#start-fresh:not([hidden])")
    assert page.locator("#retry-sync").is_hidden()
    assert srv.puts == []
    srv.loaded.context.close()


def test_a_readable_server_copy_after_retry_replaces_the_local_one(
    browser: Any, tmp_path: Path
) -> None:
    site = tmp_path / "site"
    write_demo2(site)
    state = {"version": 2, "items": {ids()["Madoc Okafor"]: {"level": "replied"}}, "manual": []}
    answers = [(500, "boom"), (200, json.dumps(state))]
    srv = serve(browser, site, lambda: answers.pop(0), local=(V2_KEY, UNREADABLE))
    page = srv.loaded.page
    page.wait_for_selector("#retry-sync:not([hidden])")
    page.click("#retry-sync")
    wait_status(page, "Madoc Okafor", "✓ replied")
    assert page.locator("#disk-note").is_hidden()
    assert srv.puts == []
    srv.loaded.context.close()


def test_talk_and_summer_titles_exist_in_the_demo() -> None:
    """The constants the tests above rely on are in the demo data."""
    titles = {i for i in ids()}
    assert {TALK, SUMMER, COMMONS} <= titles
