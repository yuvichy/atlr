"""Shared pieces of the v6 site's browser tests: the headless browser, page loading, a larger
synthetic dataset (``v6_items``) and small DOM helpers for the spreadsheet.

The page is the v6 table: People / Deadlines / Starred (plus New and Coverage), one row per
item (``tr[data-nav]``), cells you can stand on (``.stop``), the detail panel on the right
(``#detail``) and the lens strip (``#lens-strip``). Every outside URL is answered by a local
route, so nothing leaves the machine; the clock is pinned to ``CLOCK``.
"""

import json
import urllib.parse
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import NOW, lab_profile, person, program
from site_fixtures import CLOCK, PROGRAM_EXTRAS, all_items, extras_for, inject

from atelier.models import Coverage, DeadlineKind, Opportunity, OppType
from atelier.site import write_site

playwright_api = pytest.importorskip("playwright.sync_api")

V2_KEY = "atelier.status.v2"
LENS_KEY = "atelier.lenses.v1"
READY = ".panel:not([hidden]) .grid tbody tr"
INK = "rgb(43, 43, 43)"
INK3 = "rgb(102, 102, 102)"
RED = "rgb(163, 48, 42)"
GREEN = "rgb(44, 106, 61)"
TRANSPARENT = "rgba(0, 0, 0, 0)"

CLIPBOARD_STUB = """
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', {
  configurable: true,
  value: { writeText: (t) => { window.__copied.push(t); return Promise.resolve(); } },
});
"""


@dataclass
class Loaded:
    page: Any
    context: Any
    errors: list[str] = field(default_factory=list)
    dialogs: list[str] = field(default_factory=list)


def launch() -> Iterator[Any]:
    """A module-scoped headless Chromium with its sandbox on (Playwright turns it off by
    default); skipped with the reason when the browser cannot start."""
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(headless=True, chromium_sandbox=True)
        except playwright_api.Error as exc:  # pragma: no cover - depends on the environment
            pytest.skip(f"Chromium unavailable (run `uv run playwright install chromium`): {exc}")
        try:
            yield b
        finally:
            b.close()


def answer_locally(route: Any) -> None:
    if route.request.url.startswith("file:"):
        route.continue_()
    else:
        route.fulfill(status=200, content_type="text/html", body="<p>ok</p>")


# A real, non-local origin for the generated site. The page treats it exactly like file:// (no
# server API: that is only http on 127.0.0.1 / localhost), but its localStorage is an ordinary
# origin's. HTTPS (answered by a route, so no certificate) keeps it a secure context, as file://
# and localhost are: crypto.randomUUID and the like exist only there.
# Under file:// Chromium on CI intermittently gave a reloaded page, or a second tab, an empty
# localStorage (the whole store gone, sessionStorage kept), so any test of what survives a
# reload or reaches another tab failed at random. ``open_url`` therefore serves a file:// site
# from here: same files, same file mode, a dependable store. Persistence at file:// itself
# keeps a test of its own (test_site_v6, ``file_origin=True``), under ``KEEP_STORE``.
SITE_ORIGIN = "https://atlr.test"


# That Chromium fault, kept apart from what the page does. The instrumented CI runs showed the
# store empty in an init script, before any of the page's own code had run, with sessionStorage
# still whole. So the last contents the page left are kept in sessionStorage (every write and
# removal the page makes is followed), and a document that starts on an empty store gets exactly
# those back; ``LOST_KEY`` counts how often. A page that itself loses or overwrites its tracking
# is not helped: what it wrote is what is kept.
KEPT_KEY = "test.store.kept"
LOST_KEY = "test.store.lost"
KEEP_STORE = f"""(() => {{
  const kept = JSON.parse(sessionStorage.getItem('{KEPT_KEY}') || '{{}}');
  if (!localStorage.length && Object.keys(kept).length) {{
    for (const [k, v] of Object.entries(kept)) localStorage.setItem(k, v);
    sessionStorage.setItem('{LOST_KEY}', Number(sessionStorage.getItem('{LOST_KEY}') || 0) + 1);
  }}
  for (const name of ['setItem', 'removeItem', 'clear']) {{
    const real = Storage.prototype[name];
    Storage.prototype[name] = function (...args) {{
      real.apply(this, args);
      if (this === localStorage)
        sessionStorage.setItem('{KEPT_KEY}', JSON.stringify({{ ...localStorage }}));
    }};
  }}
}})();"""


def stores_lost(page: Any) -> int:
    """How often Chromium handed this tab an empty file:// store that it had to be given back."""
    return int(page.evaluate(f"sessionStorage.getItem('{LOST_KEY}') || 0"))


def serve_site(context: Any, root: Path) -> None:
    """Answer ``SITE_ORIGIN`` from the files under ``root`` (404 for anything else)."""
    base = root.resolve()

    def handle(route: Any) -> None:
        path = urllib.parse.unquote(urllib.parse.urlsplit(route.request.url).path)
        target = (base / (path.lstrip("/") or "index.html")).resolve()
        if target.is_file() and target.is_relative_to(base):
            route.fulfill(path=target)
        else:
            route.fulfill(status=404, body="not found")

    context.route(f"{SITE_ORIGIN}/**", handle)  # registered last, so it wins over answer_locally


def site_url(context: Any, url: str) -> str:
    """A file:// URL's page served at ``SITE_ORIGIN`` (its folder is the root); others as given."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "file":
        return url
    page = Path(urllib.request.url2pathname(parts.path))
    serve_site(context, page.parent)
    return urllib.parse.urlunsplit(
        ("https", "atlr.test", "/" + urllib.parse.quote(page.name), parts.query, parts.fragment)
    )


def open_url(
    browser: Any,
    url: str,
    *,
    width: int = 1440,
    height: int = 900,
    state: dict[str, Any] | None = None,
    init: str | None = None,
    clock: datetime | None = CLOCK,
    user_agent: str | None = None,
    color_scheme: str = "light",
    timezone_id: str | None = None,
    file_origin: bool = False,
) -> Loaded:
    """Open ``url`` (a file:// site, served at ``SITE_ORIGIN``) at the given size; ``state``
    seeds the saved tracking once (an init script that never overwrites what the page saved
    since). ``file_origin`` keeps a file:// URL as it is, for the tests of file:// itself, and
    gives the page back a store Chromium dropped (``KEEP_STORE``)."""
    context = browser.new_context(
        viewport={"width": width, "height": height},
        accept_downloads=True,
        reduced_motion="reduce",
        color_scheme=color_scheme,
        **({"user_agent": user_agent} if user_agent else {}),
        **({"timezone_id": timezone_id} if timezone_id else {}),
    )
    context.route("**/*", answer_locally)
    if file_origin:
        context.add_init_script(KEEP_STORE)  # before the seed, which fills an empty store
    else:
        url = site_url(context, url)
    context.add_init_script(CLIPBOARD_STUB)
    if state is not None:
        context.add_init_script(
            f"if (!localStorage.getItem({json.dumps(V2_KEY)})) "
            f"localStorage.setItem({json.dumps(V2_KEY)}, {json.dumps(json.dumps(state))});"
        )
    if init:
        context.add_init_script(init)
    page = context.new_page()
    loaded = Loaded(page, context)

    def on_dialog(d: Any) -> None:
        loaded.dialogs.append(d.message)
        d.dismiss()

    page.on("dialog", on_dialog)
    page.on("console", lambda m: loaded.errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: loaded.errors.append(str(e)))
    if clock is not None:
        page.clock.set_fixed_time(clock)
    page.goto(url)
    page.wait_for_load_state("load")
    return loaded


def write(out: Path, items: list[Opportunity], **kw: Any) -> Path:
    args: dict[str, Any] = {
        "coverage": [],
        "failed": [],
        "needs_check": [],
        "warnings": [],
        "now": NOW,
    }
    args.update(kw)
    return write_site(items, out_dir=out, **args)


def patch_items(out: Path, change: Any) -> None:
    """Edit the written payload in place: ``change(items)`` mutates the list of item dicts."""
    from atelier.site import data_js

    payload = json.loads((out / "data.json").read_text(encoding="utf-8"))
    change(payload["items"])
    (out / "data.js").write_text(data_js(payload), encoding="utf-8")
    (out / "data.json").write_text(json.dumps(payload), encoding="utf-8")


# ---- a larger dataset: the demo plus 30 more people and deadlines that exercise colour --------

DEPTS = (
    "Pritzker School of Molecular Engineering",
    "Computer Science",
    "Physics",
    "Neurobiology",
    "Committee on Computational Neuroscience",
    "Astronomy and Astrophysics",
)
TOPICS = (
    ("quantum sensing", "nanoscale diamond defects"),
    ("machine learning", "language models"),
    ("computational neuroscience", "neural circuits"),
    ("superconducting qubits", "quantum error correction"),
    ("philosophy of mind", "ai ethics"),
    ("galaxy formation", "dark matter"),
)
URGENT = "Winter research travel grant"
URGENT_INELIGIBLE = "Second-year research fellowship"
URGENT_APPLIED = "Applied already award"
URGENT_UNCONFIRMED = "Maybe-soon scholarship"
SOON_TALK = "Talk on quantum sensing with diamonds"
OFF_TALK = "Colloquium on applied combinatorics"
FIRST_YEARS = "First-year friendly research program"


def extra_people() -> list[Opportunity]:
    out: list[Opportunity] = []
    for n in range(30):
        first, last = f"Person{n:02d}", f"Surname{chr(65 + n % 26)}{n:02d}"
        name = f"{first} {last}"
        dept = DEPTS[n % len(DEPTS)]
        tags = TOPICS[n % len(TOPICS)]
        summary = (
            f"The {last} Lab studies {tags[0]} and {tags[1]}, combining theory, careful "
            f"experiments and large simulations to understand how these systems behave at "
            f"scale. {first} also teaches the introductory course."
        )
        out.append(
            person(
                name,
                "x",
                0.5 + n / 100,
                departments=(dept,),
                profile=lab_profile(
                    name,
                    summary,
                    tags,
                    undergrad_policy="welcomes" if n % 5 == 0 else "not_mentioned",
                    undergrad_quote="Undergraduates welcome." if n % 5 == 0 else None,
                    undergrad_quote_url=(
                        f"https://x.example.edu/people/{first.lower()}" if n % 5 == 0 else None
                    ),
                ),
            )
        )
    return out


def colour_programs() -> list[Opportunity]:
    soon = date(2026, 12, 21)  # four days after CLOCK
    return [
        program(URGENT, OppType.FUNDING, deadline=soon, deadline_kind=DeadlineKind.REAL),
        program(
            URGENT_INELIGIBLE,
            OppType.FUNDING,
            deadline=soon,
            deadline_kind=DeadlineKind.REAL,
            # as the pipeline writes it: its class-year tag first, then the listing's words
            restrictions=("2nd–4th years", "Open to second-, third- and fourth-year students"),
        ),
        program(URGENT_APPLIED, OppType.FUNDING, deadline=soon, deadline_kind=DeadlineKind.REAL),
        program(
            URGENT_UNCONFIRMED,
            OppType.FUNDING,
            deadline=soon,
            deadline_kind=DeadlineKind.UNCONFIRMED,
        ),
        program(
            FIRST_YEARS,
            OppType.POSITION,
            deadline=date(2027, 2, 20),
            deadline_kind=DeadlineKind.REAL,
            restrictions=("Open to first-year and second-year students",),
        ),
        program(
            SOON_TALK,
            OppType.EVENT,
            deadline=soon,
            deadline_kind=DeadlineKind.REAL,
            fields=("quantum sensing",),
        ),
        program(
            OFF_TALK,
            OppType.EVENT,
            deadline=date(2027, 1, 5),
            deadline_kind=DeadlineKind.REAL,
            fields=("applied mathematics",),
        ),
    ]


def v6_items() -> list[Opportunity]:
    return all_items() + extra_people() + colour_programs()


def write_v6(out: Path) -> Path:
    index = write(
        out,
        v6_items(),
        coverage=[Coverage("Physics", "https://physics.example.edu/people", "ok", 70, "")],
        failed=["neuroscience-institute.example.edu: HTTP 503"],
        warnings=["a warning"],
        health=["2 pages need a human click (atelier unblock)"],
    )
    inject(out, extras_for(), PROGRAM_EXTRAS)
    return index


def iso_days_ago(n: int) -> str:
    return (CLOCK - timedelta(days=n)).isoformat().replace("+00:00", "Z")


def ids_of(items: list[Opportunity]) -> dict[str, str]:
    return {i.title: i.id for i in items}


def v6_state() -> dict[str, Any]:
    """Stars on four people, a reply, an email, a note, an applied program."""
    i = ids_of(v6_items())
    items: dict[str, Any] = {}
    for n, name in enumerate(("Madoc Okafor", "Rainier Ortega", "Edric Sorensen", "Ivan Petrov")):
        items[i[name]] = {"star": True, "star_at": iso_days_ago(8 - n)}
    items[i["Edric Sorensen"]].update(
        level="replied",
        dates={
            "interested": iso_days_ago(20),
            "emailed": iso_days_ago(12),
            "replied": iso_days_ago(2),
        },
    )
    items[i["Rainier Ortega"]].update(
        level="emailed", dates={"interested": iso_days_ago(12), "emailed": iso_days_ago(9)}
    )
    items[i["Madoc Okafor"]]["note"] = "Ask about the CAREER-funded summer spot"
    items[i[URGENT_APPLIED]] = {
        "app": "applied",
        "dates": {"planning": iso_days_ago(5), "applied": iso_days_ago(1)},
    }
    return {"version": 2, "items": items, "manual": []}


# ---- DOM helpers ------------------------------------------------------------------------------


def press(page: Any, *keys: str) -> None:
    for k in keys:
        page.keyboard.press(k)


# The first screen draws before the rest of the page settles ("the other pages follow when
# idle"), so rows alone are too early a signal on a slow machine (CI): also wait for the
# browser to go idle for a frame.
SETTLED = """() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() =>
  (window.requestIdleCallback || ((f) => setTimeout(f, 0)))(() => done(true), { timeout: 2000 }))))"""


def ready(page: Any) -> None:
    page.wait_for_selector(READY)
    page.evaluate(SETTLED)


def stored(page: Any) -> Any:
    return json.loads(page.evaluate(f"localStorage.getItem('{V2_KEY}') || 'null'"))


def stored_items(page: Any) -> Any:
    state = stored(page)
    return state["items"] if state else {}


def seed(page: Any, state: dict[str, Any], key: str = V2_KEY) -> None:
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, json.dumps(state)])
    page.reload()
    page.wait_for_load_state("load")


def tab(page: Any) -> str:
    value: str = page.evaluate("document.body.dataset.tab")
    return value


def panel_id(page: Any) -> str:
    return f"#panel-{tab(page)}"


def rows(page: Any) -> Any:
    return page.locator(f"{panel_id(page)} tbody tr[data-nav]")


def row(page: Any, title: str) -> Any:
    """The row of a person (name cell) or program (its title) with exactly this text: the one in
    the complete table, not its copy in the Starred section (DESIGN 57)."""
    p = panel_id(page)
    cells = ", ".join(f'td.{c}:text-is("{title}")' for c in ("name", "program", "program .pt"))
    return page.locator(f"{p} tbody tr[data-nav]:not(.starred-copy)").filter(
        has=page.locator(cells)
    )


def details(page: Any) -> None:
    """Open the details with the cursor left on its cell of the list, or close them: what the key i did
    before Enter and Esc became the only way (DESIGN 60, ledger D080)."""
    if page.locator("#detail").is_visible():
        page.evaluate(
            "() => { const d = document.querySelector('#detail'); d.tabIndex = -1; d.focus(); }"
        )
        return press(page, "Escape")
    stop = page.locator('.panel:not([hidden]) tr.sel .stop[tabindex="0"]')
    if stop.count() and stop.get_attribute("data-action") == "panel":
        stop.focus()
        return press(page, "Enter", "Shift+Tab")
    row = page.locator(".panel:not([hidden]) tr.sel")
    cell = row.locator("td.name, td.program, td[data-key=title]")
    if row.locator("td.research").count():  # a lab's name opens it down instead (item 27)
        cell = row.locator("td.research")
    if cell.count():  # Coverage lists no records: nothing to open there
        cell.first.click()


def names(page: Any) -> list[str]:
    result: list[str] = page.locator(
        f"{panel_id(page)} tbody tr[data-nav] td.name"
    ).all_text_contents()
    return result


def programs_shown(page: Any) -> list[str]:
    """The titles, without what follows one (a stage, who can apply: DESIGN 36, 57)."""
    result: list[str] = page.evaluate(
        """(p) => [...document.querySelectorAll(p + ' tbody tr[data-nav] td.program')].map(
             (td) => (td.querySelector('.pt') || td).textContent)""",
        panel_id(page),
    )
    return result


def sel(page: Any) -> dict[str, Any]:
    """The cursor: row index, row key, the focused stop's key and whether it has focus."""
    value: dict[str, Any] = page.evaluate(
        """() => {
          const r = document.querySelector('.panel:not([hidden]) tr.sel');
          if (!r) return {index: -1, key: null, col: null, focus: false, name: null};
          const s = r.querySelector('.stop[tabindex="0"]');
          const n = r.querySelector('td.name, td.program');
          return {index: Array.from(r.parentNode.rows).indexOf(r), key: r.dataset.key,
                  col: s && s.dataset.key, focus: document.activeElement === s,
                  name: n ? n.textContent : null};
        }"""
    )
    return value


def go_to(page: Any, title: str) -> None:
    """Put the cursor on a row with the keyboard (Down from the top)."""
    press(page, "Home")
    for _ in range(120):
        if sel(page)["name"] == title:
            return
        press(page, "ArrowDown")
    raise AssertionError(f"{title} not reachable")


def go_col(page: Any, key: str) -> None:
    """Move along the cursor row, Left or Right, until the cell with this key has focus.

    It never presses Left on the first cell: there ← leaves the grid for the sidebar.
    """
    order: list[str] = page.evaluate(
        "() => Array.from(document.querySelectorAll('.panel:not([hidden]) tr.sel .stop'))"
        ".map((s) => s.dataset.key)"
    )
    if key not in order:
        raise AssertionError(f"cell {key} not reachable")
    for _ in range(14):
        col = sel(page)["col"]
        if col == key:
            return
        press(page, "ArrowLeft" if order.index(key) < order.index(col) else "ArrowRight")
    raise AssertionError(f"cell {key} not reachable")


def cols(page: Any) -> list[str]:
    result: list[str] = page.evaluate(
        "() => Array.from(document.querySelectorAll('.panel:not([hidden]) th')).map(t => t.dataset.col)"
    )
    return result


def msg(page: Any) -> str:
    text: str = page.locator("#msg").text_content() or ""
    return text


def detail(page: Any) -> str:
    text: str = page.locator("#detail").inner_text()
    return text


def color(locator: Any) -> str:
    value: str = locator.evaluate("e => getComputedStyle(e).color")
    return value


def undo(page: Any) -> None:
    press(page, "ControlOrMeta+z")


def redo(page: Any) -> None:
    press(page, "ControlOrMeta+Shift+z")


def with_one_liner(items: list[Opportunity], title: str, line: str) -> list[Opportunity]:
    out = []
    for i in items:
        if i.title == title and i.profile is not None:
            i = replace(i, profile=replace(i.profile, one_liner=line, one_liner_key="k3"))
        out.append(i)
    return out


def click_more(page: Any, label: str) -> None:
    """Pick an item from the top bar's ⋯ menu (export, import…, + add entry) with the mouse."""
    page.click("#more")
    page.locator("#menu .opt", has_text=label).click()


def open_by(page: Any, selector: str) -> None:
    """Click ``selector``; "⋯ <label>" picks that item from the ⋯ menu instead (v8c)."""
    if selector.startswith("⋯ "):
        click_more(page, selector[2:])
    else:
        page.click(selector)
