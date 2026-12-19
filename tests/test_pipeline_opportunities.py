"""The opportunity catalogue and its page check in the full run and the light refresh."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import TODAY, Web, items_by_title, make_env, make_web, setup_root, site_data

from atelier.catalogue import SOURCE_NAME, entry_id
from atelier.collectors.page_check import LABEL as PAGE_CHECK_LABEL
from atelier.pipeline import FULL_STEPS, LIGHT_STEPS, Paths, run_full, run_light
from atelier.state import load_state, save_dismissed

CATALOGUE = """
[page_check]
budget = 5
interval_days = 7

[[opportunity]]
id = "fake-safety-fellowship"
ref = "1.1"
name = "Fake Safety Fellowship"
organisation = "Fake Org"
category = "ai_safety"
kind = "position"
url = "https://safety.example.org/apply"
description = "Mentored research"
eligibility = "18+"
first_year = "yes"
status = "open"
track = "stable"
verified = 2026-12-01
deadline = 2027-01-10
deadline_kind = "real"
fields = ["Kite safety"]

[[opportunity]]
id = "fake-flyout"
ref = "2.1"
name = "Fake Trading Flyout"
organisation = "Fake Capital"
category = "industry"
kind = "position"
url = "https://capital.example.org/flyout"
description = "Four days in New York"
eligibility = "First-years"
first_year = "yes"
status = "next_year"
track = "listing"
verified = 2026-12-01
cadence = "every spring"
"""

SAFETY_URL = "https://safety.example.org/apply"


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    paths.opportunities.write_text(CATALOGUE, encoding="utf-8")
    return paths


def test_paths_name_the_catalogue_files(tmp_path: Path) -> None:
    paths = Paths.under(tmp_path)
    assert paths.opportunities == tmp_path / "opportunities.toml"
    assert paths.recommend == tmp_path / "local" / "recommend.toml"
    assert paths.fit == tmp_path / "local" / "fit.toml"
    assert paths.page_checks == tmp_path / "data" / "page_checks.json"


def test_full_run_loads_the_catalogue(paths: Paths) -> None:
    log: list[str] = []
    web = make_web()
    web.pages[SAFETY_URL] = (200, "<p>Apply by January 10, 2027</p>")
    run_full(paths, make_env(web=web, log=log))
    assert log == list(FULL_STEPS)
    assert "collect: opportunity catalogue" in log and "check: catalogue pages" in log

    items = items_by_title(paths)
    safety = items["Fake Safety Fellowship"]
    assert safety["id"] == entry_id("fake-safety-fellowship")
    assert safety["category"] == "ai_safety" and safety["first_year"] == "yes"
    assert safety["deadline"] == "2027-01-10" and safety["deadline_kind"] == "real"
    assert safety["verified"] == "2026-12-01" and safety["open_status"] == "open"
    assert safety["sources"] == [SOURCE_NAME] and safety["origin"] == "catalogue"
    assert safety["page_changed"] is None  # first read: a baseline, no change
    flyout = items["Fake Trading Flyout"]
    assert flyout["open_status"] == "next_year" and flyout["deadline"] is None
    assert flyout["cadence"] == "every spring"
    assert SOURCE_NAME not in site_data(paths)["failed"]
    # only the "stable" page was read, politely through the fetcher
    assert SAFETY_URL in web.requests and "https://capital.example.org/flyout" not in web.requests
    assert json.loads(paths.page_checks.read_text())["pages"][SAFETY_URL]["changed"] is None


def test_a_changed_official_page_is_flagged_on_a_later_run(paths: Paths) -> None:
    web = make_web()
    web.pages[SAFETY_URL] = (200, "<p>Apply by January 10, 2027</p>")
    run_full(paths, make_env(web=web))
    web.pages[SAFETY_URL] = (200, "<p>Apply by January 17, 2027</p>")
    later = TODAY + timedelta(days=8)
    run_full(paths, make_env(web=web, today=later))
    assert items_by_title(paths)["Fake Safety Fellowship"]["page_changed"] == later.isoformat()
    # the light refresh keeps showing the flag (from the saved checks; it fetches nothing)
    run_light(paths, make_env(web=web, today=later + timedelta(days=1)))
    assert items_by_title(paths)["Fake Safety Fellowship"]["page_changed"] == later.isoformat()


def test_no_catalogue_file_is_no_catalogue(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    run_full(paths, make_env())
    data = site_data(paths)
    assert SOURCE_NAME not in data["failed"]
    assert not any(i["origin"] == "catalogue" for i in data["items"])


@pytest.mark.parametrize("runs", [(run_full,), (run_light,), (run_light, run_full)])
def test_a_file_that_is_no_toml_keeps_the_last_good_catalogue(paths: Paths, runs: Any) -> None:
    run_full(paths, make_env())
    paths.opportunities.write_text("[[opportunity\nid = 3\n", encoding="utf-8")
    for n, run in enumerate(runs, 1):
        env = make_env(today=TODAY + timedelta(days=n))
        run(paths, env)
        (problem,) = env.problems
        assert problem.id == "opportunities.toml" and "not TOML" in problem.reason
        data = site_data(paths)
        assert SOURCE_NAME in data["failed"]
        assert [w for w in data["warnings"] if w.startswith(SOURCE_NAME)] == [
            f"{SOURCE_NAME}: {problem.line()}"
        ]
        kept = items_by_title(paths)
        assert "Fake Safety Fellowship" in kept and "Fake Trading Flyout" in kept
        assert kept["Fake Safety Fellowship"]["stale"] is False


def test_without_a_last_good_catalogue_its_items_are_kept(paths: Paths) -> None:
    run_full(paths, make_env())
    paths.opportunities.write_text("[[opportunity\n", encoding="utf-8")
    paths.good_opportunities.write_text("[[opportunity\n", encoding="utf-8")
    env = make_env(today=TODAY + timedelta(days=1))
    run_full(paths, env)
    (problem,) = env.problems
    assert problem.id == "opportunities.toml" and "ValueError" in problem.reason
    assert SOURCE_NAME in site_data(paths)["failed"]
    assert "Fake Safety Fellowship" in items_by_title(paths)  # carried over


@pytest.mark.parametrize("run", [run_full, run_light])
def test_a_broken_entry_leaves_out_only_itself(paths: Paths, run: Any) -> None:
    run_full(paths, make_env())
    before = items_by_title(paths)["Fake Safety Fellowship"]
    broken = CATALOGUE.replace("deadline = 2027-01-10", 'deadline = "soon"')
    paths.opportunities.write_text(
        broken.replace('"Four days in New York"', '"Five days in New York"'), encoding="utf-8"
    )
    env = make_env(today=TODAY + timedelta(days=1))
    run(paths, env)
    assert [p.line() for p in env.problems] == [
        "fake-safety-fellowship: deadline must be a date (YYYY-MM-DD)"
    ]
    items = items_by_title(paths)
    assert items["Fake Trading Flyout"]["description"] == "Five days in New York"  # it loaded
    kept = items["Fake Safety Fellowship"]  # as the last run knew it, and not called checked
    assert (kept["deadline"], kept["last_checked"]) == ("2027-01-10", before["last_checked"])
    assert kept["stale"] is False
    data = site_data(paths)
    assert SOURCE_NAME not in data["failed"]
    assert any("fake-safety-fellowship: deadline" in w for w in data["warnings"])


def test_a_light_refresh_of_the_corrected_file_ends_the_problem(paths: Paths) -> None:
    run_full(paths, make_env())
    paths.opportunities.write_text("[[opportunity\n", encoding="utf-8")
    run_full(paths, make_env(today=TODAY + timedelta(days=1)))
    assert SOURCE_NAME in site_data(paths)["failed"]
    paths.opportunities.write_text(CATALOGUE, encoding="utf-8")
    env = make_env(today=TODAY + timedelta(days=2))
    run_light(paths, env)
    data = site_data(paths)
    assert env.problems == [] and SOURCE_NAME not in data["failed"]
    assert not any(w.startswith(SOURCE_NAME) for w in data["warnings"])


def test_a_failed_page_check_does_not_stop_the_run(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: object, **_k: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr("atelier.pipeline.check_pages", broken)
    run_full(paths, make_env())
    data = site_data(paths)
    assert PAGE_CHECK_LABEL in data["failed"]
    assert "Fake Safety Fellowship" in items_by_title(paths)


def test_dismissing_a_catalogue_item_survives_runs(paths: Paths) -> None:
    save_dismissed(paths.dismissed, {entry_id("fake-safety-fellowship")})
    run_full(paths, make_env())
    assert items_by_title(paths)["Fake Safety Fellowship"]["status"] == "dismissed"


def test_the_light_refresh_picks_up_catalogue_edits(paths: Paths) -> None:
    log: list[str] = []
    run_full(paths, make_env())
    first = {i.title: i for i in load_state(paths.state, today=TODAY, warnings=[])}
    paths.opportunities.write_text(
        CATALOGUE.replace('status = "next_year"', 'status = "open"')
        .replace('cadence = "every spring"', 'deadline = 2027-01-31\ndeadline_kind = "real"')
        .replace("Mentored research", "Mentored research, now remote"),
        encoding="utf-8",
    )
    later = TODAY + timedelta(days=2)
    run_light(paths, make_env(today=later, log=log))
    assert log == list(LIGHT_STEPS)
    items = items_by_title(paths)
    assert items["Fake Trading Flyout"]["open_status"] == "open"
    assert items["Fake Trading Flyout"]["deadline"] == "2027-01-31"
    assert items["Fake Safety Fellowship"]["description"] == "Mentored research, now remote"
    assert (
        items["Fake Safety Fellowship"]["first_seen"]
        == first["Fake Safety Fellowship"].first_seen.isoformat()
    )


def test_the_light_refresh_adds_new_catalogue_entries(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    run_full(paths, make_env())
    paths.opportunities.write_text(CATALOGUE, encoding="utf-8")
    run_light(paths, make_env(today=TODAY + timedelta(days=1)))
    items = items_by_title(paths)
    assert items["Fake Safety Fellowship"]["new"] is True


def test_a_broken_catalogue_in_the_light_refresh(paths: Paths) -> None:
    run_full(paths, make_env())
    paths.opportunities.write_text("not toml [", encoding="utf-8")
    run_light(paths, make_env(today=TODAY + timedelta(days=1)))
    data = site_data(paths)
    assert SOURCE_NAME in data["failed"]
    assert "Fake Safety Fellowship" in items_by_title(paths)


RECOMMEND = """
[recommend]
red_days = 30
yellow_categories = ["industry"]
[recommend.topics]
"Kite safety" = ["kite safety"]

[[applications.chosen]]
entry = "fake-safety-fellowship"
kit = "2027-01-10-fake.md"

[[applications.chosen]]
entry = "not-in-the-catalogue"
"""


def test_the_site_gets_recommendations_and_seeded_applications(paths: Paths) -> None:
    paths.recommend.write_text(RECOMMEND.replace("red_days = 30", "red_days = 14"), "utf-8")
    run_full(paths, make_env())
    items = items_by_title(paths)
    safety = items["Fake Safety Fellowship"]
    assert safety["application"] is True and safety["stage"] == "not started"
    assert safety["kit"] == "2027-01-10-fake.md"
    assert safety["rec_level"] is None  # chosen, due in 24 days: already in To do
    assert items["Fake Trading Flyout"]["rec_level"] is None  # next year: watchlist only
    assert any("not-in-the-catalogue" in w for w in site_data(paths)["warnings"])
    # derived fields stay out of the state
    state = {i.title: i for i in load_state(paths.state, today=TODAY, warnings=[])}
    assert state["Fake Safety Fellowship"].application is False


def test_a_chosen_application_closing_soon_is_red(paths: Paths) -> None:
    paths.recommend.write_text(RECOMMEND, "utf-8")
    run_full(paths, make_env())
    safety = items_by_title(paths)["Fake Safety Fellowship"]
    assert safety["rec_level"] == "red"
    assert safety["rec_why"] == "your application · closes Jan 10"
    # the light refresh recomputes them too
    run_light(paths, make_env(today=TODAY + timedelta(days=1)))
    assert items_by_title(paths)["Fake Safety Fellowship"]["rec_level"] == "red"


def test_no_recommend_file_means_no_recommendations(paths: Paths) -> None:
    run_full(paths, make_env())
    safety = items_by_title(paths)["Fake Safety Fellowship"]
    assert safety["rec_level"] is None and safety["application"] is False
    assert "Recommendations" not in site_data(paths)["failed"]


def test_a_broken_recommend_file_is_a_failed_step(paths: Paths) -> None:
    paths.recommend.write_text("[recommend]\nred_days = -3\n", "utf-8")
    run_full(paths, make_env())
    data = site_data(paths)
    assert "Recommendations" in data["failed"]
    assert "Fake Safety Fellowship" in items_by_title(paths)


def test_every_opportunity_on_the_site_has_a_type(paths: Paths) -> None:
    paths.opportunities.write_text(
        CATALOGUE.replace(
            'category = "ai_safety"', 'category = "ai_safety"\nopp_type = "fellowship"'
        ),
        "utf-8",
    )
    run_full(paths, make_env())
    items = items_by_title(paths)
    assert items["Fake Safety Fellowship"]["opp_type"] == "fellowship"  # from the catalogue
    assert items["Quantum Fellowship"]["opp_type"] == "fellowship"  # inferred from the title
    assert items["Undated Grant"]["opp_type"] == "grant"
    assert items["Fake Trading Flyout"]["opp_type"] == "first_year_program"  # inferred
    assert items["Azra Example"]["opp_type"] is None  # people have none
    state = {i.title: i for i in load_state(paths.state, today=TODAY, warnings=[])}
    assert state["Quantum Fellowship"].opp_type is None  # inferred types stay out of the state


def test_types_are_inferred_without_a_catalogue(tmp_path: Path) -> None:
    paths = setup_root(tmp_path / "root")
    run_full(paths, make_env())
    assert items_by_title(paths)["Undated Grant"]["opp_type"] == "grant"


QUANTUM_ENTRY = """
[[opportunity]]
id = "quantum-fellowship"
ref = "3.99"
name = "Quantum Fellowship 2027"
organisation = "Fund Office"
category = "fellowship"
kind = "funding"
url = "https://fund.example.edu/quantum-fellowship"
description = "A fellowship"
eligibility = "Undergraduates"
first_year = "yes"
status = "open"
track = "listing"
verified = 2026-12-01
deadline = 2027-03-01
deadline_kind = "real"
"""


def test_copies_of_catalogued_programs_are_folded_and_counted(paths: Paths) -> None:
    paths.opportunities.write_text(CATALOGUE + QUANTUM_ENTRY, "utf-8")
    run_full(paths, make_env())
    data = site_data(paths)
    titles = [i["title"] for i in data["items"]]
    assert "Quantum Fellowship 2027" in titles and "Quantum Fellowship" not in titles
    (quantum,) = [i for i in data["items"] if i["title"] == "Quantum Fellowship 2027"]
    assert quantum["id"] == entry_id("quantum-fellowship")
    assert set(quantum["sources"]) == {SOURCE_NAME, "Fellowships"}
    (row,) = [c for c in data["coverage"] if c["unit"] == "Opportunity dedupe"]
    assert row["people"] == 1 and "1 copy" in row["note"]
    # a second run keeps one item (the parsed copy's old id is a former id)
    run_full(paths, make_env(today=TODAY + timedelta(days=1)))
    titles = [i["title"] for i in site_data(paths)["items"]]
    assert titles.count("Quantum Fellowship 2027") == 1 and "Quantum Fellowship" not in titles
    run_light(paths, make_env(today=TODAY + timedelta(days=2)))
    titles = [i["title"] for i in site_data(paths)["items"]]
    assert titles.count("Quantum Fellowship 2027") == 1 and "Quantum Fellowship" not in titles


def _feeds_web() -> Web:
    fixtures = Path(__file__).resolve().parent / "fixtures"
    web = make_web()
    for name in ("training", "events", "funding"):
        body = (fixtures / f"aisafety_{name}.json").read_text(encoding="utf-8")
        web.pages[f"https://aisafety.com/api/v1/{name}"] = (200, body)
    web.pages["https://aisafety.com/robots.txt"] = (
        200,
        "User-agent: *\nAllow: /api/v1\nDisallow: /api/\n",
    )
    return web  # jobs: 404


def test_the_aisafety_feeds_add_items_with_attribution(paths: Paths) -> None:
    paths.opportunities.write_text("[feeds]\naisafety = true\n" + CATALOGUE, "utf-8")
    log: list[str] = []
    run_full(paths, make_env(web=_feeds_web(), log=log))
    assert "collect: AISafety.com feeds" in log
    data = site_data(paths)
    titles = [i["title"] for i in data["items"]]
    assert "Quill Research Fellowship: Summer 2027" in titles and "Kestrel Microgrants" in titles
    # the Weekday and Weekend cohorts of one bootcamp are one item
    assert sum(t.startswith("Switch tracks into AI safety") for t in titles) == 1
    assert "AISafety.com jobs" in data["failed"]
    rows = {c["unit"]: c for c in data["coverage"]}
    assert "1 repeat listing of one program" in rows["Opportunity dedupe"]["note"]
    assert rows["AISafety.com training"]["people"] == 8
    assert "CC-BY" in rows["AISafety.com training"]["note"]
    # a failed feed's items from the last run are carried over, not dropped
    later = TODAY + timedelta(days=1)
    web = _feeds_web()
    del web.pages["https://aisafety.com/api/v1/funding"]
    run_full(paths, make_env(web=web, today=later))
    assert "Kestrel Microgrants" in items_by_title(paths)


def test_the_light_run_folds_repeat_listings_too(paths: Paths) -> None:
    paths.opportunities.write_text("[feeds]\naisafety = true\n" + CATALOGUE, "utf-8")
    run_full(paths, make_env(web=_feeds_web()))
    run_light(paths, make_env(web=_feeds_web(), today=TODAY + timedelta(days=1)))
    titles = [i["title"] for i in site_data(paths)["items"]]
    assert sum(t.startswith("Switch tracks into AI safety") for t in titles) == 1


def test_feeds_off_means_no_request(paths: Paths) -> None:
    web = _feeds_web()
    run_full(paths, make_env(web=web))
    assert not any("aisafety.com" in u for u in web.requests)


def test_a_crashing_feed_collector_marks_every_feed_failed(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: object, **_k: object) -> object:
        raise RuntimeError("boom")

    paths.opportunities.write_text("[feeds]\naisafety = true\n" + CATALOGUE, "utf-8")
    monkeypatch.setattr("atelier.pipeline.collect_aisafety", broken)
    run_full(paths, make_env())
    failed = site_data(paths)["failed"]
    assert "AISafety.com feeds" in failed and "AISafety.com training" in failed


FIT = """
[fit]
exclusions = ["trading"]
[fit.interests]
"Kite safety" = ["kite safety"]
"""


def test_the_site_gets_fit_tiers_and_the_config(paths: Paths) -> None:
    paths.fit.write_text(FIT, "utf-8")
    run_full(paths, make_env())
    data = site_data(paths)
    assert data["fit"]["rule"] == "rule-based"
    assert data["fit"]["exclusions"] == ["trading"]
    items = items_by_title(paths)
    assert items["Fake Safety Fellowship"]["fit_tier"] == "core"
    assert items["Fake Trading Flyout"]["fit_tier"] == "off-topic"


def test_no_fit_file_means_no_tiers(paths: Paths) -> None:
    run_full(paths, make_env())
    assert "fit" not in site_data(paths)
    assert items_by_title(paths)["Fake Safety Fellowship"]["fit_tier"] is None


def test_a_broken_fit_file_is_a_failed_step_and_the_site_still_builds(paths: Paths) -> None:
    paths.fit.write_text("[fit", "utf-8")
    run_full(paths, make_env())
    data = site_data(paths)
    assert "Fit tiers" in data["failed"]
    assert "fit" not in data


YELLOW_BY_FIT = """
[recommend]
red_days = 1
yellow_tiers = ["core"]
yellow_days = 30
[recommend.topics]
"Kite safety" = ["kite safety"]
"""


@pytest.mark.parametrize(("interest", "level"), [("kite safety", "yellow"), ("topology", None)])
def test_yellow_follows_the_fit_tier(paths: Paths, interest: str, level: str | None) -> None:
    paths.recommend.write_text(YELLOW_BY_FIT, "utf-8")
    paths.fit.write_text(f'[fit.interests]\n"Mine" = ["{interest}"]\n', "utf-8")
    run_full(paths, make_env())
    run_light(paths, make_env(today=TODAY + timedelta(days=1)))
    assert items_by_title(paths)["Fake Safety Fellowship"]["rec_level"] == level
