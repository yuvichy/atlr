"""The light refresh reads the sources that no run has read yet (``pipeline.never_read``), so a new
one does not wait up to two weeks for the next full run. Every name is invented; no network."""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import (
    EVENT_QUOTE,
    SOURCES_TOML,
    TODAY,
    FakeRunner,
    Web,
    items_by_title,
    make_env,
    make_web,
    setup_root,
    site_data,
)

from atelier import pipeline
from atelier.collectors.browser import (
    BrowserPages,
    BrowserResult,
    NeedsHuman,
    StoredPage,
    load_queue,
    save_pages,
    save_queue,
)
from atelier.collectors.faculty import join_people
from atelier.models import Opportunity, OppType, make_opportunity
from atelier.pipeline import (
    NEW_SOURCES_A_DAY,
    LastRun,
    Paths,
    load_last_run,
    run_full,
    run_light,
    save_last_run,
)
from atelier.state import load_state, save_dismissed

LATER = TODAY + timedelta(days=1)
STATS = """
[[source]]
name = "Statistics"
url = "https://stat.example.edu/people/"
kind = "lab"
fields = ["computer science", "statistics"]
selector_hint = "div.card :: .name :: a"
"""
STATS_URL = "https://stat.example.edu/people/"
NOTICES = """
[[source]]
name = "Notices"
url = "https://notices.example.edu/"
kind = "event"
"""
NOTICES_URL = "https://notices.example.edu/"
WALLED = """
[[source]]
name = "Walled directory"
url = "https://walled.example.edu/people/"
kind = "lab"
automation = "manual"
fetch = "browser"
selector_hint = "div.card :: .name :: a"
"""
WALLED_URL = "https://walled.example.edu/people/"


def cards(host: str, *names: str) -> str:
    rows = "".join(
        f'<div class="card"><a href="https://{host}/{n.split()[0].lower()}">'
        f'<span class="name">{n}</span></a></div>'
        for n in names
    )
    return f"<html><body>{rows}</body></html>"


def add(paths: Paths, *blocks: str) -> None:
    paths.sources.write_text("".join((SOURCES_TOML, *blocks)), encoding="utf-8")


def reads(web: Web, url: str) -> int:
    return web.requests.count(url)


def record(paths: Paths) -> LastRun:
    last = load_last_run(paths.last_run, today=LATER, warnings=[])
    assert last is not None
    return last


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    run_full(paths, make_env())
    return paths


@pytest.fixture
def web() -> Web:
    web = make_web()
    web.pages[STATS_URL] = (200, cards("stat.example.edu", "Nora Invented", "Azra Example"))
    web.pages[NOTICES_URL] = (200, f"<p>{EVENT_QUOTE}</p>")
    return web


def test_a_new_directory_is_read_by_the_next_light_refresh_and_once(paths: Paths, web: Web) -> None:
    add(paths, STATS)
    before = items_by_title(paths)["Azra Example"]
    run_light(paths, make_env(web=web, today=LATER))
    assert reads(web, STATS_URL) == 1
    assert "https://stat.example.edu/robots.txt" in web.requests  # as polite as a full run
    assert reads(web, "https://cs.example.edu/people/") == 0  # read before: the full run's
    items = items_by_title(paths)
    assert items["Nora Invented"]["new"] is True
    assert items["Nora Invented"]["departments"] == ["Statistics"]
    ada = items["Azra Example"]  # listed on both: still one row, with all that was known of her
    assert ada["departments"] == ["CS", "Statistics"]
    assert (ada["id"], ada["profile"]) == (before["id"], before["profile"])
    rows = {r["unit"]: r for r in site_data(paths)["coverage"]}
    assert (rows["Statistics"]["status"], rows["Statistics"]["people"]) == ("ok", 2)
    assert "Statistics" in record(paths).read and record(paths).tried["Statistics"] == LATER

    run_light(paths, make_env(web=web, today=LATER + timedelta(days=1)))
    assert reads(web, STATS_URL) == 1
    assert "Statistics" in {r["unit"] for r in site_data(paths)["coverage"]}


def test_a_page_that_needs_the_ai_is_read_once_also_when_it_holds_nothing(
    paths: Paths, web: Web
) -> None:
    add(paths, NOTICES)
    run_light(paths, make_env(web=web, today=LATER, no_ai=True))
    assert reads(web, NOTICES_URL) == 0  # nobody could read it: it stays new
    runner = FakeRunner()
    run_light(paths, make_env(web=web, today=LATER, runner=runner))
    assert runner.kinds() == ["extract"] and reads(web, NOTICES_URL) == 1
    # the page of the full run names the same talk: two rows of one title, in the order of their ids
    talks = [i for i in site_data(paths)["items"] if i["title"] == "Quantum talk by Azra Example"]
    assert sorted(t["sources"] for t in talks) == [["Events"], ["Notices"]]

    add(paths, NOTICES.replace("Notices", "Empty page").replace("notices.", "empty."))
    web.pages["https://empty.example.edu/"] = (200, "<p>Nothing here.</p>")
    for n in (1, 2):
        env = make_env(web=web, today=LATER + timedelta(days=n))
        env.runner = lambda _prompt, **_options: "[]"
        run_light(paths, env)
    assert reads(web, "https://empty.example.edu/") == 1
    assert "Empty page" in record(paths).read


def test_at_most_fifteen_a_day_and_the_rest_the_next_day(paths: Paths, web: Web) -> None:
    many = NEW_SOURCES_A_DAY + 2
    blocks = [
        STATS.replace("Statistics", f"Unit {n}").replace("stat.", f"u{n}.") for n in range(many)
    ]
    for n in range(many):
        web.pages[f"https://u{n}.example.edu/people/"] = (
            200,
            cards(f"u{n}.example.edu", f"Person{chr(65 + n)} Invented{chr(65 + n)}"),
        )
    add(paths, *blocks)

    def units() -> int:
        return sum(r.startswith("https://u") and r.endswith("/people/") for r in web.requests)

    run_light(paths, make_env(web=web, today=LATER))
    assert units() == NEW_SOURCES_A_DAY
    run_light(paths, make_env(web=web, today=LATER + timedelta(days=1)))
    assert units() == many


def test_a_new_source_that_fails_is_tried_again_after_the_untried_ones(
    paths: Paths, web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "NEW_SOURCES_A_DAY", 1)
    # Physics answered HTTP 500 in the full run, so it was never read; Statistics is untried
    add(paths, STATS)
    run_light(paths, make_env(web=web, today=LATER))
    assert reads(web, STATS_URL) == 1 and reads(web, "https://phys.example.edu/people/") == 0
    assert "Physics" in site_data(paths)["failed"]
    run_light(paths, make_env(web=web, today=LATER + timedelta(days=1)))
    assert reads(web, "https://phys.example.edu/people/") == 1
    assert "Physics" in site_data(paths)["failed"]
    web.pages["https://phys.example.edu/people/"] = (200, cards("phys.example.edu", "Otto Made"))
    run_light(paths, make_env(web=web, today=LATER + timedelta(days=2)))
    assert "Otto Made" in items_by_title(paths)
    assert "Physics" not in site_data(paths)["failed"]


def test_nothing_new_is_nothing_asked(paths: Paths, web: Web) -> None:
    web.pages["https://phys.example.edu/people/"] = (200, cards("phys.example.edu", "Otto Made"))
    run_light(paths, make_env(web=web, today=LATER))  # the one the full run could not read
    web.requests.clear()
    run_light(paths, make_env(web=web, today=LATER))
    assert not any("/people/" in r for r in web.requests)


def test_a_crash_while_reading_directories_costs_the_refresh_nothing(
    paths: Paths, web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("down")

    add(paths, STATS)
    monkeypatch.setattr(pipeline, "collect_faculty", boom)
    run_light(paths, make_env(web=web, today=LATER))
    assert "Faculty directories" in site_data(paths)["failed"]
    assert "Statistics" not in record(paths).read
    assert "Azra Example" in items_by_title(paths)


def test_a_person_you_dismissed_does_not_come_back_as_new(paths: Paths, web: Web) -> None:
    add(paths, STATS)
    run_light(paths, make_env(web=web, today=LATER))
    nora = items_by_title(paths)["Nora Invented"]
    save_dismissed(paths.dismissed, {str(nora["id"])})
    items = [i for i in load_state(paths.state, today=LATER, warnings=[]) if i.id != nora["id"]]
    pipeline.save_state(paths.state, items)
    last = record(paths)
    save_last_run(
        paths.last_run,
        replace(
            last,
            read=[n for n in last.read if n != "Statistics"],
            coverage=[r for r in last.coverage if r.unit != "Statistics"],
        ),
    )
    for item in items:  # nobody is left who was read there
        assert "Statistics" not in item.sources or item.title == "Azra Example"
    pipeline.save_state(
        paths.state,
        [replace(i, sources=tuple(s for s in i.sources if s != "Statistics")) for i in items],
    )
    run_light(paths, make_env(web=web, today=LATER + timedelta(days=1)))
    assert items_by_title(paths)["Nora Invented"]["status"] == "dismissed"


# ---- pages only Chrome can open -------------------------------------------------------------


def test_chrome_tries_a_new_source_once_and_keeps_the_waiting_pages(paths: Paths, web: Web) -> None:
    calls: list[list[str]] = []

    def step(sources: Any, _fetcher: Any, **_kw: Any) -> BrowserPages:
        calls.append([s.name for s in sources if s.fetch == "browser"])
        save_queue(paths.needs_human, [NeedsHuman(WALLED_URL, "h", "bot check", "2026-12-18")])
        return BrowserPages([BrowserResult("Walled directory", "needs_human", "bot check")])

    other = WALLED.replace("Walled directory", "Older wall").replace("walled.", "older.")
    older = NeedsHuman(
        "https://older.example.edu/people/",
        "older.example.edu",
        "bot check",
        "2026-12-01",
        source="Older wall",
    )
    save_queue(paths.needs_human, [older])
    add(paths, other)
    save_last_run(paths.last_run, replace(record(paths), tried={"Older wall": TODAY}))
    add(paths, other, WALLED)
    for n in (0, 1):
        env = make_env(web=web, today=LATER + timedelta(days=n))
        env.browser = step
        run_light(paths, env)
    assert calls == [["Walled directory"]]  # a bot check does not go away by itself
    allowed = pipeline.registry_urls(paths.sources, contacts=paths.contacts)
    assert older in load_queue(paths.needs_human, allowed)


def test_a_copy_you_saved_is_read_the_next_day(paths: Paths, web: Web) -> None:
    add(paths, WALLED)
    run_light(paths, make_env(web=web, today=LATER))
    assert "Vera Fictional" not in items_by_title(paths)
    page = StoredPage(
        LATER, cards("walled.example.edu", "Vera Fictional"), "saved", "Walled directory"
    )
    save_pages(paths.browser_pages, {f"{WALLED_URL}?page=1": page})
    run_light(paths, make_env(web=web, today=LATER))
    assert "Vera Fictional" in items_by_title(paths)
    assert not any("walled.example.edu" in r for r in web.requests)


# ---- who is already there ---------------------------------------------------------------------


def person(name: str, host: str, *fields: str, listed: bool = True) -> Opportunity:
    url = f"https://{host}/{name.split()[0].lower()}"
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=(url,),
        fields=fields,
        contact_name=name,
        contact_url=url if listed else None,
        sources=(host,),
        origin="directory" if listed else "openalex",
    )
    return replace(item, in_directory=listed, departments=(host,) if listed else ())


def test_join_people_by_link_name_and_evidence() -> None:
    physics = person("Ivo Made", "phys.example.edu", "physics")
    same = replace(person("Ivo M. Made", "x.example.edu"), contact_url=physics.contact_url)
    (out,), new = join_people([physics], [same])
    assert new == [] and out.departments == ("phys.example.edu", "x.example.edu")
    assert (out.id, out.title) == (physics.id, "Ivo Made")

    # one name, two units with nothing in common: two people
    chemist = person("Ivo Made", "chem.example.edu", "chemistry")
    assert join_people([physics], [chemist]) == ([physics], [chemist])
    # the same host is evidence, and so is a shared field
    host = replace(chemist, contact_url="https://www.phys.example.edu/staff/ivo")
    assert join_people([physics], [host])[1] == []
    assert join_people([physics], [person("Ivo Made", "q.example.edu", "physics")])[1] == []

    # known from publications only: the directory gives the page and the department
    author = person("Ivo Made", "openalex.example.org", "optics", listed=False)
    (out,), new = join_people([author], [chemist])
    assert new == [] and out.in_directory and out.origin == "directory"
    assert out.contact_url == chemist.contact_url and out.id == author.id
    # two people of that name on either side: nobody is guessed
    assert len(join_people([author], [chemist, physics])[1]) == 2
    assert len(join_people([author, physics], [person("Ivo Made", "z.example.edu")])[1]) == 1
    # what is not a person is never matched
    grant = make_opportunity(type=OppType.FUNDING, title="Ivo Made", today=TODAY)
    assert join_people([grant], [chemist])[1] == [chemist]


def test_the_record_keeps_what_was_read_and_tried(tmp_path: Path) -> None:
    path = tmp_path / "last_run.json"
    save_last_run(path, LastRun(read=["CS"], tried={"CS": TODAY}))
    last = load_last_run(path, today=TODAY, warnings=[])
    assert last is not None and (last.read, last.tried) == (["CS"], {"CS": TODAY})
    raw = json.loads(path.read_text())
    del raw["read"], raw["tried"]  # a record of an earlier version
    path.write_text(json.dumps(raw))
    last = load_last_run(path, today=date(2026, 12, 18), warnings=[])
    assert last is not None and (last.read, last.tried) == ([], {})
    path.write_text(json.dumps(raw | {"tried": ["CS"]}))
    warnings: list[str] = []
    assert load_last_run(path, today=TODAY, warnings=warnings) is None and warnings
