"""The real page against the real local server (127.0.0.1, ephemeral port): the /api/state
contract from Task 10e, end to end. Headless Chromium; every non-loopback request is aborted."""

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from site_demo import NOW
from site_fixtures import all_items, demo_state, ids, write_demo2

from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.site import write_site

playwright_api = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

V2_KEY = "atelier.status.v2"


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        try:
            # headless with Chromium's sandbox on (Playwright disables it by default)
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable (run `uv run playwright install chromium`): {exc}")
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[AtelierServer]:
    write_demo2(tmp_path / "site")
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(tmp_path / "site", store, port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def _only_loopback(route: Any) -> None:
    if route.request.url.startswith(("http://127.0.0.1:", "http://localhost:")):
        route.continue_()
    else:  # pragma: no cover - the page makes no outside requests
        route.abort()


def open_page(
    browser: Any,
    srv: AtelierServer,
    local: dict[str, Any] | None = None,
    *,
    host: str = "127.0.0.1",
    context: Any = None,
) -> Any:
    if context is None:
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.route("**/*", _only_loopback)
    if local is not None:
        script = f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(local))});"
        context.add_init_script(script)
    page = context.new_page()
    page.goto(f"http://{host}:{srv.server_address[1]}/")
    page.wait_for_selector(".panel:not([hidden]) .grid tbody tr")
    return page


def wait_for(page: Any, predicate: Any, timeout: float = 5.0) -> None:
    """Poll ``predicate``, letting the page's requests through meanwhile: they pass a route
    handler that runs only while Playwright does, so a plain sleep would hold up the very save
    being waited for."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        page.wait_for_timeout(50)
    raise AssertionError("condition not met in time")


def test_empty_server_is_seeded_from_the_browser(browser: Any, server: AtelierServer) -> None:
    state = demo_state()
    page = open_page(browser, server, local=state)
    wait_for(page, server.store.path.exists)
    saved = json.loads(server.store.path.read_text())
    assert saved["version"] == 2
    assert set(saved["items"]) == set(state["items"])
    assert [m["id"] for m in saved["manual"]] == [m["id"] for m in state["manual"]]


def test_server_copy_is_loaded_into_the_page(browser: Any, server: AtelierServer) -> None:
    state = demo_state()
    server.store.write(state)
    page = open_page(browser, server)
    page.wait_for_function(f"() => localStorage.getItem({json.dumps(V2_KEY)}) !== null")
    local = json.loads(page.evaluate(f"localStorage.getItem({json.dumps(V2_KEY)})"))
    assert set(local["items"]) == set(state["items"])
    assert page.locator("#disk-note").is_hidden()


@pytest.mark.parametrize("tab", ["people", "starred", "email", "deadlines", "status"])
def test_the_servers_late_answer_leaves_the_focus_where_it_was(
    browser: Any, server: AtelierServer, tab: str
) -> None:
    """The page draws from the browser's copy and again once the server's copy is read. That
    second draw replaced the focused cell, so a cursor already moved lost its focus to the body."""
    state = demo_state()
    for name in ("Madoc Okafor", "Azra Lindqvist", "Edric Sorensen"):  # rows for every page
        state["items"][ids()[name]]["star"] = True
    server.store.write(state)
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.route("**/*", _only_loopback)
    held: list[Any] = []
    context.route(
        "**/api/state",
        lambda r: held.append(r) if r.request.method == "GET" else r.continue_(),
    )
    older = json.loads(json.dumps(state))  # the browser's copy: the same records, other notes
    for record in older["items"].values():
        record["note"] = "an older note"
    context.add_init_script(
        f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(older))});"
    )
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/#{tab}")
    page.wait_for_selector(f"#panel-{tab} [data-key]")
    page.keyboard.press("ArrowDown")
    at = (
        "(() => { const r = document.activeElement.closest('[data-key]:is([data-nav], [data-row])');"
        " return r ? r.dataset.key : ''; })()"
    )
    before = page.evaluate(at)
    assert before and held
    for route in held:
        route.continue_()
    note = f"localStorage.getItem({json.dumps(V2_KEY)}).includes('an older note')"
    wait_for(page, lambda: not page.evaluate(note))  # the server's copy is in, and drawn with it
    assert page.evaluate(at) == before
    context.close()


def test_unreadable_server_copy_shows_the_notice_and_is_kept(
    browser: Any, server: AtelierServer
) -> None:
    server.store.path.parent.mkdir(parents=True, exist_ok=True)
    server.store.path.write_text("{broken", encoding="utf-8")
    page = open_page(browser, server, local=demo_state())
    page.wait_for_selector("#disk-note", state="visible")
    aside = list(server.store.path.parent.glob("tracking.json.corrupt-*"))
    assert [p.read_text() for p in aside] == ["{broken"]


def test_follow_up_override_reaches_the_server_and_reloads(
    browser: Any, server: AtelierServer
) -> None:
    state = demo_state()
    server.store.write(state)
    page = open_page(browser, server)
    row(page, "Madoc Okafor").locator("td.name").click()  # opens the details panel
    page.locator('#detail [data-act="follow"][data-value="off"]').click()
    maya = next(k for k, v in state["items"].items() if v.get("note", "").startswith("Ask"))

    def saved_follow() -> Any:
        return json.loads(server.store.path.read_text())["items"][maya].get("follow")

    for _ in range(100):  # the page's requests are routed in Python: wait in the page
        if server.store.path.exists() and saved_follow() == "off":
            break
        page.wait_for_timeout(50)
    assert saved_follow() == "off"
    assert page.locator("#disk-note").is_hidden()
    page.reload()
    page.wait_for_selector(".panel:not([hidden]) .grid tbody tr")
    local = json.loads(page.evaluate(f"localStorage.getItem({json.dumps(V2_KEY)})"))
    assert local["items"][maya]["follow"] == "off"


def test_a_server_record_under_an_old_id_moves_to_the_new_id(
    browser: Any, server: AtelierServer, tmp_path: Path
) -> None:
    old = "d" * 16
    items = all_items()
    maya = next(i for i in items if i.title == "Madoc Okafor")
    moved = [replace(i, former_ids=(old,)) if i.id == maya.id else i for i in items]
    write_site(
        moved,
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        out_dir=tmp_path / "site",
        now=NOW,
    )
    server.store.write({"version": 2, "items": {old: {"level": "emailed"}}, "manual": []})
    page = open_page(browser, server)

    def saved() -> Any:
        return json.loads(server.store.path.read_text())["items"]

    for _ in range(100):  # the page's requests are routed in Python: wait in the page
        if maya.id in saved():
            break
        page.wait_for_timeout(50)
    assert saved() == {maya.id: {"level": "emailed"}}


# ---- two copies of the page never overwrite each other (final review I4) ---------------------


def row(page: Any, name: str) -> Any:
    return page.locator("#panel-people tbody tr[data-nav]").filter(
        has=page.locator(f'td.name:text-is("{name}")')
    )


def mark(page: Any, name: str) -> None:
    """Step a person's status once (blank -> interested) by clicking their status cell."""
    row(page, name).locator("td.status").click()


def status_of(page: Any, name: str) -> str:
    cell = row(page, name).locator("td.status")
    return "" if cell.count() == 0 else str(cell.text_content())


def saved_levels(srv: AtelierServer) -> dict[str, str]:
    if not srv.store.path.exists():
        return {}
    items = json.loads(srv.store.path.read_text())["items"]
    return {k: v.get("level", "") for k, v in items.items()}


def wait_in(page: Any, predicate: Any) -> None:
    for _ in range(100):  # the page's requests are routed in Python: wait in the page
        if predicate():
            return
        page.wait_for_timeout(50)
    raise AssertionError("condition not met in time")


def test_an_older_copy_on_another_origin_merges_instead_of_overwriting(
    browser: Any, server: AtelierServer
) -> None:
    server.store.write(demo_state())
    before = saved_levels(server)
    old = open_page(browser, server, host="127.0.0.1")  # open since yesterday
    new = open_page(browser, server, host="localhost")  # separate browser storage
    wait_in(new, lambda: new.evaluate("localStorage.length") > 0)
    mark(new, "Rainier Ortega")
    rainier, lena = ids()["Rainier Ortega"], ids()["Lena Fischbach"]
    wait_in(new, lambda: saved_levels(server).get(rainier) == "interested")
    mark(old, "Lena Fischbach")  # based on the older revision: refused, re-read, merged
    wait_in(old, lambda: saved_levels(server).get(lena) == "interested")
    levels = saved_levels(server)
    assert levels[rainier] == "interested"  # the newer copy's change survived
    assert {k: v for k, v in levels.items() if k not in (rainier, lena)} == before
    assert status_of(old, "Rainier Ortega").startswith("drafted")  # and the old page shows it
    assert old.locator("#disk-note").is_hidden()


def test_a_second_tab_of_the_same_origin_is_merged_at_once(
    browser: Any, server: AtelierServer
) -> None:
    server.store.write(demo_state())
    first = open_page(browser, server)
    second = open_page(browser, server, context=first.context)
    mark(second, "Rainier Ortega")
    # the first tab hears about it through the storage event, before saving anything itself
    wait_in(first, lambda: status_of(first, "Rainier Ortega").startswith("drafted"))
    mark(first, "Lena Fischbach")
    rainier, lena = ids()["Rainier Ortega"], ids()["Lena Fischbach"]
    wait_in(first, lambda: saved_levels(server).get(lena) == "interested")
    wait_in(first, lambda: saved_levels(server).get(rainier) == "interested")


def test_a_page_shown_again_reads_changes_saved_elsewhere(
    browser: Any, server: AtelierServer
) -> None:
    server.store.write(demo_state())
    page = open_page(browser, server)
    wait_in(page, lambda: page.evaluate("localStorage.length") > 0)
    state = demo_state()
    state["items"][ids()["Rainier Ortega"]] = {"level": "replied"}
    server.store.write(state)  # e.g. saved from another browser
    page.evaluate(
        "() => { Object.defineProperty(document, 'visibilityState', {value: 'visible', "
        "configurable: true}); document.dispatchEvent(new Event('visibilitychange')); }"
    )
    wait_in(page, lambda: status_of(page, "Rainier Ortega").startswith("✓ replied"))


# ---- round 2: sync holes found in the re-review --------------------------------------------


def show_again(page: Any) -> None:
    page.evaluate(
        "() => { Object.defineProperty(document, 'visibilityState', {value: 'visible', "
        "configurable: true}); document.dispatchEvent(new Event('visibilitychange')); }"
    )


def saved_items(srv: AtelierServer) -> dict[str, Any]:
    if not srv.store.path.exists():
        return {}
    items: dict[str, Any] = json.loads(srv.store.path.read_text())["items"]
    return items


def local_items(page: Any) -> dict[str, Any]:
    raw = page.evaluate(f"localStorage.getItem({json.dumps(V2_KEY)})")
    items: dict[str, Any] = json.loads(raw)["items"] if raw else {}
    return items


def test_records_with_several_dates_merge_whatever_the_key_order(
    browser: Any, server: AtelierServer
) -> None:
    """The server sends sorted keys; a record built here has dates in click order
    (interested, then emailed). Key order alone must never count as a local change."""
    server.store.write(demo_state())
    rainier, lena = ids()["Rainier Ortega"], ids()["Lena Fischbach"]
    a = open_page(browser, server, host="127.0.0.1")
    mark(a, "Rainier Ortega")
    mark(a, "Rainier Ortega")  # interested, then emailed: two dates
    wait_in(a, lambda: saved_items(server).get(rainier, {}).get("level") == "emailed")
    assert list(saved_items(server)[rainier]["dates"]) == ["emailed", "interested"]  # sorted
    show_again(a)  # a pull that changes nothing
    a.wait_for_timeout(300)
    assert (
        a.locator("#msg").text_content() != "Your tracking was updated from another tab or window."
    )
    b = open_page(browser, server, host="localhost")
    mark(b, "Rainier Ortega")  # emailed -> replied in the other window
    wait_in(b, lambda: saved_items(server)[rainier]["level"] == "replied")
    show_again(a)
    wait_in(a, lambda: status_of(a, "Rainier Ortega").startswith("✓ replied"))
    mark(a, "Lena Fischbach")  # any later edit in A must not bring back "emailed"
    mark(a, "Lena Fischbach")
    wait_in(a, lambda: saved_items(server).get(lena, {}).get("level") == "emailed")
    saved = saved_items(server)
    assert saved[rainier]["level"] == "replied"
    assert set(saved[rainier]["dates"]) == {"interested", "emailed", "replied"}
    assert set(saved[lena]["dates"]) == {"interested", "emailed"}


def test_an_empty_or_missing_server_copy_never_wipes_the_browser_copy(
    browser: Any, server: AtelierServer
) -> None:
    server.store.write(demo_state())
    page = open_page(browser, server)
    mark(page, "Rainier Ortega")
    mark(page, "Rainier Ortega")
    rainier = ids()["Rainier Ortega"]
    wait_in(page, lambda: saved_items(server).get(rainier, {}).get("level") == "emailed")
    full = local_items(page)
    server.store.path.unlink()  # moved aside as corrupt, deleted, or another checkout's server
    show_again(page)
    wait_in(page, lambda: saved_items(server) == full)  # refilled from the browser copy
    assert local_items(page) == full
    assert status_of(page, "Rainier Ortega").startswith("sent")


def test_unsaved_changes_on_reload_merge_with_a_newer_server_copy(
    browser: Any, server: AtelierServer
) -> None:
    server.store.write(demo_state())
    rainier, lena = ids()["Rainier Ortega"], ids()["Lena Fischbach"]
    a = open_page(browser, server, host="127.0.0.1")
    wait_in(a, lambda: a.evaluate("localStorage.length") > 0)

    def refuse_puts(route: Any) -> None:
        if route.request.method == "PUT":
            route.abort()
        else:
            route.continue_()

    a.context.route("**/api/state", refuse_puts)
    mark(a, "Rainier Ortega")
    mark(a, "Rainier Ortega")  # two dates, never reached the server: the copy stays dirty
    wait_in(a, lambda: a.locator("#disk-note").is_visible())
    a.close()
    a_context = a.context
    a_context.unroute("**/api/state", refuse_puts)
    b = open_page(browser, server, host="localhost")
    mark(b, "Lena Fischbach")
    mark(b, "Lena Fischbach")
    wait_in(b, lambda: saved_items(server).get(lena, {}).get("level") == "emailed")
    again = open_page(browser, server, host="127.0.0.1", context=a_context)
    wait_in(again, lambda: saved_items(server).get(rainier, {}).get("level") == "emailed")
    saved = saved_items(server)
    assert saved[lena]["level"] == "emailed"  # the newer server change survived
    assert set(saved[lena]["dates"]) == {"interested", "emailed"}
    assert set(saved[rainier]["dates"]) == {"interested", "emailed"}
    wait_in(again, lambda: status_of(again, "Lena Fischbach").startswith("sent"))


# ---- polish: minors from re-review 2 --------------------------------------------------------


EMPTY_STATE: dict[str, Any] = {"version": 2, "items": {}, "manual": []}


def test_a_deliberate_clear_elsewhere_is_merged_not_undone(
    browser: Any, server: AtelierServer
) -> None:
    """Only a missing server file is refilled from the browser; a file another window emptied
    on purpose merges as deletions, both when the page is shown again and on a reload."""
    server.store.write(demo_state())
    a = open_page(browser, server, host="127.0.0.1")
    wait_in(a, lambda: local_items(a) == saved_items(server) != {})
    server.store.write(EMPTY_STATE)  # window B removed every record
    show_again(a)
    wait_in(a, lambda: local_items(a) == {})
    a.wait_for_timeout(300)
    assert saved_items(server) == {}  # not resurrected
    # no status of yours: the status cell is blank (the lab's word lives in the undergrads column)
    assert status_of(a, "Madoc Okafor") == ""
    assert row(a, "Madoc Okafor").locator("td.ug").text_content() == "open"
    # the same on a reload: the copy last shared a full revision, the server is now empty
    server.store.write(demo_state())
    show_again(a)
    wait_in(a, lambda: local_items(a) == saved_items(server) != {})
    context = a.context
    a.close()
    server.store.write(EMPTY_STATE)
    again = open_page(browser, server, host="127.0.0.1", context=context)
    wait_in(again, lambda: local_items(again) == {})
    again.wait_for_timeout(300)
    assert saved_items(server) == {}


def test_a_verdict_you_turned_round_survives_another_windows_change(
    browser: Any, server: AtelierServer
) -> None:
    """The word on whether a program is worth it (DESIGN 64) is a field group of its own: a star set
    here and a word given elsewhere are both kept, and the word saved last wins, also ""."""
    award, prize = ids()["Commons Undergraduate Research Scholars"], ids()["Madoc Okafor"]
    server.store.write(demo_state())
    page = open_page(browser, server)
    wait_in(page, lambda: page.evaluate("localStorage.length") > 0)
    state = demo_state()
    said = {"worth": "hide", "worth_at": "2026-12-16T10:00:00Z"}
    back = {"worth_at": "2026-12-16T11:00:00Z"}  # turned round and taken back
    state["items"][award] = {**state["items"].get(award, {}), **said}
    state["items"][prize] = {**state["items"][prize], **back}
    server.store.write(state)  # another window
    mark(page, "Lena Fischbach")  # refused, read again, merged, saved
    lena = ids()["Lena Fischbach"]
    wait_in(page, lambda: saved_levels(server).get(lena) == "interested")
    saved = saved_items(server)
    assert {k: saved[award][k] for k in said} == said
    assert saved[prize]["worth_at"] == back["worth_at"] and "worth" not in saved[prize]


DIRTY_KEY = "atelier.status.v2.dirty"
SYNC_KEY = "atelier.status.v2.synced"


def test_a_put_that_landed_unacknowledged_never_undoes_a_newer_change(
    browser: Any, server: AtelierServer
) -> None:
    """The reviewer's sequence: A's save reaches the server but A never hears back (the
    keepalive flush on leaving the page); B moves the same person on; A reopens with its
    unsaved mark. The newer status from B is kept."""
    server.store.write(demo_state())
    rainier = ids()["Rainier Ortega"]
    a = open_page(browser, server, host="127.0.0.1")
    wait_in(a, lambda: a.evaluate("localStorage.length") > 0)

    def lose_the_answer(route: Any) -> None:
        if route.request.method == "PUT":
            route.fetch()  # the save lands on the server...
            route.abort()  # ...but the page never sees the answer
        else:
            route.continue_()

    a.context.route("**/api/state", lose_the_answer)
    mark(a, "Rainier Ortega")
    wait_in(a, lambda: saved_items(server).get(rainier, {}).get("level") == "interested")
    wait_in(a, lambda: a.locator("#disk-note").is_visible())
    a_context = a.context
    a.close()
    a_context.unroute("**/api/state", lose_the_answer)
    b = open_page(browser, server, host="localhost")
    mark(b, "Rainier Ortega")  # interested -> emailed
    wait_in(b, lambda: saved_items(server)[rainier]["level"] == "emailed")
    again = open_page(browser, server, host="127.0.0.1", context=a_context)
    wait_in(again, lambda: status_of(again, "Rainier Ortega").startswith("sent"))
    wait_in(again, lambda: again.evaluate(f"localStorage.getItem('{DIRTY_KEY}')") is None)
    saved = saved_items(server)
    assert saved[rainier]["level"] == "emailed"
    assert set(saved[rainier]["dates"]) == {"interested", "emailed"}


def test_both_copies_changing_one_record_keep_the_newer_value_per_field(
    browser: Any, server: AtelierServer
) -> None:
    """Records with several dates, changed on both sides since the revision this copy last
    shared: status and application go by their newest date (a dated value beats a cleared
    one), not-for-me by its date, and the undated note and follow-up keep this copy's."""
    i = ids()
    rainier, maya, edric, azra = (
        i["Rainier Ortega"],
        i["Madoc Okafor"],
        i["Edric Sorensen"],
        i["Azra Lindqvist"],
    )
    base = demo_state()
    server.store.write(base)
    _, base_rev = server.store.read_with_revision()
    d1, d2 = "2026-12-10T09:00:00Z", "2026-12-16T23:00:00Z"
    d3 = "2026-12-16T20:00:00-06:00"  # 02:00Z on the 17th: later than d2, though it sorts first
    d4 = "2026-12-17T03:00:00Z"
    local = demo_state()  # this copy's unsaved changes (its save landed unacknowledged)
    local["items"][rainier] = {
        "level": "emailed",
        "dates": {"interested": d1, "emailed": d2},
        "note": "Saw the lab talk",
    }
    maya_dates = dict(base["items"][maya]["dates"], replied=d4)
    local["items"][maya] = dict(base["items"][maya], level="replied", dates=maya_dates)
    local["items"][edric] = dict(base["items"][edric], note="Local note")
    del local["items"][azra]  # cleared here
    local["items"][i["Dyfan Reyes-Hart"]] = {"nfm": True, "nfm_at": d4}
    remote = demo_state()  # what the other window saved since
    remote["items"][rainier] = {
        "level": "replied",
        "dates": {"interested": d1, "emailed": d2, "replied": d3},
    }
    remote["items"][maya] = {"note": "Remote note on Madoc"}  # status cleared over there
    remote["items"][edric] = dict(base["items"][edric], note="Remote note")
    remote["items"][azra] = {"level": "emailed", "dates": {"interested": d1, "emailed": d2}}
    remote["items"][i["Dyfan Reyes-Hart"]] = {"nfm": True, "nfm_at": d3}
    gerlinde = i["Gerlinde Nair"]  # a star here, a verdict turned here and taken back there, later
    local["items"][gerlinde] = {"star": True, "star_at": d2, "worth": "hide", "worth_at": d2}
    remote["items"][gerlinde] = {"note": "Remote note", "worth_at": d3}
    server.store.write(remote)
    context = browser.new_context()
    context.route("**/*", _only_loopback)
    sync = {"rev": base_rev, "base": base}
    context.add_init_script(
        f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(local))});"
        f"localStorage.setItem({json.dumps(DIRTY_KEY)}, '1');"
        f"localStorage.setItem({json.dumps(SYNC_KEY)}, {json.dumps(json.dumps(sync))});"
    )
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
    wait_in(page, lambda: saved_items(server) != remote["items"])
    wait_in(page, lambda: page.evaluate(f"localStorage.getItem('{DIRTY_KEY}')") is None)
    saved = saved_items(server)
    assert saved[rainier] == {
        "level": "replied",
        "dates": {"emailed": d2, "interested": d1, "replied": d3},
        "note": "Saw the lab talk",
    }
    assert saved[maya] == {
        "level": "replied",
        "dates": maya_dates,
        "note": "Remote note on Madoc",
    }
    assert saved[edric]["note"] == "Local note"
    assert saved[azra] == remote["items"][azra]
    assert saved[i["Dyfan Reyes-Hart"]] == {"nfm": True, "nfm_at": d4}
    starred = {"star": True, "star_at": d2, "note": "Remote note"}
    assert saved[gerlinde] == {**starred, "worth_at": saved[gerlinde]["worth_at"]}
    assert datetime.fromisoformat(saved[gerlinde]["worth_at"]) == datetime.fromisoformat(d3)
    assert local_items(page) == saved


# ---- stars and lenses travel with the tracking -------------------------------------------------


def lens_page(page: Any) -> None:
    """The smart-filter chips and the + new / edit links live on the New page's strip (reachable
    by its hash, not in the sidebar); People has no chips. Wide, so no link is squeezed out."""
    page.set_viewport_size({"width": 1920, "height": 900})
    page.evaluate("location.hash = '#new'")
    page.wait_for_selector('#lens-strip [data-act="new-lens"]')


def edit_lens(page: Any, lens_id: str) -> None:
    lens_page(page)
    page.click(f'#lens-strip .chip[data-lens="{lens_id}"]')
    page.click('#lens-strip [data-act="edit-lens"]')


def make_lens(page: Any, name: str, topics: str) -> None:
    lens_page(page)
    page.click('#lens-strip [data-act="new-lens"]')
    first, *more = topics.split("\n")
    page.fill("#lens-interest", first)
    page.fill("#lens-add", ", ".join(more))
    page.fill("#lens-name", name)
    page.press("#lens-name", "Enter")


def saved_state(srv: AtelierServer) -> dict[str, Any]:
    if not srv.store.path.exists():
        return {}
    state: dict[str, Any] = json.loads(srv.store.path.read_text())
    return state


def test_a_lens_and_a_star_survive_a_browser_reset(browser: Any, server: AtelierServer) -> None:
    server.store.write(demo_state())
    page = open_page(browser, server)
    make_lens(page, "Robots", "robotics\nmotor control")
    row(page, "Rainier Ortega").locator("td.star").click()
    rainier = ids()["Rainier Ortega"]
    wait_in(page, lambda: saved_state(server).get("items", {}).get(rainier, {}).get("star") is True)
    wait_in(
        page,
        lambda: any(lens["name"] == "Robots" for lens in saved_state(server).get("lenses", [])),
    )
    page.context.close()
    fresh = open_page(browser, server)  # a new browser profile: empty localStorage
    lens_page(fresh)
    fresh.wait_for_function(
        "() => document.getElementById('lens-strip').textContent.includes('Robots')"
    )
    assert row(fresh, "Rainier Ortega").locator("td.star").text_content() == "x"
    local = json.loads(fresh.evaluate(f"localStorage.getItem({json.dumps(V2_KEY)})"))
    assert local["lenses"][-1]["topics"] == ["robotics", "motor control"]


def test_lens_edits_from_two_origins_merge_through_if_match(
    browser: Any, server: AtelierServer
) -> None:
    """Each page saves with If-Match; the older one gets 412, re-reads and merges, so a lens
    made in one window and a status set in the other both survive."""
    server.store.write(demo_state())
    old = open_page(browser, server, host="127.0.0.1")
    new = open_page(browser, server, host="localhost")
    wait_in(new, lambda: new.evaluate("localStorage.length") > 0)
    make_lens(new, "Robots", "robotics")
    wait_in(new, lambda: "lenses" in saved_state(server))
    mark(old, "Lena Fischbach")  # based on the older revision: refused, re-read, merged
    lena = ids()["Lena Fischbach"]
    wait_in(old, lambda: saved_state(server)["items"].get(lena, {}).get("level") == "interested")
    state = saved_state(server)
    assert [lens["name"] for lens in state["lenses"]][-1] == "Robots"
    lens_page(old)
    old.wait_for_function(
        "() => document.getElementById('lens-strip').textContent.includes('Robots')"
    )
    assert old.locator("#disk-note").is_hidden()


def test_a_lens_deleted_in_one_window_stays_deleted(browser: Any, server: AtelierServer) -> None:
    server.store.write(demo_state())
    a = open_page(browser, server, host="127.0.0.1")
    b = open_page(browser, server, host="localhost")
    wait_in(b, lambda: b.evaluate("localStorage.length") > 0)
    edit_lens(a, "quantum")
    a.click("#lens-delete")
    wait_in(
        a,
        lambda: (
            [x["id"] for x in saved_state(server).get("lenses", [])] == ["ml", "life", "humanities"]
        ),
    )
    mark(b, "Lena Fischbach")  # b still has the four default lenses: the deletion is kept
    lena = ids()["Lena Fischbach"]
    wait_in(b, lambda: saved_state(server)["items"].get(lena, {}).get("level") == "interested")
    assert [x["id"] for x in saved_state(server)["lenses"]] == ["ml", "life", "humanities"]
    lens_page(b)
    b.wait_for_function(
        "() => !document.getElementById('lens-strip').textContent.includes('Quantum')"
    )


def test_a_lens_deleted_in_one_window_and_another_edited_elsewhere_both_survive(
    browser: Any, server: AtelierServer
) -> None:
    """Lenses merge per lens id: window A deletes Quantum, window B (still on the older
    revision) renames ML; B's save is refused, re-read and merged, and neither change is lost."""
    server.store.write(demo_state())
    a = open_page(browser, server, host="127.0.0.1")
    b = open_page(browser, server, host="localhost")
    wait_in(b, lambda: b.evaluate("localStorage.length") > 0)
    edit_lens(a, "quantum")
    a.click("#lens-delete")
    wait_in(
        a,
        lambda: (
            [x["id"] for x in saved_state(server).get("lenses", [])] == ["ml", "life", "humanities"]
        ),
    )
    edit_lens(b, "ml")
    b.fill("#lens-name", "Learning")
    b.press("#lens-name", "Enter")
    wait_in(
        b,
        lambda: "Learning" in [x["name"] for x in saved_state(server).get("lenses", [])],
    )
    lenses = saved_state(server)["lenses"]
    assert [x["id"] for x in lenses] == ["ml", "life", "humanities"]
    assert lenses[0]["name"] == "Learning"
    lens_page(b)
    b.wait_for_function(
        "() => !document.getElementById('lens-strip').textContent.includes('Quantum')"
    )
    a.reload()
    lens_page(a)
    a.wait_for_function(
        "() => document.getElementById('lens-strip').textContent.includes('Learning')"
    )


def test_an_edit_beats_a_deletion_of_the_same_lens(browser: Any, server: AtelierServer) -> None:
    server.store.write(demo_state())
    a = open_page(browser, server, host="127.0.0.1")
    b = open_page(browser, server, host="localhost")
    wait_in(b, lambda: b.evaluate("localStorage.length") > 0)
    edit_lens(a, "quantum")
    a.click("#lens-delete")
    wait_in(a, lambda: len(saved_state(server).get("lenses", [])) == 3)
    edit_lens(b, "quantum")
    b.fill("#lens-name", "Qubits")
    b.press("#lens-name", "Enter")
    wait_in(b, lambda: "Qubits" in [x["name"] for x in saved_state(server)["lenses"]])
    assert [x["id"] for x in saved_state(server)["lenses"]] == [
        "ml",
        "life",
        "humanities",
        "quantum",
    ]


def test_the_latest_star_toggle_wins_across_two_windows(
    browser: Any, server: AtelierServer
) -> None:
    """Unstarring keeps the toggle time in star_at, so a later unstar in a stale window beats
    an earlier re-star in another instead of losing to it for want of a date."""
    rainier = ids()["Rainier Ortega"]
    state = demo_state()
    state["items"][rainier] = {"star": True, "star_at": "2026-12-01T10:00:00.000Z"}
    server.store.write(state)
    a = open_page(browser, server, host="127.0.0.1")
    b = open_page(browser, server, host="localhost")
    wait_in(b, lambda: b.evaluate("localStorage.length") > 0)
    star_b = row(b, "Rainier Ortega").locator("td.star")
    star_b.click()  # unstar
    wait_in(b, lambda: saved_state(server)["items"].get(rainier, {}).get("star") is not True)
    star_b.click()  # and star again, later than the seeded star
    wait_in(b, lambda: saved_state(server)["items"].get(rainier, {}).get("star") is True)
    row(a, "Rainier Ortega").locator("td.star").click()  # A unstars last, from the old revision
    wait_in(a, lambda: saved_state(server)["items"].get(rainier, {}).get("star") is not True)
    record = saved_state(server)["items"][rainier]
    assert record["star_at"] > "2026-12-01T10:00:00.000Z"
    b.reload()
    b.wait_for_selector(".panel:not([hidden]) .grid tbody tr")
    wait_in(b, lambda: row(b, "Rainier Ortega").locator("td.star").text_content() != "x")
