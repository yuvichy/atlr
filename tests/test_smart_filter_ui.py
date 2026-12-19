"""Smart filters on the site (docs/smart-filters-api.md; DESIGN.md v9): the JS matcher against
the shared vectors, the editor (interest, suggested terms, add and remove, rename, delete), the
migration of saved topic filters, and the search bar's hint.

Headless Chromium with its sandbox on. The file:// tests use the v6 dataset with every outside
URL answered locally; the served tests run the real local server on an ephemeral port with a
stub expansion runner, and abort every non-loopback request.
"""

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    Loaded,
    detail,
    details,
    launch,
    open_url,
    press,
    ready,
    stored,
    v6_state,
    write_v6,
)

from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.smart_filters import SmartFilters

pytestmark = pytest.mark.browser

ROOT = Path(__file__).resolve().parents[1]
VECTORS = json.loads(
    (ROOT / "tests" / "fixtures" / "smart_filter_vectors.json").read_text(encoding="utf-8")
)
RETRY_KEY = "atelier.smart.retry"
TERMS = '{"terms": ["machine learning", "neural networks", "large simulations"]}'

Opener = Callable[..., Loaded]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("smart") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str = "", **kw: Any) -> Loaded:
        kw.setdefault("state", v6_state())
        loaded = open_url(browser, (site / "index.html").as_uri() + query, **kw)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def lens_named(page: Any, name: str) -> dict[str, Any]:
    state = stored(page)
    for lens in state["lenses"]:
        if lens["name"] == name:
            out: dict[str, Any] = lens
            return out
    raise AssertionError(f"no lens {name!r} in {state['lenses']}")


def to_lenses(page: Any) -> None:
    """The smart-filter editor links (+ new, edit) now live on the New page's strip, which is
    reachable by its hash but not in the sidebar; People and Starred have no chips."""
    page.evaluate("location.hash = '#new'")
    page.wait_for_selector('#lens-strip [data-act="new-lens"]')


def chips(page: Any) -> list[str]:
    out: list[str] = page.eval_on_selector_all(
        "#lens-terms .term", "ns => ns.map(n => n.dataset.term)"
    )
    return out


# ---- the matcher ---------------------------------------------------------------------------


def test_the_js_matcher_passes_every_shared_vector(browser: Any) -> None:
    context = browser.new_context()
    page = context.new_page()
    page.set_content("<!doctype html><title>t</title>")
    page.add_script_tag(path=str(ROOT / "site" / "smart.js"))
    got = page.evaluate(
        """v => ({
          normalize: v.normalize.map(([t]) => AtelierSmart.normalize(t)),
          variants: v.variants.map(([t]) => AtelierSmart.variants(t)),
          match: v.match.map(m => AtelierSmart.match(m.terms, m.blob)),
        })""",
        VECTORS,
    )
    context.close()
    assert got["normalize"] == [want for _, want in VECTORS["normalize"]]
    assert got["variants"] == [want for _, want in VECTORS["variants"]]
    assert got["match"] == [m["hits"] for m in VECTORS["match"]]


def test_a_filter_finds_words_in_summaries_and_says_where(opener: Opener) -> None:
    page = opener().page
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-interest", "large simulations")
    press(page, "Enter")
    page.keyboard.press("ControlOrMeta+Enter")
    assert page.locator("#lens-dialog").is_hidden()
    # saving lands on People (which has no chip strip now) with the filter in force
    assert "saved" in page.inner_text("#msg")
    assert "large simulations" in lens_named(page, "large simulations")["topics"]
    # (the relevance column is now the 1-5 rating alone: the matched words no longer print in
    # the cell, so "where" is checked in the detail panel below)
    page.locator(".panel:not([hidden]) tbody tr[data-nav] td.name").first.click()
    details(page)
    assert "large simulations — summary" in detail(page)


# ---- the editor, opened from a file (no AI) ------------------------------------------------


def test_a_new_filter_from_an_interest_with_terms_added_and_removed(opener: Opener) -> None:
    page = opener().page
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    assert page.locator("#lens-heading").inner_text() == "New smart filter"
    assert page.evaluate("document.activeElement.id") == "lens-interest"
    page.keyboard.type("Galaxy formation")
    press(page, "Enter")
    assert chips(page) == ["galaxy formation"]
    # the interest itself is always a term: it has no remove button
    assert page.locator('#lens-terms .term[data-term="galaxy formation"] button').count() == 0
    assert "opened from a file" in page.inner_text("#lens-source")
    page.focus("#lens-add")
    page.keyboard.type("dark matter, junk")
    press(page, "Enter")
    assert chips(page) == ["galaxy formation", "dark matter", "junk"]
    assert page.input_value("#lens-add") == ""
    press(page, "Backspace")  # an empty add box steps back onto the last term
    assert page.evaluate("document.activeElement.closest('.term').dataset.term") == "junk"
    press(page, "Backspace")
    assert chips(page) == ["galaxy formation", "dark matter"]
    assert page.evaluate("document.activeElement.id") == "lens-add"
    page.keyboard.press("ControlOrMeta+Enter")
    assert page.locator("#lens-dialog").is_hidden()
    lens = lens_named(page, "Galaxy formation")
    assert lens["interest"] == "Galaxy formation"
    assert lens["topics"] == ["galaxy formation", "dark matter"]
    # (the topic list used to show in People's chip strip, which is gone; the saved topics
    # asserted above are the contract)


def test_rename_and_delete_a_smart_filter(opener: Opener) -> None:
    state = v6_state()
    state["lenses"] = [
        {"id": "gal", "name": "Galaxies", "interest": "galaxies", "topics": ["galaxies"]}
    ]
    page = opener("?lens=gal", state=state).page
    to_lenses(page)
    page.click('#lens-strip [data-act="edit-lens"]')
    assert page.locator("#lens-heading").inner_text() == "Edit smart filter"
    assert page.input_value("#lens-interest") == "galaxies"
    assert chips(page) == ["galaxies"]
    page.fill("#lens-name", "Space")
    press(page, "Enter")
    assert lens_named(page, "Space")["interest"] == "galaxies"
    to_lenses(page)
    page.click('#lens-strip [data-act="edit-lens"]')
    page.click("#lens-delete")
    assert stored(page)["lenses"] == []


def test_a_term_button_removes_with_enter_and_arrows_move(opener: Opener) -> None:
    page = opener().page
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-interest", "dark matter")
    press(page, "Enter")
    page.focus("#lens-add")
    page.keyboard.type("a b, c d, e f")
    press(page, "Enter", "ArrowLeft")
    assert page.evaluate("document.activeElement.closest('.term').dataset.term") == "e f"
    press(page, "ArrowLeft")
    assert page.evaluate("document.activeElement.closest('.term').dataset.term") == "c d"
    press(page, "Enter")
    assert chips(page) == ["dark matter", "a b", "e f"]
    assert page.evaluate("document.activeElement.closest('.term').dataset.term") == "e f"


def test_the_editor_refuses_an_empty_interest_and_a_long_term(opener: Opener) -> None:
    page = opener().page
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.keyboard.press("ControlOrMeta+Enter")
    assert page.inner_text("#lens-error") == "Type an interest first."
    page.fill("#lens-interest", "dark matter")
    page.focus("#lens-add")
    page.keyboard.type("x" * 40)
    press(page, "Enter")
    assert "under 40" in page.inner_text("#lens-error")
    assert chips(page) == ["dark matter"]  # leaving the interest box filled in its term


def test_a_saved_interest_is_accepted_from_the_saved_state(opener: Opener) -> None:
    state = v6_state()
    state["lenses"] = [
        {"id": "q", "name": "Q", "interest": "quantum sensing", "topics": ["quantum sensing"]}
    ]
    page = opener(state=state).page
    to_lenses(page)
    assert 'data-lens="q"' in page.inner_html("#lens-strip")
    assert stored(page)["lenses"][0]["interest"] == "quantum sensing"


def test_from_a_file_a_saved_topic_filter_is_matched_but_not_migrated(opener: Opener) -> None:
    page = opener().page
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="life"]')
    page.wait_for_timeout(300)
    assert (stored(page) or {}).get("lenses") is None  # still the defaults, untouched
    assert " in Life sciences" in page.inner_text("#lens-strip")


# ---- the search bar -----------------------------------------------------------------------


def test_the_search_bar_explains_itself_without_tooltips(opener: Opener) -> None:
    page = opener().page
    # the example is the placeholder: the same on every page and width, never beside the box
    assert page.get_attribute("#search", "placeholder") == "search, e.g. neuro imaging"
    assert page.locator("#search").evaluate("e => e.scrollWidth <= e.clientWidth")
    example = page.locator("#search-example")
    assert example.evaluate("e => e.getBoundingClientRect().width") <= 1  # described by, not drawn
    page.fill("#search", "neuro")
    assert example.is_hidden()
    page.fill("#search", "")
    assert page.locator(".top [title]").count() == 0


def test_the_search_placeholder_stays_whole_and_the_bar_fits_at_every_width(
    opener: Opener,
) -> None:
    page = opener(width=1280).page
    press(page, "3")
    for width in range(1440, 1259, -20):
        page.set_viewport_size({"width": width, "height": 900})
        page.evaluate("window.dispatchEvent(new Event('resize'))")
        page.wait_for_timeout(120)
        bar = page.evaluate(
            "(() => { const b = document.getElementById('toolbar'); return [b.scrollWidth, b.clientWidth]; })()"
        )
        assert bar[0] <= bar[1] + 1, (width, bar)
        assert page.locator("#search").evaluate("e => e.scrollWidth <= e.clientWidth")


# ---- served: the AI expansion and the migration ---------------------------------------------


class Runner:
    def __init__(self, answer: str = TERMS) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        return self.answer


def serve(tmp_path: Path, smart: SmartFilters | None) -> Iterator[AtelierServer]:
    out = write_v6(tmp_path / "site").parent
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(out, store, port=0, smart=smart)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


@pytest.fixture
def runner() -> Runner:
    return Runner()


@pytest.fixture
def served(tmp_path: Path, runner: Runner) -> Iterator[AtelierServer]:
    yield from serve(tmp_path, SmartFilters(tmp_path / "local" / "smart.json", runner))


@pytest.fixture
def served_fallback(tmp_path: Path) -> Iterator[AtelierServer]:
    yield from serve(tmp_path, SmartFilters(tmp_path / "local" / "smart.json", None))


@pytest.fixture
def served_plain(tmp_path: Path) -> Iterator[AtelierServer]:
    yield from serve(tmp_path, None)


def _only_loopback(route: Any) -> None:
    if route.request.url.startswith(("http://127.0.0.1:", "http://localhost:")):
        route.continue_()
    else:  # pragma: no cover - the page makes no outside requests
        route.abort()


@pytest.fixture
def open_served(browser: Any) -> Iterator[Callable[[AtelierServer], Any]]:
    contexts: list[tuple[Any, list[str]]] = []

    def go(srv: AtelierServer) -> Any:
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.route("**/*", _only_loopback)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/")
        ready(page)
        contexts.append((context, errors))
        return page

    yield go
    for context, errors in contexts:
        assert errors == []
        context.close()


def saved(srv: AtelierServer) -> dict[str, Any]:
    if not srv.store.path.exists():
        return {}
    out: dict[str, Any] = json.loads(srv.store.path.read_text())
    return out


def wait_for(page: Any, predicate: Callable[[], Any], timeout: float = 8.0) -> None:
    """Poll ``predicate`` while the page runs (the loopback route is answered from this
    thread, so a plain sleep would stall the page's requests)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        page.wait_for_timeout(50)
    raise AssertionError("condition not met in time")


def saved_lens(srv: AtelierServer, lens_id: str) -> dict[str, Any] | None:
    for lens in saved(srv).get("lenses") or []:
        if lens["id"] == lens_id:
            out: dict[str, Any] = lens
            return out
    return None


def test_served_a_new_filter_shows_claudes_terms(
    open_served: Callable[[AtelierServer], Any], served: AtelierServer, runner: Runner
) -> None:
    page = open_served(served)
    to_lenses(page)
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-interest", "Interpretability")
    press(page, "Enter")
    page.locator("#lens-terms .term").nth(1).wait_for()
    assert chips(page) == [
        "interpretability",
        "machine learning",
        "neural networks",
        "large simulations",
    ]
    assert "suggested by Claude" in page.inner_text("#lens-source")
    page.click('#lens-terms .term[data-term="neural networks"] button')
    page.keyboard.press("ControlOrMeta+Enter")
    wait_for(
        page,
        lambda: (saved(served).get("lenses") or [{}])[-1].get("interest") == "Interpretability",
    )
    lens = saved(served)["lenses"][-1]
    assert lens["name"] == "Interpretability"
    assert lens["topics"] == ["interpretability", "machine learning", "large simulations"]
    assert len(runner.prompts) == 1


def test_served_a_saved_topic_filter_is_migrated_on_first_use(
    open_served: Callable[[AtelierServer], Any], served: AtelierServer, runner: Runner
) -> None:
    served.store.write(
        {
            "version": 2,
            "items": {},
            "manual": [],
            "lenses": [
                {"id": "ai", "name": "Interp", "topics": ["interpretability"]},
                {
                    "id": "two",
                    "name": "Two",
                    "topics": ["robotics", "Human-Centered AI", "神经科学", "c++", "c#"],
                },
            ],
        }
    )
    page = open_served(served)
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="ai"]')
    wait_for(page, lambda: (saved_lens(served, "ai") or {}).get("interest") == "interpretability")
    lens = saved_lens(served, "ai")
    assert lens is not None
    assert lens["topics"] == [
        "interpretability",
        "machine learning",
        "neural networks",
        "large simulations",
    ]
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="two"]')
    wait_for(page, lambda: (saved_lens(served, "two") or {}).get("interest") == "Two")
    two = saved_lens(served, "two")
    assert two is not None
    # the old topics come first, exactly as they were: nothing the user chose is lost
    # (even topics with no a-z letters, and two that normalise alike: security audit M1)
    assert two["topics"][:5] == ["robotics", "human-centered ai", "神经科学", "c++", "c#"]
    assert "machine learning" in two["topics"]
    # an expanded term that is an old topic in another spelling is not added twice
    assert "human centered ai" not in two["topics"]
    assert page.evaluate(f"localStorage.getItem('{RETRY_KEY}')") in (None, "[]", "{}")
    # selecting it again asks nothing more
    calls = len(runner.prompts)
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="ai"]')
    page.wait_for_timeout(300)
    assert len(runner.prompts) == calls


def test_served_a_fallback_migration_is_saved_and_marked_for_later(
    open_served: Callable[[AtelierServer], Any], served_fallback: AtelierServer
) -> None:
    page = open_served(served_fallback)
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="life"]')
    wait_for(
        page, lambda: (saved_lens(served_fallback, "life") or {}).get("interest") == "Life sciences"
    )
    neuro = saved_lens(served_fallback, "life")
    assert neuro is not None
    assert neuro["topics"][0] == "neuroscience"
    retry = json.loads(page.evaluate(f"localStorage.getItem('{RETRY_KEY}')"))
    assert retry["life"][0] == "neuroscience"
    # the other defaults are kept as they were
    assert [x["id"] for x in saved(served_fallback)["lenses"]] == [
        "quantum",
        "ml",
        "life",
        "humanities",
    ]


def test_served_without_smart_filters_nothing_is_migrated(
    open_served: Callable[[AtelierServer], Any], served_plain: AtelierServer
) -> None:
    page = open_served(served_plain)
    to_lenses(page)
    page.click('#lens-strip .chip[data-lens="life"]')
    page.wait_for_timeout(500)
    assert saved_lens(served_plain, "life") is None
    page.click('#lens-strip .chip[data-lens=""]')  # back to "all": the strip has room for + new
    page.click('#lens-strip [data-act="new-lens"]')
    page.fill("#lens-interest", "robots")
    press(page, "Enter")
    assert chips(page) == ["robots"]
    assert "No AI" in page.inner_text("#lens-source")


def test_editing_keeps_every_saved_term_and_a_long_interest(opener: Opener) -> None:
    """Saving never drops a term the filter had, even one that normalises to nothing or to
    the same words as another; a saved interest of up to 60 characters stays whole."""
    long = "computational models of language acquisition in children"
    state = v6_state()
    state["lenses"] = [
        {"id": "x", "name": "X", "interest": long, "topics": [long, "神经科学", "c++", "c#"]}
    ]
    page = opener("?lens=x", state=state).page
    to_lenses(page)
    page.click('#lens-strip [data-act="edit-lens"]')
    assert page.input_value("#lens-interest") == long
    page.fill("#lens-name", "Y")
    press(page, "Enter")
    lens = lens_named(page, "Y")
    assert lens["interest"] == long
    assert lens["topics"] == [long, "神经科学", "c++", "c#"]
