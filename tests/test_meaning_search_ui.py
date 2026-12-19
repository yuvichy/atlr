"""Search by meaning on the site (DESIGN.md v13): Cmd+Enter in the search box, the term chips,
the ranking, the why-it-matched detail, and the quiet fallbacks.

Headless Chromium, sandbox on. The expansion endpoint is the real one, on an ephemeral
loopback port, with a stub runner (never the live server on 8765); every non-loopback request
is aborted.
"""

import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, detail, launch, open_url, press, ready, write_v6

from atelier.meaning_search import MeaningSearch
from atelier.server import AtelierServer, TrackingStore, make_server
from atelier.smart_filters import SmartFilters

pytestmark = pytest.mark.browser

ANSWER = json.dumps(
    {
        "terms": [
            {"term": "quantum error correction", "weight": 0.9},
            {"term": "superconducting qubits", "weight": 0.7},
            {"term": "galaxy formation", "weight": 0.2},
        ]
    }
)
QUERY = "making qubits reliable"  # none of these words is in any profile


class Runner:
    def __init__(self, answer: str = ANSWER) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        return self.answer


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def serve(tmp_path: Path, runner: Runner | None) -> Iterator[AtelierServer]:
    out = write_v6(tmp_path / "site").parent
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    smart = SmartFilters(tmp_path / "local" / "smart.json", runner)
    meaning = MeaningSearch(smart, tmp_path / "local" / "search_expansions.json")
    srv = make_server(out, store, port=0, smart=smart, meaning=meaning)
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
    yield from serve(tmp_path, runner)


@pytest.fixture
def served_off(tmp_path: Path) -> Iterator[AtelierServer]:
    yield from serve(tmp_path, None)


def _only_loopback(route: Any) -> None:
    if route.request.url.startswith(("http://127.0.0.1:", "http://localhost:")):
        route.continue_()
    else:  # pragma: no cover - the page makes no outside requests
        route.abort()


@pytest.fixture
def open_served(browser: Any) -> Iterator[Callable[..., Any]]:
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


def search_by_meaning(page: Any, query: str = QUERY) -> None:
    page.fill("#search", query)
    page.press("#search", "ControlOrMeta+Enter")


def rows(page: Any) -> list[str]:
    out: list[str] = page.locator("#panel-people tr.prow td.name").all_inner_texts()
    return out


def terms(page: Any) -> list[str]:
    out: list[str] = page.locator("#lens-strip .chip.term span:first-child").all_inner_texts()
    return out


def test_keywords_find_nothing_but_meaning_finds_the_qubit_people(
    served: AtelierServer, runner: Runner, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    page.fill("#search", QUERY)
    # instant keyword search is untouched: no person has every word, so the table says so
    assert "Nothing matches" in page.locator("#panel-people tr.empty").inner_text()
    assert page.locator("#search-meaning-hint").is_visible()
    page.press("#search", "ControlOrMeta+Enter")
    page.wait_for_selector("#lens-strip .chip.term")
    assert terms(page) == [
        "making qubits reliable",
        "quantum error correction",
        "superconducting qubits",
        "galaxy formation",
    ]
    found = rows(page)
    assert "Person03 SurnameD03" in found  # tags: superconducting qubits, quantum error correction
    assert "Person00 SurnameA00" not in found  # quantum sensing: no related term
    assert "by meaning" in page.locator("#lens-strip .strip-count").inner_text()
    # (the relevance cell no longer prints the matched words, only the 1-5 rating; the detail
    # panel's "why" is covered by the next test)
    assert len(runner.prompts) == 1 and QUERY in runner.prompts[0]
    # best match first: the strongly related qubit people (tags: superconducting qubits,
    # quantum error correction) lead, the weak galaxy-term people come after
    lead = rows(page)[:5]
    assert all(
        n.startswith(("Person03", "Person09", "Person15", "Person21", "Person27")) for n in lead
    )


def test_the_detail_says_why_and_marks_the_words(
    served: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    page.locator("#panel-people tr.prow td.name").first.click()
    page.wait_for_selector("#detail mark.meaning-mark")
    text = detail(page)
    assert "Matched by meaning" in text and "quantum error correction" in text
    assert page.locator("#detail mark.meaning-mark").count() >= 1


def test_removing_a_chip_narrows_the_list_and_restoring_widens_it(
    served: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    before = len(rows(page))
    page.click("#lens-strip .chip.term[data-term='quantum error correction']")
    page.click("#lens-strip .chip.term[data-term='superconducting qubits']")
    assert len(rows(page)) < before
    assert page.locator("#lens-strip .chip.term.off").count() == 2
    page.click("#lens-strip .chip.term[data-term='quantum error correction']")
    assert len(rows(page)) > 0


def test_typing_or_escape_leaves_the_mode(
    served: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    page.press("#search", "x")
    assert page.locator("#lens-strip .meaning-label").count() == 0
    search_by_meaning(page, QUERY)
    page.wait_for_selector("#lens-strip .chip.term")
    page.press("#search", "Escape")  # back to the table
    page.keyboard.press("Escape")
    assert page.locator("#lens-strip .meaning-label").count() == 0
    page.fill("#search", "Person03")
    assert len(rows(page)) == 1


def test_the_clear_button_and_repeat_queries_are_instant(
    served: AtelierServer, runner: Runner, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    page.click("#lens-strip [data-act='clear-meaning']")
    assert page.locator("#lens-strip .meaning-label").count() == 0
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    assert len(runner.prompts) == 1  # the page remembered it


def test_without_claude_the_keyword_search_stays_with_a_quiet_note(
    served_off: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served_off)
    search_by_meaning(page, "Person03")
    page.locator("#lens-strip", has_text="keyword search stays").wait_for()
    note = page.locator("#lens-strip").inner_text()
    assert "keyword search stays" in note and "off" in note
    assert page.locator("#lens-strip .chip.term").count() == 0
    assert len(rows(page)) == 1


def test_a_bad_answer_is_a_quiet_note(tmp_path: Path, open_served: Callable[..., Any]) -> None:
    for srv in serve(tmp_path, Runner("not json")):
        page = open_served(srv)
        search_by_meaning(page)
        page.locator("#lens-strip", has_text="keyword search stays").wait_for()
        assert "usable term list" in page.locator("#lens-strip").inner_text()


def test_from_a_file_there_is_no_server_and_no_hint(browser: Any, tmp_path: Path) -> None:
    site = write_v6(tmp_path / "site").parent
    loaded: Loaded = open_url(browser, (site / "index.html").as_uri())
    ready(loaded.page)
    page = loaded.page
    page.fill("#search", "Person03")
    assert page.locator("#search-meaning-hint").is_hidden()
    page.press("#search", "ControlOrMeta+Enter")
    page.locator("#lens-strip", has_text="keyword search stays").wait_for()
    assert "needs the local server" in page.locator("#lens-strip").inner_text()
    assert loaded.errors == []
    loaded.context.close()


def test_everyone_the_keywords_find_is_kept_and_marked_as_your_words(
    tmp_path: Path, open_served: Callable[..., Any]
) -> None:
    only = json.dumps({"terms": [{"term": "quantum sensing", "weight": 0.5}]})
    for srv in serve(tmp_path, Runner(only)):
        page = open_served(srv)
        page.fill("#search", "galaxy formation")
        keyword_rows = rows(page)
        assert keyword_rows
        page.press("#search", "ControlOrMeta+Enter")
        page.wait_for_selector("#lens-strip .chip.term")
        assert set(keyword_rows) <= set(rows(page))
        press(page, "ArrowDown")
        press(page, "Enter")
        page.locator("#detail", has_text="your words").wait_for()


def test_a_different_phrasing_still_lands_as_a_loose_match(
    tmp_path: Path, open_served: Callable[..., Any]
) -> None:
    loose = json.dumps({"terms": [{"term": "qubits error", "weight": 1}]})
    for srv in serve(tmp_path, Runner(loose)):
        page = open_served(srv)
        search_by_meaning(page, "fixing noisy hardware")
        page.wait_for_selector("#lens-strip .chip.term")
        assert "Person03 SurnameD03" in rows(page)
        press(page, "ArrowDown")
        press(page, "Enter")
        page.locator("#detail", has_text="its words, not the phrase").wait_for()


def test_a_term_found_in_many_people_counts_for_less(
    served: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    out = page.evaluate(
        """() => {
          const S = window.AtelierSmart;
          const blobs = [];
          for (let i = 0; i < 40; i++) blobs.push({ tag: "machine learning" + (i === 0 ? " | sparse autoencoders" : "") });
          const w = S.weighDocs(S.compileWeighted([
            { term: "machine learning", weight: 1 }, { term: "sparse autoencoders", weight: 1 },
            { term: "nothing here", weight: 1 }, { term: "machine learning", weight: 0.2 },
          ]), blobs);
          return w.map((c) => [c.term, c.factor, c.weight]);
        }"""
    )
    by = {t: (f, wt) for t, f, wt in out}
    assert len(out) == 3  # a repeated term keeps its first weight
    assert by["machine learning"][0] == 0.15 and by["machine learning"][1] == 1
    assert by["sparse autoencoders"][0] > 0.9 and by["nothing here"][0] == 1


def test_the_other_pages_use_the_same_search_without_errors(
    served: AtelierServer, open_served: Callable[..., Any]
) -> None:
    page = open_served(served)
    search_by_meaning(page)
    page.wait_for_selector("#lens-strip .chip.term")
    for key in ("2", "3", "5", "1"):
        page.locator("body").press(key)
    assert page.locator("#lens-strip .chip.term").count() >= 3
