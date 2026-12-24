"""What the Mac app says, and when: its own rules (app/macos/Logic.swift) over days of a Mac that is on,
asleep or off, an app that is closed and a server that does not answer. ``app/macos/tests/simulate.swift``
plays macOS and shows nothing; the lists come from ``atelier.reminders`` as the server makes them."""

import json
import os
import random
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from atelier.reminders import LATE, closing, own, things

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="the Swift menu-bar app builds on macOS with swiftc only",
)

TEST_SH = Path(__file__).resolve().parent.parent / "app" / "macos" / "test.sh"
When = Callable[[datetime], Any]


@pytest.fixture(scope="module")
def simulator(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("simulator") / "simulate"
    env = {**os.environ, "ATLR_SIMULATOR": str(out)}
    done = subprocess.run([str(TEST_SH)], capture_output=True, text=True, check=False, env=env)
    assert done.returncode == 0, done.stderr
    return out


def at(text: str) -> datetime:
    """A moment on the clock here ("Jan 10 09:00", 2027 but for December)."""
    found = datetime.strptime(f"2027 {text}", "%Y %b %d %H:%M")
    return found.replace(year=2026 if found.month == 12 else 2027).astimezone()


def _moments(start: datetime, end: datetime, also: tuple[str, ...]) -> list[datetime]:
    """Every quarter of an hour, and every minute around 9:00 and the moments in ``also``."""
    out = set()
    now = start
    while now <= end:
        near = 8 * 60 + 50 <= now.hour * 60 + now.minute <= 9 * 60 + 10
        if near or now.minute % 15 == 0:
            out.add(now)
        now += timedelta(minutes=1)
    for text in also:
        out |= {at(text) + timedelta(minutes=m) for m in range(-2, 4)}
    return sorted(m for m in out if start <= m <= end)


class Play:
    """One story: ``said`` is what comes, as ("Jan 10 09:00", "Prize: Due today, Sun Jan 10")."""

    def __init__(self, simulator: Path, folder: Path) -> None:
        self.simulator, self.folder = simulator, folder

    def run(
        self,
        items: Any,
        marks: Any,
        start: str,
        end: str,
        *,
        manual: tuple[dict[str, Any], ...] = (),
        also: tuple[str, ...] = (),
        mac: When = lambda _: "on",
        app: When = lambda _: True,
        server: When = lambda _: True,
        saved: When = lambda _: False,
        cleared: When = lambda _: False,
        extra: dict[str, Any] | None = None,
    ) -> list[tuple[str, str]]:
        rows = []
        for now in _moments(at(start), at(end), also):
            row: dict[str, Any] = {
                "now": now.isoformat(timespec="seconds"),
                "mac": mac(now),
                "app": app(now),
                "saved": saved(now),
                "cleared": cleared(now),
            }
            if server(now) and app(now) and mac(now) == "on":
                given = items(now) if callable(items) else items
                state = {
                    "items": marks(now) if callable(marks) else marks,
                    "manual": list(manual),
                    **(extra or {}),
                }
                found = things(given, state, now)
                row["said"] = {
                    "own": own(found, now, back=LATE),
                    "closing": closing(found, now),
                    "summary": "daily",
                }
            rows.append(row)
        file = self.folder / "play.json"
        file.write_text(json.dumps(rows))
        done = subprocess.run(
            [str(self.simulator), str(file)], capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr
        out = []
        for line in done.stdout.splitlines():
            when, title, _, body = line.split(" | ")
            stamp = datetime.fromisoformat(when)
            out.append(
                (f"{stamp:%b} {stamp.day} {stamp:%H:%M}", f"{title}: {body}" if title else body)
            )
        return out


@pytest.fixture
def play(simulator: Path, tmp_path: Path) -> Play:
    return Play(simulator, tmp_path)


def program(id_: str = "Prize", deadline: str | None = "2027-01-10", **more: Any) -> dict[str, Any]:
    kind = "real" if deadline else "none"
    base = {"id": id_, "title": id_, "type": "funding", "status": "active"}
    return {**base, "deadline": deadline, "deadline_kind": kind, "worth": None, **more}


def closes(moment: str) -> dict[str, Any]:
    """A deadline with a stated hour, on the clock here."""
    when = at(moment)
    return {"deadline": when.date().isoformat(), "assessment": {"deadline_at": when.isoformat()}}


STAR = {"Prize": {"star": True}}
WEEK = ("Jan 3 09:00", "Prize: Due in 7 days, Sun Jan 10")
TWO = ("Jan 8 09:00", "Prize: Due in 2 days, Sun Jan 10")
TODAY = ("Jan 10 09:00", "Prize: Due today, Sun Jan 10")
OFFICE = {"id": "manual:a", "title": "Call the office", "kind": "other", "url": ""}


def after(moment: str, then: Any, before: Any = None) -> When:
    return lambda now: then if now > at(moment) else ({} if before is None else before)


def between(first: str, last: str, inside: Any, outside: Any) -> When:
    return lambda now: inside if at(first) <= now < at(last) else outside


# ---- the plain case, and what is finished -------------------------------------------------------


def test_three_times_and_no_more(play: Play) -> None:
    assert play.run([program()], STAR, "Jan 1 08:00", "Jan 12 12:00") == [WEEK, TWO, TODAY]


@pytest.mark.parametrize("told", [True, False])
def test_what_is_submitted_minutes_before_is_not_announced(play: Play, told: bool) -> None:
    """The page tells the app when it saves; without that the app asks the server before it speaks."""
    marks = after("Jan 10 08:53", {"Prize": {"star": True, "app": "applied"}}, STAR)
    saved = (lambda now: now == at("Jan 10 08:54")) if told else (lambda _: False)
    got = play.run([program()], marks, "Jan 1 08:00", "Jan 12 12:00", saved=saved)
    assert got == [WEEK, TWO]


# ---- once ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start", ["Dec 26 07:30", "Dec 26 08:00", "Dec 26 08:40", "Dec 26 10:07", "Dec 25 23:00"]
)
def test_a_first_start_says_what_is_due_today_once(play: Play, start: str) -> None:
    item = program(**closes("Dec 26 22:00"))
    (said,) = play.run([item], STAR, start, "Dec 26 23:00")
    assert said[1] == "Prize: Due today, Sat Dec 26, 10:00 PM"
    assert at("Dec 26 08:00") <= at(said[0]) <= at("Dec 26 10:15")


@pytest.mark.parametrize("starred", ["Jan 9 15:00", "Jan 9 20:00", "Jan 9 23:30", "Jan 10 07:10"])
def test_a_star_shortly_before_is_said_once_in_the_morning(play: Play, starred: str) -> None:
    got = play.run([program()], after(starred, STAR), "Jan 9 08:00", "Jan 12 12:00")
    assert got == [TODAY]


# ---- quiet hours --------------------------------------------------------------------------------


def test_nothing_comes_at_night(play: Play) -> None:
    many = [program(f"P{n}", f"2027-01-{10 + n // 3}") for n in range(12)]
    marks = {i["id"]: {"star": True} for i in many}
    got = play.run(many, marks, "Jan 9 21:00", "Jan 14 12:00")
    assert got and all(8 <= int(when[-5:-3]) < 22 for when, _ in got)
    assert max(sum(w == when for w, _ in got) for when, _ in got) <= 4


def test_what_you_type_in_for_tonight_comes_at_once_and_once(play: Play) -> None:
    typed = "Jan 9 23:00"

    def said(day: str) -> list[tuple[str, str]]:
        return play.run(
            [],
            after(typed, {"manual:a": {"due": day}}),
            "Jan 9 21:00",
            "Jan 11 12:00",
            manual=(OFFICE,),
            also=(typed,),
            saved=lambda now: now == at(typed) + timedelta(minutes=1),
        )

    # a date alone ends with its day: the morning is time enough
    assert said("2027-01-10") == [("Jan 10 09:00", "Call the office: Due today, Sun Jan 10")]
    assert said("2027-01-09") == [("Jan 9 23:01", "Call the office: Due today, Sat Jan 9")]


def test_what_was_missed_and_closes_before_the_morning_comes_at_night(play: Play) -> None:
    """The Mac was off on the last morning, and there is no other one: 9:00 would be too late."""
    item = program(**closes("Jan 11 06:59"))
    mac = between("Jan 10 00:30", "Jan 10 22:10", "off", "on")
    more: dict[str, Any] = {"mac": mac, "also": ("Jan 10 22:10",)}
    got = play.run([item], STAR, "Jan 8 08:00", "Jan 11 12:00", **more)
    assert got == [
        ("Jan 8 09:00", "Prize: Due in 3 days, Mon Jan 11, 6:59 AM"),
        ("Jan 10 22:10", "Prize: Due tomorrow, Mon Jan 11, 6:59 AM"),
    ]
    # a date alone ends with its day; and the server need not answer
    (_, said) = play.run([program()], STAR, "Jan 8 08:00", "Jan 11 12:00", **more)
    assert said == ("Jan 10 22:10", TODAY[1])
    server = lambda now: now < at("Jan 10 00:00")
    got = play.run([item], STAR, "Jan 8 08:00", "Jan 11 12:00", server=server, **more)
    assert got[1] == ("Jan 10 22:10", "Prize: Due tomorrow, Mon Jan 11, 6:59 AM")
    # on again when the deadline leaves a morning: that is time enough
    late = program(**closes("Jan 11 11:00"))
    got = play.run([late], STAR, "Jan 8 08:00", "Jan 11 12:00", **more)
    assert got[1] == ("Jan 11 08:00", "Prize: Due today, Mon Jan 11, 11:00 AM")


def test_a_night_deadline_after_your_own_date_has_its_last_morning(play: Play) -> None:
    """Your date is over at midnight, and the program closes at 3:00: not first said at midnight."""
    mark = {"Prize": {"star": True, "due": "2027-01-11"}}
    item = program(**closes("Jan 12 03:00"))
    got = play.run([item], mark, "Jan 9 08:00", "Jan 12 12:00", also=("Jan 12 00:00",))
    assert got == [
        ("Jan 9 09:00", "Prize: Due in 2 days, Mon Jan 11"),
        ("Jan 11 09:00", "Prize: Due today, Mon Jan 11"),
        ("Jan 11 09:00", "Prize: Due tomorrow, Tue Jan 12, 3:00 AM"),
    ]


@pytest.mark.parametrize("how", ["star", "date"])
def test_what_you_marked_within_the_hour_is_not_said_at_night(play: Play, how: str) -> None:
    item = program(**closes("Jan 11 06:59")) if how == "star" else program(deadline=None)
    mark = {"Prize": {"star": True} if how == "star" else {"due": "2027-01-10"}}
    now = "Jan 10 22:31"
    got = play.run([item], after(now, mark), "Jan 10 20:00", "Jan 11 12:00", also=(now,))
    due = "Due tomorrow, Mon Jan 11, 6:59 AM" if how == "star" else "Due today, Sun Jan 10"
    assert got == [("Jan 10 23:45", f"Prize: {due}")]


def test_a_star_at_night_for_the_next_morning_waits_until_eight(play: Play) -> None:
    item = program(**closes("Jan 10 11:00"))
    got = play.run([item], after("Jan 9 22:30", STAR), "Jan 9 20:00", "Jan 11 12:00")
    assert got == [("Jan 10 08:00", "Prize: Due today, Sun Jan 10, 11:00 AM")]


# ---- a Mac that is off or asleep ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "last", "want"),
    [
        ("Jan 9 20:00", "Jan 10 14:00", [WEEK, TWO, ("Jan 10 14:00", TODAY[1])]),
        ("Jan 7 20:00", "Jan 10 14:00", [WEEK, ("Jan 10 14:00", TODAY[1])]),
        ("Jan 9 20:00", "Jan 11 10:00", [WEEK, TWO, ("Jan 11 10:00", "Prize: Was due yesterday, Sun Jan 10")]),
        ("Jan 9 20:00", "Jan 13 10:00", [WEEK, TWO, ("Jan 13 10:00", "Prize: Was due Sun Jan 10")]),
        ("Jan 2 20:00", "Jan 4 10:00", [("Jan 4 10:00", "Prize: Due in 6 days, Sun Jan 10"), TWO, TODAY]),
        ("Jan 9 20:00", "Jan 10 06:30", [WEEK, TWO, TODAY]),
    ],
)  # fmt: skip
def test_what_a_mac_that_was_off_missed_is_said_when_it_is_on(
    play: Play, first: str, last: str, want: list[tuple[str, str]]
) -> None:
    """macOS forgets a notice whose moment passes while the Mac is off; it was taken for said."""
    mac = between(first, last, "off", "on")
    assert play.run([program()], STAR, "Jan 1 08:00", "Jan 14 12:00", mac=mac) == want


def test_a_grant_has_its_notices_and_counts_as_one_of_three(play: Play) -> None:
    fund = {"amount": "up to $275", "by": "2027-01-10"}
    trips = [program(f"T{n}", worth={"rule": {"show": True}, "grant": fund}) for n in range(2)]
    marks: dict[str, Any] = {i["id"]: {"star": True} for i in trips}
    ticked = {**marks, "grant:T0": {"done": True}, "grant:T1": {"done": True}}
    got = play.run(trips, after("Jan 9 12:00", ticked, marks), "Jan 3 08:00", "Jan 11 12:00")
    first = ("T0", "T1", "Grant for T0")
    assert got == [
        *(("Jan 3 09:00", f"{name}: Due in 7 days, Sun Jan 10") for name in first),
        ("Jan 3 09:00", "1 more due soon: Grant for T1"),
        *(("Jan 8 09:00", f"{name}: Due in 2 days, Sun Jan 10") for name in first),
        ("Jan 8 09:00", "1 more due soon: Grant for T1"),
        ("Jan 10 09:00", "T0: Due today, Sun Jan 10"),
        ("Jan 10 09:00", "T1: Due today, Sun Jan 10"),
    ]


def test_of_many_at_once_what_is_still_open_comes_first(play: Play) -> None:
    """The rest are one, which says how many of them are over."""
    items = [program(f"P{n}", f"2027-01-{6 + n:02d}") for n in range(8)]
    marks = {i["id"]: {"star": True} for i in items}
    mac = between("Jan 5 20:00", "Jan 10 10:00", "off", "on")
    got = play.run(items, marks, "Jan 5 12:00", "Jan 10 10:05", mac=mac)
    assert [words for when, words in got if when == "Jan 10 10:00"] == [
        "P4: Due today, Sun Jan 10",
        "P5: Due tomorrow, Mon Jan 11",
        "P6: Due in 2 days, Tue Jan 12",
        "1 more due soon, 4 were due: P7, P0, P1 and 2 more",
    ]


def test_what_was_finished_meanwhile_was_not_due(play: Play) -> None:
    mac = between("Jan 9 20:00", "Jan 11 10:00", "off", "on")
    marks = after("Jan 9 19:00", {"Prize": {"star": True, "done": True}}, STAR)
    assert play.run([program()], marks, "Jan 1 08:00", "Jan 14 12:00", mac=mac) == [WEEK, TWO]


def test_after_sleep_macos_says_it_late_and_the_app_not_again(play: Play) -> None:
    mac = between("Jan 7 20:00", "Jan 8 10:30", "asleep", "on")
    got = play.run([program()], STAR, "Jan 1 08:00", "Jan 12 12:00", mac=mac)
    assert got == [WEEK, ("Jan 8 10:30", TWO[1]), TODAY]


def test_emptying_notification_center_brings_nothing_back(play: Play) -> None:
    cleared = lambda now: now.minute == 5
    got = play.run([program()], STAR, "Jan 1 08:00", "Jan 12 12:00", cleared=cleared)
    assert got == [WEEK, TWO, TODAY]


def test_nobody_saw_whether_it_came_so_it_is_said_again(play: Play) -> None:
    """The app was closed at the moment and Notification Center is empty when it opens: once too often
    is better than never."""
    app = between("Jan 7 20:00", "Jan 8 12:00", False, True)
    cleared = lambda now: now == at("Jan 8 11:00")
    got = play.run([program()], STAR, "Jan 1 08:00", "Jan 12 12:00", app=app, cleared=cleared)
    assert got == [WEEK, TWO, ("Jan 8 12:00", TWO[1]), TODAY]


# ---- a closed app -------------------------------------------------------------------------------


def test_every_date_comes_while_the_app_is_closed(play: Play) -> None:
    marks = {"Prize": {"star": True, "due": "2027-01-05"}}
    app = between("Jan 4 18:00", "Jan 12 08:00", False, True)
    got = play.run([program()], marks, "Jan 1 08:00", "Jan 12 18:00", app=app)
    assert got == [
        ("Jan 1 09:00", "Prize: Due in 4 days, Tue Jan 5"),
        ("Jan 3 09:00", "Prize: Due in 2 days, Tue Jan 5"),
        ("Jan 5 09:00", "Prize: Due today, Tue Jan 5"),
        ("Jan 6 09:00", "Prize: Due in 4 days, Sun Jan 10"),
        TWO,
        TODAY,
    ]


def test_the_next_round_comes_while_the_app_is_closed(play: Play) -> None:
    rounds = [{"day": "2027-01-10", "at": None}, {"day": "2027-01-14", "at": None}]
    app = between("Jan 9 08:00", "Jan 16 08:00", False, True)
    got = play.run([program(rounds=rounds)], STAR, "Jan 1 08:00", "Jan 16 18:00", app=app)
    assert got == [
        WEEK,
        TWO,
        TODAY,
        ("Jan 11 09:00", "Prize: Due in 3 days, Thu Jan 14"),
        ("Jan 12 09:00", "Prize: Due in 2 days, Thu Jan 14"),
        ("Jan 14 09:00", "Prize: Due today, Thu Jan 14"),
    ]


def test_a_month_ahead_with_the_nearest_first(play: Play) -> None:
    """macOS keeps 64 notices of an app: the first 60 moments are given, the later ones not."""
    many = [
        program(f"P{n}", (date(2027, 1, 10) + timedelta(days=n)).isoformat()) for n in range(28)
    ]
    marks = {i["id"]: {"star": True} for i in many}
    app = between("Jan 1 12:00", "Feb 28 08:00", False, True)
    got = play.run(many, marks, "Jan 1 08:00", "Feb 7 12:00", app=app)
    assert len(got) == 60 and got[-1][0] == "Jan 26 09:00"  # then the app would have to look again


# ---- a server that says nothing -----------------------------------------------------------------


def test_a_silent_server_is_said_once_and_what_was_known_still_comes(play: Play) -> None:
    server = lambda now: now < at("Jan 2 15:00")
    got = play.run([program()], STAR, "Jan 1 08:00", "Jan 12 18:00", server=server)
    assert [g for g in got if "server" not in g[1]] == [WEEK, TWO, TODAY]
    (when, words) = next(g for g in got if "server" in g[1])
    assert when == "Jan 3 15:00" and len(got) == 4
    assert words == (
        "atlr’s server has not answered since Sat Jan 2. "
        "Deadlines it knew by then still come, up to Sun Jan 10; new ones do not."
    )


def test_a_server_that_is_back_brings_nothing_twice(play: Play) -> None:
    server = between("Jan 2 15:00", "Jan 9 10:00", False, True)
    got = play.run([program()], STAR, "Jan 1 08:00", "Jan 12 18:00", server=server)
    assert [g for g in got if "server" not in g[1]] == [WEEK, TWO, TODAY]


# ---- how many that is ---------------------------------------------------------------------------


def _realistic() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """400 programs in the shape of the real data (every one was checked on some day, or is
    "unverified"; one in fourteen is a pick; half are worth it), and what a student has marked."""
    rng = random.Random(20261223)
    first = date(2027, 1, 4)
    items = []
    for n in range(400):
        show = rng.random() < 0.5
        day = first + timedelta(days=rng.randrange(-20, 60))
        moment = f"{day}T23:59:00{rng.choice(['-12:00', '-05:00', '+00:00', '+09:00'])}"
        items.append(
            {
                "id": f"{n:016x}",
                "title": f"Program number {n} of the Tern Foundation, Summer 2027",
                "type": rng.choice(["position", "funding", "event"]),
                "status": "past" if day < first else "active",
                "deadline": str(day) if rng.random() < 0.7 else None,
                "deadline_kind": rng.choice(["real", "real", "unconfirmed", "placeholder"]),
                "assessment": {"deadline_at": moment if rng.random() < 0.4 else None},
                "verified": rng.choice(["2026-12-21", "2026-12-23", "unverified", None]),
                "rec_level": rng.choice([None] * 13 + ["yellow"]),
                "open_status": rng.choice([None, "open", "rolling", "closed"]),
                "worth": {"show": show, "rule": {"show": show, "tool": False}},
            }
        )
    mine = {"deadline_kind": "real", "deadline": "2027-01-12", "assessment": None}
    for n in range(5):
        items[n].update(mine, status="active", application=n < 2)
    marks: dict[str, Any] = {items[n]["id"]: {"star": True} for n in range(2, 5)}
    marks[items[9]["id"]] = {"nfm": True}
    return items, marks


def test_two_weeks_of_realistic_data_are_a_handful_of_notices(play: Play) -> None:
    """The first rule announced whatever had a ``verified``, which is the day a page was checked: 280
    notices in two weeks, 79 in one morning."""
    items, marks = _realistic()
    got = play.run(items, marks, "Jan 4 20:45", "Jan 18 20:45")
    summaries = [when[:-6] for when, words in got if words.startswith("Closing this week, ")]
    mine = [g for g in got if not g[1].startswith("Closing")]
    assert len(summaries) == len(set(summaries)) and 5 <= len(summaries) <= 14
    # five things of the user's due on one day: three and "2 more", at each of the three steps
    assert len(mine) == 12 and {when[-5:] for when, _ in mine} == {"09:00"}
    assert sum(words.startswith("2 more due soon") for _, words in mine) == 3
    assert got[0][0] == "Jan 5 09:00"  # nothing on the evening it starts
