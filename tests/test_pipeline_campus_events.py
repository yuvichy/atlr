"""Campus and club events in the full run and the light refresh: one read of the UChicago
events calendar shared with the talks, Blueprint's RSS and a club iCal calendar."""

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import TODAY, Web, items_by_title, make_env, make_web, setup_root, site_data

from atelier.collectors.campus_events import BLUEPRINT_RSS, BLUEPRINT_SOURCE, CALENDAR_SOURCE
from atelier.collectors.talks import SOURCE as TALKS_SOURCE
from atelier.collectors.talks import page_url
from atelier.pipeline import CAMPUS_LABEL, Paths, run_full, run_light

CLUB_URL = "https://club.example.org/feed.ics"
CLUB = "Club calendar: Example Club"
RULES = f"""
[campus_events]
window_days = 60
interests = ["robotics"]
drop_groups = ["Court Theatre"]

[campus_events.type_labels]
"Lectures-Seminars" = "seminar"

[[campus_events.types]]
slug = "info_session"
keywords = ["info session"]
always = true

[blueprint]
enabled = true

[[calendar]]
name = "Example Club"
url = "{CLUB_URL}"
keep_all = true
"""


def record(rid: int, title: str, day: date, group: str = "Physics") -> dict[str, object]:
    return {
        "id": rid,
        "title": title,
        "url": f"https://events.uchicago.edu/event/{rid}",
        "date_iso": f"{day.isoformat()}T16:00:00-06:00",
        "date_time": "4:00pm",
        "group_title": group,
        "event_types": ["Lectures-Seminars"],
    }


def rss(*titles: str, day: date = TODAY + timedelta(days=3)) -> str:
    stamp = f"{day.strftime('%a, %d %b %Y')} 23:00:00 GMT"
    items = "".join(
        f"<item><title>{t}</title><link>https://blueprint.uchicago.edu/event/{n}</link>"
        f'<start xmlns="events">{stamp}</start></item>'
        for n, t in enumerate(titles)
    )
    return f'<rss version="2.0"><channel><title>x</title>{items}</channel></rss>'


def ics(*titles: str, day: date = TODAY + timedelta(days=4)) -> str:
    events = "".join(
        f"BEGIN:VEVENT\r\nUID:u{n}\r\nDTSTART:{day.strftime('%Y%m%d')}T230000Z\r\n"
        f"SUMMARY:{t}\r\nEND:VEVENT\r\n"
        for n, t in enumerate(titles)
    )
    return f"BEGIN:VCALENDAR\r\n{events}END:VCALENDAR\r\n"


TALK = record(
    1, "CS Colloquium: Azra Example (UChicago) on machine learning", TODAY + timedelta(10)
)
SEMINAR = record(2, "Robotics seminar", TODAY + timedelta(days=12))
PLAY = record(3, "Machine learning, the play", TODAY + timedelta(days=5), "Court Theatre")
INFO = record(4, "Summer program info session", TODAY + timedelta(days=6), "College")


def web_with(
    records: list[dict[str, object]] | None = None,
    blueprint: str | None = None,
    club: str | None = None,
    today: date = TODAY,
) -> Web:
    web = make_web()
    if records is not None:
        body = json.dumps({"meta": {"total_pages": 1}, "data": records})
        web.pages[page_url(today, 1).split("?")[0]] = (200, body)
    if blueprint is not None:
        web.pages[BLUEPRINT_RSS] = (200, blueprint)
    if club is not None:
        web.pages[CLUB_URL] = (200, club)
    return web


def full_web(today: date = TODAY) -> Web:
    return web_with(
        [TALK, SEMINAR, PLAY, INFO],
        rss("Machine learning club meeting", "Knitting circle"),
        ics("Club social"),
        today,
    )


def feeds(paths: Paths, *, talks: bool = True) -> None:
    flags = f"uchicago_events = {'true' if talks else 'false'}\ncampus_events = true\n"
    paths.opportunities.write_text("[feeds]\n" + flags, encoding="utf-8")


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    paths = setup_root(tmp_path / "root")
    feeds(paths)
    paths.events.write_text(RULES, encoding="utf-8")
    return paths


def calendar_reads(web: Web) -> int:
    return sum("events.uchicago.edu/live/json" in u for u in web.requests)


def test_full_run_lists_matching_events_once_beside_the_talks(paths: Paths) -> None:
    web = full_web()
    run_full(paths, make_env(web=web))
    assert calendar_reads(web) == 1  # the talks and the events share one read
    items = items_by_title(paths)
    talk = items[TALK["title"]]  # type: ignore[index]
    assert talk["sources"] == [TALKS_SOURCE]  # a talk, not also a campus event
    seminar = items["Robotics seminar"]
    assert seminar["category"] == "campus_event" and seminar["opp_type"] == "seminar"
    assert seminar["sources"] == [CALENDAR_SOURCE] and seminar["type"] == "event"
    assert items["Summer program info session"]["opp_type"] == "info_session"
    assert "Machine learning, the play" not in items  # Court Theatre is dropped
    assert items["Machine learning club meeting"]["sources"] == [BLUEPRINT_SOURCE]
    assert "Knitting circle" not in items
    assert items["Club social"]["sources"] == [CLUB]  # keep_all
    rows = {c["unit"]: c for c in site_data(paths)["coverage"]}
    assert rows[CALENDAR_SOURCE]["status"] == "ok" and rows[CLUB]["status"] == "ok"
    assert rows[BLUEPRINT_SOURCE]["note"].startswith("1 of 2 events kept")


def test_a_failed_source_keeps_its_events_and_past_ones_go(paths: Paths) -> None:
    run_full(paths, make_env(web=full_web()))
    later = TODAY + timedelta(days=1)
    web = web_with([TALK, INFO], rss("Machine learning club meeting"), None, later)
    run_full(paths, make_env(web=web, today=later))  # the club calendar answers 404
    data = site_data(paths)
    assert CLUB in data["failed"]
    items = items_by_title(paths)
    assert "Club social" in items  # carried over
    assert "Robotics seminar" not in items  # no longer listed
    after = TODAY + timedelta(days=5)
    run_full(paths, make_env(web=web_with([], rss(), ics(), after), today=after))
    items = items_by_title(paths)
    assert "Club social" not in items and "Machine learning club meeting" not in items


def test_light_refresh_replaces_events_per_source(paths: Paths) -> None:
    run_full(paths, make_env(web=full_web()))
    later = TODAY + timedelta(days=1)
    web = web_with([TALK, record(9, "Robotics workshop", later + timedelta(3))], None, None, later)
    run_light(paths, make_env(web=web, today=later))
    items = items_by_title(paths)
    assert items["Robotics workshop"]["new"] is True
    assert "Robotics seminar" not in items  # the calendar was read: replaced
    assert "Club social" in items and "Machine learning club meeting" in items  # failed: kept
    assert BLUEPRINT_SOURCE in site_data(paths)["failed"]


@pytest.mark.parametrize("refresh", [run_full, run_light])
def test_an_event_that_was_moved_keeps_its_marks(paths: Paths, refresh: Any) -> None:
    """Its id has its date in it: the star stayed on the old one, or on nothing, and the reminder came
    for the old date."""
    run_full(paths, make_env(web=full_web()))
    old = items_by_title(paths)["Robotics seminar"]
    later = TODAY + timedelta(days=1)
    sooner = record(2, "Robotics seminar", TODAY + timedelta(days=8))
    refresh(paths, make_env(web=web_with([TALK, sooner], today=later), today=later))
    found = [i for i in site_data(paths)["items"] if i["title"] == "Robotics seminar"]
    assert [i["deadline"] for i in found] == [str(TODAY + timedelta(days=8))]
    assert found[0]["id"] != old["id"] and old["id"] in found[0]["former_ids"]
    assert found[0]["new"] is False and found[0]["first_seen"] == old["first_seen"]


@pytest.mark.parametrize("refresh", [run_full, run_light])
def test_a_starred_event_that_is_missing_once_and_comes_back_moved_keeps_its_star(
    paths: Paths, refresh: Any
) -> None:
    run_full(paths, make_env(web=full_web()))
    old = items_by_title(paths)["Robotics seminar"]["id"]
    paths.tracking.write_text(json.dumps({"version": 2, "items": {old: {"star": True}}}))
    day = TODAY + timedelta(days=1)
    refresh(paths, make_env(web=web_with([TALK], today=day), today=day))
    kept = items_by_title(paths)["Robotics seminar"]
    assert (kept["id"], kept["deadline_kind"], kept["status"]) == (old, "unconfirmed", "active")
    day = TODAY + timedelta(days=2)
    moved = record(2, "RESCHEDULED: Robotics seminar", TODAY + timedelta(days=8))
    refresh(paths, make_env(web=web_with([TALK, moved], today=day), today=day))
    found = [i for i in site_data(paths)["items"] if "Robotics seminar" in i["title"]]
    assert [i["deadline"] for i in found] == [str(TODAY + timedelta(days=8))]
    assert old in found[0]["former_ids"]


def test_light_refresh_keeps_everything_when_the_calendar_fails(paths: Paths) -> None:
    run_full(paths, make_env(web=full_web()))
    later = TODAY + timedelta(days=1)
    run_light(paths, make_env(web=web_with(None, rss(), ics(), later), today=later))
    failed = site_data(paths)["failed"]
    assert TALKS_SOURCE in failed and CALENDAR_SOURCE in failed
    items = items_by_title(paths)
    assert "Robotics seminar" in items and TALK["title"] in items


def test_campus_events_alone_still_read_the_calendar(paths: Paths) -> None:
    feeds(paths, talks=False)
    run_full(paths, make_env(web=full_web()))
    items = items_by_title(paths)
    rows = {c["unit"] for c in site_data(paths)["coverage"]}
    assert TALKS_SOURCE not in rows and CALENDAR_SOURCE in rows
    # without talks the colloquium is an ordinary campus event (it matches machine learning)
    assert items[TALK["title"]]["sources"] == [CALENDAR_SOURCE]  # type: ignore[index]


def test_a_broken_config_keeps_last_runs_events(paths: Paths) -> None:
    run_full(paths, make_env(web=full_web()))
    paths.events.write_text("[campus_events]\nwindow_days = 0\n", encoding="utf-8")
    later = TODAY + timedelta(days=1)
    run_full(paths, make_env(web=full_web(later), today=later))
    assert CAMPUS_LABEL in site_data(paths)["failed"]
    items = items_by_title(paths)
    assert "Club social" in items and "Robotics seminar" in items
    run_light(paths, make_env(web=full_web(later), today=later))
    assert "Club social" in items_by_title(paths)


def test_without_any_rules_file_only_interests_count(paths: Paths) -> None:
    paths.events.unlink()
    (paths.fit).write_text('[fit.interests]\n"robots" = ["robotics"]\n', encoding="utf-8")
    web = full_web()
    run_full(paths, make_env(web=web))
    items = items_by_title(paths)
    assert "Robotics seminar" in items  # from fit.toml
    assert "Summer program info session" not in items  # no types without rules
    assert not any(BLUEPRINT_RSS in u or CLUB_URL in u for u in web.requests)


def test_the_shipped_example_is_used_without_a_copy(paths: Paths) -> None:
    paths.events.unlink()
    paths.events_example.write_text(RULES.replace("Example Club", "Shipped Club"), encoding="utf-8")
    paths.fit.write_text("[fit]\nenabled = 7\n", encoding="utf-8")  # broken: ignored here
    run_full(paths, make_env(web=full_web()))
    items = items_by_title(paths)
    assert items["Club social"]["sources"] == ["Club calendar: Shipped Club"]
    assert "Robotics seminar" in items  # the example's own interests


def test_a_crash_in_the_collector_is_contained(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_full(paths, make_env(web=full_web()))

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr("atelier.pipeline.collect_events", boom)
    later = TODAY + timedelta(days=1)
    run_full(paths, make_env(web=full_web(later), today=later))
    assert CAMPUS_LABEL in site_data(paths)["failed"]
    assert "Club social" in items_by_title(paths)
