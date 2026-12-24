"""What the page has to do with the reminders of the Mac app (``atelier.reminders``): the setting of
the one summary, and the lines that say when nothing is announced. Real page, real local server,
headless Chromium; the clocks of both stand on one moment."""

import json
import plistlib
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import write_demo2

from atelier.apply_kits import list_kits
from atelier.reminders import closing, own, things
from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.site import data_js

playwright_api = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

NOW = datetime(2027, 1, 4, 12, 0).astimezone()  # a Monday, noon


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable (run `uv run playwright install chromium`): {exc}")
        try:
            yield b
        finally:
            b.close()


@dataclass
class World:
    server: AtelierServer
    browser: Any
    pages: list[Any] = field(default_factory=list)

    @property
    def local(self) -> Path:
        return self.server.store.path.parent

    def items(self, items: list[dict[str, Any]], **more: Any) -> None:
        """The site's data with ``items`` in place of its own programs (each filled up with the
        fields of a real one); its people stay."""
        site = self.server.site_dir
        payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
        given = next(i for i in payload["items"] if i["type"] == "funding")
        blank = {**given, "former_ids": [], "merged_ids": [], "assessment": None, "extras": None}
        people = [i for i in payload["items"] if i["type"] == "lab"]
        payload |= {"items": people + [{**blank, **i} for i in items], **more}
        (site / "data.json").write_text(json.dumps(payload), encoding="utf-8")
        (site / "data.js").write_text(data_js(payload), encoding="utf-8")

    def open(self, tab: str, *, script: str = "", ticking: bool = False) -> Any:
        context = self.browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        if script:
            page.add_init_script(script)
        if ticking:
            page.clock.install(time=NOW)
        else:
            page.clock.set_fixed_time(NOW)
        with page.expect_response("**/api/status"), page.expect_response("**/api/kits"):
            page.goto(f"http://127.0.0.1:{self.server.server_address[1]}/#{tab}")
        page.wait_for_selector(f"#panel-{tab}:not([hidden])")
        page.wait_for_timeout(200)
        self.pages.append(context)
        return page


@pytest.fixture
def world(browser: Any, tmp_path: Path) -> Iterator[World]:
    write_demo2(tmp_path / "site")
    local = tmp_path / "local"
    store = TrackingStore(
        local / "tracking.json",
        backups=local / "backups",
        clock=lambda: NOW.replace(tzinfo=None),
    )
    store.write({"version": 2, "items": {}, "manual": []})
    kits = local / "applications"
    kits.mkdir()
    srv = make_server(
        tmp_path / "site",
        store,
        port=0,
        status_path=local / "status.json",
        kits_dir=kits,
        clock=lambda: NOW,
        agents=tmp_path / "Library/LaunchAgents",
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    out = World(srv, browser)
    yield out
    for context in out.pages:
        context.close()
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def until(page: Any, ready: Callable[[], bool]) -> None:
    for _ in range(60):
        if ready():
            return
        page.wait_for_timeout(50)
    raise AssertionError("not in time")


def line(page: Any, tab: str, key: str) -> str:
    row = page.locator(f'#panel-{tab} tr[data-key="{key}"]').first
    return " ".join(row.inner_text().split())


def dated(id_: str, deadline: str | None, **fields: Any) -> dict[str, Any]:
    kind = "real" if deadline else "none"
    return {
        "id": id_,
        "title": f"Prize {id_}",
        "deadline": deadline,
        "deadline_kind": kind,
        "status": "active",
        **fields,
    }


def test_your_own_date_stays_beside_the_programs(world: World) -> None:
    """A refresh found a date for a program you had set one for, and yours was gone from every list."""
    world.items(
        [
            dated("later", "2027-01-31"),
            dated("over", "2027-01-02", status="past"),
            dated("sooner", "2027-01-06"),
            dated("none", None),
        ]
    )
    due = {"star": True, "due": "2027-01-08"}
    world.server.store.write(
        {"version": 2, "items": {i: due for i in ("later", "over", "sooner", "none")}, "manual": []}
    )
    page = world.open("todo")
    assert "Jan 8" in line(page, "todo", "later")
    assert "the program closes Jan 31" in line(page, "todo", "later")
    assert "Jan 8" in line(page, "todo", "over") and "closed Jan 2" in line(page, "todo", "over")
    assert "Jan 6" in line(page, "todo", "sooner") and "your date Jan 8" in line(
        page, "todo", "sooner"
    )
    assert "Jan 8" in line(page, "todo", "none") and "closes" not in line(page, "todo", "none")
    page = world.open("deadlines")
    # the list of programs goes by the program's date; one that is over stands on yours
    assert "Jan 31" in line(page, "deadlines", "later") and "Jan 8" in line(
        page, "deadlines", "over"
    )
    for item, own_line in (("later", "Jan 8"), ("over", "Jan 8")):
        page.evaluate("(i) => { location.hash = '#item=' + i; }", item)
        page.wait_for_timeout(150)
        if page.locator("#detail").is_hidden():
            page.keyboard.press("Enter")
        page.wait_for_selector(f"#detail:has-text('Prize {item}') dl")
        panel = " ".join(page.locator("#detail").inner_text().split())
        assert "your day" in panel.lower() and panel.count(own_line) == 1


KIT = """# {title}

## At a glance

- **Deadline:** see the page
{due}
## Submit steps

1. Open {form}.
"""

# (program, its kit, the kit's own "Due:" line, marks): every way in which the page and what is
# announced could disagree on what is yours, when it is due, or whether it went in.
SHARED: list[tuple[dict[str, Any] | None, str, str, dict[str, Any]]] = [
    (dated("plain", "2027-01-20"), "", "", {"plain": {"star": True}}),
    (dated("aoe", "2027-01-20", assessment={"deadline_at": "2027-01-20T23:59:00-12:00"}), "", "",
     {"aoe": {"app": "planning"}}),
    (dated("nodate", None), "2027-01-12-nodate-one", "2027-01-12T20:00:00-06:00", {}),
    (dated("fileday", None), "2027-01-13-fileday-one", "", {}),
    (dated("hour", "2027-01-14"), "2027-01-14-hour-one", "2027-01-14T08:00:00-06:00", {}),
    (dated("kitlater", "2027-01-15"), "2027-01-16-kitlater-one", "", {}),
    (dated("kitfirst", "2027-01-17"), "2027-01-16-kitfirst-one", "2027-01-16T21:00:00-06:00", {}),
    (dated("round", "2027-01-31"), "2027-01-08-round-one", "2027-01-08T23:59:00+00:00", {}),
    (dated("yours", "2027-01-31"), "2027-01-31-yours-one", "", {"yours": {"due": "2027-01-18"}}),
    (dated("unstarred", None), "", "", {"unstarred": {"due": "2027-01-18"}}),
    (dated("sent", "2027-01-20"), "2027-01-20-sent-one", "", {"sent": {"app": "applied"}}),
    (dated("ticked", "2027-01-20"), "2027-01-20-ticked-one", "",
     {"kit:2027-01-20-ticked-one": {"done": True}}),
    (dated("waits", "2027-01-20", application=True), "", "", {"waits": {"app": "waitlisted"}}),
    (dated("seeded", "2027-01-20", application=True, stage="submitted"), "", "", {}),
    (dated("off", "2027-01-20"), "2027-01-20-off-one", "", {"off": {"nfm": True}}),
    (None, "2027-01-19-lonely-writing-days", "2027-01-19T17:00:00-06:00", {}),
]  # fmt: skip


def announced(world: World, items: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """id -> (day, hour) as the server gives them to the app, on the clock here."""
    found = things(
        items,
        world.server.store.read(),
        NOW,
        kits=list_kits(world.local / "applications"),
    )
    out = {}
    for row in own(found, NOW):
        at = datetime.fromisoformat(row["at"]).astimezone() if row["at"] else None
        day = at or datetime.fromisoformat(row["day"])
        out[row["id"]] = (f"{day:%b} {day.day}", f"{at:%-I:%M %p}" if at else "")
    return out


def test_what_is_announced_is_what_the_page_says(world: World) -> None:
    """To do and Applications together list what is yours; the same things, with the same day and
    hour, are announced. None that is in, by a stage of your own or a ticked kit too."""
    items, marks = [], {}
    for item, slug, due, mark in SHARED:
        if slug:
            line_ = f"- **Due:** {due}" if due else ""
            text = KIT.format(title=f"Kit of {slug}", due=line_, form="https://form.example.edu/x")
            (world.local / "applications" / f"{slug}.md").write_text(text, encoding="utf-8")
        if item:
            linked = {"kit": f"{slug}.md"} if slug else {}
            items.append({**item, **linked})
        marks |= mark
    world.items(items)
    entry = {"id": "manual:camp", "title": "Camp", "kind": "position", "url": ""}
    marks["manual:camp"] = {"due": "2027-01-19"}  # as "add your own entry" saves it, without a star
    manual = [{**entry, "added": "2026-12-20T10:00:00.000Z"}]
    state = {"version": 2, "items": marks, "manual": manual}
    world.server.store.write({**state, "statuses": {"out": [], "app": ["waitlisted"]}})
    page_says: dict[str, tuple[str, str]] = {}
    for tab, group in (("applications", "td.due"), ("todo", "td.date")):
        page = world.open(tab)
        rows = page.evaluate(
            """([tab, cell]) => { let g = ""; const out = [];
              for (const tr of document.querySelectorAll(`#panel-${tab} tbody tr`)) {
                if (tr.classList.contains("grp")) g = tr.textContent;
                else if (tr.dataset.key && tr.querySelector(cell))
                  out.push([g, tr.dataset.key, tr.querySelector(cell).textContent]);
              }
              return out; }""",
            [tab, group],
        )
        for heading, key, text in rows:
            if any(w in heading for w in ("Done", "Submitted", "Waiting", "Result", "Not ")):
                continue
            found = re.search(r"([A-Z][a-z]{2} \d+)(?:, (\d+:\d\d [AP]M))?", text)
            assert found, (tab, key, text)
            by_id = {f"kit:{s}": i["id"] for i, s, _, _ in SHARED if i and s}
            page_says[by_id.get(key, key)] = (found[1], found[2] or "")
    assert announced(world, items) == page_says
    assert {"sent", "ticked", "waits", "seeded", "off"}.isdisjoint(page_says)
    assert len(page_says) == 12


FUND = {
    "id": "kite", "name": "Kite Fund", "url": "https://kites.example.edu/", "source": None,
    "row": "trip grant", "amount": "up to $275", "covers": "trip", "rest": "you pay the rest",
    "by_why": "the grant's last day", "until": "", "automatic": False, "doubts": [],
    "conditions": "The guild decides.", "asks": [], "also": [],
}  # fmt: skip


def judged(id_: str, show: bool = True, **fields: Any) -> dict[str, Any]:
    rule = {"show": show, "why": "a reason", "group": None if show else "a group", "tool": False}
    verdict = {
        "show": show,
        "why": "a reason",
        "by": "rules",
        "rule": rule,
        "reasons": [],
        "back": None,
    }
    given = {"deadline": "2027-01-08", "worth": verdict, "type": "position", "origin": "catalogue"}
    return {**dated(id_, "2027-01-08"), **given, **fields}


WORTH = {"on": True, "shown": 1, "hidden": 1, "tools": 1, "unjudged": 0, "ask": [], "ask_about": []}
STAR = {"star": True}
# (program, a kit or not, what else its data say, the marks, whether its grant is announced)
GRANTS: list[tuple[str, bool, dict[str, Any], dict[str, Any], bool]] = [
    ("star", False, {}, {"star": STAR}, True),
    ("begun", False, {}, {"begun": {"app": "planning"}}, True),
    ("sent", False, {}, {"sent": {"app": "applied"}}, True),
    ("seeded", False, {"application": True, "stage": "submitted"}, {}, True),
    ("done", False, {}, {"done": {**STAR, "done": True}}, True),
    ("yours", False, {}, {"yours": {"due": "2027-01-08"}}, True),
    ("kit", True, {}, {}, True),
    ("kitdone", True, {}, {"kit:kitdone": {"done": True}}, True),
    ("kitoff", True, {}, {"kit:kitoff": {"nfm": True}, "kitoff": STAR}, False),
    ("nobody", False, {}, {}, False),
    ("noted", False, {}, {"noted": {"note": "look at this", "mine_fit": 5}}, False),
    ("off", False, {}, {"off": {**STAR, "nfm": True}}, False),
    ("ticked", False, {}, {"ticked": STAR, "grant:ticked": {"done": True}}, False),
    ("skipped", False, {}, {"skipped": STAR, "grant:skipped": {"nfm": True}}, False),
    ("moved", False, {"former_ids": ["old"]}, {"old": STAR, "grant:old": {"done": True}}, False),
    ("copy", False, {"merged_ids": ["other"]}, {"copy": STAR, "grant:other": {"nfm": True}}, False),
    ("undone", False, {"former_ids": ["was"]}, {"undone": STAR,
     "grant:was": {"done": True, "done_at": "2027-01-01T10:00:00.000Z"},
     "grant:undone": {"done": False, "done_at": "2027-01-02T10:00:00.000Z"}}, True),
    ("again", False, {"former_ids": ["then"]}, {"again": STAR,
     "grant:again": {"note": "x"}, "grant:then": {"done": True}}, False),
]  # fmt: skip


def test_the_grants_that_are_announced_are_those_on_to_do(world: World) -> None:
    items, marks = [], {}
    for n, (id_, with_kit, more, mark, _) in enumerate(GRANTS):
        item = judged(id_, deadline="2027-01-20", title=f"Camp {id_}", **more)
        item["worth"]["grant"] = {**FUND, "by": f"2027-01-{9 + n:02d}"}
        if with_kit:
            file = world.local / "applications" / f"{id_}.md"
            text = KIT.format(title=f"Kit of {id_}", due="", form="https://form.example.edu/x")
            file.write_text(text, encoding="utf-8")
            item["kit"] = file.name
        items.append(item)
        marks |= mark
    undated = judged("undated")
    undated["worth"]["grant"] = {**FUND, "by": None, "by_why": "10 days before it starts"}
    comes = judged("comes")
    comes["worth"]["grant"] = {**FUND, "automatic": True}
    marks |= {"undated": STAR, "comes": STAR}
    world.items([*items, undated, comes], worth=WORTH)
    world.server.store.write({"version": 2, "items": marks, "manual": []})
    page = world.open("todo")
    rows = page.evaluate(
        """() => [...document.querySelectorAll('#panel-todo tr[data-key^="grant:"]:not(.done-row)')]
          .map((tr) => [tr.dataset.key, tr.querySelector("td.date").textContent])"""
    )
    said = {key: day for key, (day, _) in _grants(world, [*items, undated, comes]).items()}
    assert {k: v for k, v in rows if "undated" not in k} == said
    assert set(said) == {f"grant:{id_}" for id_, *_, yes in GRANTS if yes}
    # one without a day stands there, and nothing is announced of it
    assert [k for k, _ in rows if "undated" in k] == ["grant:undated"]


def _grants(world: World, items: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    return {k: v for k, v in announced(world, items).items() if k.startswith("grant:")}


def test_a_click_on_a_grants_notice_opens_the_program_at_its_grant(world: World) -> None:
    item = judged("camp", deadline="2027-01-20", former_ids=["before"])
    item["worth"]["grant"] = {**FUND, "by": "2027-01-09"}
    world.items([item, judged("other")], worth=WORTH)
    world.server.store.write({"version": 2, "items": {"camp": STAR}, "manual": []})
    (row,) = (
        r for r in own(things([item], world.server.store.read(), NOW), NOW) if "grant" in r["id"]
    )
    page = world.open("todo")
    for link in (row["open"], "item=grant:before"):
        page.evaluate("(to) => { location.hash = to; }", f"#{link}")
        page.wait_for_selector("#detail .d-grant a:focus")
        assert "Prize camp" in page.locator("#detail").inner_text()
        page.evaluate("location.hash = '#todo'")
        page.wait_for_selector("#panel-todo:not([hidden])")
    # as the app opens it when it was closed
    page.goto(f"http://127.0.0.1:{world.server.server_address[1]}/#{row['open']}")
    page.reload()
    page.wait_for_selector("#detail .d-grant a:focus")


def test_the_summary_names_what_the_page_lists_as_closing_this_week(world: World) -> None:
    tool = judged("tool", show=False)
    tool["worth"]["rule"]["tool"] = True
    event = {"type": "event", "opp_type": "hackathon", "series": "e" * 16}
    items = [
        judged("plain"),
        judged("under", show=False),
        tool,
        judged("hidden"),
        judged("wanted", show=False),
        judged("rated", show=False),
        judged("noted", show=False),
        judged("eighth", deadline="2027-01-12"),
        judged("today", deadline="2027-01-04"),
        judged("over", deadline="2027-01-03", status="past"),
        judged("closed", open_status="closed"),
        judged("oldcycle", open_status="closed", deadline_kind="unconfirmed"),
        judged("nextyear", open_status="next_year"),
        judged("rolling", open_status="rolling", deadline_kind="unconfirmed"),
        judged("night", assessment={"deadline_at": "2027-01-12T05:00:00" + f"{NOW:%z}"[:3] + ":00"},
               deadline="2027-01-12"),
        judged("off"),
        judged("star"),
        judged("sent"),
        judged("own"),
        judged("d1", **event, deadline="2027-01-06"),
        judged("d2", **event, deadline="2027-01-08"),
        judged("x1", **{**event, "series": "f" * 16}, deadline="2027-01-06"),
        judged("x2", **{**event, "series": "f" * 16}, deadline="2027-01-08"),
        judged("talk", type="event", opp_type="seminar"),
        judged("campus", type="event", opp_type="seminar", category="campus_event", date_role="happens"),
    ]  # fmt: skip
    for one in items:
        ahead = [i for i in items if i.get("series") and i.get("series") == one.get("series")]
        if ahead:
            one["dates"] = [{"date": i["deadline"], "id": i["id"], "url": None} for i in ahead]
    at = "2027-01-01T10:00:00.000Z"
    marks = {
        "hidden": {"worth": "hide", "worth_at": at},
        "wanted": {"worth": "show", "worth_at": at},
        "rated": {"mine_fit": 5, "mine_at": at},
        "noted": {"note": "look at this"},
        "off": {"nfm": True, "nfm_at": at},
        "star": {"star": True, "star_at": at},
        "sent": {"app": "applied"},
        "own": {"due": "2027-01-20"},
        "x1": {"nfm": True, "nfm_at": at, "series": "f" * 16},
    }
    world.items(items, worth=WORTH)
    world.server.store.write({"version": 2, "items": marks, "manual": []})
    page = world.open("deadlines")
    listed = page.evaluate(
        """() => { let g = ""; const out = [];
          for (const tr of document.querySelectorAll("#panel-deadlines tbody tr")) {
            if (tr.classList.contains("grp")) g = tr.textContent;
            else if (tr.classList.contains("fold-row") || tr.classList.contains("fold-dl")) g = "";
            else if (g.startsWith("Closing this week") && tr.dataset.key) out.push(tr.dataset.key);
          }
          return out; }"""
    )
    mine = {"star", "sent", "own"}
    found = closing(things(items, world.server.store.read(), NOW), NOW)
    # what takes place on its day does not close: the page lists it, the summary leaves it out
    assert {r["id"] for r in found} == set(listed) - mine - {"campus"}
    assert {"plain", "wanted", "rated", "noted", "today", "oldcycle", "night"} <= set(listed)
    assert {"under", "tool", "hidden", "closed", "off", "x2", "eighth"}.isdisjoint(listed)


def notes(page: Any, tab: str) -> list[str]:
    return [str(t) for t in page.locator(f"#panel-{tab} .remind-note").all_inner_texts()]


def test_the_page_says_when_a_file_could_not_be_read(world: World) -> None:
    store = world.server.store
    store.write({"version": 2, "items": {"x": {"star": True}}, "manual": []})
    for tab in ("status", "todo"):
        assert notes(world.open(tab), tab) == []
    store.path.write_bytes(store.path.read_bytes()[:20])
    for tab in ("status", "todo"):
        (said,) = notes(world.open(tab), tab)
        assert said.startswith("Your saved marks could not be read on ")
        assert "went back to its last good copy" in said
    assert "x" in json.loads(store.path.read_text())["items"]


@pytest.mark.parametrize("tab", ["status", "todo"])
def test_the_page_says_when_macos_lets_nothing_through(world: World, tab: str) -> None:
    file = world.local / "reminders.json"
    where = "System Settings › Notifications › atlr"
    for said, start in (
        ("denied", "atlr’s notifications are turned off, so no deadline is announced."),
        ("unanswered", "macOS still waits for your permission, so no deadline is announced."),
    ):
        file.write_text(json.dumps({"permission": said}))
        (line_,) = notes(world.open(tab), tab)
        assert line_.startswith(start) and where in line_
    file.write_text(json.dumps({"permission": "granted"}))
    assert notes(world.open(tab), tab) == []


def test_the_page_says_when_the_login_job_opens_an_app_that_is_gone(world: World) -> None:
    agents = world.local.parent / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    app = world.local.parent / "Applications/atlr.app"
    args = ["/usr/bin/open", "-g", "-a", str(app), "--args", "--background"]
    job = {"Label": "com.atelier.app", "ProgramArguments": args}
    (agents / "com.atelier.app.plist").write_bytes(plistlib.dumps(job))
    (said,) = notes(world.open("status"), "status")
    assert said == (
        "atlr does not start with the Mac: its login job opens ~/Applications/atlr.app, which is not "
        "there. Install the app again, and open it once."
    )
    app.mkdir(parents=True)
    assert notes(world.open("status"), "status") == []


BRIDGE = """window.said = []; window.webkit = { messageHandlers: { atlrTheme: {
  postMessage: (word) => window.said.push(word) } } };"""


def test_the_app_is_told_when_a_mark_is_saved(world: World) -> None:
    """It asks the server at once, so what you just submitted is not announced."""
    world.items([dated("p", "2027-01-08")])
    world.server.store.write({"version": 2, "items": {"p": {"star": True}}, "manual": []})
    page = world.open("todo", script=BRIDGE)
    assert "saved" not in page.evaluate("window.said")
    page.locator('#panel-todo tr[data-key="p"] td.check').click()
    until(page, lambda: page.evaluate("window.said.filter((w) => w === 'saved').length") == 1)
    assert world.server.store.read()["items"]["p"]["done"] is True  # type: ignore[index]


def test_an_open_page_sees_that_macos_turned_them_off(world: World) -> None:
    file = world.local / "reminders.json"
    file.write_text(json.dumps({"permission": "granted"}))
    page = world.open("todo", ticking=True)
    assert notes(page, "todo") == []
    file.write_text(json.dumps({"permission": "denied"}))
    page.clock.run_for(61000)
    until(page, lambda: len(notes(page, "todo")) == 1)


def test_starting_with_the_mac_is_a_setting(world: World) -> None:
    page = world.open("settings", script=BRIDGE)
    value = page.locator('[data-key="login"] td.value')
    assert value.inner_text() == "on"
    value.click()
    until(page, lambda: value.inner_text() == "off")
    assert json.loads((world.local / "reminders.json").read_text())["login"] == "off"
    assert "saved" in page.evaluate("window.said")


def test_how_often_the_summary_comes_is_set_in_settings(world: World) -> None:
    page = world.open("settings")
    row = page.locator('[data-key="closing"]')
    assert row.locator("td.value").inner_text() == "every day"
    file = world.local / "reminders.json"
    for word, kept in (("on Mondays", "weekly"), ("never", "off"), ("every day", "daily")):
        row.locator("td.value").click()
        until(page, lambda w=word: row.locator("td.value").inner_text() == w)
        assert json.loads(file.read_text())["summary"] == kept
    # a server that does not take it: said, and the row keeps what is true
    file.unlink()
    file.mkdir()
    page.focus('#panel-settings tr[data-key="closing"] .stop')
    page.keyboard.press("Enter")
    until(page, lambda: "not saved" in page.locator("#msg").inner_text())
    assert row.locator("td.value").inner_text() == "every day"
