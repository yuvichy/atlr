"""``local/refresh-status.json``: the run record, the health line and the notification."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from atelier import refresh_health
from atelier.catalogue import Problem
from atelier.models import Coverage
from atelier.refresh_health import (
    REFRESH_FILE,
    failed_sources,
    last_good_start,
    notify_once,
    osascript_notify,
    source_of,
    summarize,
    tracked_run,
)

TZ = timezone(timedelta(hours=-6))
NOON = datetime(2026, 12, 19, 12, 0, tzinfo=TZ)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def write(path: Path, last: object = None, current: object = None, notified: object = None) -> None:
    path.write_text(
        json.dumps({"version": 1, "last": last, "current": current, "notified": notified})
    )


def ok_run(finished: datetime, **extra: object) -> dict[str, object]:
    return {"started": finished.isoformat(), "finished": finished.isoformat(), "ok": True} | extra


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "local" / REFRESH_FILE


class Clock:
    def __init__(self, *times: datetime) -> None:
        self.times = list(times)

    def __call__(self) -> datetime:
        return self.times.pop(0) if len(self.times) > 1 else self.times[0]


def test_no_file_or_junk_is_unknown(path: Path) -> None:
    assert summarize(path, NOON)["state"] == "unknown"
    path.parent.mkdir()
    for junk in ("not json", "[]", '{"version": 9}'):
        path.write_text(junk)
        assert summarize(path, NOON)["text"] == "no refresh recorded yet"
    write(path, last="x", current=3, notified=4)
    assert summarize(path, NOON)["state"] == "unknown"


def test_fresh_today_says_when_and_next(path: Path) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(19, 9, 2)))
    got = summarize(path, NOON)
    assert got["state"] == "fresh"
    assert got["text"] == "refreshed today 9:02am · next 9:00am tomorrow"
    assert got["detail"] == "" and got["key"] == ""


def test_fresh_yesterday_before_and_after_the_hour(path: Path) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(18, 21, 30)))
    assert summarize(path, at(19, 7))["text"] == "refreshed yesterday 9:30pm · next 9:00am today"
    assert summarize(path, at(19, 9, 30))["text"] == "refreshed yesterday 9:30pm · next due now"


def test_fresh_lists_failed_sources_and_waiting_pages(path: Path) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(19, 9), sources_failed=1, needs_human=2))
    assert summarize(path, NOON)["detail"] == "1 source failed; 2 pages need a human click."
    write(path, ok_run(at(19, 9), sources_failed=3, needs_human=1))
    assert summarize(path, NOON)["detail"] == "3 sources failed; 1 page needs a human click."
    write(path, ok_run(at(19, 9), sources_failed=True, needs_human=-1))
    assert summarize(path, NOON)["detail"] == ""


def test_stale_after_36_hours(path: Path) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(16, 9)))
    got = summarize(path, NOON)
    assert got["state"] == "stale" and got["text"] == "not refreshed for 3 days"
    assert got["key"].startswith("stale:")
    write(path, ok_run(at(18, 9)))  # 51 hours? no: 27 hours before noon the 19th is fresh
    assert summarize(path, NOON)["state"] == "fresh"
    write(path, ok_run(at(17, 23)))  # 37 hours
    assert summarize(path, NOON)["state"] == "stale"


def test_failed_names_the_step_and_a_date_for_older_runs(path: Path) -> None:
    path.parent.mkdir()
    bad = ok_run(at(18, 9, 5)) | {"ok": False, "failed_step": "Profiles", "error": "OSError: x"}
    write(path, bad)
    got = summarize(path, NOON)
    assert got["state"] == "failed" and got["text"] == "last refresh failed at Profiles"
    assert "yesterday 9:05am" in got["detail"] and "OSError: x" in got["detail"]
    write(path, bad | {"failed_step": 7, "finished": at(10, 9).isoformat()})
    got = summarize(path, NOON)
    assert got["text"] == "last refresh failed" and "Dec 10" in got["detail"]


def test_bad_timestamps_count_as_no_record(path: Path) -> None:
    path.parent.mkdir()
    for bad in ("nope", 5, "2026-12-19T09:00:00"):  # no offset
        write(path, {"finished": bad, "ok": True})
        assert summarize(path, NOON)["state"] == "unknown"


def test_running_and_interrupted(path: Path) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(18, 9)), {"started": at(19, 11).isoformat(), "step": "Collect"})
    got = summarize(path, NOON)
    assert got["state"] == "running" and got["text"] == "refreshing now (Collect)"
    write(path, ok_run(at(18, 9)), {"started": at(19, 11).isoformat()})
    assert summarize(path, NOON)["text"] == "refreshing now"
    write(path, ok_run(at(18, 9)), {"started": at(19, 1).isoformat(), "step": "Profiles"})
    got = summarize(path, NOON)
    assert got["state"] == "failed" and got["text"] == "last refresh stopped during Profiles"
    assert got["key"].startswith("interrupted:")
    write(path, None, {"started": at(19, 1).isoformat()})
    assert summarize(path, NOON)["text"] == "last refresh stopped"
    # a current older than the last finish is stale bookkeeping
    write(path, ok_run(at(19, 10)), {"started": at(19, 9).isoformat()})
    assert summarize(path, NOON)["state"] == "fresh"


def test_tracked_run_records_success_with_counts(path: Path) -> None:
    sent: list[tuple[str, str]] = []
    with tracked_run(path, Clock(at(19, 9), at(19, 9, 2)), lambda t, m: sent.append((t, m))) as t:
        t.set_step("Collect")
        assert json.loads(path.read_text())["current"]["step"] == "Collect"
        t.sources_failed, t.needs_human = 2, 1
    data = json.loads(path.read_text())
    assert data["current"] is None
    assert data["last"] == {
        "started": at(19, 9).isoformat(),
        "finished": at(19, 9, 2).isoformat(),
        "ok": True,
        "failed_step": "",
        "error": "",
        "sources_failed": 2,
        "needs_human": 1,
        "problems": [],
    }
    assert sent == [] and not list(path.parent.glob("*.tmp"))


def test_the_last_good_refresh_says_when_it_began(path: Path) -> None:
    """A page saved before that has been read already, and no longer waits for you."""
    assert last_good_start(path) is None
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, ok_run(at(19, 9)))
    assert last_good_start(path) == at(19, 9)
    write(path, ok_run(at(19, 9), ok=False))
    assert last_good_start(path) is None


def test_tracked_run_records_failure_reraises_and_notifies_once(path: Path) -> None:
    sent: list[tuple[str, str]] = []
    with (
        pytest.raises(RuntimeError, match="boom"),
        tracked_run(path, Clock(at(19, 9), at(19, 9, 1)), lambda t, m: sent.append((t, m))) as t,
    ):
        t.set_step("Profiles")
        raise RuntimeError("boom")
    last = json.loads(path.read_text())["last"]
    assert last["ok"] is False and last["failed_step"] == "Profiles"
    assert last["error"] == "RuntimeError: boom"
    assert len(sent) == 1 and "failed at Profiles" in sent[0][1]
    assert notify_once(path, at(19, 9, 5), lambda t, m: sent.append((t, m))) is False
    assert len(sent) == 1


def test_what_a_run_could_not_use_is_said_until_a_run_finds_nothing_wrong(path: Path) -> None:
    sent: list[tuple[str, str]] = []

    def run(hour: int, *problems: Problem) -> None:
        clock = Clock(at(19, hour), at(19, hour, 1))
        with tracked_run(path, clock, lambda t, m: sent.append((t, m))) as t:
            t.problems += problems

    run(9, Problem("invented-club", "deadline must be a date"), Problem("feeds", "must be a table"))
    found = summarize(path, at(19, 9, 5))
    assert found["state"] == "fresh" and found["text"].startswith("refreshed today")
    assert found["problems"] == ["invented-club: deadline must be a date", "feeds: must be a table"]
    assert len(sent) == 1 and "invented-club: deadline must be a date" in sent[0][1]
    assert last_good_start(path) == at(19, 9)  # the refresh itself went well
    run(
        10, Problem("invented-club", "deadline must be a date"), Problem("feeds", "must be a table")
    )
    assert len(sent) == 1  # the same thing is not announced again every day
    run(11)
    assert summarize(path, at(19, 11, 5))["problems"] == [] and len(sent) == 1
    run(12, Problem("opportunities.toml", "not TOML: line 3"))  # the file's name is said once
    assert sent[1][1] == "To fix in opportunities.toml: not TOML: line 3"
    grant = Problem("grants.toml, kite", "url must be an https address")
    run(13, grant)
    assert sent[2][1] == "To fix in grants.toml, kite: url must be an https address"
    run(14, Problem("invented-club", "wrong"), grant)
    told = "To fix in opportunities.toml: invented-club: wrong. To fix in grants.toml, kite: url"
    assert sent[3][1].startswith(told)


@pytest.mark.parametrize("junk", [None, "x", [3], [{}], [{"id": 3}]])
def test_junk_problems_are_none(path: Path, junk: object) -> None:
    path.parent.mkdir()
    write(path, ok_run(at(19, 9)) | {"problems": junk})
    assert summarize(path, at(19, 9, 5))["problems"] == []


def test_tracked_run_without_notifier(path: Path) -> None:
    with pytest.raises(ValueError), tracked_run(path, Clock(at(19, 9)), None):
        raise ValueError("x")
    assert json.loads(path.read_text())["notified"] is None


def test_notify_once_for_stale_and_a_new_problem(path: Path) -> None:
    path.parent.mkdir()
    sent: list[tuple[str, str]] = []
    write(path, ok_run(at(15, 9)))
    assert notify_once(path, NOON, lambda t, m: sent.append((t, m))) is True
    assert notify_once(path, NOON + timedelta(hours=3), lambda t, m: sent.append((t, m))) is False
    write(path, ok_run(at(16, 9)), notified=json.loads(path.read_text())["notified"])
    assert notify_once(path, NOON, lambda t, m: sent.append((t, m))) is True
    assert len(sent) == 2 and "not refreshed" in sent[0][1]
    write(path, ok_run(at(19, 9)))
    assert notify_once(path, NOON, lambda t, m: sent.append((t, m))) is False


def test_osascript_passes_text_as_arguments(_no_real_notifications: list[list[str]]) -> None:
    osascript_notify("Title", 'say "hi" & quit')
    (cmd,) = _no_real_notifications
    assert cmd[0] == "osascript" and cmd[-2:] == ['say "hi" & quit', "Title"]
    assert not any("hi" in part for part in cmd[1:-2])
    assert refresh_health.REFRESH_FILE == "refresh-status.json"


# ---- failed sources: an empty faculty roster is a failure, not a silent ok -------------------


def test_an_empty_faculty_roster_counts_as_failed() -> None:
    coverage = [
        Coverage("Booth School of Business", "https://booth.example.edu/dir", "empty", 0, "x"),
        Coverage("Statistics", "https://stat.example.edu/people", "ok", 40, ""),
        Coverage("Club calendar: Placeholder Club", "https://luma.example/c", "empty", 0, ""),
        Coverage("Chemistry", "https://chem.example.edu/faculty", "skipped", 0, "manual"),
    ]
    directories = {"Booth School of Business", "Statistics", "Chemistry"}
    got = failed_sources(["OpenAlex: robotics"], coverage, directories)
    assert got == ["OpenAlex: robotics", "Booth School of Business (faculty list read empty)"]


def test_failed_sources_keeps_order_and_never_repeats_a_source() -> None:
    coverage = [Coverage("Booth School of Business", "https://b.example.edu", "empty", 0, "")]
    got = failed_sources(
        ["Booth School of Business", "OpenAlex: robotics"], coverage, {"Booth School of Business"}
    )
    assert got == ["Booth School of Business", "OpenAlex: robotics"]
    assert failed_sources([], [], set()) == []


def test_failed_sources_is_idempotent_over_its_own_output() -> None:
    coverage = [Coverage("Booth School of Business", "https://b.example.edu", "empty", 0, "")]
    once = failed_sources(["OpenAlex: robotics"], coverage, {"Booth School of Business"})
    assert failed_sources(once, coverage, {"Booth School of Business"}) == once
    assert source_of(once[-1]) == "Booth School of Business"
    assert source_of("OpenAlex: robotics") == "OpenAlex: robotics"
