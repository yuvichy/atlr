"""The order learned from your marks (DESIGN.md 68) on Research, New, You and Status: it sorts labs of
equal fit and nothing else, says what changed, and does what you say about it. Headless Chromium,
invented labs and words."""

import json
import threading
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from site_fixtures import CLOCK
from test_me_service import World
from test_order_browser import group, on_disk
from test_research_page_browser import at, stand
from test_server_browser import _only_loopback, wait_for
from v6_helpers import Loaded, launch, msg, open_url, press, ready, stored

from atelier.me.files import write_json
from atelier.me.learn import _empty
from atelier.server import AtelierServer, TrackingStore, make_server

pytestmark = pytest.mark.browser

L, P = F.LABS, F.PEOPLE
Opener = Callable[..., Any]
WHY = "you put sleep above memory"
SECOND = "you like labs that build kites"
# n1 to n4 lead labs of fit 5 here, the best known first; n5 has 4 and n6 has 1
FIVES = [L[f"neuro_{n}"] for n in range(1, 5)]
FOUR, ONE = L["neuro_5"], L["neuro_6"]
LEARNED = [FIVES[3], FIVES[1], FIVES[0], FIVES[2]]


# what the local server says about the order; the page's data has none of it
SAID = {
    "r2": [
        {"id": "s1", "text": WHY, "from": ["starred Tarn Sleep Lab", "placed Vale Memory Lab"]},
        {"id": "s2", "text": SECOND, "from": ["starred Brandt-Ilk Lab"]},
    ],
    "r1": [],
}


def world(days: float = 1, used: bool = True) -> dict[str, Any]:
    data = F.payload()
    by_id = {i["id"]: i for i in data["items"]}
    for n, fit in enumerate((5, 5, 5, 5, 4, 1), 1):
        lead = by_id[P[f"n{n}"]]
        lead["evidence"] = {**lead["evidence"], "fit": fit}
        lead["tiebreak"] = 100 - n
    when = (CLOCK - timedelta(days=days)).isoformat()
    before = {"id": "r1", "at": when, "moved": 1}
    before["order"] = {"5": [FIVES[2], FIVES[0], FIVES[1], FIVES[3]], "4": []}
    run = {"id": "r2", "at": when, "moved": 2, "order": {"5": LEARNED, "4": [FOUR]}}
    data["learned"] = {
        "runs": [run, before] if used else [],
        "test": {"pairs": 18, "labs": 3, "learned": 14, "today": 9, "at": when, "used": used},
        "unmatched": 1,
    }
    return data


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    return F.write_research(tmp_path_factory.mktemp("learned") / "site", world()).as_uri()


@pytest.fixture
def opened(browser: Any, site: str) -> Iterator[Opener]:
    held: list[Loaded] = []

    def go(url: str = "#research", base: str = site, **kw: Any) -> Any:
        o = open_url(browser, base + url, **kw)
        ready(o.page)
        held.append(o)
        return o.page

    yield go
    for o in held:
        assert o.errors == []
        o.context.close()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[AtelierServer]:
    data = world()
    F.write_research(tmp_path / "site", data)
    me = World(tmp_path)
    runs = [{**run, "said": SAID[run["id"]], "shown": []} for run in data["learned"]["runs"]]
    write_json(me.root / "learned.json", {**_empty(), "runs": runs, "unmatched": ["Kite Lab"]})
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(tmp_path / "site", store, port=0, me=me.service())
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@pytest.fixture
def served(browser: Any, server: AtelierServer) -> Iterator[Opener]:
    """A window of the page as ``atlr serve`` gives it, with what the server says was learned."""
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    context.route("**/*", _only_loopback)
    broken: list[str] = []

    def go(url: str = "#research", host: str = "127.0.0.1") -> Any:
        page = context.new_page()
        page.on("pageerror", lambda e: broken.append(str(e)))
        page.clock.set_fixed_time(CLOCK)
        page.goto(f"http://{host}:{server.server_address[1]}/{url}")
        # not wait_for_function: the page's own policy refuses the eval of its second look
        line = page.locator("#panel-new tr.learned-row").filter(has_text="sleep")
        line.first.wait_for(state="attached")
        return page

    yield go
    assert broken == []
    context.close()


def said_of(page: Any) -> Any:
    return (stored(page) or {}).get("learned")


def line(page: Any) -> str:
    out: str = page.inner_text("#panel-new tr.learned-row")
    return out.strip()


def to_new(page: Any) -> None:
    page.evaluate("location.hash = '#new'")
    page.wait_for_selector("#panel-new:not([hidden])")


def to_you(page: Any) -> None:
    page.evaluate("location.hash = '#you'")
    page.wait_for_selector("#panel-you:not([hidden]) #y-learned")


def lines(page: Any) -> list[str]:
    return [t.strip() for t in page.locator("#y-learned li").all_inner_texts()]


def on(page: Any, key: str) -> None:
    page.focus(f'#panel-you [data-key="{key}"]')


# ---- the order ------------------------------------------------------------------------------------


def test_it_sorts_labs_of_equal_fit_and_nothing_else(opened: Opener) -> None:
    page = opened()
    assert group(page) == [*LEARNED, FOUR, ONE]
    fits = page.locator("#panel-people tr.labrow[data-key^='lab:'] td.relevance").all_inner_texts()
    assert fits.count("5") >= 4  # the numbers are the ones the rating gave


def test_a_lab_you_placed_stays_right_after_the_one_you_chose(opened: Opener) -> None:
    page = opened()
    stand(page, LEARNED[3])
    press(page, "Alt+Shift+Home")
    placed = [LEARNED[3], *LEARNED[:3], FOUR, ONE]
    assert group(page) == placed and at(page) == LEARNED[3]
    page.reload()
    ready(page)
    assert group(page) == placed


def test_your_own_rating_wins(opened: Opener) -> None:
    mine = {"mine_fit": 5, "mine_at": "2026-12-20T10:00:00Z"}
    page = opened(state={"version": 2, "items": {P["n5"]: mine}, "manual": []})
    # fit 5 now, which the order knows nothing about: last by prestige, so last of them
    assert group(page) == [*LEARNED, FOUR, ONE]
    mine = {"mine_fit": 2, "mine_at": "2026-12-20T10:00:00Z"}
    page = opened(state={"version": 2, "items": {P["n4"]: mine}, "manual": []})
    assert group(page) == [*LEARNED[1:], FOUR, LEARNED[0], ONE]


# ---- New ----------------------------------------------------------------------------------------------


def test_new_says_what_changed_and_why_and_undoes_it(served: Opener) -> None:
    page = served()
    to_new(page)
    assert line(page) == f"moved 2 labs: {WHY} · Enter undoes it"
    page.click("#panel-new tr.learned-row td")
    press(page, "Enter")
    assert "is taken back · Enter uses it again" in line(page)
    assert list(said_of(page)) == ["run:r2"] and "Taken back" in msg(page)
    page.evaluate("location.hash = '#research'")
    page.wait_for_selector("#panel-people:not([hidden])")
    assert group(page)[:4] == [FIVES[2], FIVES[0], FIVES[1], FIVES[3]]  # the order before it
    page.reload()
    ready(page)
    assert group(page)[0] == FIVES[2]
    to_new(page)
    page.focus("#panel-new tr.learned-row td")
    press(page, "Enter")
    assert said_of(page) == {} and WHY in line(page)
    press(page, "Meta+z")
    assert list(said_of(page)) == ["run:r2"]


def test_new_is_quiet_after_a_week_and_under_a_search(opened: Opener, tmp_path: Path) -> None:
    old = F.write_research(tmp_path / "old", world(days=8)).as_uri()
    page = opened(base=old)
    assert group(page)[:4] == LEARNED
    to_new(page)
    assert page.locator("tr.learned-row").count() == 0
    page = opened()
    to_new(page)
    page.fill("#search", "zzz")
    page.wait_for_selector("tr.learned-row", state="detached")


@pytest.mark.parametrize("broken", ["runs", "test"])
def test_a_bad_date_breaks_no_page(opened: Opener, tmp_path: Path, broken: str) -> None:
    data = world()
    if broken == "runs":
        data["learned"]["runs"][0]["at"] = "soon"
    else:
        data["learned"]["test"] = {"at": "soon", "used": True}
    page = opened(base=F.write_research(tmp_path / broken, data).as_uri())
    first = FIVES[2] if broken == "runs" else LEARNED[0]  # the order before a broken one
    assert group(page)[0] == first
    to_new(page)
    to_you(page)
    assert "is in use" in lines(page)[-1]


# ---- You ----------------------------------------------------------------------------------------------


def test_you_lists_what_was_learned_and_takes_your_words(served: Opener) -> None:
    page = served()
    to_you(page)
    first, second, last = lines(page)
    assert (
        first.startswith(WHY) and "from: starred Tarn Sleep Lab · placed Vale Memory Lab" in first
    )
    assert second.startswith(SECOND) and "is in use · Enter takes it back" in last
    on(page, "learned-s1")
    press(page, "Enter")
    assert page.input_value("#you-text") == WHY and page.is_hidden("#you-name-field")
    page.fill("#you-text", "  ")
    press(page, "Meta+Enter")
    assert "delete it" in page.inner_text("#you-error")
    page.fill("#you-text", "x" * 201)
    press(page, "Meta+Enter")
    assert "At most 200" in page.inner_text("#you-error")
    page.fill("#you-text", "I want labs\nabout sleep")
    press(page, "Meta+Enter")
    assert lines(page)[0].split("\n")[0] == "I want labs about sleep"
    assert "in your words" in lines(page)[0]
    assert said_of(page)["said:s1"] == {
        "at": said_of(page)["said:s1"]["at"],
        "was": WHY,
        "text": "I want labs about sleep",
    }
    to_new(page)
    assert "moved 2 labs: I want labs about sleep" in line(page)


def test_you_deletes_by_key_and_in_the_editor(served: Opener) -> None:
    page = served()
    to_you(page)
    on(page, "learned-s1")
    press(page, "d")
    assert lines(page)[0].startswith(SECOND) and "not learned again" in msg(page)
    assert page.evaluate("document.activeElement.dataset.key") == "learned-s2"
    press(page, "Meta+z")
    assert lines(page)[0].startswith(WHY)
    on(page, "learned-s2")
    press(page, "Enter")
    page.click("#you-delete")
    assert len(lines(page)) == 2 and said_of(page)["said:s2"]["text"] == ""
    page.reload()
    page.wait_for_selector("#panel-you:not([hidden]) #y-learned")
    assert len(lines(page)) == 2


def test_you_takes_the_order_back(served: Opener) -> None:
    page = served()
    to_you(page)
    on(page, "learned-run")
    press(page, "Enter")
    assert len(lines(page)) == 1 and "is taken back · Enter uses it again" in lines(page)[0]


def test_without_anything_learned_nothing_is_said(opened: Opener, tmp_path: Path) -> None:
    kept = F.write_research(tmp_path / "kept", world(used=False)).as_uri()
    bare = F.write_research(tmp_path / "bare").as_uri()
    for base in (kept, bare):
        page = opened(base=base)
        to_new(page)
        assert page.locator("tr.learned-row").count() == 0
        page.evaluate("location.hash = '#you'")
        page.wait_for_selector("#panel-you:not([hidden]) .st-sec")
        assert page.locator("#y-learned").count() == 0


# ---- Status, and where it is saved ----------------------------------------------------------------------


def test_status_has_both_numbers_and_the_server_your_words(
    served: Opener, server: AtelierServer
) -> None:
    page = served("#status")
    page.wait_for_selector('[data-key="data-learned"]')
    text = page.inner_text('[data-key="data-learned"]').replace("\u00a0", " ")
    assert "right on 14 of 18 pairs it was not shown" in text
    assert "the order before: 9" in text and "in use since" in text
    assert "used unless the test says it is worse" in text
    page.wait_for_selector('[data-key="data-liked"]:has-text("no lab is called Kite Lab")')
    to_new(page)
    page.focus("#panel-new tr.learned-row td")
    press(page, "Enter")
    wait_for(page, lambda: "learned" in on_disk(server))
    assert list(on_disk(server)["learned"]) == ["run:r2"]
    page.evaluate("location.hash = '#status'")
    page.wait_for_selector('[data-key="data-learned"]:has-text("you took it back")')


def test_after_another_window_saved_the_line_brings_it_back_and_not_undo(
    served: Opener, server: AtelierServer
) -> None:
    """⌘Z puts a whole state back, so the page forgets its steps when another window changed the state: it
    would take that window's star with it. The line on New is no step back, and works all the same."""
    page, other = served("#new"), served("#research", host="localhost")
    page.focus("#panel-new tr.learned-row td")
    press(page, "Enter")
    wait_for(page, lambda: "run:r2" in (on_disk(server).get("learned") or {}))
    stand(other, FOUR)
    press(other, "x")
    wait_for(other, lambda: FOUR in on_disk(server)["items"])
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    wait_for(page, lambda: FOUR in stored(page)["items"])
    press(page, "Meta+z")
    assert "Nothing to undo" in msg(page) and "is taken back" in line(page)
    page.focus("#panel-new tr.learned-row td")
    press(page, "Enter")
    wait_for(page, lambda: on_disk(server)["learned"] == {})
    assert WHY in line(page) and on_disk(server)["items"][FOUR]["star"]
    press(page, "Meta+z")  # a step of its own again
    wait_for(page, lambda: "run:r2" in on_disk(server)["learned"])
    assert on_disk(server)["items"][FOUR]["star"]


def test_the_pages_data_has_no_word_of_it_and_a_page_from_disk_says_so_plainly(
    opened: Opener, server: AtelierServer, tmp_path: Path
) -> None:
    for name in ("data.json", "data.js"):
        text = (tmp_path / "site" / name).read_text(encoding="utf-8")
        assert WHY not in text and "placed Vale" not in text
    page = opened()
    to_new(page)
    assert line(page) == "moved 2 labs, after your marks · Enter undoes it"
    to_you(page)
    assert len(lines(page)) == 1 and "is in use" in lines(page)[0]


def test_the_exported_file_leaves_it_out(served: Opener) -> None:
    page = served()
    to_you(page)
    on(page, "learned-s1")
    press(page, "d")
    with page.expect_download() as got:
        page.evaluate("document.querySelector('#export').click()")
    body = json.loads(Path(got.value.path()).read_text(encoding="utf-8"))
    assert "learned" not in body and body["version"] == 2
