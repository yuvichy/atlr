"""Opportunities, Funded, To do, Applications and the sidebar (DESIGN.md 57). Each test names the
ledger entry it guards; the ledger itself is private, so only its ids and invented programs, people
and forms stand here.

Headless Chromium against the real local server with invented kits; every non-GET /api request is
refused; the clock is pinned to Thu 17 Dec 2026, noon in Chicago.
"""

import json
import re
import threading
import urllib.request
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, person, program
from test_redesign_browser import CONTRAST, HANGING
from v6_helpers import (
    CLIPBOARD_STUB,
    CLOCK,
    answer_locally,
    details,
    iso_days_ago,
    launch,
    msg,
    open_url,
    patch_items,
    press,
    sel,
    write,
)

from atelier.fit import annotate, config_json, load_fit
from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.server import TrackingStore, make_server

pytestmark = pytest.mark.browser

ROOT = Path(__file__).resolve().parents[1]
V2_KEY = "atelier.status.v2"
LANTERN = "Lantern Safety Fellowship"  # yours: a kit, due tomorrow at 5 PM
HARBOR = "Harbor Research Summer"  # yours: a kit whose questions overlap with Lantern's
MARSH = "Marsh Travel Grant"  # yours: starred, no kit, due in 4 days
QUILL = "Quill Safety Prize"  # core, not starred, 6 days
PEBBLE = "Pebble Build Weekend"  # maybe, 2 days; its board says "Online"
FERRY = "Ferry Town Hack"  # maybe, 3 days; its board names a town
OSPREY = "Osprey Trip Fund"  # core and funded, 30 days
CLOSED_YEAR = "Thistle Summer School"  # closed this year, back next year
UNDATED = "Bramble Open Call"
OVER = "Cinder Workshop"  # passed
LONG = "The Willowbrook Institute Undergraduate Research Fellowship in Everything Else"
IDA, OTIS, WREN = "Ida Fernsby", "Otis Tarwyke", "Wren Halloway"
TASK = "manual:passport"

KIT = """# {title}

## At a glance

- **Due:** {due}
- **Link:** https://forms.example.org/{slug}

## Exactly what they ask

I read this form on 2026-12-10.

- "Full name *"
{asks}

## What I need from you

- [x] Transcript
- [ ] Statement
"""
WHY = '"Why do you want to take part in this program? *" (200 words)'
PROJECT = '"Tell us about a project you are proud of." (up to 150 words)'
WHY_2 = '"What draws you to this summer, and what do you hope to learn?" (3–5 sentences)'
CLAIM = '"Name one paper you would like to repeat." (no limit)'


def day(n: int) -> Any:
    return TODAY + timedelta(days=n)


def items() -> list[Opportunity]:
    def dated(title: str, kind: OppType, n: int) -> Opportunity:
        return program(title, kind, deadline=day(n), deadline_kind=DeadlineKind.REAL)

    return [
        dated(LANTERN, OppType.POSITION, 1),
        dated(HARBOR, OppType.POSITION, 21),
        dated(MARSH, OppType.FUNDING, 4),
        dated(QUILL, OppType.FUNDING, 6),
        dated(PEBBLE, OppType.EVENT, 2),
        dated(FERRY, OppType.EVENT, 3),
        dated(OSPREY, OppType.FUNDING, 30),
        dated(LONG, OppType.POSITION, 40),
        dated(OVER, OppType.EVENT, -4),
        program(CLOSED_YEAR, OppType.POSITION),
        program(UNDATED, OppType.POSITION),
        person(IDA, "physics", 0.9),
        person(OTIS, "physics", 0.8),
        person(WREN, "physics", 0.7),
    ]


def _reach(word: str, place: str = "", **kw: Any) -> dict[str, Any]:
    return {"word": word, "mode": word.split(" · ")[0], "pay": word.split(" · ")[-1], "place": place,
            "length_word": "6 wk", **kw}  # fmt: skip


def _shape(rows: list[dict[str, Any]]) -> None:
    by = {r["title"]: r for r in rows}
    for r in rows:
        r["fit_tier"], r["fit_why"] = "maybe", "test"
    by[LANTERN].update(
        kind={"verb": "apply", "noun": "fellowship"},
        kit="lantern.md",
        reach=_reach("abroad · part-paid", "Oslo"),
        assessment={"deadline_at": "2026-12-18T17:00:00-06:00", "open_score": 4},
    )
    by[HARBOR].update(
        kind={"verb": "apply", "noun": "internship"},
        kit="harbor.md",
        reach=_reach("flight · not stated", "Portland"),
        assessment={"open_score": 2},
    )
    by[MARSH].update(kind={"verb": "apply", "noun": "travel grant"}, category="travel")
    by[MARSH]["reach"] = _reach("no trip")
    by[QUILL].update(
        kind={"verb": "compete", "noun": ""},
        fit_tier="core",
        rec_level="yellow",
        rec_why="AI safety · funded · first-year: unclear · closes Dec 23",
        reach=_reach("remote"),
    )
    for title, said in (
        (PEBBLE, "Online · $500 in prizes"),
        (FERRY, "Ferrytown, Canada · by Tern"),
    ):
        by[title].update(
            kind={"verb": "compete", "noun": "hackathon"},
            sources=["Devpost hackathons"],
            description=said,
        )
    by[OSPREY].update(
        kind={"verb": "attend", "noun": "conference"},
        fit_tier="core",
        category="travel",
        reach=_reach("abroad · paid", "Lisbon"),
        # an hour, a score and three things it covers: Funded's widest row
        assessment={
            "deadline_at": "2027-01-16T17:00:00-06:00",
            "open_score": 2,
            "funded": True,
            "perks": [
                {"kind": k, "quote": "covered", "value": "full"}
                for k in ("travel", "housing", "stipend")
            ],
        },
    )
    by[LONG].update(
        kind={"verb": "apply", "noun": "research"},
        category="travel",
        reach=_reach("Chicago"),
        assessment={"open_score": 4},
    )
    by[CLOSED_YEAR].update(kind={"verb": "apply", "noun": "school"}, open_status="next_year")
    by[UNDATED].update(kind={"verb": "apply", "noun": "program"})
    for name in (IDA, OTIS, WREN):
        by[name]["contact_email"] = name.split()[0].lower() + "@example.edu"


def ids() -> dict[str, str]:
    return {i.title: i.id for i in items()}


STAR = {"star": True, "star_at": "2026-12-10T10:00:00Z"}


def state() -> dict[str, Any]:
    by = ids()
    emailed = {**STAR, "level": "emailed", "dates": {"emailed": iso_days_ago(12)}}
    return {
        "version": 2,
        "items": {
            by[MARSH]: dict(STAR),
            by[OVER]: dict(STAR),
            by[IDA]: dict(STAR),
            by[OTIS]: dict(STAR),
            by[WREN]: emailed,
            TASK: {**STAR, "due": "2026-12-19"},
        },
        "manual": [
            {
                "id": TASK,
                "title": "Renew the library card",
                "kind": "other",
                "url": "",
                "added": "2026-12-10T10:00:00Z",
            }
        ],
    }


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("work")
    config = load_fit(ROOT / "fit.example.toml")
    write(root / "site", annotate(items(), config), fit=config_json(config))
    patch_items(root / "site", _shape)
    kits = root / "local" / "applications"
    kits.mkdir(parents=True)
    for slug, title, due, asks in (
        ("lantern", LANTERN, "2026-12-18T17:00-06:00", (WHY, PROJECT)),
        ("harbor", "Harbor kit", "2027-01-07T23:59-12:00", (WHY_2, CLAIM)),
    ):
        text = KIT.format(title=title, slug=slug, due=due, asks="\n".join("- " + a for a in asks))
        (kits / f"{slug}.md").write_text(text, encoding="utf-8")
    store = TrackingStore(root / "local" / "tracking.json", backups=root / "local" / "b")
    srv = make_server(root / "site", store, port=0, kits_dir=kits)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()
    srv.server_close()
    thread.join(5)


Opener = Callable[..., Any]


@pytest.fixture
def opener(browser: Any, served: str) -> Iterator[Opener]:
    opened: list[tuple[Any, list[str]]] = []

    def go(
        hash_: str,
        *,
        width: int = 1440,
        height: int = 900,
        st: dict[str, Any] | None = None,
        now: datetime = CLOCK,
        scheme: str = "light",
        prompts: dict[str, Any] | None = None,
    ) -> Any:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
            color_scheme=scheme,
            timezone_id="America/Chicago",
        )

        def guard(route: Any) -> None:
            req = route.request
            if req.url.endswith("/api/apply"):
                route.fulfill(json={"apply": prompts or {}})
            elif "/api" in req.url and req.method != "GET":
                route.abort()
            elif req.url.startswith("http://127.0.0.1"):
                route.continue_()
            else:
                answer_locally(route)

        context.route("**/*", guard)
        context.add_init_script(CLIPBOARD_STUB)
        for key, value in (
            (V2_KEY, json.dumps(st if st is not None else state())),
            ("atelier.notice.x-stars.v1", "seen"),
            ("atelier.notice.keys.v2", "seen"),
        ):
            context.add_init_script(
                f"localStorage.getItem({key!r}) || localStorage.setItem({key!r}, {json.dumps(value)})"
            )
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.clock.set_fixed_time(now)
        with page.expect_response("**/api/kits"):
            page.goto(served + hash_)
        page.wait_for_selector(".panel:not([hidden]) tr[data-nav]")
        page.wait_for_timeout(100)  # the page draws once more with the kits
        opened.append((context, errors))
        return page

    yield go
    for context, errors in opened:
        assert errors == []
        context.close()


def until(page: Any, expr: str, tries: int = 200) -> None:
    for _ in range(tries):
        if page.evaluate(f"() => Boolean({expr})"):
            return
        page.wait_for_timeout(25)
    raise AssertionError(f"never true: {expr}")


def heads(page: Any) -> list[str]:
    out: list[str] = page.eval_on_selector_all(
        ".panel:not([hidden]) thead th",
        "ths => ths.map((t) => t.textContent.replace(/ [↑↓]$/, ''))",
    )
    return out


def table(page: Any) -> list[tuple[str, str, str]]:
    """(group, key, title) of every row on the page; a fold line's title is its words."""
    out: list[list[str]] = page.evaluate(
        """() => { let g = ''; const out = [];
          for (const r of document.querySelectorAll('.panel:not([hidden]) tbody tr')) {
            if (r.classList.contains('grp')) { g = r.querySelector('.grp-name').textContent; continue; }
            if (r.dataset.nav === undefined) continue;
            const t = r.querySelector('td.program') || r;
            out.push([g, r.dataset.key, (t.querySelector('.pt') || t.firstChild.firstChild || t).textContent]);
          } return out; }"""
    )
    return [(g, k, t) for g, k, t in out]


def places(page: Any, title: str) -> list[str]:
    at = ids()[title]
    return [g for g, k, _ in table(page) if k in (at, "star:" + at)]


def cell(page: Any, title: str, column: str) -> str:
    row = f".panel:not([hidden]) tr[data-key='{ids()[title]}'] td.{column}"
    return str(page.locator(row).inner_text()).strip()


def to(page: Any, key: str) -> None:
    """The cursor on a row, by the keys: on To do a click would open it."""
    press(page, "Home")
    for _ in range(40):
        if sel(page)["key"] == key:
            return
        press(page, "ArrowDown")
    raise AssertionError(f"no row {key}")


def list_folds(page: Any) -> None:
    shut = "#panel-deadlines td[data-action=fold-dl][aria-expanded=false]"
    while page.locator(shut).count():
        page.locator(shut).first.click()


def due_rows(page: Any) -> list[tuple[str, str, str]]:
    out: list[list[str]] = page.evaluate(
        """() => { let g = document.querySelector('#due-label').textContent; const out = [];
          for (const n of document.querySelectorAll('#due-list > *')) {
            if (n.classList.contains('due-sub')) { g = n.textContent; continue; }
            if (!n.classList.contains('due-row')) continue;
            const t = (s) => (n.querySelector(s) || {textContent: ''}).textContent;
            out.push([g, t('.due-title'), t('.due-why')]);
          } return out; }"""
    )
    return [(a, b, c) for a, b, c in out]


# ---- Opportunities and Funded: the Starred section ----------------------------------------------------


@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_D038_a_star_stands_in_the_section_and_in_its_place(opener: Opener, hash_: str) -> None:
    page = opener(hash_)
    assert places(page, MARSH) == ["Starred", "Closing this week"]
    assert table(page)[0][1] == "star:" + ids()[MARSH]


def test_D038_starring_leaves_the_row_the_cursor_and_the_eye_in_place(opener: Opener) -> None:
    page = opener("#deadlines", height=420)
    key = ids()[OSPREY]
    to(page, key)
    top = "() => document.querySelector('#panel-deadlines tr.sel').getBoundingClientRect().top"
    was, order = page.evaluate(top), [r for r in table(page) if not r[1].startswith("star:")]
    press(page, "x")
    assert sel(page)["key"] == key
    assert abs(page.evaluate(top) - was) <= 1
    assert [r for r in table(page) if not r[1].startswith("star:")] == order
    assert places(page, OSPREY) == ["Starred", "Next few weeks"]
    assert msg(page) == ""  # D082


def test_D038_unstarring_a_copy_goes_to_the_next_copy(opener: Opener) -> None:
    st = state()
    st["items"][ids()[OSPREY]] = dict(STAR)
    page = opener("#deadlines", st=st)
    to(page, "star:" + ids()[MARSH])
    press(page, "x")
    assert sel(page)["key"] == "star:" + ids()[OSPREY]
    assert places(page, MARSH) == ["Closing this week"]
    press(page, "x")  # the last open one: its own row in the table
    assert sel(page)["key"] == "fold:starred" or sel(page)["key"] == ids()[OSPREY]


def test_D038_see_starred_shows_the_section_alone_by_word_key_and_esc(opener: Opener) -> None:
    page = opener("#deadlines")
    word = page.locator("#see .see-word")
    assert page.inner_text("#see").split() == ["see", "starred", "1"]
    everything = table(page)
    word.click()
    assert {g for g, _, _ in table(page)} == {"Starred"}
    assert word.get_attribute("aria-pressed") == "true"
    word.click()
    assert table(page) == everything
    to(page, ids()[MARSH])
    assert "p see starred" in page.inner_text("#keys")
    press(page, "p")
    assert sel(page)["key"] == "star:" + ids()[MARSH]  # the same program
    press(page, "Escape")
    assert table(page) == everything and word.get_attribute("aria-pressed") == "false"
    press(page, "p")
    press(page, "ControlOrMeta+z")
    assert table(page) == everything


def test_D038_see_starred_with_no_star_says_how_to_get_one(opener: Opener) -> None:
    page = opener("#deadlines", st={"version": 2, "items": {}, "manual": []})
    press(page, "p")
    assert "x stars a row" in page.inner_text("#panel-deadlines")


# ---- what a row says --------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 1440, 1920])
@pytest.mark.parametrize("hash_", ["#deadlines", "#funded"])
def test_D103_every_item_names_its_kind(opener: Opener, hash_: str, width: int) -> None:
    page = opener(hash_, width=width)
    list_folds(page)
    assert "kind" in heads(page)
    assert cell(page, OSPREY, "otype") == "attend conference"
    cut = "tds => tds.filter((t) => t.scrollWidth > t.clientWidth).map((t) => t.textContent)"
    assert page.eval_on_selector_all("#panel-deadlines td.otype, #panel-deadlines th", cut) == []


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_D111_getting_there_is_read_whole_in_the_row(opener: Opener, width: int) -> None:
    page = opener("#deadlines", width=width)
    assert "getting there" in heads(page)
    assert cell(page, LANTERN, "reach").startswith("abroad · part-paid")
    # with no room for it, "not stated" is left to the panel, never the trip itself
    trip = cell(page, HARBOR, "reach")
    assert trip == {1280: "flight", 1920: "flight · not stated · Portland"}.get(width, trip)
    assert trip.startswith("flight")
    cut = "tds => tds.filter((t) => t.scrollWidth > t.clientWidth).map((t) => t.textContent)"
    assert page.eval_on_selector_all("#panel-deadlines td.reach", cut) == []
    if width == 1440:
        assert "getting there" in heads(opener("#funded", width=width))


def test_D111_a_boards_own_place_fills_the_cell(opener: Opener) -> None:
    page = opener("#deadlines")
    assert cell(page, PEBBLE, "reach") == "remote"
    assert cell(page, FERRY, "reach") == "in person"
    to(page, ids()[FERRY])
    details(page)
    text = page.inner_text("#detail")
    assert "Ferrytown, Canada" in text and "from the listing" in text


def test_D119_D130_what_has_no_date_folds_in_lines_of_its_own(opener: Opener) -> None:
    page = opener("#deadlines")
    folds = [t for _, k, t in table(page) if k.startswith("fold:") and k != "fold:starred"]
    words = " | ".join(page.locator("#panel-deadlines tr.fold-row").all_inner_texts())
    assert len(folds) == 3
    assert "1 with no date announced" in words and "1 for next year, closed to you now" in words
    assert "1 passed" in words and "everything else" not in words
    list_folds(page)
    assert places(page, CLOSED_YEAR) == ["Next year"]
    assert places(page, UNDATED) == ["Not announced"]
    assert cell(page, CLOSED_YEAR, "date") == "next year"
    assert cell(page, UNDATED, "date") == "not announced"  # D129
    to(page, ids()[CLOSED_YEAR])
    details(page)
    assert "this year's round is closed" in page.inner_text("#detail .d-facts")


def test_D117_a_programs_answers_come_first(opener: Opener) -> None:
    page = opener("#deadlines")
    to(page, ids()[LANTERN])
    details(page)
    labels = page.locator("#detail .d-facts dt").all_inner_texts()
    assert labels[:3] == ["apply by", "where", "open"]
    assert page.evaluate(HANGING) == []


# ---- the hour, to the moment ---------------------------------------------------------------------------


def test_a_stated_hour_counts_down_on_every_page(opener: Opener) -> None:
    """The user, 2026-12-22: hours left inside a day, the same words in every list."""
    late = CLOCK + timedelta(hours=11)  # 11 PM on Thursday; Lantern closes at 5 PM on Friday
    want = "18 hours left"
    page = opener("#deadlines", now=late)
    left = page.locator(f"tr[data-key='{ids()[LANTERN]}'] td.left")
    assert left.inner_text() == want and "urgent" in left.get_attribute("class")
    assert page.locator("#due-list .due-when").first.inner_text() == want
    todo = opener("#todo", now=late)
    row = todo.locator("tr[data-key='kit:lantern'] td.left")
    assert row.inner_text() == want and row.locator(".urgent").count() == 1
    apps = opener("#applications", now=late)
    assert want in apps.locator(f"tr[data-key='{ids()[LANTERN]}'] td.due").inner_text()
    # the page stays right while it is open
    page.clock.set_fixed_time(late + timedelta(hours=17, minutes=20))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert left.inner_text() == "40 minutes left"


# ---- the sidebar -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("hash_", ["#research", "#deadlines", "#status"])
def test_D133_the_first_screen_says_what_is_next(opener: Opener, hash_: str) -> None:
    page = opener("#people")
    page.evaluate(f"() => {{ location.hash = {hash_!r}; }}")
    until(page, f"location.hash === {hash_!r}")
    rows = due_rows(page)
    assert rows[0] == ("Next for you", LANTERN, "kit · 1 of 2 ticked")
    assert [r[0] for r in rows[1:]].count("Next for you") == 0


def test_D133_with_nothing_due_the_next_core_program_is_named(opener: Opener) -> None:
    page = opener("#deadlines", st={"version": 2, "items": {}, "manual": []})
    # the kits are yours whatever you starred; past them the band's rule decides
    assert due_rows(page)[0][1] == LANTERN


def test_D133_to_do_opens_on_the_first_thing_due(opener: Opener) -> None:
    page = opener("#todo")
    until(page, "document.querySelector('#panel-todo tr.sel')")
    assert sel(page)["key"] == table(page)[0][1]


def test_D137_suggestions_stay_apart(opener: Opener) -> None:
    page = opener("#people", height=1300)
    rows = due_rows(page)
    closing = [r for r in rows if r[0] == "Closing this week"]
    assert ("Closing this week", QUILL, "AI safety · funded") in closing
    assert all(why for _, _, why in closing)  # each says why
    assert MARSH not in [t for _, t, _ in closing]  # yours is not a suggestion
    page.locator("#due-list .due-row", has_text=QUILL).focus()
    press(page, "x")
    assert QUILL in [t for g, t, _ in due_rows(page) if g != "Closing this week"]
    assert json.loads(page.evaluate(f"localStorage.getItem('{V2_KEY}')"))["items"][ids()[QUILL]][
        "star"
    ]
    assert msg(page) == ""  # D082
    assert page.evaluate("document.activeElement.classList.contains('due-row')")
    # d dismisses one for good
    page.locator("#due-list .due-row", has_text=FERRY).focus()
    press(page, "d")
    assert FERRY not in [t for _, t, _ in due_rows(page)]


def test_D191_closing_this_week_is_in_order(opener: Opener) -> None:
    page = opener("#people", height=1300)
    closing = [t for g, t, _ in due_rows(page) if g == "Closing this week"]
    assert closing == [PEBBLE, FERRY, QUILL]  # 2, 3 and 6 days


# ---- To do ----------------------------------------------------------------------------------------------------


def test_D086_anything_can_be_not_doing(opener: Opener) -> None:
    page = opener("#todo")
    for key in ("kit:lantern", ids()[MARSH], TASK):
        to(page, key)
        press(page, "d")
        assert "Finished already" not in msg(page)
        row = page.locator(f"#panel-todo tr.done-row[data-key='{key}']")
        assert row.locator("td.step").inner_text() == "skipped"
    # the kit's program with it, and d on the row brings both back
    assert LANTERN not in page.inner_text("#due-list")
    to(page, "kit:lantern")
    press(page, "d")
    assert page.locator("#panel-todo tr.done-row[data-key='kit:lantern']").count() == 0
    kept = json.loads(page.evaluate(f"localStorage.getItem('{V2_KEY}')"))["items"]
    assert not kept.get("kit:lantern", {}).get("nfm")
    assert not kept.get(ids()[LANTERN], {}).get("nfm")


def test_D135_to_do_holds_everything_to_act_on(opener: Opener) -> None:
    page = opener("#todo")
    rows = {k: (g, t) for g, k, t in table(page)}
    follow = "follow:" + ids()[WREN]
    assert rows[follow] == ("Due today", "Follow up with " + WREN)
    line = page.locator("#panel-todo tr[data-key='fold:emails']")
    assert line.inner_text() == "▸ 2 people to email · Enter opens the Email list"
    assert rows["kit:lantern"][0] == "Due tomorrow" and rows[TASK][0] == "Closing this week"
    line.locator("td").click()
    assert page.evaluate("document.body.dataset.tab") == "email"
    # x on a follow-up: you wrote again, so the reminder moves on
    page = opener("#todo")
    to_follow = page.locator(f"#panel-todo tr[data-key='{follow}'] td.check")
    to_follow.click()
    assert page.locator(f"#panel-todo tr[data-key='{follow}']").count() == 0
    assert msg(page) == "Followed up · the next reminder is Dec 24"
    kept = json.loads(page.evaluate(f"localStorage.getItem('{V2_KEY}')"))["items"][ids()[WREN]]
    assert kept["follow"] == "2026-12-24" and kept["level"] == "emailed"


def test_D135_n_adds_a_task_with_a_date_and_stays_here(opener: Opener) -> None:
    page = opener("#todo")
    press(page, "n")
    assert page.inner_text("#entry-heading") == "Add a to-do"
    page.keyboard.type("Ask for the transcript")
    press(page, "ArrowDown", "ArrowDown")
    page.keyboard.type("smarch 9")
    press(page, "Enter")
    assert "not a date" in page.inner_text("#entry-error")
    page.fill("#entry-due", "in 2 days")
    assert page.inner_text("#entry-due-said") == "Sat, Dec 19"
    press(page, "Enter")
    assert page.evaluate("document.body.dataset.tab") == "todo"
    row = page.locator("#panel-todo tr.sel")
    assert row.locator("td.program").inner_text() == "Ask for the transcript"
    assert row.locator("td.date").inner_text() == "Dec 19"
    # a task is no program: Opportunities does not list it
    page.evaluate("() => { location.hash = '#deadlines'; }")
    until(page, "document.querySelector('#panel-deadlines tr[data-nav]')")
    assert "transcript" not in page.inner_text("#panel-deadlines")


def test_D135_enter_on_a_task_opens_what_you_wrote(opener: Opener) -> None:
    page = opener("#todo")
    page.locator(f"#panel-todo tr[data-key='{TASK}'] td.program").click()
    assert page.input_value("#entry-due") == "Dec 19, 2026"
    page.fill("#entry-due", "")
    press(page, "Enter")
    assert {k: g for g, k, _ in table(page)}[TASK] == "No date"


# ---- what Funded holds, and what heads it (D105) ----------------------------------------------------------


def test_D105_paid_travel_is_funded_and_a_small_prize_heads_nothing(
    browser: Any, tmp_path: Path
) -> None:
    """A program whose trip is paid ("flight · paid") was missing from Funded, and hackathons with a
    $50 prize filled its first group."""
    paid, part = _reach("flight · paid", "Tern City"), _reach("abroad · part-paid", "Oslo")
    paid.update(travel="full", travel_quote="We pay for your flight.")
    part["travel"] = "partial"

    def prize(amount: str | None) -> dict[str, Any]:
        perk = {"kind": "prize", "quote": "prizes", "value": None, "amount": amount, "by": "ai"}
        return {"funded": True, "perks": [perk]}

    def shape(rows: list[dict[str, Any]]) -> None:
        _shape(rows)
        by = {r["title"]: r for r in rows}
        by[HARBOR].update(reach=paid, category="")
        by[LANTERN].update(reach=_reach("remote") | {"travel": "partial", "pay": None}, category="")
        by[LONG].update(reach=part, category="")
        by[PEBBLE]["assessment"] = prize("$50")
        by[FERRY]["assessment"] = prize(None)
        by[QUILL]["assessment"] = prize("$25,000")
        by[OSPREY]["deadline"] = by[MARSH]["deadline"]

    out = tmp_path / "site"
    config = load_fit(ROOT / "fit.example.toml")
    write(out, annotate(items(), config), fit=config_json(config))
    patch_items(out, shape)
    o = open_url(
        browser, (out / "index.html").as_uri() + "#funded", state={"version": 2, "items": {}}
    )
    page = o.page
    page.wait_for_selector("#panel-deadlines tr[data-nav]")
    names = [t for _, _, t in table(page)]
    assert HARBOR in names and LONG in names and LANTERN not in names
    week = [t for g, _, t in table(page) if g == "Closing this week"]
    # soonest first, but what is only a small prize, or one of no stated size, stands last
    assert week[-2:] == [PEBBLE, FERRY] and week.index(QUILL) < week.index(PEBBLE)
    page.locator(f"#panel-deadlines tr[data-key='{ids()[HARBOR]}'] td.program").click()
    if not page.locator("#detail").is_visible():
        press(page, "Enter")
    assert "travel: “We pay for your flight.”" in page.inner_text("#detail")
    press(page, "Escape")
    page.locator("#panel-deadlines thead th", has_text="item").click()  # a sort you choose holds
    picked = [t for g, _, t in table(page) if g == "Closing this week"]
    assert picked == sorted(week) and picked != week
    assert o.errors == []
    o.context.close()


# ---- undo stays where you are (D083) -------------------------------------------------------------------------


@pytest.mark.parametrize("by_tab", [True, False])
def test_D083_undo_on_funded_stays_on_funded_and_on_its_row(opener: Opener, by_tab: bool) -> None:
    """Undoing a star went to Opportunities and to another row, where the next key would act."""
    page = opener("#deadlines" if by_tab else "#funded")
    if by_tab:
        page.locator("#subtab-funded").click()
    here = "document.querySelector('tr.sel').dataset.key"
    row = f"#panel-deadlines tr[data-key='{ids()[LONG]}']"
    page.locator(row + " td.program").click()
    key = page.evaluate(here)
    press(page, "x")
    assert page.locator(f"#panel-deadlines tr[data-key='star:{key}']").count() == 1
    for keys in ("ControlOrMeta+z", "ControlOrMeta+Shift+z", "ControlOrMeta+z"):
        press(page, keys)
        assert page.evaluate("location.hash") == "#funded", keys
        assert page.locator("#subtab-funded").get_attribute("aria-selected") == "true"
        assert page.evaluate(here) == key
    assert page.locator(f"#panel-deadlines tr[data-key='star:{key}']").count() == 0
    # and from the other tab it goes back to where the action was
    press(page, "x")
    page.locator("#subtab-deadlines").click()
    press(page, "ControlOrMeta+z")
    assert page.evaluate("location.hash") == "#funded" and page.evaluate(here) == key


# ---- questions: one by one, and where they overlap ----------------------------------------------------------


COPIED = """() => { const d = window.__copied || null; return d; }"""
CATCH = """() => document.addEventListener('copy', (e) => {
  window.__copied = {html: e.clipboardData.getData('text/html'), text: e.clipboardData.getData('text/plain')};
})"""


def test_D139_each_question_of_a_kit_copies_alone(opener: Opener) -> None:
    page = opener("#todo")
    page.evaluate(CATCH)
    page.locator("#panel-todo tr[data-key='kit:lantern'] td.program").click()
    asks = page.locator(".kit-ask")
    assert asks.count() == 3 and page.locator(".kit-ask .ask-copy").count() == 3
    press(page, "j")  # the next section, over its questions
    assert page.evaluate("document.activeElement.classList.contains('kit-sec')")
    press(page, "ArrowDown", "ArrowDown")
    assert "Why do you want" in page.evaluate("document.activeElement.textContent")
    press(page, "c")
    got = page.evaluate(COPIED)
    assert got["text"] == WHY + "\n\n\n"  # the limit stands in the question: not said twice
    assert got["html"].count("Times New Roman") >= 4 and "font-size: 11pt" in got["html"]
    assert "font-weight: 700" in got["html"] and "<ul" not in got["html"]
    asks.nth(2).locator(".ask-copy").click()
    assert page.evaluate(COPIED)["text"].startswith(PROJECT)


def test_D139_applications_lists_the_questions(opener: Opener) -> None:
    page = opener("#applications")
    page.evaluate(CATCH)
    to_app(page, LANTERN)
    asks = page.locator("#detail .d-asks > li")
    assert asks.count() == 2  # the two to write; the name is a form field
    assert "and 1 form field" in page.inner_text("#detail")
    asks.first.locator(".ask-copy").click()
    assert page.evaluate(COPIED)["text"].startswith(WHY)


def to_app(page: Any, title: str) -> None:
    page.locator(f"#panel-applications tr[data-key='{ids()[title]}'] td.program").click()
    if not page.locator("#detail").is_visible():
        press(page, "Enter")
    until(page, "document.querySelector('#detail').innerText.includes('Your kit')")


def test_D139_without_a_kit_the_read_questions_are_listed(opener: Opener) -> None:
    st = state()
    st["items"][ids()[OSPREY]] = {"app": "planning", "dates": {}}
    prompts = {
        ids()[OSPREY]: {
            "prompts": [
                {"text": "Why do you want to attend?", "limit": "300 words max"},
                {"text": "Email address", "limit": "none stated"},
            ]
        }
    }
    page = opener("#applications", st=st, prompts=prompts)
    to_app(page, OSPREY)
    until(page, "document.querySelector('#detail .d-asks')")
    assert page.locator("#detail .d-asks > li").count() == 1
    text = page.inner_text("#detail")
    assert "Why do you want to attend? (300 words max)" in text
    assert LANTERN + " asks this too (why this program)" in text


def answer(route: Any) -> Any:
    """What the server says to a request, asked by the test itself: Playwright's own copy of an answer is
    gone when the page it was for has moved on."""
    with urllib.request.urlopen(route.request.url) as got:
        return json.load(got)


GUESS = """The form isn't publicly readable. Typical questions, unverified:"""


def guessing(page: Any) -> None:
    """Lantern's kit was written before anybody could read the form."""

    def guess(route: Any) -> None:
        body = answer(route)
        for kit in body["kits"]:
            if kit["slug"] == "lantern":
                for sec in kit["sections"]:
                    if "ask" in sec["title"]:
                        li = {
                            "kind": "li",
                            "level": 0,
                            "runs": [{"t": "Why us, and an availability grid"}],
                        }
                        sec["blocks"] = [{"kind": "p", "level": 0, "runs": [{"t": GUESS}]}, li]
                    if "need" in sec["title"]:
                        more = {"kind": "li", "level": 0, "checked": False}
                        sec["blocks"].append(
                            more | {"runs": [{"t": "The real form questions, pasted here"}]}
                        )
        route.fulfill(json=body)

    page.context.route("**/api/kits", guess)
    with page.expect_response("**/api/kits"):
        page.reload()
    page.wait_for_selector(".panel:not([hidden]) tr[data-nav]")


REAL = "What will you do after this fellowship? Give us a plan."


def test_D139_the_forms_real_questions_win_over_a_kits_guess(opener: Opener) -> None:
    """D139, D143: where atlr has read the form, the kit, its copy and the Applications panel show those
    questions, and nothing guessed."""
    asked = [
        {"text": REAL, "limit": "150 words", "pieces": []},
        {"text": "Where did you hear about this?", "limit": "none stated"},
    ]
    prompts = {ids()[LANTERN]: {"prompts": asked}}
    page = opener("#todo", prompts=prompts)
    guessing(page)
    page.evaluate(CATCH)
    row = page.locator("#panel-todo tr[data-key='kit:lantern']")
    until(
        page,
        "/ of 2 ticked/.test(document.querySelector('tr[data-key=\"kit:lantern\"]').textContent)",
    )
    row.locator("td.program").click()
    until(page, "document.querySelectorAll('.kit-ask').length === 2")
    text = page.inner_text(".kit-view")
    assert REAL + " (150 words)" in text and "Exactly what they ask" in text
    for gone in ("Typical", "unverified", "availability grid", "real form questions"):
        assert gone not in text, gone
    press(page, "C")  # the whole kit
    copied = page.evaluate(COPIED)
    assert "1. " + REAL + " (150 words)" in copied["text"] and "nverified" not in copied["text"]
    page.locator(".kit-ask .ask-copy").first.click()
    assert page.evaluate(COPIED)["text"].startswith(REAL + " (150 words)\n")
    apps = opener("#applications", prompts=prompts)
    guessing(apps)
    to_app(apps, LANTERN)
    until(apps, "document.querySelector('#detail .d-asks')")
    said = apps.inner_text("#detail")
    assert REAL in said and "nverified" not in said and "availability grid" not in said


def test_a_kits_count_is_one_on_applications_and_to_do(opener: Opener) -> None:
    """The kit's line that asks for the real questions goes once atlr has read them: To do counted
    without it, and Applications kept the count it was drawn with before they came ("0/4", "0 of 3")."""
    prompts = {ids()[LANTERN]: {"prompts": [{"text": REAL, "limit": "150 words", "pieces": []}]}}
    page = opener("#applications", prompts=prompts)
    held: list[Any] = []
    page.context.route("**/api/apply", held.append)
    guessing(page)
    cell = f"document.querySelector('#panel-applications tr[data-key=\"{ids()[LANTERN]}\"] td.kit')"
    until(page, f"{cell} && {cell}.textContent === 'kit · 1/3 ticked'")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    held[0].fulfill(json={"apply": prompts})
    until(page, f"{cell}.textContent === 'kit · 1/2 ticked'")
    with page.expect_response("**/api/kits"):  # To do asks for the kits again
        page.evaluate("location.hash = '#todo'")
    row = page.locator("#panel-todo tr[data-key='kit:lantern']")
    assert row.locator("td.step").inner_text() == "kit · 1 of 2 ticked"


def test_D139_a_guess_is_never_offered_as_a_question(opener: Opener) -> None:
    """Nobody has read the form: the panel says so, and the kit's guess has no copy button."""
    page = opener("#applications")
    guessing(page)
    to_app(page, LANTERN)
    said = page.inner_text("#detail")
    assert "Not known: the form may show them only once you open it." in said
    assert "availability grid" not in said
    page.locator("#detail [data-act='open-kit']").click()
    assert GUESS in page.inner_text(".kit-view") and page.locator(".kit-ask").count() == 0


def test_D141_overlapping_questions_are_shown(opener: Opener) -> None:
    """Worked out from the forms' own questions, where you write."""
    page = opener("#todo")
    page.locator("#panel-todo tr[data-key='kit:lantern'] td.program").click()
    notes = page.locator(".kit-ask .kit-over")
    assert notes.count() == 1
    assert notes.inner_text().startswith(HARBOR + " asks this too (why this program): ")
    assert "What draws you to this summer" in notes.inner_text()
    apps = opener("#applications")
    to_app(apps, HARBOR)
    assert LANTERN + " asks this too" in apps.inner_text("#detail")


def test_D139_what_is_sent_is_not_missed(opener: Opener) -> None:
    st = state()
    st["items"][ids()[LANTERN]] = {"app": "applied", "dates": {"applied": iso_days_ago(1)}}
    page = opener("#todo", st=st, now=CLOCK + timedelta(days=3))
    until(page, "document.querySelector('#panel-todo tr.grp-done')")
    got = [(g, t) for g, _, t in table(page) if t == LANTERN]
    assert got == [("Done", LANTERN)]


# ---- the pages keep the redesign's standard ---------------------------------------------------------------


CUT = """() => [...document.querySelectorAll('.panel:not([hidden]) th, .panel:not([hidden]) td:not(.program)')]
  .filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => n.className + ': ' + n.textContent)"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_the_work_pages_are_whole_and_readable(opener: Opener, width: int, scheme: str) -> None:
    for hash_ in ("#deadlines", "#funded", "#todo", "#applications"):
        page = opener(hash_, width=width, scheme=scheme)
        cut = page.evaluate(CUT)
        if (hash_, width) == ("#funded", 1280):
            # DESIGN 61: beside the copy column, what a program covers may end in "…" here: only a
            # third thing it pays for; the panel has all of it
            cut = [c for c in cut if not re.match(r"perks\b.*: [^·]+ · [^·]+ · ", c)]
        assert cut == [], (hash_, width)
        assert page.evaluate(CONTRAST) == [], (hash_, width)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), hash_
    page.locator("#panel-applications td.program").first.click()
    details(page)
    until(page, "document.querySelector('#detail').innerText.includes('Questions')")
    assert page.evaluate(CUT) == [] and page.evaluate(HANGING) == []
    assert page.evaluate(CONTRAST) == []


def test_a_kit_with_no_listing_has_the_same_parts(opener: Opener, served: str) -> None:
    page = opener("#applications")
    to_app(page, LANTERN)
    assert page.locator("#detail .d-stage").count() == 1  # one stage control
    assert page.locator("#detail .d-links a").first.inner_text() == "Application form ↗"
    page.locator("#detail [data-act='open-kit']").click()
    assert page.inner_text(".kit-title") == LANTERN
    press(page, "Escape")
    assert page.evaluate("document.body.dataset.tab") == "applications"


# ---- a kit whose program moved ---------------------------------------------------------------------------


def test_a_kit_goes_by_its_programs_current_date(opener: Opener) -> None:
    """Seen in a full build: a kit written for an earlier round stood under Missed while its program was
    open for two more weeks. The program's date wins, and the row says the date changed."""

    def earlier(route: Any) -> None:
        body = answer(route)
        for kit in body["kits"]:
            if kit["slug"] == "harbor":
                kit.update(due="2026-12-14T23:59:00-12:00", deadline="2026-12-14", due_exact=True)
        route.fulfill(json=body)

    page = opener("#todo")
    page.context.route("**/api/kits", earlier)
    with page.expect_response("**/api/kits"):
        page.reload()
    until(page, "document.querySelector('#panel-todo tr[data-key=\"kit:harbor\"]')")
    row = page.locator("#panel-todo tr[data-key='kit:harbor']")
    until(
        page, "document.querySelector('tr[data-key=\"kit:harbor\"]').textContent.includes('moved')"
    )
    assert [g for g, _, t in table(page) if t == HARBOR] == ["Next few weeks"]
    assert row.locator("td.step").inner_text() == "moved from Dec 14 · 1 of 2 ticked"
    assert row.locator("td.date").inner_text() == "Jan 7"  # a day, with no hour made up
    assert row.locator("td.date .unc").count() == 0
    row.locator("td.program").click()
    press(page, "Enter")
    head = page.inner_text(".kit-head")
    assert "the date changed: your kit was written for Dec 14" in head and "missed" not in head
    press(page, "Escape")
    press(page, "}")
    until(page, "document.querySelector('#panel-applications tr[data-nav]')")
    app = page.locator(f"#panel-applications tr[data-key='{ids()[HARBOR]}']")
    assert "Jan 7" in app.locator("td.due").inner_text()
    app.locator("td.program").click()
    assert "your kit was written for Dec 14" in page.inner_text("#detail")
