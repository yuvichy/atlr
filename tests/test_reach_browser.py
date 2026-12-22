"""P15-P17 in the page: the kind word, getting there, length, the panel block and the Google Docs
copy (C, then C again for the list). Headless Chromium; invented programs and readings only;
every non-GET /api request is refused by a route."""

import json
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, program
from v6_helpers import (
    CLIPBOARD_STUB,
    Loaded,
    answer_locally,
    details,
    launch,
    open_url,
    ready,
    write,
)

from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.reach import Base, ReachConfig
from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

CLOCK = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
FELLOW = "Fake Summer Fellowship on Fake Topics"
HACK = "Fake Hack Day"
SUMMIT = "Fake Policy Summit"
BLOCKED = "Fake Blocked Insight Day"
REMOTE = "Fake Remote Course"
MYSTERY = "Fake Mystery Workshop"
NOREAD = "Fake Unread Internship"
FUNDED = "Fake Funded Conference"
# the longest kind words ("apply travel grant", "attend insight day") and the longest getting
# there ("no flight · not stated"); a long title, so a length word that joins the tail is squeezed
GRANT = "Fake Conference Travel Grant"
INSIGHT = "Fake Insight Day With An Uncommonly Long Name So Its Length Word Joins The Item Tail"
TITLES = (FELLOW, HACK, SUMMIT, BLOCKED, REMOTE, MYSTERY, NOREAD, FUNDED, GRANT, INSIGHT)
PROMPT = "Why this fellowship? Tell us in 200 words."
PARA = "[Paraphrase from the program page] A short goals statement."
CONFIG = ReachConfig(bases=(Base("Chicago", 41.85, -87.65, ("Chicago",), "always"),))
BERKELEY = {"name": "Berkeley", "cc": "US", "lat": 37.8716, "lon": -122.2728}
LONDON = {"name": "London", "cc": "GB", "lat": 51.5085, "lon": -0.1257}
DETROIT = {"name": "Detroit", "cc": "US", "lat": 42.3314, "lon": -83.0458}


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def items(extra: int = 0) -> list[Opportunity]:
    real = DeadlineKind.REAL
    out = [
        program(FELLOW, OppType.POSITION, deadline=day(16), deadline_kind=real),
        program(HACK, OppType.EVENT, deadline=day(3), deadline_kind=real),
        program(SUMMIT, OppType.EVENT, deadline=day(20), deadline_kind=real),
        program(BLOCKED, OppType.EVENT, deadline=day(9), deadline_kind=real),
        program(REMOTE, OppType.POSITION, deadline=day(12), deadline_kind=real),
        program(MYSTERY, OppType.EVENT, deadline=day(25), deadline_kind=real),
        program(NOREAD, OppType.POSITION, deadline=day(30), deadline_kind=real),
        program(FUNDED, OppType.EVENT, deadline=day(40), deadline_kind=real),
        program(GRANT, OppType.FUNDING, deadline=day(14), deadline_kind=real),
        program(INSIGHT, OppType.EVENT, deadline=day(18), deadline_kind=real),
    ]
    out[0] = replace(
        out[0], opp_type="fellowship", first_year="yes", apply_url="https://fake.example/apply"
    )
    out[1] = replace(out[1], opp_type="hackathon")
    out[2] = replace(
        out[2],
        opp_type="conference_travel",
        origin="catalogue",
        evidence_quote="March 19-21, 2027 in a fake hall",
    )
    out[3] = replace(out[3], opp_type="first_year_program")
    out[4] = replace(out[4], opp_type="course")
    out[5] = replace(out[5], opp_type="workshop")
    out[6] = replace(out[6], opp_type="internship")
    out[7] = replace(out[7], opp_type="conference_travel", category="travel")
    out[8] = replace(out[8], opp_type="conference_travel", apply_url=out[8].source_urls[0] + "/")
    out[9] = replace(out[9], opp_type="first_year_program")
    for n in range(extra):
        out.append(
            replace(
                program(
                    f"Fake bulk program {n:03d}",
                    OppType.POSITION,
                    deadline=day(5 + n % 50),
                    deadline_kind=real,
                ),
                opp_type="internship",
            )
        )
    return out


def row(item: Opportunity, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": item.title.lower().replace(" ", "-"),
        "item_id": item.id,
        "kind": "apply",
        "subtype": "fellowship",
        "format": "in_person",
        "sites": [BERKELEY],
        "travel": "full",
        "housing": "full",
        "travel_quote": "Travel is covered for every fake fellow",
        "housing_quote": "Free fake housing on site",
        "days": 70,
        "duration": "10 weeks",
        "url": "https://fake.example/program",
        "read": "read",
        "read_on": "2026-12-21",
    }
    base.update(kw)
    return base


def rows(all_items: list[Opportunity]) -> list[dict[str, Any]]:
    by = {i.title: i for i in all_items}
    return [
        row(by[FELLOW]),
        row(
            by[HACK],
            kind="compete",
            subtype="hackathon",
            sites=[DETROIT],
            travel="no",
            housing="no",
            days=1,
            duration="1 day",
            travel_quote=None,
            housing_quote=None,
        ),
        row(
            by[SUMMIT],
            kind="attend",
            subtype="summit",
            sites=[LONDON],
            travel="unknown",
            housing="unknown",
            days=3,
            duration="3 days",
            travel_quote=None,
            housing_quote=None,
        ),
        row(
            by[BLOCKED],
            kind="attend",
            subtype="insight program",
            sites=[LONDON],
            travel="unknown",
            housing="unknown",
            days=1,
            read="blocked",
            travel_quote=None,
            housing_quote=None,
        ),
        row(by[REMOTE], subtype="course", format="remote", sites=[], days=None, duration=None),
        row(
            by[MYSTERY],
            kind="attend",
            subtype="workshop",
            format="unknown",
            sites=[BERKELEY],
            travel="unknown",
            housing="unknown",
            travel_note="unquoted",
            days=2,
            duration="2 days",
            travel_quote=None,
            housing_quote=None,
        ),
        row(by[FUNDED], kind="attend", subtype="conference", days=4, duration="4 days"),
        row(
            by[GRANT],
            subtype="conference travel grant",
            sites=[DETROIT],
            travel="unknown",
            housing="unknown",
            days=None,
            duration=None,
            travel_quote=None,
            housing_quote=None,
        ),
        row(
            by[INSIGHT],
            kind="attend",
            subtype="insight day",
            sites=[DETROIT],
            travel="unknown",
            housing="unknown",
            days=11,
            duration="11 days",
            travel_quote=None,
            housing_quote=None,
        ),
    ]


def build(out: Path, extra: int = 0) -> Path:
    its = items(extra)
    return write(out, its, reach=(rows(its), CONFIG))


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("reach") / "site")


RICH = """window.__rich = [];
document.addEventListener('copy', (e) => {
  if (e.clipboardData) window.__rich.push({html: e.clipboardData.getData('text/html'),
                                           text: e.clipboardData.getData('text/plain')});
});"""


def opened(
    browser: Any, url: str, *, width: int = 1440, scheme: str = "light", hash_: str = "#deadlines"
) -> Loaded:
    got = open_url(
        browser,
        url + hash_,
        width=width,
        color_scheme=scheme,
        clock=CLOCK,
        init=RICH,
        timezone_id="America/Chicago",
    )
    ready(got.page)
    return got


def cells(page: Any, key: str) -> dict[str, str]:
    return page.evaluate(
        """(key) => { const out = {};
          for (const tr of document.querySelectorAll('#panel-deadlines tr[data-nav]')) {
            const c = tr.querySelector('td.stop[data-key="' + key + '"]');
            const t = tr.querySelector('td.program');
            if (c && t) out[t.textContent.trim()] = c.textContent; }
          return out; }""",
        key,
    )


def title_of(text: str) -> str:
    return next(t for t in TITLES if text.startswith(t))


def by_title(page: Any, key: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in cells(page, key).items():
        if k.startswith("Fake bulk"):
            continue
        out[title_of(k)] = v
    return out


def test_kind_cells_and_on_dates(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    page = got.page
    kinds = by_title(page, "otype")
    assert kinds[FELLOW] == "apply fellowship" and kinds[HACK] == "compete hackathon"
    assert kinds[SUMMIT] == "attend conference" and kinds[NOREAD] == "apply internship"
    assert all(v.split(" ")[0] in ("apply", "attend", "compete") for v in kinds.values())
    dims = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines td.otype'))
              .every((td) => !td.querySelector('span') || td.querySelector('span').classList.contains('dim'))"""
    )
    assert dims
    header = page.evaluate(
        "() => Array.from(document.querySelectorAll('#panel-deadlines th')).map((t) => t.textContent)"
    )
    assert any(h.startswith("kind") for h in header) and not any(
        h.startswith("type") for h in header
    )
    dates = by_title(page, "date")
    assert dates[SUMMIT].startswith("on ")
    assert [t for t, v in dates.items() if v.startswith("on ")] == [SUMMIT]
    assert got.errors == []
    got.context.close()


def test_getting_there_and_length_cells(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    reach = by_title(got.page, "reach")
    assert reach[FELLOW] == "flight · paid"
    assert reach[HACK] == "no flight · you pay"
    assert reach[SUMMIT] == "abroad · not stated"
    assert reach[REMOTE] == "remote" and reach[NOREAD] == "–"
    assert reach[MYSTERY] == "flight · not stated"
    assert "?" not in "".join(reach.values())
    length = by_title(got.page, "length")
    assert length[FELLOW] == "10 wk" and length[HACK] == "1 d" and length[REMOTE] == "–"
    got.context.close()


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_mode_word_is_never_clipped(browser: Any, site: Path, width: int, scheme: str) -> None:
    got = opened(browser, site.as_uri(), width=width, scheme=scheme)
    # the longest words are on the page, in both columns
    kinds, reach = by_title(got.page, "otype"), by_title(got.page, "reach")
    assert kinds[GRANT] == "apply travel grant" and kinds[INSIGHT] == "attend insight day"
    # DESIGN 51: from 1920 the cell names the place too
    # DESIGN 57, 61: at 1280 "not stated" gives its room to the copy column; the panel says it
    want = {1280: "no flight", 1440: "no flight · not stated"}.get(
        width, "no flight · not stated · Detroit"
    )
    assert reach[GRANT] == reach[INSIGHT] == want
    clipped = got.page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines td.reach, #panel-deadlines td.otype'))
              .filter((td) => td.scrollWidth > td.clientWidth).map((td) => td.textContent)"""
    )
    assert clipped == []
    small = got.page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines td.reach, #panel-deadlines td.otype, #panel-deadlines td.length'))
              .filter((td) => parseFloat(getComputedStyle(td).fontSize) < 12).length"""
    )
    assert small == 0
    if width == 1280:
        # the item's title keeps room for 32 characters
        room = got.page.evaluate(
            """() => { const td = document.querySelector('#panel-deadlines td.program');
                 const probe = document.createElement('span');
                 probe.textContent = 'Fake Summer Fellowship on Fake T';
                 probe.style.cssText = 'position:absolute; visibility:hidden; white-space:nowrap';
                 td.appendChild(probe); const w = probe.getBoundingClientRect().width; probe.remove();
                 return td.clientWidth >= w; }"""
        )
        assert room
    got.context.close()


TAIL = """() => {
  const shown = !!document.querySelector('#panel-deadlines th[data-col="length"]');
  const out = [];
  for (const td of document.querySelectorAll('#panel-deadlines td.program')) {
    const s = td.querySelector('.pl');
    if (!s) continue;
    const a = s.getBoundingClientRect(), b = td.getBoundingClientRect();
    out.push([td.textContent, s.textContent.trim(),
              s.scrollWidth <= s.clientWidth + 0.5 && a.width > 0 && a.right <= b.right + 0.5]);
  }
  return {shown, out}; }"""


# with these invented rows the length column gives way at 1024, and at 1580 with the panel open
# (the real list, with more columns, gives way at 1440 with the panel closed)
@pytest.mark.parametrize(("width", "panel"), [(1024, False), (1580, True)])
def test_the_length_word_in_the_tail_is_whole(
    browser: Any, site: Path, width: int, panel: bool
) -> None:
    got = opened(browser, site.as_uri(), width=width)
    if panel:
        panel_of(got.page, FELLOW)
    tail = got.page.evaluate(TAIL)
    assert not tail["shown"], "the length column drops into the item tail here"
    words = {title_of(t): w for t, w, _ in tail["out"] if not t.startswith("Fake bulk")}
    assert words[INSIGHT] == "· 11 d" and words[FELLOW] == "· 10 wk"
    assert [t for t, _, whole in tail["out"] if not whole] == []
    got.context.close()


def test_the_dim_noun_has_contrast(browser: Any, site: Path) -> None:
    for scheme in ("light", "dark"):
        got = opened(browser, site.as_uri(), scheme=scheme)
        ratio = got.page.evaluate(
            """() => { const s = document.querySelector('#panel-deadlines td.otype span.dim');
              const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number);
              const lum = (c) => { const v = rgb(c).map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
                return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
              let el = s, bg = 'rgba(0, 0, 0, 0)';
              while (el && (bg === 'rgba(0, 0, 0, 0)' || bg === 'transparent')) { bg = getComputedStyle(el).backgroundColor; el = el.parentElement; }
              const a = lum(getComputedStyle(s).color), b = lum(bg);
              return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }"""
        )
        assert ratio >= 4.5, (scheme, ratio)
        got.context.close()


def test_hover_changes_nothing(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    page = got.page
    sel = "#panel-deadlines td.reach"
    before = page.eval_on_selector(
        sel,
        "(td) => [getComputedStyle(td).color, getComputedStyle(td).background, td.textContent, td.title]",
    )
    page.hover(sel)
    after = page.eval_on_selector(
        sel,
        "(td) => [getComputedStyle(td).color, getComputedStyle(td).background, td.textContent, td.title]",
    )
    assert before == after and page.locator("[role=tooltip]:visible").count() == 0
    got.context.close()


def test_every_number_has_its_noun(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    texts = list(by_title(got.page, "length").values()) + list(by_title(got.page, "reach").values())
    for t in texts:
        assert (
            t == "–"
            or not any(w.isdigit() for w in t.split())
            or any(u in t.split() for u in ("h", "d", "wk", "mo", "yr"))
        )
    got.context.close()


def panel_of(page: Any, title: str) -> str:
    page.locator("#panel-deadlines td.program", has_text=title).first.click()
    if not page.evaluate("() => !document.querySelector('#detail').hidden"):
        details(page)
    page.wait_for_function(
        "(t) => !document.querySelector('#detail').hidden && document.querySelector('#detail').textContent.includes(t)",
        arg=title,
    )
    return str(page.inner_text("#detail"))


def facts_of(page: Any) -> dict[str, str]:
    return dict(
        page.evaluate(
            """() => Array.from(document.querySelectorAll('#detail .d-fact')).map((f) =>
                 [f.querySelector('dt').textContent, f.querySelector('dd').textContent])"""
        )
    )


def test_panel_kind_dates_and_getting_there(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    page = got.page
    text = panel_of(page, FELLOW)
    assert page.inner_text("#detail .d-sub").startswith("apply · fellowship · 10 wk")
    # DESIGN 51: the answers lead, as label and value; the sections keep the evidence
    assert facts_of(page)["apply by"] == "Jan 2 · 16d left"
    assert facts_of(page)["where"].startswith("flight · paid · Berkeley")
    assert "Getting there" in text and text.count("Berkeley") == 1
    assert "Travel: paid “Travel is covered for every fake fellow”" in text
    assert "Length:" not in text  # "10 weeks" beside the subtitle's "10 wk" is the same fact
    assert "C copy for Docs" in text
    page.keyboard.press("Escape")
    text = panel_of(page, HACK)
    assert facts_of(page)["enter by"].startswith("Dec 20 · ")
    assert page.inner_text("#detail .d-sub").startswith("compete · hackathon")
    page.keyboard.press("Escape")
    text = panel_of(page, SUMMIT)
    assert facts_of(page)["happens"] == "Jan 6 · in 20d · register-by date not stated"
    assert "Travel: the page doesn't say. Counted as you pay." in text
    page.keyboard.press("Escape")
    text = panel_of(page, BLOCKED)
    assert "Travel: page not read (it blocks automated reading). Not denied, only unknown." in text
    page.keyboard.press("Escape")
    text = panel_of(page, MYSTERY)
    assert "Format not stated; counted as in person." in text
    assert (
        "Travel: the reading said funded but quoted nothing about travel; treated as not stated."
        in text
    )
    page.keyboard.press("Escape")
    text = panel_of(page, REMOTE)
    assert "Travel:" not in text and "Length: not stated. Counted as 28 days." in text
    got.context.close()


GROUPED = """(key) => { const th = document.querySelector('#panel-deadlines th[data-col="' + key + '"]');
  th.click(); const out = []; let g = '';
  for (const tr of document.querySelectorAll('#panel-deadlines tbody tr')) {
    if (tr.classList.contains('grp')) { g = tr.textContent.trim(); continue; }
    if (tr.dataset.nav === undefined) continue;
    const c = (k) => (tr.querySelector('td.stop[data-key="' + k + '"]') || {textContent: ''}).textContent;
    out.push([g, tr.querySelector('td.program').textContent.trim(), c('reach'), c('length')]); }
  return out; }"""
EASE = ["remote", "no trip", "Chicago", "near", "no flight", "flight", "abroad"]
PAYS = ["paid", "part-paid", "not stated", "you pay"]
UNITS = {"h": 1 / 24, "d": 1, "wk": 7, "mo": 30.4, "yr": 365}


def ease(word: str) -> float:
    if word == "–":
        return 999
    mode, _, pay = word.partition(" · ")
    return EASE.index(mode.split(" ")[0] if mode.startswith("near") else mode) * 10 + (
        PAYS.index(pay) if pay else 0
    )


def days(word: str) -> float:
    n, _, unit = word.partition(" ")
    return float(n) * UNITS[unit] if unit else 999  # "–", or blank beside a "–" (DESIGN 51)


def groups(rows_: list[list[str]]) -> dict[str, list[list[str]]]:
    out: dict[str, list[list[str]]] = {}
    for r in rows_:
        out.setdefault(r[0], []).append(r)
    return out


def test_o_sorts_getting_there_and_length(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    page = got.page
    easy = page.evaluate(GROUPED, "reach")
    hard = page.evaluate(GROUPED, "reach")
    longest = page.evaluate(GROUPED, "length")
    shortest = page.evaluate(GROUPED, "length")
    for g in groups(easy).values():
        keys = [ease(r[2]) for r in g]
        assert keys == sorted(keys)
    for g in groups(hard).values():
        keys = [ease(r[2]) for r in g if r[2] != "–"]
        assert keys == sorted(keys, reverse=True)
        assert [r[2] for r in g][len(keys) :] == ["–"] * (len(g) - len(keys))
    for g in groups(longest).values():
        known = [days(r[3]) for r in g if r[3] not in ("–", "")]
        assert known == sorted(known, reverse=True)
        assert all(r[3] in ("–", "") for r in g[len(known) :])
    for g in groups(shortest).values():
        known = [days(r[3]) for r in g if r[3] not in ("–", "")]
        assert known == sorted(known)
    whole = [sorted(r[1] for r in x) for x in (easy, hard, longest, shortest)]
    assert whole[0] == whole[1] == whole[2] == whole[3]
    assert any(len(g) > 2 for g in groups(easy).values())
    got.context.close()


def test_funded_covers_leave_the_fare_to_getting_there(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri(), hash_="#funded")
    page = got.page
    covers = page.evaluate(
        """() => Array.from(document.querySelectorAll('#panel-deadlines tr[data-nav]')).map((tr) => [
             (tr.querySelector('td.reach') || {textContent: ''}).textContent,
             (tr.querySelector('td.perks') || {textContent: ''}).textContent])"""
    )
    assert covers, "Funded lists the travel-tagged row"
    for reach, perks in covers:
        if " · " in reach:
            assert "travel" not in perks
    got.context.close()


def rich(page: Any) -> list[dict[str, str]]:
    return list(page.evaluate("() => window.__rich"))


def toast(page: Any) -> str:
    page.wait_for_selector("#td-toast.on")
    return str(page.inner_text("#td-toast"))


def focus_row(page: Any, title: str) -> None:
    page.locator("#panel-deadlines td.program", has_text=title).first.click()


def test_static_copy_one_then_all(browser: Any, site: Path) -> None:
    got = opened(browser, site.as_uri())
    page = got.page
    focus_row(page, FELLOW)
    page.keyboard.press("Shift+C")
    first = rich(page)[-1]
    # DESIGN 61: one program is a document to write in, never a table
    assert "<table" not in first["html"]
    for bad in ("background", "class="):
        assert bad not in first["html"]
    hrefs = page.evaluate(
        "(h) => { const d = document.createElement('div'); d.innerHTML = h; return Array.from(d.querySelectorAll('a')).map((a) => a.getAttribute('href')); }",
        first["html"],
    )
    assert hrefs and all(h.startswith("https://") for h in hrefs)
    lines = first["text"].split("\n")
    assert lines == [
        FELLOW,
        "Deadline: Jan 2, 2027 (no time stated)",
        "Application link: https://fake.example/apply",
        "Questions: not visible without opening the form",
        "",
        "",
        "",
    ]
    n = page.locator("#panel-deadlines tr[data-nav]").count()
    assert toast(page) == (
        f"Copied {FELLOW} · 0 questions, they need atlr serve · paste into Google Docs"
        f" · C again: all {n} shown"
    )
    page.keyboard.press("Shift+C")
    second = rich(page)[-1]
    assert second["html"].count("<tr") == n + 1
    assert (
        second["text"].split("\n")[0]
        == "Opportunity\tKind\tDeadline\tFirst-years\tMaterials\tPrompts\tGetting there"
    )
    page.wait_for_function(
        f"() => document.querySelector('#td-toast').textContent.startsWith('Copied {n} opportunities')"
    )
    # a row with no reading: "–", the page doesn't say
    unread = next(r for r in second["text"].split("\n") if r.startswith(NOREAD))
    assert unread.split("\t")[-1] == "–"
    # after 4 s, C copies one row again
    page.clock.set_fixed_time(CLOCK + timedelta(seconds=10))
    page.keyboard.press("Shift+C")
    page.clock.set_fixed_time(CLOCK + timedelta(seconds=20))
    page.keyboard.press("Shift+C")
    assert not rich(page)[-1]["text"].startswith("Opportunity\tKind")
    got.context.close()


def test_the_list_copy_is_capped(browser: Any, tmp_path: Path) -> None:
    big = build(tmp_path / "big", extra=300)
    got = opened(browser, big.as_uri())
    page = got.page
    n = page.locator("#panel-deadlines tr[data-nav]").count()
    assert n > 300
    focus_row(page, FELLOW)
    page.keyboard.press("Shift+C")
    page.keyboard.press("Shift+C")
    assert rich(page)[-1]["html"].count("<tr") == 301
    page.wait_for_function(
        f"() => document.querySelector('#td-toast').textContent.startsWith('Copied the first 300 of {n} opportunities')"
    )
    got.context.close()


# ---- served mode: /api/apply -------------------------------------------------------------------


def write_writing(root: Path, item_id: str) -> Path:
    writing = root / "writing"
    (writing / "docs").mkdir(parents=True)
    doc = "1ExampleDocIdAbC9"
    (writing / "application-requirements-all.json").write_text(
        json.dumps(
            [
                {
                    "id": item_id,
                    "first_year_ok": "yes",
                    "materials": ["CV", "one fake essay"],
                    "prompts": [
                        {"text": PROMPT, "limit": "200 words"},
                        {"text": PARA, "limit": "one page"},
                    ],
                    "recommenders": "1 fake letter",
                    "url": "https://fake.example/form",
                    "note": "n",
                }
            ]
        )
    )
    (writing / "prompt-matches.jsonl").write_text(
        json.dumps(
            {
                "opportunity_id": item_id,
                "prompt": PROMPT,
                "matches": [{"piece": doc, "title": "t", "why_lines": ["never sent"]}],
            }
        )
        + "\n"
    )
    (writing / "catalog.json").write_text(
        json.dumps(
            {"pieces": [{"canonical_id": doc, "title": "My fake essay", "authorship": "user"}]}
        )
    )
    (writing / "docs" / f"{doc}.md").write_text(
        '---\nmimeType: "application/vnd.google-apps.document"\n---\n'
    )
    return writing


@pytest.fixture
def served(site: Path, tmp_path: Path) -> Iterator[str]:
    fellow = next(i for i in items() if i.title == FELLOW)
    local = tmp_path / "local"
    srv: AtelierServer = make_server(
        site.parent,
        TrackingStore(local / "tracking.json", backups=local / "backups"),
        port=0,
        writing_dir=write_writing(tmp_path, fellow.id),
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def test_served_copy_carries_the_prompts(browser: Any, served: str) -> None:
    context = browser.new_context(
        viewport={"width": 1440, "height": 900}, timezone_id="America/Chicago"
    )

    def route(r: Any) -> None:
        if r.request.url.startswith("http://127.0.0.1"):
            if "/api/" in r.request.url and r.request.method != "GET":
                r.abort()
            else:
                r.continue_()
        else:
            answer_locally(r)

    context.route("**/*", route)
    context.add_init_script(CLIPBOARD_STUB)
    context.add_init_script(RICH)
    page = context.new_page()
    page.clock.set_fixed_time(CLOCK)
    answered: list[str] = []
    page.on("requestfinished", lambda r: answered.append(r.url))
    page.goto(served + "#deadlines")
    ready(page)
    for _ in range(100):
        if any("/api/apply" in u for u in answered):
            break
        page.wait_for_timeout(50)
    page.wait_for_timeout(100)
    focus_row(page, FELLOW)
    page.keyboard.press("Shift+C")
    copied = rich(page)[-1]
    lines = copied["text"].split("\n")
    assert PROMPT + " (200 words)" in lines
    # the reading's own label gives way to the words that say it
    assert "A short goals statement. (1 page) (not the form's exact words)" in lines
    assert lines[-2:] == ["Past pieces", "Question 1: My fake essay"]
    assert "Materials: CV; one fake essay" in lines and "Letters: 1 fake letter" in lines
    assert "Application link: https://fake.example/form" in lines
    assert "never sent" not in copied["html"]
    assert "https://docs.google.com/document/d/1ExampleDocIdAbC9/edit" in copied["html"]
    assert toast(page).startswith(
        f"Copied {FELLOW} · 2 questions · paste into Google Docs · C again: all "
    )
    assert "atlr serve" not in toast(page)
    # one not read yet
    page.keyboard.press("Escape")
    page.clock.set_fixed_time(CLOCK + timedelta(seconds=30))
    focus_row(page, NOREAD)
    page.keyboard.press("Shift+C")
    page.wait_for_function(
        "() => document.querySelector('#td-toast').textContent.includes('0 questions, none known')"
    )
    context.close()


def test_deadline_text_aoe_and_dst(browser: Any, tmp_path: Path) -> None:
    its = items()
    its[0] = replace(its[0], deadline=date(2027, 3, 14))
    out = write(tmp_path / "dst", its, reach=(rows(its), CONFIG)).parent

    def at(instant: str) -> list[str]:
        def patch(rows_: list[dict[str, Any]]) -> None:
            for r in rows_:
                if r["title"] == FELLOW:
                    r["assessment"] = {
                        "deadline_at": instant,
                        "open_score": 4,
                        "open_label": "x",
                        "open_reason": "x",
                        "open_by": "x",
                        "provenance": "page",
                        "confidence": "high",
                        "funded": True,
                        "perks": [],
                    }

        from v6_helpers import patch_items

        patch_items(out, patch)
        got = opened(browser, (out / "index.html").as_uri())
        focus_row(got.page, FELLOW)
        got.page.keyboard.press("Shift+C")
        text = rich(got.page)[-1]["text"].split("\n")
        got.context.close()
        return [line for line in text if line.startswith("Deadline: ")]

    # 11:59 PM AoE on Mar 13 is 6:59 AM in Chicago on Mar 14, the first day of US daylight time
    assert at("2027-03-13T23:59:00-12:00") == [
        "Deadline: Mar 14, 2027, 6:59 AM CT (Mar 13, 11:59 PM AoE)"
    ]
    # the day before the switch: 11:59 PM AoE is 5:59 AM standard time
    assert at("2027-03-12T23:59:00-12:00") == [
        "Deadline: Mar 13, 2027, 5:59 AM CT (Mar 12, 11:59 PM AoE)"
    ]
