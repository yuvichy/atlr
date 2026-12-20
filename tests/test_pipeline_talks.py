"""Upcoming talks from the UChicago events calendar in the full run and the light refresh."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from pipeline_world import TODAY, Web, items_by_title, make_env, make_web, setup_root, site_data

from atelier.collectors.talks import SOURCE, page_url
from atelier.pipeline import FULL_STEPS, LIGHT_STEPS, Paths, run_full, run_light

FEEDS_ON = "[feeds]\nuchicago_events = true\n"


def record(rid: int, title: str, day: date, description: str = "") -> dict[str, object]:
    return {
        "id": rid,
        "title": title,
        "url": f"https://events.uchicago.edu/event/{rid}",
        "date_iso": f"{day.isoformat()}T16:00:00-06:00",
        "date_time": "4:00pm",
        "location": "Eckhart 133",
        "group_title": "Department of Computer Science",
        "description": description,
    }


def feed_web(today: date, *records: dict[str, object]) -> Web:
    web = make_web()
    body = json.dumps({"meta": {"total_pages": 1}, "data": list(records)})
    web.pages[page_url(today, 1).split("?")[0]] = (200, body)
    return web


TALK = record(1, "CS Colloquium: Azra Example (UChicago)", TODAY + timedelta(days=10))
HOSTED = record(2, "Visitor talk", TODAY + timedelta(days=11), "<p>Host: Azra Example</p>")
TALK_TITLE = "CS Colloquium: Azra Example (UChicago)"


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    paths.opportunities.write_text(FEEDS_ON, encoding="utf-8")
    return paths


def test_full_run_links_talks_to_their_speakers(paths: Paths) -> None:
    log: list[str] = []
    run_full(paths, make_env(web=feed_web(TODAY, TALK, HOSTED), log=log))
    assert log == list(FULL_STEPS)
    assert log.index("collect: UChicago talks and campus events") + 1 == log.index(
        "enrich: connections"
    )
    items = items_by_title(paths)
    talk = items[TALK_TITLE]
    assert talk["type"] == "event" and talk["speakers"] == ["Azra Example"]
    assert talk["deadline_kind"] == "real" and talk["sources"] == [SOURCE]
    assert "Visitor talk" not in items  # Azra only hosts it
    assert talk["id"] in items["Azra Example"]["extras"]["talks"]
    rows = {c["unit"]: c for c in site_data(paths)["coverage"]}
    assert rows[SOURCE]["status"] == "ok" and rows[SOURCE]["people"] == 1


def test_a_failed_read_keeps_talks_and_past_ones_go(paths: Paths) -> None:
    run_full(paths, make_env(web=feed_web(TODAY, TALK)))
    talk_id = items_by_title(paths)[TALK_TITLE]["id"]
    later = TODAY + timedelta(days=1)
    run_full(paths, make_env(web=make_web(), today=later))  # calendar answers 404
    data = site_data(paths)
    assert SOURCE in data["failed"]
    assert {c["unit"]: c["status"] for c in data["coverage"]}[SOURCE] == "failed"
    items = items_by_title(paths)
    assert items[TALK_TITLE]["id"] in items["Azra Example"]["extras"]["talks"]
    after = TODAY + timedelta(days=11)
    run_full(paths, make_env(web=feed_web(after), today=after))
    items = items_by_title(paths)
    assert TALK_TITLE not in items and talk_id not in items["Azra Example"]["extras"]["talks"]


def test_a_talk_no_longer_listed_is_dropped(paths: Paths) -> None:
    run_full(paths, make_env(web=feed_web(TODAY, TALK)))
    later = TODAY + timedelta(days=1)
    run_full(paths, make_env(web=feed_web(later), today=later))
    assert TALK_TITLE not in items_by_title(paths)


def test_light_refresh_replaces_talks(paths: Paths) -> None:
    run_full(paths, make_env(web=feed_web(TODAY, TALK)))
    later = TODAY + timedelta(days=1)
    moved = record(3, "Azra Example: new date", TODAY + timedelta(days=20))
    log: list[str] = []
    run_light(paths, make_env(web=feed_web(later, moved), today=later, log=log))
    assert log == list(LIGHT_STEPS)
    items = items_by_title(paths)
    assert TALK_TITLE not in items
    assert items["Azra Example: new date"]["new"] is True
    talks = items["Azra Example"]["extras"]["talks"]
    assert items["Azra Example: new date"]["id"] in talks and len(talks) == 2  # + the world's talk


def test_light_refresh_keeps_talks_when_the_calendar_fails(paths: Paths) -> None:
    run_full(paths, make_env(web=feed_web(TODAY, TALK)))
    later = TODAY + timedelta(days=1)
    run_light(paths, make_env(web=make_web(), today=later))
    assert SOURCE in site_data(paths)["failed"]
    items = items_by_title(paths)
    assert items[TALK_TITLE]["id"] in items["Azra Example"]["extras"]["talks"]


def test_feed_off_means_no_request(paths: Paths) -> None:
    paths.opportunities.write_text("", encoding="utf-8")
    web = feed_web(TODAY, TALK)
    run_full(paths, make_env(web=web))
    run_light(paths, make_env(web=web, today=TODAY + timedelta(days=1)))
    assert not any("events.uchicago.edu" in u for u in web.requests)
