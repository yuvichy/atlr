"""The refresh health line in the sidebar, against the real local server (127.0.0.1, ephemeral
port, a temporary ``local/``; never the live port). Headless Chromium, loopback only."""

import json
import os
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import write_demo2

from atelier import server as server_module
from atelier.inbox import Inbox
from atelier.server import AtelierServer, TrackingStore, make_server

playwright_api = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.browser

SHOTS = os.environ.get("HEALTH_SHOTS")


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """One instant per test: what ``record`` writes against, what the server summarizes at
    (``local_now``) and what the page's clock reads. With three clocks, a midnight between them
    turned "today" into "yesterday"."""
    instant = datetime.now().astimezone()
    monkeypatch.setattr(server_module, "local_now", lambda: instant)
    return instant


def record(local: Path, state: str, now: datetime) -> None:
    """Write refresh-status.json for one state, relative to ``now``."""
    if state in ("fresh", "problem"):
        # five minutes ago, but never before midnight: just after it, that is "yesterday"
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        finished = max(now - timedelta(minutes=5), midnight)
        last: dict[str, Any] = {"finished": finished.isoformat(), "ok": True}
        last |= {"sources_failed": 2, "needs_human": 1}
        if state == "problem":
            last["problems"] = [{"id": "invented-club", "reason": "deadline must be a date"}]
    elif state == "stale":
        last = {"finished": (now - timedelta(days=3)).isoformat(), "ok": True}
    else:
        last = {
            "finished": (now - timedelta(hours=1)).isoformat(),
            "ok": False,
            "failed_step": "Profiles",
            "error": "OSError: disk full",
        }
    doc: dict[str, Any] = {"version": 1, "last": last}
    if state in ("running", "stopped"):
        hours = 1 if state == "running" else 30
        doc["current"] = {"started": (now - timedelta(hours=hours)).isoformat(), "step": "collect"}
        last["ok"], last["finished"] = True, (now - timedelta(days=2)).isoformat()
    (local / "refresh-status.json").write_text(json.dumps(doc))


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable: {exc}")
        yield b
        b.close()


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[AtelierServer, Path]]:
    write_demo2(tmp_path / "site")
    local = tmp_path / "local"
    local.mkdir()
    store = TrackingStore(local / "tracking.json", backups=local / "backups")
    srv = make_server(
        tmp_path / "site",
        store,
        port=0,
        status_path=local / "status.json",
        inbox=Inbox(local / "inbox", ingest=lambda: {"ingested": [], "skipped": []}),
    )
    assert srv.server_address[1] != 8765
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv, local
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@pytest.fixture
def open_page(
    browser: Any, served: tuple[AtelierServer, Path], now: datetime
) -> Iterator[Callable[..., Any]]:
    contexts: list[Any] = []

    def go(*, width: int = 1440, scheme: str = "light") -> Any:
        ctx = browser.new_context(
            viewport={"width": width, "height": 900}, color_scheme=scheme, reduced_motion="reduce"
        )
        contexts.append(ctx)
        ctx.route(
            "**/*",
            lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1:") else r.abort(),
        )
        page = ctx.new_page()
        page.clock.set_fixed_time(now)
        page.goto(f"http://127.0.0.1:{served[0].server_address[1]}/#people")
        return page

    yield go
    for c in contexts:
        c.close()


def test_fresh_line_is_quiet_and_opens_coverage(
    open_page: Callable[..., Any], served: tuple[AtelierServer, Path], now: datetime
) -> None:
    record(served[1], "fresh", now)
    page = open_page()
    line = page.locator("#refresh-health")
    line.wait_for(state="visible")
    assert line.get_attribute("data-state") == "fresh"
    # v17: one short line in the sidebar's foot; the server's sentence is read out
    assert line.inner_text().startswith("updated ")
    label = line.get_attribute("aria-label") or ""
    assert "refreshed today" in label and "next 9:00 AM" in label  # one way to write an hour
    assert page.locator("#updated").is_hidden()  # the health line says the date instead
    assert line.evaluate("e => e.closest('.side-foot') !== null")
    # v9: no tooltip; the detail is read out (aria-label) and Enter opens Coverage
    assert line.get_attribute("title") is None
    assert "2 sources failed" in (line.get_attribute("aria-label") or "")
    line.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash === '#coverage'")


@pytest.mark.parametrize(
    ("state", "words", "short"),
    [
        ("stale", "not refreshed for 3 days", "not refreshed 3d"),
        ("failed", "last refresh failed at Profiles", "refresh failed"),
    ],
)
def test_stale_and_failed_warn_calmly_with_words(
    open_page: Callable[..., Any],
    served: tuple[AtelierServer, Path],
    now: datetime,
    state: str,
    words: str,
    short: str,
) -> None:
    record(served[1], state, now)
    page = open_page()
    line = page.locator("#refresh-health")
    line.wait_for(state="visible")
    assert line.get_attribute("data-state") == state
    assert line.inner_text() == "! " + short or line.inner_text() == short
    assert words in (line.get_attribute("aria-label") or "")
    assert "Opens Coverage" in (line.get_attribute("aria-label") or "")
    # one line, never wrapping
    assert line.evaluate("e => e.getBoundingClientRect().height") < 20


@pytest.mark.parametrize(
    ("state", "short", "words"),
    [
        ("running", "refreshing…", "refreshing now (collect)"),
        ("stopped", "refresh stopped", "last refresh stopped during collect"),
    ],
)
def test_a_running_or_stopped_refresh_is_a_few_words(
    open_page: Callable[..., Any],
    served: tuple[AtelierServer, Path],
    now: datetime,
    state: str,
    short: str,
    words: str,
) -> None:
    record(served[1], state, now)
    page = open_page()
    line = page.locator("#refresh-health")
    line.wait_for(state="visible")
    assert line.inner_text() == short
    assert words in (line.get_attribute("aria-label") or "")


def test_no_record_yet_shows_when_the_data_was_made(
    open_page: Callable[..., Any], served: tuple[AtelierServer, Path]
) -> None:
    """v19 QA: with no refresh record but data on the page, the line says when that data was
    made (the last run, ``generated_at``), not "no refresh yet"."""
    page = open_page()
    line = page.locator("#refresh-health")
    for _ in range(100):
        if page.evaluate("document.getElementById('refresh-health').dataset.state || ''"):
            break
        page.wait_for_timeout(30)
    want = page.evaluate(
        """() => {
          const d = new Date(window.ATELIER_DATA.generated_at);
          const day = new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric'}).format(d);
          const t = new Intl.DateTimeFormat('en-US', {hour: 'numeric', minute: '2-digit'}).format(d);
          return 'updated ' + day + ', ' + t.replace(/\u202f/g, ' ');
        }"""
    )
    assert line.text_content() == want
    label = line.get_attribute("aria-label") or ""
    assert "no refresh recorded yet" in label and "data from" in label
    assert line.evaluate("e => e.getBoundingClientRect().height") < 20


def test_a_wrong_entry_is_red_in_the_sidebar_and_first_on_status(
    open_page: Callable[..., Any], served: tuple[AtelierServer, Path], now: datetime
) -> None:
    record(served[1], "problem", now)
    page = open_page()
    line = page.locator("#refresh-health")
    line.wait_for(state="visible")
    assert line.inner_text() == "updated, 1 problem"
    red = page.evaluate(
        "() => { const p = document.body.appendChild(document.createElement('p'));"
        " p.style.color = 'var(--red)'; const c = getComputedStyle(p).color; p.remove(); return c; }"
    )
    assert line.evaluate("e => getComputedStyle(e).color") == red
    assert "invented-club: deadline must be a date" in (line.get_attribute("aria-label") or "")
    line.click()
    page.wait_for_function("location.hash === '#status'")
    first = page.locator("#panel-status .st-col > *").first
    assert first.inner_text() == (
        "problem in opportunities.toml: invented-club: deadline must be a date"
    )
    # Status is drawn again when the server answers: ask for the line that stands there then
    page.wait_for_function(
        "red => { const e = document.querySelector('#panel-status .st-col > .st-problem');"
        " return e && getComputedStyle(e).color === red; }",
        arg=red,
    )
    # a file that is no TOML at all: its name is said once
    last = json.loads((served[1] / "refresh-status.json").read_text())
    last["last"]["problems"] = [{"id": "opportunities.toml", "reason": "not TOML: line 3"}]
    (served[1] / "refresh-status.json").write_text(json.dumps(last))
    page.reload()
    page.locator("#panel-status .st-problem").wait_for()
    said = page.locator("#panel-status .st-problem").inner_text()
    assert said == "problem in opportunities.toml: not TOML: line 3"
    page.set_viewport_size({"width": 800, "height": 900})  # the folded sidebar keeps a sign of it
    assert line.is_visible()
    assert line.evaluate("e => getComputedStyle(e, '::before').content") == '"!"'


@pytest.mark.skipif(not SHOTS, reason="set HEALTH_SHOTS to a folder to save the sidebar shots")
@pytest.mark.parametrize("state", ["fresh", "stale", "failed", "problem"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_screenshots(
    open_page: Callable[..., Any],
    served: tuple[AtelierServer, Path],
    now: datetime,
    state: str,
    scheme: str,
    width: int,
) -> None:  # pragma: no cover - only with HEALTH_SHOTS
    record(served[1], state, now)
    page = open_page(width=width, scheme=scheme)
    page.locator("#refresh-health").wait_for(state="visible")
    out = Path(SHOTS or ".")
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / f"sidebar-{state}-{scheme}-{width}.png"))
