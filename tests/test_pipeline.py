"""The run pipeline with fakes: fake web (MockTransport), fake runner, temporary paths, fixed
today. No network, no real ``claude``."""

import json
import shutil
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from pipeline_world import (
    AUTHORS,
    AZRA_OPENALEX,
    AZRA_URL,
    FELLOWSHIPS_PAGE,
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
from atelier.collectors.discovery import RunnerError
from atelier.collectors.inbox import read_inbox
from atelier.collectors.profiles import load_profiles, save_profiles
from atelier.collectors.public import load_sources
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    Opportunity,
    OppType,
    Status,
    make_id,
    make_opportunity,
)
from atelier.pipeline import (
    AI_SOURCE,
    FULL_STEPS,
    CachingTransport,
    GuardedRunner,
    LastRun,
    LockBusy,
    Paths,
    blocked_hosts,
    is_due,
    load_last_run,
    regenerate_site,
    run_full,
    run_light,
    run_lock,
    run_one_liners,
    run_profiles,
    save_last_run,
)
from atelier.state import load_dismissed, load_state, save_dismissed, save_state


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


# ---- the full run ---------------------------------------------------------------------------


def test_full_run_steps_in_order_and_writes_everything(paths: Paths) -> None:
    log: list[str] = []
    runner = FakeRunner()
    index = run_full(paths, make_env(runner=runner, log=log))

    assert log == list(FULL_STEPS)
    assert log[log.index("profiles") + 1] == "enrich: one-liners"
    assert index == paths.site / "index.html" and index.exists()
    assert json.loads(paths.program_dedupe.read_text())["version"] == 1
    assert runner.kinds()[:3] == ["inbox", "extract", "discover"]
    assert "profiles" in runner.kinds()

    items = items_by_title(paths)
    azra = items["Azra Example"]
    assert azra["in_directory"] is True
    assert AZRA_OPENALEX in azra["source_urls"]
    assert azra["profile"]["summary"] == "Builds fake quantum machines."
    assert azra["extras"]["h_index"] == 20
    assert azra["extras"]["grants_checked"] is True
    assert azra["extras"]["prestige"] is not None
    assert items["Carol Author"]["in_directory"] is False
    assert items["Quantum Fellowship"]["deadline_kind"] == "real"
    assert items["Undated Grant"]["deadline_kind"] == "none"
    assert items["Undated Grant"]["deadline"] is None
    talk = items["Quantum talk by Azra Example"]
    assert talk["deadline_kind"] == "real"
    assert talk["id"] in azra["extras"]["talks"]
    assert items["Summer Lab Assistant"]["sources"] == ["listserv: Physics Ugrad"]
    assert items["Machine learning RA"]["sources"] == ["ai-discovery"]
    assert all(i["new"] for i in items.values())

    data = site_data(paths)
    assert "Physics" in data["failed"]
    assert AI_SOURCE not in data["failed"]
    assert {"name": "Handshake", "url": "https://hs.example.edu/"} in data["needs_check"]
    assert {"name": "CCRF summer research", "url": "https://ccrf.uchicago.edu/summer"} in data[
        "needs_check"
    ]
    units = {c["unit"]: c["status"] for c in data["coverage"]}
    assert units["CS"] == "ok" and units["Physics"] == "failed"
    assert data["generated_at"] == "2026-12-17T18:00:00+00:00"

    assert len(load_state(paths.state, today=TODAY, warnings=[])) == len(items)
    assert json.loads(paths.profiles.read_text())["profiles"]
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full == TODAY and last.light is None
    assert last.failed == data["failed"]
    seen = json.loads((paths.inbox / ".seen.json").read_text())
    assert len(seen) == 1


def test_offline_full_run_does_not_count_as_the_last_full_run(paths: Paths) -> None:
    earlier = TODAY - timedelta(days=20)
    save_last_run(paths.last_run, LastRun(full=earlier))
    run_full(paths, make_env(web=Web()))  # every URL is 404: nothing can be read
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full == earlier
    assert is_due(last, TODAY)
    assert any("not recorded" in w for w in site_data(paths)["warnings"])


def test_offline_first_full_run_leaves_a_full_run_due(paths: Paths) -> None:
    run_full(paths, make_env(web=Web()))
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full is None
    assert is_due(last, TODAY)


def test_registry_without_directories_counts_a_read_program_page(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r", inbox_message=False)
    text = paths.sources.read_text(encoding="utf-8")
    paths.sources.write_text(text.split('[[source]]\nname = "CS"')[0], encoding="utf-8")
    run_full(paths, make_env())
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full == TODAY
    web = make_web()
    web.pages.pop("https://fund.example.edu/fellowships/")
    run_full(paths, make_env(web=web, today=TODAY + timedelta(days=20)))
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full == TODAY


def test_one_collector_crashing_does_not_stop_the_run(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(pipeline, "collect_public", boom)
    monkeypatch.setattr(pipeline, "collect_grants", boom)
    run_full(paths, make_env())
    data = site_data(paths)
    assert "Public pages" in data["failed"]
    assert "NSF/NIH grants" in data["failed"]
    assert any("parser exploded" in w for w in data["warnings"])
    titles = items_by_title(paths)
    assert "Azra Example" in titles and "Quantum Fellowship" not in titles
    # every non-directory source counts as unavailable, so Events/Fellowships are check-by-hand
    names = [c["name"] for c in data["needs_check"]]
    assert "Fellowships" in names and "Events" in names


def test_same_inputs_same_state_same_today_same_output(tmp_path: Path) -> None:
    first = setup_root(tmp_path / "a")
    run_full(first, make_env())
    shutil.copytree(tmp_path / "a", tmp_path / "b")
    second = Paths.under(tmp_path / "b")
    run_full(first, make_env())
    run_full(second, make_env())
    a, b = site_data(first), site_data(second)
    a.pop("generated_at")
    b.pop("generated_at")
    assert a == b
    # and a repeated run is no longer "new"
    assert not any(i["new"] for i in a["items"])


def test_claude_unavailable_is_a_failed_source_not_a_crash(paths: Paths) -> None:
    runner = FakeRunner(error="claude exited with status 1")
    run_full(paths, make_env(runner=runner))
    data = site_data(paths)
    assert data["failed"].count(AI_SOURCE) == 1
    assert any("AI step unavailable" in w for w in data["warnings"])
    # two failures in a row stop all further calls: inbox + first page extraction only
    assert runner.kinds() == ["inbox", "extract"]
    assert not (paths.inbox / ".seen.json").exists()
    assert "Azra Example" in items_by_title(paths)


def test_claude_missing_stops_after_the_first_call(paths: Paths) -> None:
    runner = FakeRunner(error="claude CLI not found (claude)")
    run_full(paths, make_env(runner=runner))
    assert len(runner.prompts) == 1
    assert AI_SOURCE in site_data(paths)["failed"]


def test_discovery_failure_alone_marks_ai_discovery_unavailable(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r", inbox_message=False)

    def fail_discover(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "discover":
            raise RunnerError("claude timed out after 300s")

    run_full(paths, make_env(runner=FakeRunner(on_call=fail_discover)))
    data = site_data(paths)
    assert AI_SOURCE in data["failed"]


def test_no_ai_runs_without_any_runner_call(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    data = site_data(paths)
    assert AI_SOURCE not in data["failed"]
    assert any("--no-ai" in w for w in data["warnings"])
    names = [c["name"] for c in data["needs_check"]]
    assert "Events" in names
    assert not (paths.inbox / ".seen.json").exists()
    assert "Machine learning RA" not in items_by_title(paths)


def test_no_ai_keeps_cached_profiles(paths: Paths) -> None:
    run_full(paths, make_env())
    run_full(paths, make_env(no_ai=True))
    azra = items_by_title(paths)["Azra Example"]
    assert azra["profile"]["summary"] == "Builds fake quantum machines."


def test_inbox_message_with_failed_extraction_is_retried(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r")

    def fail_inbox(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "inbox":
            raise RunnerError("claude timed out after 300s")

    run_full(paths, make_env(runner=FakeRunner(on_call=fail_inbox)))
    assert not (paths.inbox / ".seen.json").exists()
    runner = FakeRunner()
    run_full(paths, make_env(runner=runner))
    assert runner.kinds()[0] == "inbox"
    assert (paths.inbox / ".seen.json").exists()


def _write_messages(paths: Paths, count: int) -> list[str]:
    texts = []
    for n in range(count):
        text = f"Subject: Lab {n}\nList-Id: Physics Ugrad <ugrad.lists.example.edu>\n\nJob {n}."
        (paths.inbox / f"msg{n}.txt").write_text(text, encoding="utf-8")
        texts.append(text)
    return texts


def test_inbox_messages_stay_unseen_once_claude_is_unavailable(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r", inbox_message=False)
    _write_messages(paths, 4)
    runner = FakeRunner(error="claude exited with status 1")
    run_full(paths, make_env(runner=runner))
    assert runner.kinds() == ["inbox", "inbox"]  # the guard trips after two failures
    assert not (paths.inbox / ".seen.json").exists()
    # the next run (claude back) extracts every message
    retry = FakeRunner()
    run_full(paths, make_env(runner=retry))
    assert retry.kinds().count("inbox") == 4
    assert len(json.loads((paths.inbox / ".seen.json").read_text())) == 4


def test_inbox_only_messages_extracted_before_the_guard_trips_are_seen(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r", inbox_message=False)
    _write_messages(paths, 4)
    calls: list[str] = []

    def fail_after_first(prompt: str, **_options: object) -> None:
        calls.append(prompt)
        if len(calls) > 1:
            raise RunnerError("claude exited with status 1")

    run_full(paths, make_env(runner=FakeRunner(on_call=fail_after_first)))
    seen = json.loads((paths.inbox / ".seen.json").read_text())
    assert len(seen) == 1


def test_hintless_page_that_cannot_be_fetched_is_failed(paths: Paths) -> None:
    web = make_web()
    web.pages["https://events.example.edu/"] = (503, "busy")
    run_full(paths, make_env(web=web))
    data = site_data(paths)
    assert "Events" in data["failed"]


def test_hintless_extraction_failure_keeps_previous_items(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "r", inbox_message=False)
    run_full(paths, make_env())
    assert "Quantum talk by Azra Example" in items_by_title(paths)

    def fail_extract(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "extract":
            raise RunnerError("claude timed out after 300s")

    run_full(paths, make_env(runner=FakeRunner(on_call=fail_extract)))
    talk = items_by_title(paths)["Quantum talk by Azra Example"]
    assert talk["new"] is False
    # carried unchanged because its source was unavailable (not "vanished": not stale)
    assert talk["deadline_kind"] == "real" and talk["stale"] is False


def test_old_openalex_id_hands_over_first_seen_but_not_its_dismissal(paths: Paths) -> None:
    old_id = make_id("Azra Example", key_url=AZRA_OPENALEX)
    previous = make_opportunity(
        type=OppType.LAB,
        title="Azra Example",
        today=date(2026, 11, 1),
        source_urls=(AZRA_OPENALEX,),
        sources=("OpenAlex: quantum computing",),
        origin="openalex",
    )
    assert previous.id == old_id
    save_state(paths.state, [previous])
    save_dismissed(paths.dismissed, {old_id})
    run_full(paths, make_env())
    azra = items_by_title(paths)["Azra Example"]
    assert azra["id"] == make_id("Azra Example", key_url=AZRA_URL)
    # the old id is now a merged id of the person: only first_seen is handed over, never a
    # dismissal (a dismissed OpenAlex stub must not hide the directory person)
    assert azra["status"] != "dismissed"
    assert azra["first_seen"] == "2026-11-01"
    assert azra["new"] is False


def test_vanished_items_follow_source_availability(paths: Paths) -> None:
    def undated(title: str, source: str) -> Opportunity:
        return make_opportunity(
            type=OppType.POSITION,
            title=title,
            today=date(2026, 12, 1),
            key_url=f"https://x.example.edu/{title.replace(' ', '-')}",
            sources=(source,),
        )

    previous = [
        undated("From failed directory", "Physics"),
        undated("From removed source", "Gone"),
        undated("From a listserv", "listserv: Physics Ugrad"),
        undated("From hand-checked page", "Handshake"),
    ]
    save_state(paths.state, previous)
    run_full(paths, make_env())
    titles = items_by_title(paths)
    assert "From failed directory" in titles
    assert "From a listserv" in titles
    assert "From hand-checked page" in titles
    assert "From removed source" not in titles


def test_openalex_rate_limit_skips_author_stats(paths: Paths) -> None:
    web = make_web()
    web.pages["https://api.openalex.org/works"] = (429, "slow down")
    run_full(paths, make_env(web=web))
    assert not any("/authors" in r for r in web.requests)
    data = site_data(paths)
    assert any("author stats skipped" in w for w in data["warnings"])
    assert "OpenAlex: quantum computing" in data["failed"]


def test_openalex_collector_crash_is_isolated(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise ValueError("bad topic")

    monkeypatch.setattr(pipeline, "collect_labs", boom)
    run_full(paths, make_env())
    data = site_data(paths)
    assert "OpenAlex: quantum computing" in data["failed"]


def test_faculty_collector_crash_keeps_previous_directory_labs(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("directory parser exploded")

    def lab(title: str, source: str) -> Opportunity:
        made = make_opportunity(
            type=OppType.LAB,
            title=title,
            today=date(2026, 11, 1),
            contact_url=f"https://x.example.edu/people/{title.split()[0].lower()}",
            sources=(source,),
            origin="directory",
        )
        return replace(made, in_directory=True)

    save_state(paths.state, [lab("Kept Person", "CS"), lab("Hand Person", "Bot-checked directory")])
    monkeypatch.setattr(pipeline, "collect_faculty", boom)
    run_full(paths, make_env())
    items = items_by_title(paths)
    assert "Kept Person" in items and "Hand Person" in items
    assert items["Kept Person"]["first_seen"] == "2026-11-01"
    failed = site_data(paths)["failed"]
    assert "Faculty directories" in failed
    assert "CS" in failed and "Physics" in failed
    assert "Bot-checked directory" not in failed  # manual: never fetched, so not a failure


def test_empty_directory_warns_and_counts_as_unavailable(paths: Paths) -> None:
    web = make_web()
    web.pages["https://cs.example.edu/people/"] = (200, "<html><body></body></html>")
    save_state(
        paths.state,
        [
            make_opportunity(
                type=OppType.LAB,
                title="Kept Person",
                today=TODAY,
                contact_url="https://cs.example.edu/people/kept",
                sources=("CS",),
            )
        ],
    )
    run_full(paths, make_env(web=web))
    assert "Kept Person" in items_by_title(paths)
    assert any("CS" in w and "empty" in w for w in site_data(paths)["warnings"])


def test_corrupt_files_are_surfaced_as_warnings(paths: Paths) -> None:
    paths.state.write_text("{oops", encoding="utf-8")
    paths.profiles.write_text("{oops", encoding="utf-8")
    paths.tracking.write_text("x", encoding="utf-8")
    (paths.tracking.parent / "tracking.json.corrupt-2026-12-01").write_text("x")
    run_full(paths, make_env())
    warnings = site_data(paths)["warnings"]
    assert any("state.json" in w and "corrupt" in w for w in warnings)
    assert any("profiles.json" in w for w in warnings)
    assert any("tracking file" in w for w in warnings)
    # when the server put the last good copy back, the page says that itself
    paths.tracking.with_name("tracking.damage.json").write_text("{}")
    run_light(paths, make_env())
    assert not any("restore it by hand" in w for w in site_data(paths)["warnings"])


def test_blocked_hosts_are_manual_hosts_not_shared_with_automatic_ones(paths: Paths) -> None:
    hosts = blocked_hosts(load_sources(paths.sources))
    assert {"ccrf.uchicago.edu", "datascience.uchicago.edu", "hs.example.edu"} <= hosts
    assert "bots.example.edu" in hosts
    assert "cs.example.edu" not in hosts


class ListingRunner(FakeRunner):
    """Extracts one page-less grant from the events listing."""

    def __call__(self, prompt: str, **_options: object) -> str:
        if self.kind(prompt) == "extract":
            self.prompts.append(prompt)
            return json.dumps([{"type": "funding", "title": "Big Quantum Grant"}])
        return super().__call__(prompt)


def test_listed_ai_items_get_their_own_page_and_its_deadline(paths: Paths) -> None:
    web = make_web()
    web.pages["https://events.example.edu/"] = (
        200,
        '<html><body><a href="/grant">Big Quantum Grant</a></body></html>',
    )
    web.pages["https://events.example.edu/grant"] = (
        200,
        (
            "<html><body><h1>Big Quantum Grant</h1><p>Application deadline: February 2, 2027.</p>"
            "<p>Open to sophomores and juniors.</p></body></html>"
        ),
    )
    log: list[str] = []
    run_full(paths, make_env(web=web, runner=ListingRunner(), log=log))
    grant = items_by_title(paths)["Big Quantum Grant"]
    assert grant["source_urls"] == ["https://events.example.edu/grant"]
    assert grant["id"] == make_id("Big Quantum Grant", key_url="https://events.example.edu/grant")
    assert grant["former_ids"] == [make_id("Big Quantum Grant", scope="https://events.example.edu")]
    assert (grant["deadline"], grant["deadline_kind"]) == ("2027-02-02", "real")
    assert grant["restrictions"] == ["2nd–3rd years"]
    assert "program pages (deadlines, eligibility)" in log


# ---- light refresh --------------------------------------------------------------------------


def test_light_refresh_rechecks_program_pages_only(paths: Paths) -> None:
    run_full(paths, make_env())
    full_report = paths.program_dedupe.read_text()
    before = items_by_title(paths)
    web = make_web()
    web.pages["https://fund.example.edu/fellowships/"] = (
        200,
        (
            "<html><body><h3>Quantum Fellowship</h3><p>Deadline: April 2, 2027.</p>"
            "<h3>Brand New Award</h3><p>Rolling.</p></body></html>"
        ),
    )
    runner = FakeRunner()
    log: list[str] = []
    later = TODAY + timedelta(days=3)
    run_light(paths, make_env(web=web, runner=runner, today=later, log=log))
    assert runner.prompts == []
    # OpenAlex is asked about the saved people who are due, never swept by topic (DESIGN 59)
    assert not any("title_and_abstract" in r or "cs.example.edu" in r for r in web.requests)
    assert json.loads(paths.program_dedupe_light.read_text())["version"] == 1
    assert paths.program_dedupe.read_text() == full_report  # a light run never overwrites it
    items = items_by_title(paths)
    assert items["Quantum Fellowship"]["deadline"] == "2027-04-02"
    assert items["Quantum Fellowship"]["last_checked"] == later.isoformat()
    assert items["Brand New Award"]["new"] is True
    assert items["Azra Example"]["profile"] == before["Azra Example"]["profile"]
    assert items["Undated Grant"]["deadline"] is None  # no made-up date, even on refresh
    data = site_data(paths)
    assert {c["unit"] for c in data["coverage"]} >= {"CS", "Physics"}
    assert "Physics" in data["failed"]
    assert any("Light refresh" in w for w in data["warnings"])
    last = load_last_run(paths.last_run, today=later, warnings=[])
    assert last is not None and last.full == TODAY and last.light == later
    assert log == list(pipeline.LIGHT_STEPS)


HOME = {"id": "https://openalex.org/I40347166"}
NSF = "https://api.nsf.gov/services/v1/awards.json"
FUNDED = {
    "response": {
        "metadata": {"totalCount": 1},
        "award": [
            {
                "id": "9000041",
                "title": "Fake qubits at scale",
                "pdPIName": "Azra Example",
                "awardeeName": "University of Chicago",
                "expDate": "12/31/2029",
                "estimatedTotalAmt": "5",
            }
        ],
    }
}


def _with_facts(web: Web) -> Web:
    """OpenAlex knows Azra by name, with topics that fit her department, and one paper of hers."""
    azra = {
        **AUTHORS["results"][0],
        "display_name": "Azra Example",
        "works_count": 9,
        "last_known_institutions": [HOME],
        "topics": [{"display_name": "Quantum computing", "field": {"display_name": "Physics"}}],
        "counts_by_year": [{"year": 2026, "works_count": 1}],
    }
    web.pages["https://api.openalex.org/authors"] = (200, json.dumps({"results": [azra]}))
    web.pages[NSF] = (200, json.dumps(FUNDED))
    return web


def _ada(paths: Paths) -> dict[str, Any]:
    extras: dict[str, Any] = items_by_title(paths)["Azra Example"]["extras"]
    return extras


def test_a_light_refresh_looks_up_dated_work_and_grants(paths: Paths) -> None:
    """D046, D152: until now nobody had a dated work, and 60 people a run had grants."""
    run_full(paths, make_env())
    state = load_state(paths.state, today=TODAY, warnings=[])
    state = [replace(i, extras=None) if i.title == "Azra Example" else i for i in state]
    state = [
        replace(i, extras=replace(i.extras, grants_checked_on=None)) if i.extras else i
        for i in state
    ]
    save_state(paths.state, state)
    web = _with_facts(make_web())
    later = TODAY + timedelta(days=1)
    run_light(paths, make_env(web=web, today=later))
    azra = _ada(paths)
    assert [w["title"] for w in azra["recent_works_dated"]] == [
        "Quantum computing with fake qubits"
    ]
    assert azra["works_checked"] == azra["grants_checked_on"] == later.isoformat()
    assert [g["title"] for g in azra["grants"]] == ["Fake qubits at scale", "Fake qubits at scale"]
    assert azra["prestige"] > 0
    item = items_by_title(paths)["Azra Example"]
    assert item["research_active"] is True
    assert item["research_evidence"][0] == "last work May 2026 (OpenAlex)"
    # nobody is due the next day, so nothing is asked
    web = _with_facts(make_web())
    run_light(paths, make_env(web=web, today=later + timedelta(days=1)))
    assert not any("azra" in r.lower() for r in web.requests if "openalex" in r)
    assert not any("nsf.gov" in r for r in web.requests)


def test_a_full_run_openalex_refuses_keeps_the_dated_work(paths: Paths) -> None:
    """The cause of the empty facts: the run of 2026-12-21 got HTTP 429 and lost what was known."""
    run_full(paths, make_env())
    run_light(paths, make_env(web=_with_facts(make_web())))
    before = _ada(paths)
    assert before["recent_works_dated"]
    web = make_web()
    web.pages["https://api.openalex.org/works"] = (429, "slow down")
    web.pages["https://api.openalex.org/authors"] = (429, "slow down")
    web.pages[NSF] = (500, "down")
    run_full(paths, make_env(web=web, today=TODAY + timedelta(days=14)))
    after = _ada(paths)
    for key in ("recent_works_dated", "works_checked", "citations", "h_index", "grants"):
        assert after[key] == before[key], key


def test_a_full_run_asks_for_the_people_before_the_topics(paths: Paths) -> None:
    run_full(paths, make_env())
    state = load_state(paths.state, today=TODAY, warnings=[])
    save_state(paths.state, [replace(i, extras=None) for i in state])
    web = _with_facts(make_web())
    run_full(paths, make_env(web=web, today=TODAY + timedelta(days=14)))
    asked = [r for r in web.requests if "openalex" in r]
    assert "display_name.search" in asked[0]
    assert any("title_and_abstract" in r for r in asked[1:])


def test_light_refresh_shows_the_feed_date_over_a_disagreeing_ai_date(paths: Paths) -> None:
    run_full(paths, make_env())
    [fellowship] = [
        i
        for i in load_state(paths.state, today=TODAY, warnings=[])
        if i.title == "Quantum Fellowship"
    ]
    url = "https://fund.example.edu/fellowships/"
    claims = (
        DeadlineClaim(date(2027, 2, 1), DeadlineKind.UNCONFIRMED, "Feb 1", url, "ai-discovery"),
        DeadlineClaim(date(2027, 3, 1), DeadlineKind.REAL, "March 1", url, "Fellowships"),
    )
    merged = replace(
        fellowship,
        deadline=date(2027, 2, 1),
        deadline_kind=DeadlineKind.UNCONFIRMED,
        deadline_claims=claims,
    )
    save_state(paths.state, [merged])
    run_light(paths, make_env())
    item = items_by_title(paths)["Quantum Fellowship"]
    # a listing's date is trusted over an AI reading's; both are kept, unconfirmed
    assert item["deadline"] == "2027-03-01" and item["deadline_kind"] == "unconfirmed"
    assert [c["source"] for c in item["deadline_claims"]] == ["ai-discovery", "Fellowships"]


def _linked_fellowships(web: Web, page_date: str) -> None:
    """The Fellowships listing links Undated Grant to its own page, which states a date."""
    web.pages["https://fund.example.edu/fellowships/"] = (
        200,
        (
            "<html><body><h3>Quantum Fellowship</h3><p>Deadline: March 1, 2027.</p>"
            '<h3><a href="https://fund.example.edu/undated">Undated Grant</a></h3>'
            "<p>Rolling admissions.</p></body></html>"
        ),
    )
    web.pages["https://fund.example.edu/undated"] = (
        200,
        (
            f"<html><body><h1>Undated Grant</h1><p>Application deadline: {page_date}.</p>"
            "</body></html>"
        ),
    )


def test_light_refresh_keeps_a_program_page_deadline(paths: Paths) -> None:
    web = make_web()
    _linked_fellowships(web, "February 2, 2027")
    run_full(paths, make_env(web=web))
    grant = items_by_title(paths)["Undated Grant"]
    assert (grant["deadline"], grant["deadline_kind"]) == ("2027-02-02", "real")
    later = TODAY + timedelta(days=3)
    run_light(paths, make_env(web=web, today=later))
    items = items_by_title(paths)
    grant = items["Undated Grant"]
    assert (grant["deadline"], grant["deadline_kind"]) == ("2027-02-02", "real")
    assert grant["last_checked"] == later.isoformat()
    # a deadline the listing itself states still follows the listing
    web.pages["https://fund.example.edu/fellowships/"] = (
        200,
        web.pages["https://fund.example.edu/fellowships/"][1].replace("March 1", "April 2"),
    )
    run_light(paths, make_env(web=web, today=later))
    items = items_by_title(paths)
    assert items["Quantum Fellowship"]["deadline"] == "2027-04-02"
    assert items["Undated Grant"]["deadline"] == "2027-02-02"


class RedirectingWeb(Web):
    """``redirects`` maps a URL to the Location it answers with (HTTP 302)."""

    redirects: dict[str, str]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        if url in self.redirects:
            self.requests.append(url)
            return httpx.Response(302, headers={"location": self.redirects[url]})
        return super().__call__(request)


def test_a_program_page_redirecting_off_trusted_hosts_is_not_followed(paths: Paths) -> None:
    web = RedirectingWeb(make_web().pages)
    web.redirects = {"https://fund.example.edu/undated": "https://evil.example.com/undated"}
    _linked_fellowships(web, "February 2, 2027")
    web.pages["https://evil.example.com/undated"] = web.pages["https://fund.example.edu/undated"]
    run_full(paths, make_env(web=web))
    assert "https://fund.example.edu/undated" in web.requests
    assert not any("evil.example.com" in r for r in web.requests)
    assert items_by_title(paths)["Undated Grant"]["deadline_kind"] == "none"


def test_light_refresh_applies_new_dismissals(paths: Paths) -> None:
    run_full(paths, make_env())
    fellowship = items_by_title(paths)["Quantum Fellowship"]
    save_dismissed(paths.dismissed, {str(fellowship["id"])})
    run_light(paths, make_env())
    assert items_by_title(paths)["Quantum Fellowship"]["status"] == "dismissed"


@pytest.mark.parametrize("under", ["its id", "a former id"])
def test_light_refresh_applies_a_saved_dismissal_to_a_program_that_is_new(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, under: str
) -> None:
    """``atlr dismiss`` takes an id that is not in the state yet ("applies to future runs"). As in a
    full run, an id the program had before counts too."""
    page = FELLOWSHIPS_PAGE.replace("<h3>", "<h3>Brand New Award</h3><p>Rolling.</p><h3>", 1)
    web = make_web()
    web.pages["https://fund.example.edu/fellowships/"] = (200, page)
    collect = pipeline.collect_public

    def with_former(*args: Any, **options: Any) -> Any:
        items, failed, checks = collect(*args, **options)
        return [replace(i, former_ids=(f"{i.id}-old",)) for i in items], failed, checks

    monkeypatch.setattr(pipeline, "collect_public", with_former)
    run_full(paths, make_env())
    other = setup_root(tmp_path / "other")
    run_light(other, make_env(web=web))
    new = items_by_title(other)["Brand New Award"]
    assert new["status"] == "active"
    save_dismissed(paths.dismissed, {new["id"] if under == "its id" else new["former_ids"][0]})
    run_light(paths, make_env(web=web))
    items = items_by_title(paths)
    assert (items["Brand New Award"]["status"], items["Brand New Award"]["new"]) == (
        "dismissed",
        True,
    )
    assert items["Quantum Fellowship"]["status"] == "active"


def test_light_refresh_without_a_full_run(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("down")

    monkeypatch.setattr(pipeline, "collect_public", boom)
    run_light(paths, make_env())
    data = site_data(paths)
    assert any("no full run yet" in w for w in data["warnings"])
    assert "Public pages" in data["failed"]


# ---- profile backfill -----------------------------------------------------------------------


def test_profile_backfill_profiles_and_regenerates(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    assert items_by_title(paths)["Azra Example"]["profile"] is None
    runner = FakeRunner()
    run_profiles(paths, make_env(runner=runner), budget=1)
    assert runner.kinds() == ["profiles", "one-liners", "digest"]
    items = items_by_title(paths)
    profiled = [t for t, i in items.items() if i["profile"] is not None]
    assert len(profiled) == 1
    assert items[profiled[0]]["profile"]["one_liner"] == "Fake quantum machines"
    warnings = site_data(paths)["warnings"]
    assert sum("not yet profiled" in w for w in warnings) == 1


def test_full_run_writes_one_liners_and_keeps_them_while_the_summary_holds(
    paths: Paths,
) -> None:
    runner = FakeRunner()
    run_full(paths, make_env(runner=runner))
    assert runner.kinds().count("one-liners") == 1
    azra = items_by_title(paths)["Azra Example"]["profile"]
    assert azra["one_liner"] == "Fake quantum machines" and len(azra["one_liner_key"]) == 16
    site_azra = next(i for i in site_data(paths)["items"] if i["title"] == "Azra Example")
    assert site_azra["profile"]["one_liner"] == "Fake quantum machines"
    again = FakeRunner()
    run_full(paths, make_env(runner=again))
    assert "one-liners" not in again.kinds()  # cached: the summary did not change
    assert items_by_title(paths)["Azra Example"]["profile"]["one_liner"] == "Fake quantum machines"


def test_profile_backfill_replaces_the_runs_one_liner_warnings(paths: Paths) -> None:
    def limit_on_one_liners(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "one-liners":
            raise RunnerError("claude exited with status 1")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_one_liners)))
    assert any(w.startswith("ai-one-liners batch") for w in site_data(paths)["warnings"])
    assert items_by_title(paths)["Azra Example"]["profile"]["one_liner"] is None
    run_profiles(paths, make_env(runner=FakeRunner()), budget=10)
    assert not any(w.startswith("ai-one-liners batch") for w in site_data(paths)["warnings"])
    assert items_by_title(paths)["Azra Example"]["profile"]["one_liner"] == "Fake quantum machines"


def test_profile_backfill_replaces_the_runs_profile_warnings(paths: Paths) -> None:
    def limit_on_profiles(
        prompt: str, **_options: object
    ) -> None:  # e.g. the usage limit hit mid-run
        if FakeRunner.kind(prompt) == "profiles":
            raise RunnerError("claude exited with status 1")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_profiles)))
    before = site_data(paths)["warnings"]
    assert any(w.startswith("ai-profiles batch") for w in before)
    run_profiles(paths, make_env(runner=FakeRunner()), budget=10)
    after = site_data(paths)["warnings"]
    assert not any(w.startswith("ai-profiles batch") and "failed" in w for w in after)


def test_a_limit_hit_after_discovery_does_not_fail_discovery(paths: Paths) -> None:
    def limit_on_profiles(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "profiles":  # one failure that trips the guard
            raise RunnerError("claude CLI not found (claude)")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_profiles)))
    data = site_data(paths)
    assert AI_SOURCE not in data["failed"]  # discovery itself ran and found items
    assert "Machine learning RA" in items_by_title(paths)
    assert any(w.startswith("AI step unavailable") for w in data["warnings"])


def test_a_successful_backfill_clears_the_runs_ai_and_digest_warnings(paths: Paths) -> None:
    def limit_on_profiles(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "profiles":
            raise RunnerError("claude CLI not found (claude)")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_profiles)))
    before = site_data(paths)["warnings"]
    assert any(w.startswith("AI step unavailable") for w in before)
    assert any(w.startswith("ai-digest: ") and "no profile yet" in w for w in before)
    runner = FakeRunner()
    run_profiles(paths, make_env(runner=runner), budget=10)
    after = site_data(paths)["warnings"]
    assert not any(w.startswith("AI step unavailable") for w in after)
    assert not any("no profile yet" in w for w in after)  # everyone is profiled now
    assert "digest" in runner.kinds()  # the backfill also digests the newly profiled
    assert items_by_title(paths)["Azra Example"]["profile"] is not None


def test_a_failed_backfill_keeps_the_runs_ai_warning(paths: Paths) -> None:
    def limit_on_profiles(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "profiles":
            raise RunnerError("claude CLI not found (claude)")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_profiles)))
    run_profiles(paths, make_env(runner=FakeRunner(error="claude exited with status 1")), budget=3)
    after = site_data(paths)["warnings"]
    assert sum(w.startswith("AI step unavailable") for w in after) == 2  # the run's and its own


def test_profile_backfill_with_claude_unavailable(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    run_profiles(paths, make_env(runner=FakeRunner(error="claude exited with status 1")), budget=3)
    data = site_data(paths)
    assert AI_SOURCE in data["failed"]


def test_profile_backfill_needs_ai(paths: Paths) -> None:
    with pytest.raises(ValueError, match="needs the AI step"):
        run_profiles(paths, make_env(no_ai=True), budget=3)


def test_regenerate_site_uses_saved_meta(paths: Paths) -> None:
    run_full(paths, make_env())
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, ["extra note"], today=TODAY, now=make_env().now)
    data = site_data(paths)
    assert "extra note" in data["warnings"]
    assert "Physics" in data["failed"]


# ---- pieces ---------------------------------------------------------------------------------


def test_guarded_runner_passes_through_and_counts() -> None:
    calls: list[str] = []

    def inner(prompt: str, **_options: object) -> str:
        calls.append(prompt)
        if prompt == "bad":
            raise RunnerError("claude timed out after 300s")
        return "ok"

    runner = GuardedRunner(inner)
    assert runner.available and runner("hi", step="one-liner") == "ok"
    with pytest.raises(RunnerError):
        runner("bad", step="one-liner")
    assert runner.available  # one timeout is not fatal
    assert runner("hi", step="one-liner") == "ok"  # a success resets the streak
    with pytest.raises(RunnerError):
        runner("bad", step="one-liner")
    with pytest.raises(RunnerError):
        runner("bad", step="one-liner")
    assert not runner.available and runner.failures == 3
    with pytest.raises(RunnerError, match="AI unavailable"):
        runner("hi", step="one-liner")
    assert calls == ["hi", "bad", "hi", "bad", "bad"]


def test_guarded_runner_disabled() -> None:
    runner = GuardedRunner(None)
    assert not runner.available and runner.reason == "disabled (--no-ai)"
    with pytest.raises(RunnerError, match="disabled"):
        runner("x", step="one-liner")


def test_caching_transport_serves_repeated_gets_from_memory() -> None:
    web = Web({"https://a.example.edu/p": (200, "page"), "https://a.example.edu/q": (500, "e")})
    client = httpx.Client(
        transport=CachingTransport(httpx.MockTransport(web)),
        headers={"User-Agent": "research-atelier/0.1"},
    )
    assert client.get("https://a.example.edu/p").text == "page"
    assert client.get("https://a.example.edu/p").text == "page"
    client.get("https://a.example.edu/q")
    client.get("https://a.example.edu/q")
    client.post("https://a.example.edu/p")
    assert web.requests == [
        "https://a.example.edu/p",
        "https://a.example.edu/q",
        "https://a.example.edu/q",
        "https://a.example.edu/p",
    ]


def test_caching_transport_closes_its_inner_transport() -> None:
    closed: list[bool] = []

    class Inner(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200)  # pragma: no cover - never called

        def close(self) -> None:
            closed.append(True)

    httpx.Client(transport=CachingTransport(Inner())).close()
    assert closed == [True]


def test_is_due() -> None:
    assert is_due(None, TODAY)
    last = LastRun(full=TODAY - timedelta(days=13))
    assert not is_due(last, TODAY)
    assert is_due(replace(last, full=TODAY - timedelta(days=14)), TODAY)
    assert is_due(LastRun(full=None, light=TODAY), TODAY)
    assert is_due(LastRun(full=TODAY + timedelta(days=1)), TODAY)  # a future date is suspect


def test_last_run_round_trip_and_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "last_run.json"
    assert load_last_run(path, today=TODAY, warnings=[]) is None
    last = LastRun(
        full=TODAY,
        light=None,
        failed=["Physics"],
        needs_check=[("Handshake", "https://hs.example.edu/")],
        warnings=["w"],
    )
    save_last_run(path, last)
    assert load_last_run(path, today=TODAY, warnings=[]) == last
    row = {"unit": "CS", "url": "https://cs.example.edu/", "status": "ok", "people": 2, "note": ""}
    bad_rows = [
        "x",
        {**row, "people": "2"},
        {**row, "status": "great"},
        {k: v for k, v in row.items() if k != "note"},
    ]
    bad_files = [
        '{"version": 1, "full": 3}',
        '{"version": 1, "light": "soon"}',
        "{oops",
        "[]",
        '{"version": 1, "failed": [1]}',
        '{"version": 1, "needs_check": {}}',
        '{"version": 1, "needs_check": [["only name"]]}',
        *(json.dumps({"version": 1, "coverage": [r]}) for r in bad_rows),
    ]
    for bad in bad_files:
        path.write_text(bad)
        warnings: list[str] = []
        assert load_last_run(path, today=TODAY, warnings=warnings) is None
        assert warnings and "corrupt" in warnings[0]


def test_run_lock_prevents_overlap(tmp_path: Path) -> None:
    lock = tmp_path / "data" / "run.lock"
    with run_lock(lock), pytest.raises(LockBusy), run_lock(lock):
        pass  # pragma: no cover - never entered
    with run_lock(lock):  # released after the first block
        pass


@pytest.mark.parametrize(
    ("holder", "message"),
    [
        ("run", "another atelier run is in progress"),
        ("unblock", "an `atelier unblock` session is open"),
        ("ingest", "an `atelier ingest` session is open"),
    ],
)
def test_run_lock_names_its_holder(tmp_path: Path, holder: str, message: str) -> None:
    lock = tmp_path / "data" / "run.lock"
    with run_lock(lock, holder=holder), pytest.raises(LockBusy, match=message), run_lock(lock):
        pass  # pragma: no cover - never entered


def test_run_lock_with_an_unreadable_holder_is_still_busy(tmp_path: Path) -> None:
    lock = tmp_path / "data" / "run.lock"
    with run_lock(lock):
        lock.write_text("")  # the holder's line is not written yet
        busy = pytest.raises(LockBusy, match="another atelier command is in progress")
        with busy, run_lock(lock):
            pass  # pragma: no cover - never entered


def test_full_run_dismissed_ids_from_file(paths: Paths) -> None:
    run_full(paths, make_env())
    fellowship = items_by_title(paths)["Quantum Fellowship"]
    save_dismissed(paths.dismissed, {str(fellowship["id"])})
    run_full(paths, make_env())
    assert items_by_title(paths)["Quantum Fellowship"]["status"] == "dismissed"
    assert load_dismissed(paths.dismissed, today=TODAY, warnings=[]) == {fellowship["id"]}
    assert Status.DISMISSED.value == "dismissed"


# ---- every unattended step is isolated (final review I3) -------------------------------------


@pytest.mark.parametrize(
    ("target", "failed_name"),
    [
        ("read_inbox", "Listserv inbox"),
        ("link_publications", "Link publications"),
        ("discover", AI_SOURCE),
        ("profile_people", "Profiles"),
        ("write_one_liners", "One-liners"),
        ("apply_connections", "Connections"),
        ("digest_people", "Digest"),
        ("apply_prestige", "Prestige"),
    ],
)
def test_a_crashing_step_is_a_failed_source_and_the_run_still_saves(
    paths: Paths, monkeypatch: pytest.MonkeyPatch, target: str, failed_name: str
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise KeyError("model said something odd")

    monkeypatch.setattr(pipeline, target, boom)
    run_full(paths, make_env())
    data = site_data(paths)
    assert failed_name in data["failed"]
    assert any(failed_name in w and "KeyError" in w for w in data["warnings"])
    assert "Azra Example" in items_by_title(paths)
    assert load_state(paths.state, today=TODAY, warnings=[])
    last = load_last_run(paths.last_run, today=TODAY, warnings=[])
    assert last is not None and last.full == TODAY and failed_name in last.failed


def test_a_crashing_one_liner_step_does_not_stop_the_profile_backfill(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_full(paths, make_env())

    def boom(*_a: object, **_k: object) -> object:
        raise KeyError("model said something odd")

    monkeypatch.setattr(pipeline, "write_one_liners", boom)
    run_profiles(paths, make_env(runner=FakeRunner()), budget=10)
    data = site_data(paths)
    assert "One-liners" in data["failed"]
    assert any(w.startswith("One-liners failed: KeyError") for w in data["warnings"])
    assert items_by_title(paths)["Azra Example"]["profile"] is not None  # profiles still saved


def test_a_crashing_extraction_fails_only_that_source_or_message(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def flaky(*_a: object, **_k: object) -> object:
        raise TypeError("unexpected shape")

    monkeypatch.setattr(pipeline, "extract_from_page", flaky)
    run_full(paths, make_env())
    data = site_data(paths)
    assert "Events" in data["failed"]  # the hint-less page
    assert "Listserv inbox" in data["failed"]
    assert "Events" in [c["name"] for c in data["needs_check"]]
    # the message that crashed stays unseen, so the next run retries it
    assert len(read_inbox(paths.inbox, errors=[])) == 1
    assert "Machine learning RA" in items_by_title(paths)  # discovery still ran


# ---- OpenAlex API key -----------------------------------------------------------------------

SECRET = "pipeline-secret-key-42"


def test_keyed_openalex_run_uses_the_larger_budget_and_never_writes_the_key(
    paths: Paths, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from atelier.collectors import openalex

    pages: list[int] = []
    real = openalex.collect_labs

    def spy(*args: object, **kw: object) -> list[Opportunity]:
        pages.append(int(kw["max_pages"]))  # type: ignore[call-overload]
        return real(*args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline, "collect_labs", spy)
    web = make_web()
    # A failing author batch must not leak the key into warnings either.
    web.pages["https://api.openalex.org/authors"] = (500, "down")
    env = make_env(web)
    env.openalex = openalex.make_client(SECRET, transport=httpx.MockTransport(web))
    env.openalex_keyed = True
    env.setup_warnings = ["OpenAlex: local/openalex_key is readable by other users"]
    caplog.set_level("DEBUG")
    run_full(paths, env)
    assert pages == [openalex.MAX_PAGES_WITH_KEY]
    assert all(f"api_key={SECRET}" in r for r in web.requests if "openalex" in r)
    data = site_data(paths)
    assert "OpenAlex: local/openalex_key is readable by other users" in data["warnings"]
    for path in (paths.site / "data.json", paths.site / "data.js", paths.state, paths.last_run):
        assert SECRET not in path.read_text(encoding="utf-8"), path
    assert SECRET not in caplog.text


def test_unkeyed_run_keeps_the_free_budget(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier.collectors import openalex

    pages: list[int] = []
    real = openalex.collect_labs

    def spy(*args: object, **kw: object) -> list[Opportunity]:
        pages.append(int(kw["max_pages"]))  # type: ignore[call-overload]
        return real(*args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline, "collect_labs", spy)
    run_full(paths, make_env())
    assert pages == [openalex.MAX_PAGES]


# ---- link health (weekly, cached, applied to the site only) ---------------------------------


def link_client(replies: dict[str, int], seen: list[str]) -> httpx.Client:
    """The link checker's client: URL -> status (unknown URLs answer 200)."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url}")
        assert request.headers["user-agent"] == "research-atelier/0.1"
        return httpx.Response(replies.get(str(request.url), 200))

    return httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": "research-atelier/0.1"}
    )


def test_full_run_checks_links_caches_them_and_marks_the_site_only(paths: Paths) -> None:
    seen: list[str] = []
    env = replace(make_env(), links=link_client({AZRA_URL: 404}, seen))
    run_full(paths, env)
    azra = items_by_title(paths)["Azra Example"]
    # a first 404 is only suspect: the contact page stays, marked
    assert azra["contact_url"] == AZRA_URL
    assert azra["link_status"] == {AZRA_URL: "suspect"}
    assert items_by_title(paths)["Quantum Fellowship"]["link_status"] == {}
    cache = json.loads(paths.links.read_text())["links"]
    assert cache[AZRA_URL]["status"] == "suspect"
    assert f"HEAD {AZRA_URL}" in seen
    assert any("Link check" in w and "possibly broken" in w for w in site_data(paths)["warnings"])

    # the next day the light refresh re-checks it: confirmed broken, and the only other source
    # is OpenAlex, so the contact page is dropped from the site (never from the state)
    seen.clear()
    later = TODAY + timedelta(days=1)
    run_light(paths, replace(make_env(today=later), links=link_client({AZRA_URL: 404}, seen)))
    assert seen == [f"HEAD {AZRA_URL}", f"GET {AZRA_URL}"]
    azra = items_by_title(paths)["Azra Example"]
    assert azra["contact_url"] is None and azra["link_status"] == {AZRA_URL: "broken"}
    state_azra = next(
        i for i in load_state(paths.state, today=later, warnings=[]) if i.title == "Azra Example"
    )
    assert state_azra.contact_url == AZRA_URL and state_azra.link_status == ()
    # the full run's saved summary is replaced by the light refresh's own
    warnings = site_data(paths)["warnings"]
    assert [w for w in warnings if w.startswith("Link check")] == [
        f"Link check: 1 links checked, 1 broken or landing on a homepage ({AZRA_URL})"
    ]

    # the day after, nothing is due; a week later the page is back and is restored
    seen.clear()
    run_light(
        paths, replace(make_env(today=later + timedelta(days=1)), links=link_client({}, seen))
    )
    assert seen == []
    week = later + timedelta(days=7)
    run_light(paths, replace(make_env(today=week), links=link_client({}, seen)))
    assert f"HEAD {AZRA_URL}" in seen
    azra = items_by_title(paths)["Azra Example"]
    assert azra["contact_url"] == AZRA_URL and azra["link_status"] == {}


def test_profile_backfill_applies_cached_link_results_without_checking(paths: Paths) -> None:
    run_full(paths, replace(make_env(), links=link_client({AZRA_URL: 404}, [])))
    seen: list[str] = []
    run_profiles(
        paths, replace(make_env(runner=FakeRunner()), links=link_client({}, seen)), budget=1
    )
    assert seen == []
    assert items_by_title(paths)["Azra Example"]["link_status"] == {AZRA_URL: "suspect"}


def test_a_corrupt_link_cache_is_reported_on_the_site(paths: Paths) -> None:
    run_full(paths, make_env())
    paths.links.write_text("not json", encoding="utf-8")
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=make_env().now)
    assert any("links.json" in w for w in site_data(paths)["warnings"])


def test_an_unreadable_link_cache_does_not_stop_the_run(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(*_a: object, **_k: object) -> object:
        raise PermissionError("links.json: permission denied")

    monkeypatch.setattr(pipeline, "load_links", unreadable)
    run_full(paths, replace(make_env(), links=link_client({}, [])))
    data = site_data(paths)
    assert {"Link check", "Link results"} <= set(data["failed"])
    assert any("permission denied" in w for w in data["warnings"])
    assert items_by_title(paths)["Azra Example"]["contact_url"] == AZRA_URL


def test_without_a_link_client_the_step_checks_nothing(paths: Paths) -> None:
    log: list[str] = []
    run_full(paths, make_env(log=log))
    assert "check links" in log
    assert not paths.links.exists()
    assert items_by_title(paths)["Azra Example"]["contact_url"] == AZRA_URL


def test_a_crashing_link_check_is_a_failed_step_not_a_failed_run(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("link checker exploded")

    monkeypatch.setattr(pipeline, "check_links", boom)
    run_full(paths, replace(make_env(), links=link_client({}, [])))
    data = site_data(paths)
    assert "Link check" in data["failed"]
    assert any("link checker exploded" in w for w in data["warnings"])
    assert not paths.links.exists()


# ---- one-liners only ------------------------------------------------------------------------


def _without_one_liners(paths: Paths) -> None:
    def limit_on_one_liners(prompt: str, **_options: object) -> None:
        if FakeRunner.kind(prompt) == "one-liners":
            raise RunnerError("claude exited with status 1")

    run_full(paths, make_env(runner=FakeRunner(on_call=limit_on_one_liners)))
    assert items_by_title(paths)["Azra Example"]["profile"]["one_liner"] is None


def test_one_liners_fills_only_the_missing_lines_and_rewrites_the_site(paths: Paths) -> None:
    _without_one_liners(paths)
    runner = FakeRunner()
    log: list[str] = []
    index = run_one_liners(paths, make_env(runner=runner, log=log))
    assert index == paths.site / "index.html"
    assert set(runner.kinds()) == {"one-liners"}
    assert any(line.startswith("saved ") for line in log)
    azra = items_by_title(paths)["Azra Example"]["profile"]
    assert azra["one_liner"] == "Fake quantum machines"
    assert azra["summary"] == "Builds fake quantum machines."
    assert load_profiles(paths.profiles, warnings=[], today=TODAY)  # saved to the cache too


def test_one_liners_run_on_their_own_runner_and_model_everywhere(paths: Paths) -> None:
    """Full run, profile backfill and ``atelier one-liners`` write lines with the one-liner
    runner and record its model, so switching commands never rewrites them."""
    run_full(paths, make_env(runner=FakeRunner()))
    main, lines = FakeRunner(), FakeRunner()
    env = replace(make_env(runner=main), one_liner_runner=lines, one_liner_model="claude-opus-5-6")
    run_full(paths, env)
    assert "one-liners" not in main.kinds() and lines.kinds().count("one-liners") == 1
    profile = load_profiles(paths.profiles, warnings=[], today=TODAY)
    assert {p.one_liner_model for p in profile.values() if p.one_liner_key} == {"claude-opus-5-6"}
    backfill = FakeRunner()
    env = replace(make_env(runner=FakeRunner()), one_liner_runner=backfill, one_liner_model="opus")
    run_profiles(paths, env, budget=10)
    assert "one-liners" not in backfill.kinds()  # the same model: nothing to redo
    command = FakeRunner()
    run_one_liners(paths, replace(make_env(runner=command), one_liner_model="claude-opus-5-6"))
    assert command.prompts == []
    other = FakeRunner()
    run_one_liners(paths, replace(make_env(runner=other), one_liner_model="claude-sonnet-5-6"))
    assert set(other.kinds()) == {"one-liners"}
    profile = load_profiles(paths.profiles, warnings=[], today=TODAY)
    assert {p.one_liner_tried for p in profile.values() if p.one_liner_key} == {"claude-sonnet-5-6"}


def test_one_liners_is_resumable_and_skips_people_who_have_a_line(paths: Paths) -> None:
    _without_one_liners(paths)
    run_one_liners(paths, make_env(runner=FakeRunner()))
    again = FakeRunner()
    assert run_one_liners(paths, make_env(runner=again)) is None
    assert again.prompts == []


def test_one_liners_saves_after_each_chunk_so_a_crash_keeps_earlier_chunks(paths: Paths) -> None:
    _without_one_liners(paths)
    calls = 0

    def die_on_second(prompt: str, **_options: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt

    runner = FakeRunner(on_call=die_on_second)
    with pytest.raises(KeyboardInterrupt):
        run_one_liners(paths, make_env(runner=runner), chunk=1)
    state_lines = [
        i.profile.one_liner
        for i in load_state(paths.state, today=TODAY, warnings=[])
        if i.profile is not None and i.profile.one_liner
    ]
    assert len(state_lines) == 1  # the first chunk was on disk before the crash
    resumed = FakeRunner()
    run_one_liners(paths, make_env(runner=resumed), chunk=1)
    assert resumed.prompts  # the unfinished people are asked
    last = FakeRunner()
    assert run_one_liners(paths, make_env(runner=last), chunk=1) is None
    assert last.prompts == []  # and nobody twice


def test_one_liners_never_clobbers_a_profile_written_concurrently(paths: Paths) -> None:
    _without_one_liners(paths)
    azra_id = next(
        i.id for i in load_state(paths.state, today=TODAY, warnings=[]) if i.title == "Azra Example"
    )
    fresh = "Fresher summary from a concurrent run."

    def concurrent_write(prompt: str, **_options: object) -> None:
        disk = load_profiles(paths.profiles, warnings=[], today=TODAY)
        disk[azra_id] = replace(disk[azra_id], summary=fresh)
        save_profiles(paths.profiles, disk)
        state = load_state(paths.state, today=TODAY, warnings=[])
        save_state(
            paths.state,
            [replace(i, profile=disk[azra_id]) if i.id == azra_id else i for i in state],
        )

    run_one_liners(paths, make_env(runner=FakeRunner(on_call=concurrent_write)), chunk=100)
    disk = load_profiles(paths.profiles, warnings=[], today=TODAY)
    assert disk[azra_id].summary == fresh  # the newer data survives
    assert disk[azra_id].one_liner is None  # and the stale line was not written over it
    assert items_by_title(paths)["Azra Example"]["profile"]["summary"] == fresh


def test_one_liners_stops_at_the_limit(paths: Paths) -> None:
    _without_one_liners(paths)
    runner = FakeRunner()
    run_one_liners(paths, make_env(runner=runner), chunk=1, limit=1)
    assert len(runner.prompts) == 1


def test_one_liners_needs_the_ai_step(paths: Paths) -> None:
    run_full(paths, make_env(no_ai=True))
    with pytest.raises(ValueError, match="AI step"):
        run_one_liners(paths, make_env(no_ai=True))


def test_one_liners_stops_when_the_ai_goes_unavailable(paths: Paths) -> None:
    _without_one_liners(paths)
    runner = FakeRunner(error="claude CLI not found (claude)")
    log: list[str] = []
    assert run_one_liners(paths, make_env(runner=runner, log=log), chunk=1) is None
    assert len(runner.prompts) == 1
    assert any(line.startswith("warning:") for line in log)


def test_a_light_run_shows_the_setup_warnings(paths: Paths) -> None:
    run_full(paths, make_env())
    env = make_env()
    env.setup_warnings = ["local/models.toml: invalid TOML; using the built-in models"]
    pipeline.run_light(paths, env)
    assert env.setup_warnings[0] in site_data(paths)["warnings"]


def test_a_tripped_main_guard_keeps_the_one_liner_runner_off() -> None:
    def broken(prompt: str, **options: object) -> str:
        raise RunnerError("claude: usage limit")

    main = GuardedRunner(broken)
    for _ in range(2):
        with pytest.raises(RunnerError):
            main("x", step="one-liner")
    lines = FakeRunner()
    env = replace(make_env(runner=FakeRunner()), one_liner_runner=lines)
    assert pipeline._one_liner_ai(env, main) is main  # the reason carries over, no new budget
    assert pipeline._one_liner_ai(env, GuardedRunner(FakeRunner())) is not main
    off = GuardedRunner(None)  # --no-ai: the main guard is off, not tripped
    assert pipeline._one_liner_ai(env, off).available


def test_a_full_run_whose_ai_failed_sends_no_one_liner_calls(paths: Paths) -> None:
    def broken(prompt: str, **options: object) -> str:
        raise RunnerError("claude: usage limit")

    run_full(paths, make_env(runner=FakeRunner()))  # profiles to write lines for
    lines = FakeRunner()  # a new model: every line is due again
    env = replace(make_env(runner=broken), one_liner_runner=lines, one_liner_model="opus")
    run_full(paths, env)
    assert lines.prompts == []


def test_a_tripped_one_liner_guard_stops_the_later_ai_steps(paths: Paths) -> None:
    """A claude that stops answering during the one-liners trips the main guard too, so the
    digest after them sends no calls and the warning names the reason."""
    run_full(paths, make_env(runner=FakeRunner()))
    main, lines = FakeRunner(), FakeRunner(error="claude: command not found")
    env = replace(make_env(runner=main), one_liner_runner=lines, one_liner_model="sonnet")
    run_full(paths, env)
    assert lines.kinds() == ["one-liners"] and "digest" not in main.kinds()
    assert any("claude: command not found" in w for w in site_data(paths)["warnings"])
    main, lines = FakeRunner(), FakeRunner(error="claude: command not found")
    env = replace(make_env(runner=main), one_liner_runner=lines, one_liner_model="haiku")
    run_profiles(paths, env, budget=10)
    assert lines.kinds() == ["one-liners"] and "digest" not in main.kinds()


def test_carry_trip_copies_only_a_tripped_separate_guard() -> None:
    def broken(prompt: str, **options: object) -> str:
        raise RunnerError("claude: command not found")

    main, lines = GuardedRunner(FakeRunner()), GuardedRunner(broken)
    pipeline._carry_trip(lines, main)
    assert main.available  # the one-liner guard has not tripped yet
    with pytest.raises(RunnerError):
        lines("x", step="one-liner")
    pipeline._carry_trip(lines, main)
    assert main.reason == "claude: command not found"
    off = GuardedRunner(None)
    pipeline._carry_trip(off, main)  # a disabled runner is not a trip
    pipeline._carry_trip(main, main)
    assert main.reason == "claude: command not found"


def test_carry_trip_carries_a_started_failure_streak() -> None:
    """One failed one-liner call counts toward the main guard's streak, so the next failing
    AI call trips it, as when the two steps shared one guard."""

    def hung(prompt: str, **options: object) -> str:
        raise RunnerError("claude timed out")

    main, lines = GuardedRunner(hung), GuardedRunner(hung)
    with pytest.raises(RunnerError):
        lines("x", step="one-liner")
    assert lines.available  # one failure: the one-liner guard has not tripped
    pipeline._carry_trip(lines, main)
    assert main.available
    with pytest.raises(RunnerError):
        main("y", step="one-liner")
    assert main.reason == "claude timed out"
    with pytest.raises(RunnerError, match="AI unavailable"):
        main("z", step="one-liner")


def test_carry_trip_ignores_a_reset_streak() -> None:
    """A one-liner failure followed by a success leaves no streak to carry."""
    answers = iter([RunnerError("claude timed out"), "ok"])

    def flaky(prompt: str, **options: object) -> str:
        answer = next(answers)
        if isinstance(answer, RunnerError):
            raise answer
        return answer

    def hung(prompt: str, **options: object) -> str:
        raise RunnerError("claude timed out")

    main, lines = GuardedRunner(hung), GuardedRunner(flaky)
    with pytest.raises(RunnerError):
        lines("x", step="one-liner")
    lines("y", step="one-liner")
    pipeline._carry_trip(lines, main)
    with pytest.raises(RunnerError):
        main("z", step="one-liner")
    assert main.available


def test_a_hung_one_liner_batch_costs_the_digest_one_call(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """claude hanging from the one-liner step on: one failed one-liner batch plus one failed
    digest call trip the guard, not one plus two."""
    run_full(paths, make_env(runner=FakeRunner()))
    monkeypatch.setattr(pipeline, "digest_people", partial(pipeline.digest_people, batch_size=1))
    main = FakeRunner()

    def hang(prompt: str, **_options: object) -> None:
        main.error = "claude timed out"  # claude hangs from the one-liners on

    lines = FakeRunner(error="claude timed out", on_call=hang)
    env = replace(make_env(runner=main), one_liner_runner=lines, one_liner_model="sonnet")
    run_profiles(paths, env, budget=10)
    assert lines.kinds() == ["one-liners"]
    assert main.kinds().count("digest") == 1
