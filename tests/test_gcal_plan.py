import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from atelier.cli import main
from atelier.gcal_plan import build_plan, event_key, read_ledger, record_applied

TODAY = date(2026, 12, 19)


def item(id_: str = "a", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id_,
        "title": f"Program {id_}",
        "deadline": "2027-01-10",
        "deadline_kind": "real",
        "source_urls": ["https://example.edu/a"],
        "rec_level": "red",
    }
    return {**base, **fields}


def test_key_is_stable_and_ignores_the_date() -> None:
    assert event_key("a") == event_key("a") != event_key("b")
    assert event_key("a").startswith("atlr-")
    assert event_key("a", "followup") != event_key("a")


def test_plan_creates_with_full_body() -> None:
    plan = build_plan([item()], None, {}, TODAY)
    assert plan["calendar"] == "atlr" and plan["update"] == [] and plan["delete"] == []
    (entry,) = plan["create"]
    ev = entry["event"]
    assert entry["key"] == event_key("a")
    assert ev["summary"] == "Program a deadline"
    assert ev["description"] == "Apply: https://example.edu/a\nStage: recommended, closing soon"
    assert ev["start"] == {"date": "2027-01-10", "timeZone": "America/Chicago"}
    assert ev["end"]["date"] == "2027-01-11"
    assert ev["reminders"]["useDefault"] is False
    assert ev["extendedProperties"]["private"]["atlrKey"] == entry["key"]


def test_plan_is_idempotent_then_updates_then_deletes() -> None:
    first = build_plan([item()], None, {}, TODAY)["create"][0]
    ledger = {first["key"]: {"google_event_id": "g1", "hash": first["hash"]}}
    quiet = build_plan([item()], None, ledger, TODAY)
    assert quiet["create"] == quiet["update"] == quiet["delete"] == []
    moved = build_plan([item(deadline="2027-02-01")], None, ledger, TODAY)
    assert moved["create"] == [] and moved["update"][0]["google_event_id"] == "g1"
    assert moved["update"][0]["key"] == first["key"]
    gone = build_plan([], None, ledger, TODAY)
    assert gone["delete"] == [{"key": first["key"], "google_event_id": "g1"}]


def test_ledger_and_record(tmp_path: Path) -> None:
    ledger = tmp_path / "gcal-sync.json"
    assert read_ledger(ledger) == {}
    applied = tmp_path / "applied.json"
    applied.write_text(
        json.dumps({"applied": [{"key": "k1", "google_event_id": "g", "hash": "h"}]}),
        encoding="utf-8",
    )
    assert record_applied(ledger, applied) == (1, 0)
    assert read_ledger(ledger) == {"k1": {"google_event_id": "g", "hash": "h"}}
    applied.write_text(json.dumps({"deleted": ["k1", "zz"]}), encoding="utf-8")
    assert record_applied(ledger, applied) == (0, 2)
    assert read_ledger(ledger) == {}


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"applied": "x"},
        {"applied": [{"key": "k"}]},
        {"applied": ["x"]},
        {"deleted": [1]},
    ],
)
def test_record_rejects_malformed(tmp_path: Path, payload: Any) -> None:
    applied = tmp_path / "a.json"
    applied.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        record_applied(tmp_path / "l.json", applied)
    assert not (tmp_path / "l.json").exists()


def test_damaged_ledger(tmp_path: Path) -> None:
    path = tmp_path / "l.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        read_ledger(path)


def test_cli_plan_and_record(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "root"
    (root / "site").mkdir(parents=True)
    (root / "local").mkdir()
    future = item(deadline="2999-01-10")
    (root / "site" / "data.json").write_text(json.dumps({"items": [future]}), encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--gcal-plan"]) == 0
    plan = json.loads(capsys.readouterr().out)
    (entry,) = plan["create"]
    applied = tmp_path / "applied.json"
    applied.write_text(
        json.dumps(
            {"applied": [{"key": entry["key"], "google_event_id": "g9", "hash": entry["hash"]}]}
        ),
        encoding="utf-8",
    )
    assert main(["--root", str(root), "calendar", "--gcal-record", str(applied)]) == 0
    assert "recorded 1 event" in capsys.readouterr().out
    assert main(["--root", str(root), "calendar", "--gcal-plan"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["create"] == again["update"] == again["delete"] == []
    # a damaged list deletes nothing in Google: the last good copy stands in, and that is said
    (root / "site" / "data.json").write_text("{", encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--gcal-plan"]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["delete"] == [] and "could not be read" in out.err
    # errors
    (root / "local" / "gcal-sync.json").write_text("[]", encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--gcal-plan"]) == 1
    assert main(["--root", str(root), "calendar", "--gcal-record", str(tmp_path / "no")]) == 1


def test_plan_has_a_follow_event_with_its_own_stable_key() -> None:
    person = {
        "id": "p",
        "type": "lab",
        "title": "Lab",
        "contact_name": "Azra Prof",
        "contact_email": "brumalt@uchicago.edu",
    }
    st = {"version": 2, "items": {"p": {"level": "emailed", "follow": "2027-01-05"}}}
    (entry,) = build_plan([person], st, {}, TODAY)["create"]
    assert entry["key"] == event_key("p", "follow") != event_key("p")
    assert entry["event"]["summary"] == "Follow up: Azra Prof"
    assert entry["event"]["start"]["date"] == "2027-01-05"
    assert "Email: brumalt@uchicago.edu" in entry["event"]["description"]
    moved = {"version": 2, "items": {"p": {"level": "emailed", "follow": "2027-01-08"}}}
    ledger = {entry["key"]: {"google_event_id": "g", "hash": entry["hash"]}}
    plan = build_plan([person], moved, ledger, TODAY)
    assert [u["key"] for u in plan["update"]] == [entry["key"]]
    done = {"version": 2, "items": {"p": {"level": "replied"}}}
    assert [d["key"] for d in build_plan([person], done, ledger, TODAY)["delete"]] == [entry["key"]]


def test_an_exact_deadline_time_is_a_timed_google_event() -> None:
    at = "2027-01-10T17:00:00-05:00"
    plan = build_plan(
        [item(assessment={"deadline_at": at, "deadline_note": "5:00 PM ET"})], None, {}, TODAY
    )
    ev = plan["create"][0]["event"]
    assert ev["start"] == {"dateTime": "2027-01-10T22:00:00+00:00", "timeZone": "UTC"}
    assert ev["end"] == {"dateTime": "2027-01-10T22:15:00+00:00", "timeZone": "UTC"}
    assert ev["description"].endswith("Deadline time: 5:00 PM ET")
    all_day = build_plan([item()], None, {}, TODAY)["create"][0]
    assert all_day["hash"] != plan["create"][0]["hash"]


def test_a_follow_up_for_an_item_with_an_exact_time_stays_all_day() -> None:
    exact = {"deadline_at": "2027-01-10T17:00:00-05:00"}
    brumalt = item("p", type="lab", contact_name="Azra Prof", assessment=exact)
    st = {
        "version": 2,
        "items": {"p": {"level": "emailed", "follow": "2027-01-05"}, "q": {"star": True}},
    }
    plan = build_plan([brumalt, item("q", assessment=exact)], st, {}, TODAY)
    by_key = {e["key"]: e["event"] for e in plan["create"]}
    assert by_key[event_key("p", "follow")]["start"] == {
        "date": "2027-01-05",
        "timeZone": "America/Chicago",
    }
    assert by_key[event_key("q")]["start"]["dateTime"] == "2027-01-10T22:00:00+00:00"


def test_what_is_in_has_no_reminder_in_google_either() -> None:
    items = [item("a"), item("b")]
    st = {"version": 2, "items": {"a": {"app": "applied"}, "b": {"star": True}}}
    plan = build_plan(items, st, {}, TODAY)
    by_key = {e["key"]: e["event"]["reminders"] for e in plan["create"]}
    assert by_key[event_key("a")] == {"useDefault": False, "overrides": []}
    # 9:00 a week before and the day before, in minutes before the day begins
    popups = [{"method": "popup", "minutes": m} for m in (6 * 1440 + 900, 900)]
    assert by_key[event_key("b")] == {"useDefault": False, "overrides": popups}


def test_google_reminds_of_what_is_yours_and_not_of_a_recommendation() -> None:
    timed = item("t", assessment={"deadline_at": "2027-01-10T23:59:00-12:00"})
    st = {"version": 2, "items": {"t": {"star": True}}}
    plan = build_plan([timed, item("r", rec_level="red")], st, {}, TODAY)
    by_key = {e["key"]: e["event"] for e in plan["create"]}
    assert by_key[event_key("r")]["reminders"]["overrides"] == []
    end = datetime.fromisoformat("2027-01-10T23:59:00-12:00")
    mornings = [datetime(2027, 1, d, 9).astimezone() for d in (3, 9, 10)]
    said = [o["minutes"] for o in by_key[event_key("t")]["reminders"]["overrides"]]
    assert said == [round((end - m).total_seconds() / 60) for m in mornings]


def test_a_grant_for_the_trip_is_planned_too() -> None:
    grant = {"name": "Kite Fund", "url": "https://kites.example.edu/", "by": "2027-01-20"}
    state = {"items": {"a": {"star": True}}}
    plan = build_plan([item(rec_level=None, worth={"grant": grant})], state, {}, TODAY)
    said = {e["key"]: e["event"]["summary"] for e in plan["create"]}
    assert said[event_key("a", "grant")] == "Program a: apply for Kite Fund"
    assert len(said) == 2
