"""The opt-in browser step inside the full run, with a fake browser (no real Chrome)."""

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from pipeline_world import (
    CS_PAGE,
    FELLOWSHIPS_PAGE,
    SOURCES_TOML,
    FakeRunner,
    _item,
    items_by_title,
    make_env,
    setup_root,
    site_data,
)

from atelier.collectors.browser import (
    BrowserPages,
    BrowserResult,
    BrowserStep,
    NeedsHuman,
    PageFetcher,
    save_queue,
)
from atelier.collectors.public import Source
from atelier.pipeline import FULL_STEPS, Paths, run_full

BROWSER_SOURCES = """
[[source]]
name = "Rendered fellowships"
url = "https://rf.example.edu/"
kind = "funding"
automation = "manual"
fetch = "browser"
selector_hint = "h3"
fields = ["quantum"]

[[source]]
name = "Lab job board"
url = "https://jobs.example.edu/"
kind = "position"
automation = "manual"
fetch = "browser"
pages = ["https://jobs.example.edu/2"]

[[source]]
name = "Rendered directory"
url = "https://rd.example.edu/people/"
kind = "lab"
automation = "manual"
fetch = "browser"
selector_hint = "div.card :: .name :: a"

[[source]]
name = "AI directory"
url = "https://aid.example.edu/people/"
kind = "lab"
automation = "manual"
fetch = "browser"
fields = ["neuroscience"]

[[source]]
name = "Bot wall"
url = "https://wall.example.edu/"
kind = "funding"
automation = "manual"
fetch = "browser"

[[source]]
name = "Jobs"
url = "https://hs2.example.edu/"
kind = "position"
gated = true
automation = "manual"
fetch = "browser"
login = "handshake"
"""

RENDERED_DIR = (
    '<html><body><div class="card"><a href="https://rd.example.edu/people/dee">'
    '<span class="name">Dee Render</span></a></div></body></html>'
)


class BrowserRunner(FakeRunner):
    """The world's fake AI, plus answers for the browser pages."""

    def __init__(self, people: bool = True) -> None:
        super().__init__()
        self.people = people

    def __call__(self, prompt: str, **_options: object) -> str:
        if "aid.example.edu" in prompt:
            self.prompts.append(prompt)
            found = [
                _item(
                    type="lab",
                    title="Eve Neuron",
                    contact_url="https://neuro.uchicago.edu/eve",
                    fields=["computational neuroscience"],
                )
            ]
            return json.dumps(found if self.people else [])
        if "jobs.example.edu" in prompt:
            self.prompts.append(prompt)
            assert "First board page" in prompt and "Second board page" in prompt
            return json.dumps([_item(title="Quantum lab job", fields=["quantum"])])
        return super().__call__(prompt)


def results() -> list[BrowserResult]:
    return [
        BrowserResult(
            "Rendered fellowships",
            "ok",
            "read in Chrome (1 page)",
            {
                "https://rf.example.edu/": FELLOWSHIPS_PAGE.replace(
                    "Quantum Fellowship", "Rendered Fellowship"
                )
            },
        ),
        BrowserResult(
            "Lab job board",
            "ok",
            "read in Chrome (2 pages)",
            {
                "https://jobs.example.edu/": "<html><body><p>First board page</p></body></html>",
                "https://jobs.example.edu/2": "<html><body><p>Second board page</p></body></html>",
            },
        ),
        BrowserResult(
            "Rendered directory",
            "ok",
            "read in Chrome (1 page)",
            {"https://rd.example.edu/people/": RENDERED_DIR},
        ),
        BrowserResult(
            "AI directory",
            "ok",
            "read in Chrome (1 page)",
            {"https://aid.example.edu/people/": CS_PAGE},
        ),
        BrowserResult(
            "Bot wall", "failed", "bot check did not clear within 45 s; needs a manual visit"
        ),
        BrowserResult(
            "Jobs", "needs_human", "needs login — run `atelier browser-login handshake` once"
        ),
    ]


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    paths.sources.write_text(SOURCES_TOML + BROWSER_SOURCES, encoding="utf-8")
    return paths


def fake_step(
    calls: list[list[str]],
) -> BrowserStep:
    def step(
        sources: list[Source], fetcher: PageFetcher, *, last_live: Mapping[str, date] | None = None
    ) -> BrowserPages:
        calls.append([s.name for s in sources if s.fetch == "browser"])
        assert fetcher.allowed("probe", "https://fund.example.edu/fellowships/")
        return BrowserPages(results())

    return step


def coverage(paths: Paths) -> dict[str, tuple[str, int, str]]:
    return {r["unit"]: (r["status"], r["people"], r["note"]) for r in site_data(paths)["coverage"]}


def test_browser_pages_flow_into_parsers_ai_and_coverage(paths: Paths) -> None:
    calls: list[list[str]] = []
    log: list[str] = []
    env = make_env(runner=BrowserRunner(), log=log)
    env.browser = fake_step(calls)
    run_full(paths, env)

    assert log[0] == FULL_STEPS[0] == "collect: browser pages" and log == list(FULL_STEPS)
    assert calls == [
        [
            "Rendered fellowships",
            "Lab job board",
            "Rendered directory",
            "AI directory",
            "Bot wall",
            "Jobs",
        ]
    ]
    items = items_by_title(paths)
    assert items["Rendered Fellowship"]["sources"] == ["Rendered fellowships"]
    assert items["Quantum lab job"]["sources"] == ["Lab job board"]
    assert items["Dee Render"]["in_directory"] is True
    assert items["Eve Neuron"]["contact_url"] == "https://neuro.uchicago.edu/eve"

    rows = coverage(paths)
    assert rows["Rendered directory"] == ("ok", 1, "")
    assert rows["AI directory"][:2] == ("ok", 1)
    assert rows["Bot wall"] == (
        "failed",
        0,
        "bot check did not clear within 45 s; needs a manual visit",
    )
    assert rows["Jobs"] == (
        "skipped",
        0,
        "needs login — run `atelier browser-login handshake` once",
    )
    assert rows["Rendered fellowships"] == ("ok", 0, "read in Chrome (1 page)")
    assert rows["Lab job board"][2].endswith("items extracted by the AI step")

    data = site_data(paths)
    assert "Bot wall" in data["failed"] and "Jobs" not in data["failed"]
    by_hand = {c["name"] for c in data["needs_check"]}
    assert {"Bot wall", "Jobs"} <= by_hand
    assert not {"Rendered fellowships", "Lab job board"} & by_hand


def test_directory_where_the_ai_finds_nobody_is_empty(paths: Paths) -> None:
    env = make_env(runner=BrowserRunner(people=False))
    env.browser = fake_step([])
    run_full(paths, env)
    assert coverage(paths)["AI directory"][:2] == ("empty", 0)


def test_browser_step_crash_is_isolated(paths: Paths) -> None:
    def broken(sources: list[Source], fetcher: PageFetcher, **_: object) -> BrowserPages:
        raise RuntimeError("Chrome exploded")

    env = make_env(runner=BrowserRunner())
    env.browser = broken
    run_full(paths, env)
    data = site_data(paths)
    assert "Browser" in data["failed"]
    assert "Browser failed: RuntimeError: Chrome exploded" in data["warnings"]
    assert coverage(paths)["Bot wall"][0] == "skipped"  # as if the browser were off
    assert "Rendered Fellowship" not in items_by_title(paths)


def test_browser_step_not_called_without_browser_sources(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")  # the world's registry has no browser source
    calls: list[list[str]] = []
    env = make_env()
    env.browser = fake_step(calls)
    run_full(paths, env)
    assert calls == []


def test_queued_pages_are_feed_health_not_errors(paths: Paths) -> None:
    save_queue(
        paths.needs_human,
        [
            NeedsHuman("https://wall.example.edu/", "wall.example.edu", "bot check", "2026-12-17"),
            NeedsHuman("https://hs2.example.edu/", "hs2.example.edu", "needs login", "2026-12-17"),
        ],
    )
    env = make_env(runner=BrowserRunner())
    env.browser = fake_step([])
    run_full(paths, env)
    data = site_data(paths)
    line = "2 pages need a human click — run `atelier unblock`"
    assert data["health"] == [line]
    assert line not in data["warnings"] and "Jobs" not in data["failed"]


def test_ai_items_from_a_wayback_snapshot_are_dated_by_it_and_marked(paths: Paths) -> None:
    taken = date(2026, 11, 20)

    def step(
        sources: list[Source], fetcher: PageFetcher, *, last_live: Mapping[str, date] | None = None
    ) -> BrowserPages:
        found = [
            replace(r, snapshots={"https://jobs.example.edu/2": taken})
            if r.source == "Lab job board"
            else r
            for r in results()
        ]
        return BrowserPages(found)

    runner = BrowserRunner()
    env = make_env(runner=runner)
    env.browser = step
    run_full(paths, env)
    (prompt,) = [p for p in runner.prompts if "jobs.example.edu" in p]
    assert "Today is 2026-11-20." in prompt  # the AI reads the page as of the snapshot
    items = items_by_title(paths)
    assert items["Quantum lab job"]["source_snapshot"] == "2026-11-20"
    assert items["Rendered Fellowship"]["source_snapshot"] is None


def test_saved_pages_feed_the_run_without_the_browser_step(paths: Paths) -> None:
    from atelier.collectors.browser import StoredPage, save_pages

    env = make_env(runner=BrowserRunner())
    assert env.browser is None
    page = FELLOWSHIPS_PAGE.replace("Quantum Fellowship", "Saved Fellowship")
    save_pages(
        paths.browser_pages,
        {
            "https://rf.example.edu/?page=1": StoredPage(
                env.today, page, "saved", "Rendered fellowships"
            )
        },
    )
    run_full(paths, env)
    items = items_by_title(paths)
    assert items["Saved Fellowship"]["sources"] == ["Rendered fellowships"]
    # A saved copy is a copy: dated, unconfirmed, and labelled as the user's own.
    assert items["Saved Fellowship"]["source_snapshot"] == env.today.isoformat()
    assert items["Saved Fellowship"]["saved_copy"] is True
    assert items["Saved Fellowship"]["deadline_kind"] != "real"
    assert coverage(paths)["Rendered fellowships"] == (
        "ok",
        0,
        f"from your saved copy, {env.today}",
    )
    assert coverage(paths)["Bot wall"][0] == "skipped"  # not saved: as if the browser were off


def test_signed_in_pages_never_reach_the_ai_step(paths: Paths) -> None:
    runner = BrowserRunner()
    env = make_env(runner=runner)
    signed_in = BrowserResult(
        "Jobs", "ok", "read in Chrome (1 page)", {"https://hs2.example.edu/": "<p>My jobs</p>"}
    )
    env.browser = lambda _sources, _fetcher, **_kw: BrowserPages([signed_in])
    run_full(paths, env)
    assert not any("hs2.example.edu" in p or "My jobs" in p for p in runner.prompts)
    data = site_data(paths)
    assert (
        "Jobs: no postings were parsed from its pages; signed-in pages are never sent to the AI "
        "step, so check it by hand"
    ) in data["warnings"]
    assert "Jobs" in {c["name"] for c in data["needs_check"]}


def test_last_live_days_ignore_copies_and_take_the_latest() -> None:
    from atelier.models import OppType, make_opportunity
    from atelier.pipeline import _live_days

    def item(title: str, day: date, **kw: object) -> object:
        base = make_opportunity(
            type=OppType.EVENT, title=title, today=day, sources=("Fund", "Other")
        )
        return replace(base, **kw)  # type: ignore[arg-type]

    older = item("a", date(2026, 12, 1))
    newer = item("b", date(2026, 12, 8))
    copy = item("c", date(2026, 12, 15), source_snapshot=date(2026, 11, 1))
    saved = item("d", date(2026, 12, 16), saved_copy=True)
    assert _live_days([older, newer, copy, saved]) == {  # type: ignore[list-item]
        "Fund": date(2026, 12, 8),
        "Other": date(2026, 12, 8),
    }
