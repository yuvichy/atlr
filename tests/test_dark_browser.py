"""Dark mode (spec 2026-12-18; DESIGN.md v9).

The page follows macOS (``prefers-color-scheme``) until the ⋯ menu says otherwise: appearance
auto / light / dark. The choice is a display preference, kept with the follow-up default under
``atelier.ui.v1`` (never exported, never sent to the server) and applied before the first render.

Headless Chromium with its sandbox on; outside URLs answered locally; the clock pinned. The
site is in file mode at ``v6_helpers.SITE_ORIGIN``: under file:// a reload or a second tab
intermittently saw an empty localStorage on CI.
"""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, launch, open_url, press, ready, v6_state, write_v6

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]
UI_KEY = "atelier.ui.v1"
LIGHT_BG = "rgb(255, 255, 255)"
DARK_BG = "rgb(33, 32, 30)"
DARK_INK = "rgb(232, 230, 227)"
APPEARANCE = ["appearance: follow the system", "appearance: light", "appearance: dark"]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("dark") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(scheme: str = "light", ui: dict[str, Any] | None = None, **kw: Any) -> Loaded:
        kw.setdefault("state", v6_state())
        if ui is not None:
            kw["init"] = (
                f"if (!sessionStorage.getItem('seeded')) {{ sessionStorage.setItem('seeded', '1');"
                f" localStorage.setItem({json.dumps(UI_KEY)}, {json.dumps(json.dumps(ui))}); }}"
            )
        loaded = open_url(browser, (site / "index.html").as_uri(), **kw)
        loaded.page.emulate_media(color_scheme=scheme)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []


def bg(page: Any) -> str:
    out: str = page.evaluate("getComputedStyle(document.body).backgroundColor")
    return out


def theme_attr(page: Any) -> Any:
    return page.evaluate("document.documentElement.getAttribute('data-theme')")


def ui_pref(page: Any) -> Any:
    return json.loads(page.evaluate(f"localStorage.getItem('{UI_KEY}') || 'null'"))


def pick(page: Any, label: str) -> None:
    page.click("#more")
    page.locator("#menu .opt", has_text=label).click()


def test_follows_macos_by_default(opener: Opener) -> None:
    page = opener("light").page
    assert bg(page) == LIGHT_BG
    assert theme_attr(page) is None
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == "light dark"
    page.emulate_media(color_scheme="dark")
    assert bg(page) == DARK_BG
    assert page.evaluate("getComputedStyle(document.body).color") == DARK_INK
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == "dark"


def test_the_more_menu_offers_auto_light_and_dark(opener: Opener) -> None:
    page = opener().page
    page.click("#more")
    opts = [o.strip() for o in page.locator("#menu .opt").all_inner_texts()]
    assert opts[:2] == ["export", "import…"] and opts[-1] == "+ add entry"
    assert [o.split(" · ")[0] for o in opts[2:-1]] == APPEARANCE
    assert opts[2].endswith(" · on")  # the current choice says so in words
    press(page, "Escape")


def test_choosing_dark_overrides_a_light_mac_and_is_remembered(opener: Opener) -> None:
    loaded = opener("light", ui={"followDays": 14})
    page = loaded.page
    pick(page, "appearance: dark")
    assert theme_attr(page) == "dark" and bg(page) == DARK_BG
    assert ui_pref(page) == {"followDays": 14, "theme": "dark"}
    assert "dark" in (page.locator("#msg").text_content() or "")
    page.wait_for_load_state("networkidle")  # the save reaches the server before the reload
    page.reload()
    page.emulate_media(color_scheme="light")
    ready(page)
    assert theme_attr(page) == "dark" and bg(page) == DARK_BG
    page.click("#more")
    assert page.locator("#menu .opt", has_text="appearance: dark").inner_text().endswith(" · on")
    press(page, "Escape")


def test_choosing_light_overrides_a_dark_mac_and_auto_follows_again(opener: Opener) -> None:
    page = opener("dark").page
    assert bg(page) == DARK_BG
    pick(page, "appearance: light")
    assert theme_attr(page) == "light" and bg(page) == LIGHT_BG
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == "light"
    pick(page, "appearance: follow the system")
    assert theme_attr(page) is None and bg(page) == DARK_BG
    assert ui_pref(page)["theme"] == "auto"


def test_a_bad_saved_theme_is_ignored(opener: Opener) -> None:
    page = opener("light", ui={"followDays": 7, "theme": "javascript:alert(1)"}).page
    assert theme_attr(page) is None and bg(page) == LIGHT_BG


def test_a_pinned_theme_is_on_the_page_before_the_data_loads(opener: Opener) -> None:
    """No flash: theme.js (external, first in <head>) sets data-theme before data.js is even
    requested, which is before the first paint. A MutationObserver reads the attribute at the
    moment the data.js script element is inserted."""
    seed = json.dumps(json.dumps({"followDays": 14, "theme": "dark"}))
    probe = f"""
      localStorage.setItem({json.dumps(UI_KEY)}, {seed});
      window.__themeAtData = 'not seen';
      new MutationObserver((records) => {{
        for (const r of records) for (const n of r.addedNodes)
          if (n.tagName === 'SCRIPT' && /data\\.js/.test(n.getAttribute('src') || ''))
            window.__themeAtData = document.documentElement.getAttribute('data-theme');
      }}).observe(document, {{ childList: true, subtree: true }});
    """
    page = opener("light", init=probe).page  # a light Mac, pinned to dark
    assert page.evaluate("window.__themeAtData") == "dark"
    assert bg(page) == DARK_BG


def test_theme_js_ignores_anything_but_light_and_dark(opener: Opener) -> None:
    for bad in ("auto", "javascript:alert(1)", "", None, 7):
        seed = json.dumps(json.dumps({"theme": bad}))
        page = opener("light", init=f"localStorage.setItem({json.dumps(UI_KEY)}, {seed});").page
        assert theme_attr(page) is None, bad


BRIDGE_STUB = """
window.__posted = [];
window.webkit = { messageHandlers: { atlrTheme: { postMessage: (m) => window.__posted.push(m) } } };
"""


def test_the_mac_app_is_told_the_theme_in_three_words(opener: Opener) -> None:
    """The WKWebView bridge: the page posts auto / light / dark (and nothing else) on the one
    "atlrTheme" handler, at load (theme.js) and on every change (app.js)."""
    page = opener("light", init=BRIDGE_STUB).page
    assert page.evaluate("window.__posted.at(-1)") == "auto"
    pick(page, "appearance: dark")
    assert page.evaluate("window.__posted.at(-1)") == "dark"
    pick(page, "appearance: light")
    assert page.evaluate("window.__posted.at(-1)") == "light"
    pick(page, "appearance: follow the system")
    assert page.evaluate("window.__posted.at(-1)") == "auto"
    assert set(page.evaluate("window.__posted")) <= {"auto", "light", "dark"}


def test_a_pinned_theme_is_posted_at_load(opener: Opener) -> None:
    seed = json.dumps(json.dumps({"theme": "dark"}))
    page = opener(
        "light", init=BRIDGE_STUB + f"localStorage.setItem({json.dumps(UI_KEY)}, {seed});"
    ).page
    assert page.evaluate("window.__posted[0]") == "dark"


def test_a_page_without_the_bridge_is_fine(opener: Opener) -> None:
    page = opener("light").page  # a browser: no window.webkit, and no error (opener checks)
    pick(page, "appearance: dark")
    assert theme_attr(page) == "dark"


def test_the_menu_works_from_the_keyboard(opener: Opener) -> None:
    page = opener("light").page
    press(page, "Escape")  # the sidebar
    page.focus("#more")
    press(page, "Enter", "End", "ArrowUp", "Enter")  # add entry is last, dark just above it
    assert theme_attr(page) == "dark"


def test_another_tab_picks_up_the_choice(opener: Opener) -> None:
    """A second tab adopts the new theme, so its next save never writes the old one back."""
    loaded = opener("light")
    other = loaded.context.new_page()
    other.goto(loaded.page.url)
    ready(other)
    pick(loaded.page, "appearance: dark")
    # poll from Python: wait_for_function evaluates a string, which the page's CSP forbids
    for _ in range(100):
        if other.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark":
            break
        other.wait_for_timeout(50)
    assert other.evaluate("() => document.documentElement.getAttribute('data-theme')") == "dark"
    assert bg(other) == DARK_BG


def test_hovering_changes_neither_the_cursor_row_nor_any_other(opener: Opener) -> None:
    """v9: nothing on hover. The cursor row (v18 QA: #292826) keeps its tint under the mouse;
    any other row stays the page colour."""
    page = opener("dark").page
    press(page, "ArrowDown")
    td = page.locator(".panel:not([hidden]) tr.sel > td").first
    before = td.evaluate(
        "e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).boxShadow]"
    )
    td.hover()
    after = td.evaluate("e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).boxShadow]")
    assert before == after and before[0] == "rgb(41, 40, 38)" and before[1] == "none"
    other = page.locator(".panel:not([hidden]) tr[data-key]:not(.sel) > td").first
    still = other.evaluate("e => getComputedStyle(e).backgroundColor")
    other.hover()
    assert other.evaluate("e => getComputedStyle(e).backgroundColor") == still


def test_the_chosen_message_goes_when_the_choice_is_cleared(opener: Opener) -> None:
    """v14 QA: "3 chosen" must not stay on the footer after a plain arrow clears the choice."""
    page = opener("light").page
    press(page, "ArrowDown", "Shift+ArrowDown", "Shift+ArrowDown")
    assert "3 chosen" in (page.locator("#msg").text_content() or "")
    press(page, "ArrowDown")
    assert page.locator("tr.picked").count() == 0
    assert (page.locator("#msg").text_content() or "") == ""
