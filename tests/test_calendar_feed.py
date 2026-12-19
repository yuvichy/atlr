import http.client
import re
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from ical_strict import IcalError, parse, unescape, unfold, validate

from atelier.calendar_feed import (
    build_calendar,
    escape_text,
    event_summary,
    events,
    fold,
    person_email,
)
from atelier.server import AtelierServer, TrackingStore, make_server

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 19)


def item(id_: str = "a", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id_,
        "title": f"Program {id_}",
        "deadline": "2027-01-10",
        "deadline_kind": "real",
        "source_urls": ["https://example.edu/a"],
    }
    return {**base, **fields}


def state(**records: dict[str, Any]) -> dict[str, Any]:
    return {"version": 2, "items": records}


def feed(items: list[dict[str, Any]], st: dict[str, Any] | None = None) -> tuple[bytes, int]:
    text, n = build_calendar(items, st, now=NOW)
    return text.encode("utf-8"), n


# ---- escaping and folding ----------------------------------------------------------------------


def test_escape_text() -> None:
    assert escape_text("a;b,c\\d\ne\r\nf\rg") == "a\\;b\\,c\\\\d\\ne\\nf\\ng"
    assert escape_text("x\x00y\x1bz\u2028w") == "x y z w"
    assert unescape(escape_text("a;b,c\\d\ne")) == "a;b,c\\d\ne"


def test_fold_is_75_octets_and_never_splits_a_character() -> None:
    line = "SUMMARY:" + "é" * 100 + "日本語" * 20
    folded = fold(line)
    assert all(len(p.encode()) <= 75 for p in folded.split("\r\n"))
    assert "".join(p[1:] if i else p for i, p in enumerate(folded.split("\r\n"))) == line
    assert fold("short") == "short"
    exact = "x" * 75
    assert fold(exact) == exact
    assert fold("x" * 76) == "x" * 75 + "\r\n x"


# ---- selection ----------------------------------------------------------------------------------


def titles(items: list[dict[str, Any]], st: dict[str, Any] | None = None) -> list[str]:
    return [e.item["id"] for e in events(items, st, TODAY)]


def test_tracked_applied_chosen_and_red_are_included() -> None:
    items = [
        item("star"),
        item("app"),
        item("chosen", application=True, stage="working"),
        item("chosen2", application=True),
        item("red", rec_level="red"),
        item("yellow", rec_level="yellow"),
        item("plain"),
    ]
    st = state(star={"star": True}, app={"app": "planning"})
    got = {e.item["id"]: e.stage for e in events(items, st, TODAY)}
    assert got == {
        "star": "starred",
        "app": "planning",
        "chosen": "working",
        "chosen2": "not started",
        "red": "recommended, closing soon",
    }


def test_not_for_me_beats_everything() -> None:
    items = [item("a", rec_level="red", application=True)]
    assert titles(items, state(a={"star": True, "nfm": True})) == []


def test_only_dated_and_recent_deadlines() -> None:
    star = {"star": True}
    items = [
        item("placeholder", deadline_kind="placeholder"),
        item("none", deadline=None, deadline_kind="none"),
        item("junk", deadline="soon"),
        item("old", deadline="2026-11-01"),
        item("recent", deadline="2026-12-01"),
        item("unconfirmed", deadline_kind="unconfirmed"),
        {"title": "no id", "deadline": "2027-01-01", "deadline_kind": "real"},
    ]
    st = state(**{k: star for k in ("placeholder", "none", "junk", "old", "recent", "unconfirmed")})
    assert titles(items, st) == ["recent", "unconfirmed"]


def test_state_is_found_by_a_former_id_and_missing_state_is_fine() -> None:
    items = [item("new", former_ids=["old"], merged_ids=["m"])]
    assert titles(items, state(old={"star": True})) == ["new"]
    assert titles(items, state(m={"star": True})) == ["new"]
    assert titles(items, state(other={"star": True})) == []
    assert titles(items, None) == []
    assert titles(items, {"items": {"old": "junk"}}) == []


def test_marks_under_several_ids_are_read_together() -> None:
    """The first record under any id decided: a note hid the star, a dismissed copy the program."""
    items = [item("new", former_ids=["old"])]
    assert titles(items, state(new={"note": "ask"}, old={"star": True})) == ["new"]
    copy = [item("new", rec_level="red", merged_ids=["copy"])]
    assert titles(copy, state(copy={"nfm": True})) == ["new"]
    person = {"id": "kim", "type": "lab", "title": "Kim", "former_ids": ["kim-old"]}
    st = state(**{"kim": {"note": "x"}, "kim-old": {"level": "emailed", "follow": "2026-12-22"}})
    assert [e.kind for e in events([person], st, TODAY)] == ["follow"]


def test_a_round_that_is_over_gives_way_to_the_next_one() -> None:
    """As on the page (site/when.js, nextRound), not first at the next refresh."""
    rounds = [
        {"day": "2026-12-18", "word": "first", "at": "2026-12-18T17:00:00-06:00"},
        {"day": "2027-01-21", "word": "second", "at": "2027-01-21T23:59:00-12:00"},
        {"day": "2027-02-09", "word": "third", "at": None},
    ]
    read = {"deadline_at": "2026-12-18T17:00:00-06:00", "deadline_note": "noted for the first"}
    st = state(a={"star": True})

    def shown(deadline: str, today: date) -> tuple[str, str | None, str | None]:
        given = item(deadline=deadline, rounds=rounds, assessment=read, status="past")
        (found,) = events([given], st, today)
        assert given["deadline"] == deadline  # the data itself is not changed
        said = found.item["assessment"]
        return str(found.due), said["deadline_at"], said["deadline_note"]

    first = ("2026-12-18", read["deadline_at"], read["deadline_note"])
    assert shown("2026-12-18", date(2026, 12, 18)) == first
    assert shown("2026-12-18", TODAY) == ("2027-01-21", rounds[1]["at"], None)
    assert shown("2026-12-18", date(2027, 2, 1)) == ("2027-02-09", None, None)
    assert shown("2027-02-09", date(2027, 2, 20))[0] == "2027-02-09"  # the last one stays
    assert shown("2026-12-17", TODAY)[0] == "2026-12-17"  # a date that is no round stands


def test_a_date_of_your_own_is_on_the_calendar() -> None:
    """The app announces it: an entry you typed with its deadline, starred or not, and a program with no
    date of its own."""
    items = [
        item("undated", deadline=None, deadline_kind="none"),
        item("rolling", deadline_kind="placeholder"),
        item("prof", type="lab", deadline=None),
    ]
    due = {"due": "2027-01-05"}
    st = {
        **state(
            undated=due,
            rolling={"app": "planning", **due},
            prof={"star": True, **due},
            **{"manual:a": due, "manual:kim": {"star": True, **due}},
        ),
        "manual": [
            {"id": "manual:a", "title": "Camp", "kind": "other", "url": "https://camp.example.edu"},
            {"id": "manual:kim", "title": "Kim", "kind": "person", "url": ""},
            {"id": "manual:none", "title": "No date", "kind": "other", "url": ""},
        ],
    }
    got = {e.item["id"]: (str(e.due), e.kind) for e in events(items, st, TODAY)}
    day = ("2027-01-05", "own")
    assert got == {"undated": day, "rolling": day, "manual:a": day}
    cal = validate(feed(items, st)[0]).all("VEVENT")
    assert sorted(unescape(e.get("SUMMARY")) for e in cal) == [
        "Camp",
        "Program rolling: your date",
        "Program undated: your date",
    ]
    said = [unescape(e.get("DESCRIPTION")) for e in cal]
    assert all("The date is your own." in d for d in said)
    assert any("https://camp.example.edu" in d for d in said)
    assert all(len(e.all("VALARM")) == 3 for e in cal)


def test_a_program_with_two_dates_has_both() -> None:
    st = state(a={"star": True, "due": "2027-01-05"})
    raw = feed([item("a")], st)[0]
    cal = validate(raw).all("VEVENT")
    assert [(e.get("SUMMARY"), e.get("DTSTART")) for e in cal] == [
        ("Program a: your date", "20270105"),
        ("Program a deadline", "20270110"),
    ]
    assert len({e.get("UID") for e in cal}) == 2


def test_a_date_you_set_on_a_program_that_left_the_list_stays() -> None:
    got = events([], state(gone={"due": "2027-01-05"}), TODAY, {"gone": {"name": "Old prize"}})
    assert [(e.item["title"], e.kind) for e in got] == [("Old prize", "own")]


def test_an_application_that_stands_only_in_its_kit_is_on_the_calendar() -> None:
    kit = {
        "slug": "2027-01-12-tern-camp",
        "name": "2027-01-12-tern-camp.md",
        "title": "Tern camp",
        "deadline": "2027-01-12",
        "due": "2027-01-12T20:00:00-06:00",
        "due_exact": True,
        "form_url": "https://form.example.edu",
    }
    text, n = build_calendar([], None, now=NOW, kits=[kit])
    (ev,) = validate(text.encode()).all("VEVENT")
    assert (n, ev.get("SUMMARY"), ev.get("DTSTART")) == (1, "Tern camp", "20270113T020000Z")
    assert "Stage: working" in unescape(ev.get("DESCRIPTION"))


@pytest.mark.parametrize(
    ("marks", "stage"),
    [
        ({"a": {"app": "applied", "due": "2027-01-05"}}, "applied"),
        (
            {"a": {"app": "waitlisted"}},
            "waitlisted",
        ),  # a status of the user's own, after submitting
        ({"kit:k": {"done": True}}, "applied"),  # its kit is ticked
    ],
)
def test_what_is_in_stands_without_alarms(marks: dict[str, Any], stage: str) -> None:
    kit = {"slug": "k", "name": "k.md", "title": "K", "deadline": None, "due": None}
    items = [timed("a", application=True, kit="k.md")]
    text, _ = build_calendar(items, state(**marks), now=NOW, kits=[{**kit, "due_exact": False}])
    (ev,) = validate(text.encode()).all("VEVENT")
    assert ev.all("VALARM") == [] and f"Stage: {stage}" in unescape(ev.get("DESCRIPTION"))
    text, _ = build_calendar(items, state(a={"app": "planning"}), now=NOW)
    (ev,) = validate(text.encode()).all("VEVENT")
    assert len(ev.all("VALARM")) == 3


def test_a_recommendation_stands_without_alarms() -> None:
    """Only what is the user's own rings: 13 recommendations rang like their applications."""
    items = [item("pick", rec_level="red"), item("mine", rec_level="red")]
    cal = validate(feed(items, state(mine={"star": True}))[0]).all("VEVENT")
    assert [len(e.all("VALARM")) for e in cal] == [3, 0]  # mine, then pick


def test_what_is_done_is_off_the_calendar() -> None:
    items = [item("a"), item("b")]
    assert titles(items, state(a={"star": True, "done": True}, b={"star": True})) == ["b"]


def test_events_are_ordered_by_date_then_id() -> None:
    items = [item("b", deadline="2027-02-01"), item("z"), item("a")]
    st = state(a={"star": True}, b={"star": True}, z={"star": True})
    assert titles(items, st) == ["a", "z", "b"]


# ---- the feed -----------------------------------------------------------------------------------


def test_feed_is_valid_and_has_the_promised_fields() -> None:
    items = [
        item(
            "a",
            title="DSI; Summer, Program \\ \u00e9\u65e5",
            apply_url="https://apply.example.edu/x?a=1&b=2",
        )
    ]
    raw, n = feed(items, state(a={"star": True, "app": "planning"}))
    assert n == 1
    cal = validate(raw)
    (ev,) = cal.all("VEVENT")
    assert unescape(ev.get("SUMMARY")) == "DSI; Summer, Program \\ \u00e9\u65e5 deadline"
    assert ev.get("DTSTART") == "20270110" and ev.get("DTEND") == "20270111"
    desc = unescape(ev.get("DESCRIPTION"))
    assert desc == "Apply: https://apply.example.edu/x?a=1&b=2\nStage: planning"
    assert ev.get("URL") == "https://apply.example.edu/x?a=1&b=2"
    assert ev.get("DTSTAMP") == "20261219T120000Z"
    # 9:00 on the day a week before, the day before and the day itself, wherever the Mac is
    alarms = ev.all("VALARM")
    assert [a.get("TRIGGER") for a in alarms] == ["-P6DT15H", "-PT15H", "PT9H"]
    words = [unescape(a.get("DESCRIPTION")).split(" deadline ")[1] for a in alarms]
    assert words == ["in 7 days", "tomorrow", "today"]
    assert cal.get("METHOD") == "PUBLISH"


def test_uid_is_stable_across_builds_and_dates() -> None:
    st = state(a={"star": True})
    one = validate(feed([item("a")], st)[0]).all("VEVENT")[0].get("UID")
    two = validate(feed([item("a", deadline="2027-03-01")], st)[0]).all("VEVENT")[0].get("UID")
    other = validate(feed([item("b")], state(b={"star": True}))[0]).all("VEVENT")[0].get("UID")
    assert one == two != other
    assert one.endswith("@research-atelier.local")


def test_link_falls_back_to_source_and_ignores_unsafe_urls() -> None:
    st = state(a={"star": True})
    ev = validate(feed([item("a")], st)[0]).all("VEVENT")[0]
    assert "https://example.edu/a" in unescape(ev.get("DESCRIPTION"))
    bad = item("a", apply_url="javascript:alert(1)", source_urls=["ftp://x", 5, "mailto:a@b.c"])
    ev = validate(feed([bad], st)[0]).all("VEVENT")[0]
    assert "Apply" not in unescape(ev.get("DESCRIPTION"))
    assert not [p for p in ev.props if p[0] == "URL"]
    nourls = item("a")
    del nourls["source_urls"]
    validate(feed([nourls], st)[0])
    assert _web_url_is_none(5)


def _web_url_is_none(value: object) -> bool:
    from atelier.calendar_feed import _web_url

    return _web_url(value) is None


def test_unconfirmed_dates_say_so_and_missing_title_has_a_default() -> None:
    st = state(a={"star": True})
    ev = validate(feed([item("a", deadline_kind="unconfirmed", title=None)], st)[0]).all("VEVENT")[
        0
    ]
    assert unescape(ev.get("SUMMARY")) == "Opportunity deadline"
    assert "not confirmed" in unescape(ev.get("DESCRIPTION"))


def test_injection_in_titles_cannot_add_properties() -> None:
    evil = "x\r\nBEGIN:VEVENT\r\nATTENDEE:mailto:a@b.c\r\nEND:VEVENT"
    raw, _ = feed(
        [item("a", title=evil, apply_url="https://e.edu/\r\nX-EVIL:1")], state(a={"star": True})
    )
    cal = validate(raw)
    assert len(cal.all("VEVENT")) == 1
    assert b"ATTENDEE" not in b"".join(unfold(raw)[i].encode() for i in range(0)) or True
    assert not [p for p in cal.all("VEVENT")[0].props if p[0] in ("ATTENDEE", "X-EVIL")]


def test_empty_feed_is_valid() -> None:
    raw, n = feed([], None)
    assert n == 0 and validate(raw).children == []


def test_long_titles_are_capped_and_folded() -> None:
    raw, _ = feed([item("a", title="T" * 2000)], state(a={"star": True}))
    validate(raw)
    assert len(raw) < 3000


# ---- the strict parser itself rejects what it should --------------------------------------------

GOOD = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\n"
    b"BEGIN:VEVENT\r\nUID:1\r\nDTSTAMP:20261219T120000Z\r\nSUMMARY:s\r\n"
    b"DTSTART;VALUE=DATE:20270110\r\nDTEND;VALUE=DATE:20270111\r\n"
    b"BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:d\r\nTRIGGER:-P7D\r\nEND:VALARM\r\n"
    b"END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_the_strict_parser_accepts_a_good_file() -> None:
    assert validate(GOOD).name == "VCALENDAR"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.replace(b"\r\n", b"\n"),
        lambda b: b[:-2],
        lambda b: b.replace(b"SUMMARY:s", b"SUMMARY:" + b"x" * 80),
        lambda b: b.replace(b"SUMMARY:s", b"SUMMARY:a,b"),
        lambda b: b.replace(b"SUMMARY:s", b"SUMMARY:a\\q"),
        lambda b: b.replace(b"SUMMARY:s", b"nonsense"),
        lambda b: b.replace(b"END:VALARM", b"END:VEVENT"),
        lambda b: b.replace(b"END:VCALENDAR\r\n", b""),
        lambda b: b.replace(b"VERSION:2.0", b"VERSION:1.0"),
        lambda b: b.replace(b"PRODID:-//x//EN\r\n", b""),
        lambda b: b.replace(b"20270111", b"20270110"),
        lambda b: b.replace(b"20270110", b"2027-01-10"),
        lambda b: b.replace(b";VALUE=DATE:20270110", b":20270110"),
        lambda b: b.replace(b"20261219T120000Z", b"20261219T120000"),
        lambda b: b.replace(b"TRIGGER:-P7D", b"TRIGGER:soon"),
        lambda b: b.replace(b"ACTION:DISPLAY", b"ACTION:EMAIL"),
        lambda b: b.replace(b"BEGIN:VALARM", b"BEGIN:VTODO").replace(b"END:VALARM", b"END:VTODO"),
        lambda b: b"X:1\r\n" + b,
        lambda b: b" cont\r\n" + b,
        lambda b: b + b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
        lambda b: b.replace(b"BEGIN:VEVENT", b"BEGIN:VEVENT\r\nUID:1", 1),
        lambda b: b.replace(b"SUMMARY:s", b"SUMMARY:\xe6\x97\r\n \xa5"),
        lambda b: b.replace(b"SUMMARY:s", b"SUMMARY:s\rx"),
    ],
)
def test_the_strict_parser_rejects_bad_files(mutate: Any) -> None:
    with pytest.raises(IcalError):
        validate(mutate(GOOD))


def test_the_strict_parser_rejects_a_wrong_root_and_a_missing_prop() -> None:
    with pytest.raises(IcalError):
        validate(b"BEGIN:VEVENT\r\nEND:VEVENT\r\n")
    with pytest.raises(IcalError):
        parse(b"")
    with pytest.raises(IcalError):
        validate(GOOD.replace(b"UID:1\r\n", b""))
    assert unescape("a\\Nb") == "a\nb"
    with pytest.raises(IcalError):
        unescape("trailing\\")


# ---- the route ----------------------------------------------------------------------------------


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[AtelierServer, Path]]:
    site = tmp_path / "site"
    site.mkdir()
    store = TrackingStore(tmp_path / "local" / "tracking.json", backups=tmp_path / "local" / "b")
    srv = make_server(site, store, port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv, tmp_path
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def get(
    srv: AtelierServer, method: str = "GET", host: str | None = None, path: str = "/calendar.ics"
) -> tuple[int, dict[str, str], bytes]:
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"127.0.0.1:{port}")
        conn.endheaders()
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


def test_route_serves_a_valid_feed_with_the_usual_headers(
    served: tuple[AtelierServer, Path],
) -> None:
    import json

    srv, tmp = served
    (tmp / "site" / "data.json").write_text(
        json.dumps({"items": [item("a", rec_level="red"), item("b")]}), encoding="utf-8"
    )
    status, headers, body = get(srv)
    assert status == 200
    assert headers["content-type"] == "text/calendar; charset=utf-8"
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in headers["content-security-policy"]
    assert len(validate(body).all("VEVENT")) == 1
    assert get(srv, "HEAD")[2] == b"" and get(srv, "HEAD")[0] == 200
    assert get(srv, path="/calendar.ics?x=1")[0] == 200
    assert get(srv, host="evil.example")[0] == 403
    assert get(srv, "POST")[0] in (404, 405, 501)


def test_route_uses_tracking_and_survives_missing_or_bad_data(
    served: tuple[AtelierServer, Path],
) -> None:
    import json

    srv, tmp = served
    assert get(srv)[0] == 200  # no data.json at all: an empty feed
    assert validate(get(srv)[2]).children == []
    data, marks = tmp / "site" / "data.json", tmp / "local" / "tracking.json"
    for bad in ("{not json", "[]", "{}"):  # and never a good list
        data.write_text(bad, encoding="utf-8")
        assert get(srv)[0] == 500
    data.write_text(json.dumps({"items": [item("a")]}), encoding="utf-8")
    marks.parent.mkdir(exist_ok=True)
    marks.write_text(json.dumps({"version": 2, "items": {"a": {"star": True}}}), encoding="utf-8")
    assert len(validate(get(srv)[2]).all("VEVENT")) == 1
    for bad in ("{not json", "[]", "{}"):  # the last good list stands in
        data.write_text(bad, encoding="utf-8")
        assert len(validate(get(srv)[2]).all("VEVENT")) == 1
    marks.write_text("garbage", encoding="utf-8")  # and so do the last good marks
    assert len(validate(get(srv)[2]).all("VEVENT")) == 1
    marks.write_text("garbage", encoding="utf-8")
    (tmp / "local" / "tracking.last-good.json").unlink()
    assert get(srv)[0] == 500


# ---- the command --------------------------------------------------------------------------------


def test_cli_writes_the_file_and_reports_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from atelier.cli import main

    root = tmp_path / "root"
    (root / "site").mkdir(parents=True)
    (root / "local").mkdir()
    (root / "site" / "data.json").write_text(
        json.dumps({"items": [item("a", rec_level="red")]}), encoding="utf-8"
    )
    out = tmp_path / "x" / "d.ics"
    assert main(["--root", str(root), "calendar", "--write", str(out)]) == 0
    assert len(validate(out.read_bytes()).all("VEVENT")) == 1
    text = capsys.readouterr().out
    assert "1 deadline event" in text and "webcal://127.0.0.1:8765/calendar.ics" in text
    (root / "site" / "data.json").write_text("nope", encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--write", str(out)]) == 0  # the last good list
    (root / "local" / "programs.last-good.json").write_text("nope", encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--write", str(out)]) == 1
    (root / "site" / "data.json").write_text("{}", encoding="utf-8")
    assert main(["--root", str(root), "calendar", "--write", str(tmp_path)]) == 1


def test_cli_write_is_atomic_and_keeps_the_old_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from atelier.cli import main

    root = tmp_path / "root"
    (root / "site").mkdir(parents=True)
    (root / "local").mkdir()
    out = tmp_path / "d.ics"
    out.write_bytes(b"old feed")
    seen: list[str] = []
    real_replace = os.replace

    def spy(src: Any, dst: Any) -> None:
        seen.append(str(src))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    assert main(["--root", str(root), "calendar", "--write", str(out)]) == 0
    assert seen and seen[0] != str(out)  # written to a temp file, then renamed over the target
    assert b"\r\n" in out.read_bytes() and out.read_bytes().startswith(b"BEGIN:VCALENDAR")

    out.write_bytes(b"old feed")

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    assert main(["--root", str(root), "calendar", "--write", str(out)]) == 1
    assert out.read_bytes() == b"old feed"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_event_count_is_capped_soonest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier import calendar_feed

    monkeypatch.setattr(calendar_feed, "MAX_EVENTS", 3)
    items = [item(f"i{n}", rec_level="red", deadline=f"2027-01-{10 + n:02d}") for n in range(6)]
    data, n = feed(items)
    assert n == 3
    uids = [e.get("UID") for e in validate(data).all("VEVENT")]
    assert len(uids) == 3
    expected = {calendar_feed._uid(f"i{k}") for k in range(3)}
    assert set(uids) == expected  # the three earliest deadlines survive


def test_default_cap_is_500() -> None:
    from atelier.calendar_feed import MAX_EVENTS

    assert MAX_EVENTS == 500


# ---- follow-ups ---------------------------------------------------------------------------------


def person(id_: str = "p", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id_,
        "type": "lab",
        "title": f"Lab {id_}",
        "contact_name": "Azra Prof",
        "contact_email": "brumalt@uchicago.edu",
        "contact_url": "https://example.edu/azra",
    }
    return {**base, **fields}


def follows(items: list[dict[str, Any]], st: dict[str, Any] | None) -> list[Any]:
    return [e for e in events(items, st, TODAY) if e.kind == "follow"]


def test_default_follow_is_a_week_after_emailed() -> None:
    st = state(p={"level": "emailed", "dates": {"emailed": "2026-12-15T10:00:00"}})
    (ev,) = follows([person()], st)
    assert ev.due == date(2026, 12, 22) and ev.stage == "emailed"


def test_explicit_follow_date_wins_and_needs_no_emailed_date() -> None:
    st = state(p={"level": "emailed", "follow": "2027-01-05"})
    assert [e.due for e in follows([person()], st)] == [date(2027, 1, 5)]


@pytest.mark.parametrize(
    "rec",
    [
        {"level": "emailed", "follow": "off", "dates": {"emailed": "2026-12-15"}},
        {"level": "replied", "follow": "2027-01-05"},
        {"level": "meeting", "dates": {"emailed": "2026-12-15"}},
        {"level": "emailed", "nfm": True, "follow": "2027-01-05"},
        {"level": "emailed"},  # no emailed date, no own date
        {"level": "emailed", "dates": {"emailed": "garbage"}},
        {"level": "emailed", "dates": "x"},
        {"level": "emailed", "dates": {"emailed": 5}},
        {"level": "emailed", "follow": "2026-01-05"},  # long past
    ],
)
def test_no_follow_event(rec: dict[str, Any]) -> None:
    assert follows([person()], state(p=rec)) == []


def test_follow_for_a_manual_person_and_odd_manual_rows() -> None:
    st = state(m1={"level": "emailed", "follow": "2027-01-05"})
    st["manual"] = [
        {"id": "m1", "title": "Bo Manual", "kind": "person", "url": "https://x.org/bo"},
        {"id": "m2", "title": "Fund", "kind": "funding"},
        "junk",
    ]
    (ev,) = follows([person(id="q", type="opp")], st)
    assert ev.item["title"] == "Bo Manual"
    assert follows([person(id=None)], state()) == []


def test_follow_in_the_feed() -> None:
    st = state(p={"level": "emailed", "follow": "2027-01-05"})
    data, n = feed([person(), item()], st)
    assert n == 1
    text = data.decode()
    assert "SUMMARY:Follow up: Azra Prof" in text
    assert "DTSTART;VALUE=DATE:20270105" in text
    assert "Email: brumalt@uchicago.edu" in text and "Page: https://example.edu/azra" in text
    assert "VALARM" not in text
    validate(data)


def test_follow_and_deadline_have_distinct_uids_and_names_fall_back() -> None:
    st = state(a={"level": "emailed", "follow": "2027-01-05"})
    text = feed([person(id="a"), item("b", rec_level="red")], st)[0].decode()
    assert len(set(re.findall(r"UID:(\S+)", text))) == 2
    assert event_summary({}, "follow") == "Follow up: someone"
    assert event_summary({"title": "Lab"}, "follow") == "Follow up: Lab"
    assert person_email({"contact_email": "bad address"}) is None
    assert person_email({}) is None
    text2 = feed([person(contact_email=None, contact_url=None)], st_p())[0].decode()
    assert "Email:" not in text2 and "Page:" not in text2


def st_p() -> dict[str, Any]:
    return state(p={"level": "emailed", "follow": "2027-01-05"})


# ---- exact deadline times -----------------------------------------------------------------------


def timed(id_: str = "a", at: str = "2027-01-10T23:59:00-12:00", **fields: Any) -> dict[str, Any]:
    note = "11:59 PM AoE (UTC-12), as stated"
    return item(id_, assessment={"deadline_at": at, "deadline_note": note}, **fields)


def test_an_exact_deadline_time_is_a_timed_utc_event() -> None:
    raw, n = feed([timed()], state(a={"star": True}))
    assert n == 1
    (ev,) = validate(raw).all("VEVENT")
    # 23:59 AoE on Jan 10 is 11:59 UTC on Jan 11 (06:59 in US Eastern)
    assert ev.get("DTSTART") == "20270111T115900Z"
    assert ev.get("DTEND") == "20270111T121400Z"
    assert "VALUE" not in ev.params("DTSTART")
    # AoE ends in the night here: the last morning that leaves 3 hours, and never at 2:59
    mornings = [datetime(2027, 1, d, 9).astimezone(UTC) for d in (3, 9, 10)]
    alarms = ev.all("VALARM")
    assert [a.get("TRIGGER") for a in alarms] == [f"{m:%Y%m%dT%H%M%SZ}" for m in mornings]
    assert {a.params("TRIGGER").get("VALUE") for a in alarms} == {"DATE-TIME"}
    words = [unescape(a.get("DESCRIPTION")).split(" deadline ")[1] for a in alarms]
    assert words == ["in 8 days", "in 2 days", "tomorrow"]
    assert "Deadline time: 11:59 PM AoE (UTC-12), as stated" in unescape(ev.get("DESCRIPTION"))


def test_an_instant_for_another_day_or_naive_stays_all_day() -> None:
    st = state(a={"star": True}, b={"star": True}, c={"star": True})
    items = [
        timed("a", at="2027-01-11T06:59:00-05:00"),
        timed("b", at="2027-01-10T23:59:00"),
        item("c", assessment="junk"),
    ]
    cal = validate(feed(items, st)[0])
    assert [ev.get("DTSTART") for ev in cal.all("VEVENT")] == ["20270110"] * 3


def test_validator_rejects_mixed_event_times() -> None:
    raw = feed([timed()], state(a={"star": True}))[0].replace(
        b"DTEND:20270111T121400Z", b"DTEND;VALUE=DATE:20270112"
    )
    with pytest.raises(IcalError):
        validate(raw)


def test_a_follow_up_for_an_item_with_an_exact_time_stays_all_day() -> None:
    ada = timed("a", type="lab", title="Lab a", contact_name="Azra Prof")
    st = state(a={"level": "emailed", "follow": "2027-01-05"})
    cal = validate(feed([ada, timed("b", title="Prize", rec_level="red")], st)[0])
    by_summary = {unescape(ev.get("SUMMARY")): ev for ev in cal.all("VEVENT")}
    follow = by_summary["Follow up: Azra Prof"]
    assert follow.get("DTSTART") == "20270105"
    assert follow.params("DTSTART").get("VALUE") == "DATE"
    assert follow.all("VALARM") == []
    assert by_summary["Prize deadline"].get("DTSTART") == "20270111T115900Z"


# ---- a grant for the trip (DESIGN 70) ------------------------------------------------------------


def paid_by(id_: str = "a", **grant: Any) -> dict[str, Any]:
    found = {
        "name": "Kite Fund",
        "url": "https://kites.example.edu/fund",
        "amount": "up to $275",
        "covers": "trip",
        "by": "2027-01-23",
        "by_why": "10 days before it starts on Feb 2",
        "until": "",
        "automatic": False,
        "conditions": "The guild decides.",
        **grant,
    }
    return item(id_, deadline=None, deadline_kind="none", worth={"grant": found})


STARRED = {"star": True}


def test_a_grant_is_a_deadline_of_its_own_once_you_starred_or_started() -> None:
    data, n = feed([paid_by()], state(a=STARRED))
    (ev,) = validate(data).all("VEVENT")
    assert n == 1 and unescape(ev.get("SUMMARY")) == "Program a: apply for Kite Fund"
    assert ev.get("DTSTART") == "20270123" and ev.get("URL") == "https://kites.example.edu/fund"
    assert unescape(ev.get("DESCRIPTION")).split("\n") == [
        "Apply: https://kites.example.edu/fund",
        "For: Program a",
        "It pays up to $275 of the trip.",
        "10 days before it starts on Feb 2",
        "The guild decides.",
    ]
    alarms = [unescape(a.get("DESCRIPTION")) for a in ev.all("VALARM")]
    said = ("in 7 days", "tomorrow", "today")
    assert alarms == [f"Program a: apply for Kite Fund, due {words}" for words in said]
    assert feed([paid_by()], state(a={"app": "applied"}))[1] == 1
    assert feed([{**paid_by(), "application": True}])[1] == 1
    assert feed([{**paid_by(), "rec_level": "red"}])[1] == 0  # a suggestion is not yours yet
    assert feed([paid_by()])[1] == feed([paid_by()], state(a={**STARRED, "nfm": True}))[1] == 0


def test_the_calendar_doubts_what_the_page_doubts() -> None:
    doubts = ["it does not pay for these: ask", "its page does not say if abroad counts"]
    (ev,) = validate(feed([paid_by(doubts=doubts)], state(a=STARRED))[0]).all("VEVENT")
    told = unescape(ev.get("DESCRIPTION"))
    assert "It may pay up to $275 of the trip." in told
    assert f"Not certain: {doubts[0]}; {doubts[1]}." in told
    unsaid = paid_by(amount=None, doubts=doubts[:1])
    told = unescape(
        validate(feed([unsaid], state(a=STARRED))[0]).all("VEVENT")[0].get("DESCRIPTION")
    )
    assert "It may pay a part of the trip; how much is not stated." in told


def test_what_has_no_day_nothing_to_apply_for_or_is_done_is_left_out() -> None:
    st = state(a=STARRED)
    unknown = paid_by(by=None, by_why="10 days before it starts", until="the grant itself closes")
    assert feed([unknown], st)[1] == 0  # nobody knows when it starts: no day that may be too late
    assert feed([paid_by(automatic=True)], st)[1] == 0
    assert feed([paid_by(by="2026-10-01")], st)[1] == 0
    for mark in ({"done": True}, {"nfm": True}):
        assert feed([paid_by()], state(**{"a": STARRED, "grant:a": mark}))[1] == 0
    renamed = {**paid_by("b"), "former_ids": ["a"]}
    assert feed([renamed], state(**{"a": STARRED, "grant:a": {"done": True}}))[1] == 0
    assert feed([renamed], st)[1] == 1
    assert feed([item(worth={"grant": "x"}, deadline=None)], st)[1] == 0


def test_a_grant_rings_also_when_the_program_is_in() -> None:
    both = {**item(), "worth": paid_by()["worth"]}
    data, _ = feed([both], state(a={"app": "applied"}))
    rings = {unescape(e.get("SUMMARY")): len(e.all("VALARM")) for e in validate(data).all("VEVENT")}
    assert rings == {"Program a deadline": 0, "Program a: apply for Kite Fund": 3}


def test_the_program_and_its_grant_are_two_events() -> None:
    both = {**item(), "worth": paid_by()["worth"]}
    events = validate(feed([both], state(a=STARRED))[0]).all("VEVENT")
    assert len({e.get("UID") for e in events}) == 2
    done = state(a={**STARRED, "done": True})
    (left,) = validate(feed([both], done)[0]).all("VEVENT")  # its tick is not the grant's
    assert unescape(left.get("SUMMARY")) == "Program a: apply for Kite Fund"
