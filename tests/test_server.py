"""Local server: static site + /api/state. Real 127.0.0.1 ephemeral port, temporary paths."""

import http.client
import json
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from atelier import server as server_mod
from atelier.server import (
    MAX_BODY,
    AtelierServer,
    StaleRevision,
    TrackingStore,
    corrupt_tracking_files,
    make_server,
    validate_state,
)

T0 = datetime(2026, 12, 17, 12, 0, 0)

GOOD: dict[str, Any] = {
    "version": 2,
    "items": {
        "0123456789abcdef": {
            "level": "emailed",
            "nfm": True,
            "nfm_at": "2026-12-10T09:00:00.000Z",
            "note": "line one\nline two",
            "dates": {"interested": "2026-12-01T10:00:00Z", "emailed": "2026-12-08"},
        },
        "fedcba9876543210": {"app": "applied", "dates": {"applied": "2026-12-12T08:00:00+0530"}},
    },
    "manual": [
        {
            "id": "manual:abc123",
            "title": "Off-list job",
            "kind": "position",
            "url": "https://jobs.example.org/1",
            "added": "2026-12-15T00:00:00Z",
        }
    ],
}


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


# ---- validation ---------------------------------------------------------------------------


def test_valid_state_passes_unchanged() -> None:
    assert validate_state(GOOD) == GOOD


@pytest.mark.parametrize("follow", ["off", "2027-01-05", ""])
def test_follow_up_override_is_accepted(follow: str) -> None:
    state = _item(level="emailed", follow=follow)
    assert validate_state(state) == state


def test_minimal_state_passes() -> None:
    assert validate_state({"version": 2}) == {"version": 2}


def _with(**changes: Any) -> dict[str, Any]:
    state: dict[str, Any] = json.loads(json.dumps(GOOD))
    state.update(changes)
    return state


def _item(**fields: Any) -> dict[str, Any]:
    return _with(items={"0123456789abcdef": fields})


def _entry(**fields: Any) -> dict[str, Any]:
    entry = dict(GOOD["manual"][0])
    entry.update(fields)
    return _with(manual=[entry])


def test_done_and_a_target_date_are_kept() -> None:
    """v8: the To do page's done mark and target date reach the server's file."""
    state = _item(star=True, done=True, done_at="2026-12-18T10:00:00Z", due="2027-01-05")
    assert validate_state(state) == state
    cleared = _item(done=False, done_at=None, due="")
    assert validate_state(cleared) == cleared


@pytest.mark.parametrize(
    "fields",
    [
        {"done": "yes"},
        {"done": 1},
        {"done": True, "done_at": "soon"},
        {"due": "2027-02-30"},
        {"due": "tomorrow"},
        {"due": 5},
    ],
)
def test_bad_done_or_target_dates_are_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate_state(_item(**fields))


def test_star_and_its_date_are_kept() -> None:
    """v6: a star must reach the server's file, not be dropped as an unknown field."""
    state = _item(star=True, star_at="2026-12-17T09:30:00.000Z", level="interested")
    assert validate_state(state) == state


def test_your_rating_and_its_reason_are_kept() -> None:
    """One-key correction: your rating (1 to 5 since v9), why, and when, reach the server's file;
    a rating saved before v9 (mine, 0 to 3) is still accepted, so an old file stays readable."""
    state = _item(mine_fit=5, mine_why="my lab's exact topic", mine_at="2026-12-19T09:30:00.000Z")
    assert validate_state(state) == state
    assert validate_state(_item(mine_fit=1)) == _item(mine_fit=1)
    assert validate_state(_item(mine=0)) == _item(mine=0)


@pytest.mark.parametrize(
    "fields",
    [
        {"mine": 4},
        {"mine": -1},
        {"mine": True},
        {"mine": "3"},
        {"mine": 2.5},
        {"mine": 1, "mine_why": 5},
        {"mine": 1, "mine_why": "x" * 201},
        {"mine": 1, "mine_at": "soon"},
        {"mine_fit": 0},
        {"worth": "maybe"},
        {"worth": "hide", "worth_at": "soon"},
        {"nfm": True, "series": "Paper Boats"},
        {"nfm": True, "series": 7},
        {"mine_fit": 6},
        {"mine_fit": True},
        {"mine_fit": "5"},
        {"mine_fit": 4.5},
    ],
)
def test_a_bad_rating_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        validate_state(_item(**fields))


LENSES = [
    {"id": "quantum", "name": "Quantum", "topics": ["quantum sensing", "qubits"]},
    {"id": "lens-x1", "name": "Comp neuro", "topics": []},
]


def test_lenses_are_accepted_and_kept() -> None:
    """v6: lenses sync through /api/state so they survive a browser reset."""
    state = _with(lenses=LENSES)
    assert validate_state(state) == state
    assert validate_state({"version": 2, "lenses": []}) == {"version": 2, "lenses": []}


def test_a_smart_lens_keeps_its_interest() -> None:
    """Smart filters: a lens with ``interest`` holds its expanded, edited terms in ``topics``;
    a lens without it is a legacy lens, expanded on first use (docs/smart-filters-api.md)."""
    state = _with(lenses=[dict(LENSES[0], interest="quantum")])
    assert validate_state(state) == state


def _lens(**fields: Any) -> dict[str, Any]:
    lens: dict[str, Any] = {"id": "quantum", "name": "Quantum", "topics": ["qubits"]}
    lens.update(fields)
    return _with(lenses=[lens])


@pytest.mark.parametrize(
    "state",
    [
        _item(star="yes"),
        _item(star=1),
        _item(star=True, star_at="tomorrow"),
        _item(star=True, star_at="2026-02-30T10:00:00Z"),
        _with(lenses={}),
        _with(lenses=["quantum"]),
        _with(lenses=[LENSES[0]] * 2),
        _with(lenses=[dict(LENSES[0], id=f"l{n}") for n in range(31)]),
        _lens(id=""),
        _lens(id="__proto__"),
        _lens(id="x" * 201),
        _lens(name=""),
        _lens(name="   "),
        _lens(name="x" * 41),
        _lens(name=3),
        _lens(topics="qubits"),
        _lens(topics=["x" * 61]),
        _lens(topics=[7]),
        _lens(topics=["t"] * 41),
        _lens(colour="red"),
        _lens(interest=5),
        _lens(interest="x" * 61),
    ],
)
def test_bad_stars_and_lenses_are_rejected(state: Any) -> None:
    with pytest.raises(ValueError):
        validate_state(state)


@pytest.mark.parametrize(
    "state",
    [
        [],
        {"version": 1, "items": {}},
        {"version": "2"},
        _with(extra=1),
        _with(items=[]),
        _with(manual={}),
        _with(items={"": {}}),
        _with(items={"x" * 201: {}}),
        _with(items={"__proto__": {}}),
        _with(items={"constructor": {}}),
        _item(level="famous"),
        _item(app="hired"),
        _item(nfm="yes"),
        _item(nfm_at="yesterday"),
        _item(nfm_at="2026-13-01"),
        _item(note=5),
        _item(note="x" * 5001),
        _item(dates=[]),
        _item(dates={"prototype": "2026-12-01"}),
        _item(dates={"interested": "2026-02-30"}),
        _item(__proto__={"x": 1}),
        _item(follow="0000-01-01"),
        _item(dates={"interested": "2026-12-01T10:00:00+05:60"}),
        _item(dates={"interested": "2026-12-01T10:00:00+0599"}),
        _item(nfm=True, nfm_at="2026-12-01T10:00:00-23:60"),
        _item(dates={"interested": 20261201}),
        _item(follow="someday"),
        _item(follow=14),
        _item(follow=None),
        _item(follow="2027-02-30"),
        _item(follow="2027-1-5"),
        _item(follow="2027-01-05T10:00:00Z"),
        _item(follow="OFF"),
        _item(follow="<script>"),
        _with(items={"a": []}),
        _entry(id="abc"),
        _entry(id="manual:" + "x" * 200),
        _entry(title="   "),
        _entry(title="x" * 301),
        _entry(kind="party"),
        _entry(url=7),
        _entry(url="x" * 2001),
        _entry(url="javascript:alert(1)"),
        _entry(url="inbox:thread-7"),
        _entry(url="https://"),
        _entry(url="mailto:"),
        _entry(url="not a link"),
        _entry(added="soon"),
        _entry(extra=True),
        _with(manual=["x"]),
        _with(manual=[GOOD["manual"][0], GOOD["manual"][0]]),
    ],
)
def test_invalid_states_are_rejected(state: Any) -> None:
    with pytest.raises(ValueError):
        validate_state(state)


def test_offsets_up_to_23_59_are_accepted() -> None:
    state = _item(
        dates={"interested": "2026-12-01T10:00:00+23:59", "emailed": "2026-12-01T10:00-0530"}
    )
    assert validate_state(state) == state


def test_the_meeting_stage_and_its_date_are_kept_and_old_levels_stay_valid() -> None:
    """The Email list adds a fourth stage after replied; drafted, sent and replied still pass."""
    meeting = _item(
        star=True,
        level="meeting",
        dates={
            "emailed": "2026-12-10T10:00:00Z",
            "replied": "2026-12-12T10:00:00Z",
            "meeting": "2026-12-15T10:00:00Z",
        },
    )
    assert validate_state(meeting) == meeting
    for old in ("interested", "emailed", "replied", ""):
        assert validate_state(_item(level=old))["items"]["0123456789abcdef"] == {"level": old}
    for bad in ("met", "Meeting", "meeting "):
        with pytest.raises(ValueError, match="unknown status"):
            validate_state(_item(level=bad))
    with pytest.raises(ValueError, match="unknown date"):
        validate_state(_item(dates={"met": "2026-12-15T10:00:00Z"}))


def test_moved_from_is_kept_and_checked() -> None:
    ok = _item(star=True, moved_from=["aaaaaaaaaaaaaaaa"])
    assert validate_state(ok)["items"]["0123456789abcdef"]["moved_from"] == ["aaaaaaaaaaaaaaaa"]
    for bad in ("x", ["__proto__"], [1], ["a"] * 17):
        with pytest.raises(ValueError):
            validate_state(_item(star=True, moved_from=bad))


def test_same_is_kept_and_checked() -> None:
    """Re-QA (DESIGN 50): People's = saves the rows you said are one person (``same``)."""
    ok = _item(same=["aaaaaaaaaaaaaaaa"])
    assert validate_state(ok)["items"]["0123456789abcdef"]["same"] == ["aaaaaaaaaaaaaaaa"]
    for bad in ("x", ["__proto__"], [1], ["a"] * 17):
        with pytest.raises(ValueError, match="same|forbidden"):
            validate_state(_item(same=bad))


def test_unknown_record_fields_are_dropped_not_fatal() -> None:
    """A field from a newer build must never invalidate the whole state (adversarial H1)."""
    state = _item(level="emailed", colour="red", future={"x": 1})
    assert validate_state(state)["items"]["0123456789abcdef"] == {"level": "emailed"}
    assert "colour" in state["items"]["0123456789abcdef"]  # the input is not changed


def test_store_reads_a_file_with_unknown_record_fields(tmp_path: Path) -> None:
    """L3: such a file is not corrupt; the unknown fields are dropped."""
    store = make_store(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text(json.dumps(_item(level="replied", colour="red")))
    assert store.read() == _item(level="replied")
    assert corrupt_tracking_files(store.path) == []


def _pinned(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "local" / "backups").glob("pinned-*.json"))


def test_store_pins_a_backup_when_a_save_drops_many_records(tmp_path: Path) -> None:
    """M3: a save that empties the state or removes more than 20% of records keeps a pinned
    copy that rotation never deletes."""
    store = make_store(tmp_path)
    many = {"version": 2, "items": {f"id{n}": {"level": "emailed"} for n in range(10)}}
    store.write(many)
    store.write({"version": 2, "items": {f"id{n}": {"level": "emailed"} for n in range(8)}})
    assert _pinned(tmp_path) == []  # 20% exactly: not pinned
    store.write({"version": 2, "items": {f"id{n}": {"level": "emailed"} for n in range(6)}})
    assert len(_pinned(tmp_path)) == 1
    assert len(json.loads(_pinned(tmp_path)[0].read_text())["items"]) == 8
    store.write({"version": 2, "items": {}, "manual": []})
    assert len(_pinned(tmp_path)) == 2
    store.keep_recent = 1
    for n in range(5):
        store.write(_item(note=f"v{n}"))
    assert len(_pinned(tmp_path)) == 2  # never pruned


def test_lengths_count_utf16_units_like_the_browser() -> None:
    emoji = "\U0001f600"  # two UTF-16 code units
    validate_state(_item(note=emoji * 2500))
    with pytest.raises(ValueError, match="too long"):
        validate_state(_item(note=emoji * 2501))


def test_too_many_items_or_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    from atelier import server

    monkeypatch.setitem(server.LIMITS, "items", 1)
    monkeypatch.setitem(server.LIMITS, "manual", 0)
    with pytest.raises(ValueError, match="too many items"):
        validate_state(GOOD)
    with pytest.raises(ValueError, match="too many entries"):
        validate_state(_with(items={}))


def test_entry_url_may_be_missing() -> None:
    entry = {k: v for k, v in GOOD["manual"][0].items() if k != "url"}
    validate_state(_with(manual=[entry]))


@pytest.mark.parametrize(
    "url", ["", "  ", "http://x.example/a", "HTTPS://x.example", "mailto:a%E0@x.edu"]
)
def test_entry_urls_follow_the_pages_link_rules(url: str) -> None:
    """The same rule as safeUrl in site/app.js: empty, or an http, https or mailto link
    (a bad percent escape is still a link; the page shows it undecoded)."""
    validate_state(_entry(url=url))


# ---- store ----------------------------------------------------------------------------------


def make_store(tmp_path: Path, clock: Clock | None = None) -> TrackingStore:
    return TrackingStore(
        tmp_path / "local" / "tracking.json",
        backups=tmp_path / "local" / "backups",
        clock=clock or Clock(),
    )


def test_store_missing_file_reads_none(tmp_path: Path) -> None:
    assert make_store(tmp_path).read() is None


def test_store_write_then_read(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.write(GOOD)
    assert store.read() == GOOD
    assert json.loads(store.path.read_text())["version"] == 2


def test_store_keeps_rotating_backups(tmp_path: Path) -> None:
    clock = Clock()
    store = TrackingStore(
        tmp_path / "tracking.json", backups=tmp_path / "b", clock=clock, keep_recent=3
    )
    for n in range(8):
        store.write(_item(note=f"v{n}"))
    names = sorted(p.name for p in (tmp_path / "b").iterdir())
    # 7 earlier versions were backed up; 3 newest kept (all on the same day)
    assert len(names) == 3
    newest = json.loads((tmp_path / "b" / names[-1]).read_text())
    assert newest["items"]["0123456789abcdef"]["note"] == "v6"


def test_store_keeps_one_backup_per_day(tmp_path: Path) -> None:
    clock = Clock()
    store = TrackingStore(
        tmp_path / "tracking.json",
        backups=tmp_path / "b",
        clock=clock,
        keep_recent=1,
        keep_days=2,
    )
    for day in range(4):
        clock.now = T0 + timedelta(days=day)
        store.write(_item(note=f"a{day}"))
        store.write(_item(note=f"b{day}"))
    names = sorted(p.name for p in (tmp_path / "b").iterdir())
    days = sorted({n.split("-")[1][:8] for n in names})
    assert days == ["20261219", "20261220"]
    assert len(names) == 2


def test_store_backup_name_collision_gets_a_suffix(tmp_path: Path) -> None:
    fixed = datetime(2026, 12, 17, 12, 0, 0)
    store = TrackingStore(tmp_path / "tracking.json", backups=tmp_path / "b", clock=lambda: fixed)
    for n in range(3):
        store.write(_item(note=f"v{n}"))
    assert len(list((tmp_path / "b").iterdir())) == 2


@pytest.mark.parametrize("content", ["{not json", '{"version": 1}', "[]", "\udcff"])
def test_store_corrupt_file_is_moved_aside_on_read(tmp_path: Path, content: str) -> None:
    store = make_store(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text(content, encoding="utf-8", errors="surrogateescape")
    with pytest.raises(ValueError, match="moved to"):
        store.read()
    assert not store.path.exists()
    aside = list(store.path.parent.glob("tracking.json.corrupt-*"))
    assert len(aside) == 1
    assert store.notices and "tracking.json.corrupt-" in store.notices[0]
    assert corrupt_tracking_files(store.path) == aside


def test_store_never_overwrites_a_corrupt_file_on_write(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text("garbage", encoding="utf-8")
    store.write(GOOD)
    aside = list(store.path.parent.glob("tracking.json.corrupt-*"))
    assert [p.read_text() for p in aside] == ["garbage"]
    assert store.read() == GOOD


def test_a_damaged_file_gives_way_to_the_last_good_copy(tmp_path: Path) -> None:
    """A file cut in half read as no marks at all: finished applications came back, stars went quiet."""
    now = datetime(2027, 1, 4, 12, 0)
    store = TrackingStore(tmp_path / "tracking.json", backups=tmp_path / "b", clock=lambda: now)
    rev = store.write(GOOD)
    whole = store.path.read_bytes()
    store.path.write_bytes(whole[:40])
    assert store.read() == GOOD
    assert store.path.read_bytes() == whole and store.read_with_revision() == (GOOD, rev)
    aside = tmp_path / "tracking.json.corrupt-2027-01-04"
    assert aside.read_bytes() == whole[:40]
    said = store.damage(now)
    assert said.startswith("Your saved marks could not be read on Jan 4. atlr went back to")
    # said for a week, by whichever process asks
    again = TrackingStore(store.path, backups=store.backups)
    assert again.damage(now + timedelta(days=6)) == said
    assert again.damage(now + timedelta(days=8)) == ""


def test_the_last_good_copy_is_what_was_read_last_also_after_an_edit_by_hand(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    store.write(GOOD)
    edited = _item(note="by hand")
    store.path.write_text(json.dumps(edited), encoding="utf-8")
    assert store.read() == edited
    store.path.write_text("{", encoding="utf-8")
    assert store.read() == edited


def test_without_a_last_good_copy_the_newest_backup_that_can_be_read_is_used(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)
    store.write(GOOD)
    store.write(_item(note="newer"))  # GOOD is a backup now
    store.last_good.write_text("{", encoding="utf-8")
    store.path.write_text("{", encoding="utf-8")
    assert store.read() == GOOD
    lost = make_store(tmp_path / "other")
    lost.path.parent.mkdir(parents=True)
    lost.path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="moved to"):
        lost.read()
    assert "atlr has no copy of them" in lost.damage(Clock()())
    lost.note.write_text("[]", encoding="utf-8")
    assert lost.damage(Clock()()) == ""


def test_a_missing_file_is_not_put_back_but_its_marks_still_count(tmp_path: Path) -> None:
    """The page fills a missing file from its own copy; until then the readers know the marks."""
    store = make_store(tmp_path)
    assert store.known() is None
    store.write(GOOD)
    store.path.unlink()
    assert store.read() is None and store.known() == GOOD


def test_corrupt_tracking_files_none(tmp_path: Path) -> None:
    assert corrupt_tracking_files(tmp_path / "absent" / "tracking.json") == []


# ---- HTTP ------------------------------------------------------------------------------------


@pytest.fixture
def site(tmp_path: Path) -> Path:
    out = tmp_path / "site"
    out.mkdir()
    (out / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    (out / "app.js").write_text("console.log(1);", encoding="utf-8")
    (out / "smart.js").write_text("window.AtelierSmart = {};", encoding="utf-8")
    (out / "theme.js").write_text("window.AtelierTheme = 1;", encoding="utf-8")
    (out / "ds.js").write_text("window.AtlrDS = {};", encoding="utf-8")
    (out / "style.css").write_text("body{}", encoding="utf-8")
    (out / "data.js").write_text("window.ATELIER_DATA = {};", encoding="utf-8")
    (out / "data.json").write_text("{}", encoding="utf-8")
    (out / "secret.txt").write_text("nope", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("nope", encoding="utf-8")
    return out


@pytest.fixture
def server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    srv = make_server(site, make_store(tmp_path), port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def request(
    srv: AtelierServer,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    host: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host if host is not None else f"127.0.0.1:{port}")
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        if body is not None and "Content-Length" not in (headers or {}):
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def etag(srv: AtelierServer) -> str:
    return request(srv, "GET", "/api/state")[1]["etag"]


def put_json(srv: AtelierServer, payload: object, **extra: str) -> int:
    """PUT ``payload``; with the current revision as If-Match unless ``extra`` sets one."""
    headers = {"Content-Type": "application/json", **extra}
    if "If-Match" not in headers:
        headers["If-Match"] = etag(srv)
    status, _, _ = request(
        srv, "PUT", "/api/state", body=json.dumps(payload).encode(), headers=headers
    )
    return status


def test_binds_loopback_only(server: AtelierServer) -> None:
    assert server.server_address[0] == "127.0.0.1"


@pytest.mark.parametrize(
    ("path", "ctype", "text"),
    [
        ("/", "text/html; charset=utf-8", b"<!doctype html>"),
        ("/index.html", "text/html; charset=utf-8", b"<!doctype html>"),
        ("/app.js", "text/javascript; charset=utf-8", b"console.log"),
        ("/smart.js", "text/javascript; charset=utf-8", b"window.AtelierSmart"),
        ("/theme.js", "text/javascript; charset=utf-8", b"window.AtelierTheme"),
        ("/ds.js", "text/javascript; charset=utf-8", b"window.AtlrDS"),
        ("/style.css", "text/css; charset=utf-8", b"body"),
        ("/data.js?v=1", "text/javascript; charset=utf-8", b"window.ATELIER_DATA"),
        ("/data.json", "application/json; charset=utf-8", b"{}"),
    ],
)
def test_serves_the_site_files(server: AtelierServer, path: str, ctype: str, text: bytes) -> None:
    status, headers, body = request(server, "GET", path)
    assert status == 200
    assert headers["content-type"] == ctype
    assert body.startswith(text)
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "access-control-allow-origin" not in headers


def test_head_sends_headers_only(server: AtelierServer) -> None:
    status, headers, body = request(server, "HEAD", "/app.js")
    assert status == 200 and body == b"" and int(headers["content-length"]) > 0


@pytest.mark.parametrize(
    "path",
    [
        "/secret.txt",
        "/../outside.txt",
        "/%2e%2e/outside.txt",
        "/site/",
        "/api/",
        "/index.html/",
        "//etc/passwd",
    ],
)
def test_nothing_else_is_served(server: AtelierServer, path: str) -> None:
    status, _, body = request(server, "GET", path)
    assert status == 404
    assert b"nope" not in body


def test_missing_site_file_is_404(server: AtelierServer, site: Path) -> None:
    (site / "data.js").unlink()
    assert request(server, "GET", "/data.js")[0] == 404


@pytest.mark.parametrize(
    "host",
    ["evil.example.com", "evil.example.com:{port}", "127.0.0.1:1", "", "127.0.0.1.evil.com:{port}"],
)
def test_foreign_host_header_is_refused(server: AtelierServer, host: str) -> None:
    port = server.server_address[1]
    status, _, _ = request(server, "GET", "/", host=host.format(port=port))
    assert status == 403
    assert put_json(server, GOOD) == 204  # sanity: our own host still works


@pytest.mark.parametrize("host", ["localhost:{port}", "127.0.0.1:{port}", "LOCALHOST:{port}"])
def test_loopback_host_names_are_accepted(server: AtelierServer, host: str) -> None:
    port = server.server_address[1]
    assert request(server, "GET", "/", host=host.format(port=port))[0] == 200


def test_get_state_empty_is_204(server: AtelierServer) -> None:
    status, _, body = request(server, "GET", "/api/state")
    assert status == 204 and body == b""


def test_put_then_get_round_trips(server: AtelierServer) -> None:
    assert put_json(server, GOOD) == 204
    status, headers, body = request(server, "GET", "/api/state")
    assert status == 200
    assert headers["content-type"] == "application/json; charset=utf-8"
    assert json.loads(body) == GOOD


def test_put_then_get_keeps_stars_and_lenses(server: AtelierServer) -> None:
    state = _with(lenses=LENSES)
    state["items"]["0123456789abcdef"].update(star=True, star_at="2026-12-17T09:30:00Z")
    assert put_json(server, state) == 204
    _, _, body = request(server, "GET", "/api/state")
    assert json.loads(body) == state


def test_put_with_same_origin_header_is_accepted(server: AtelierServer) -> None:
    port = server.server_address[1]
    assert put_json(server, GOOD, Origin=f"http://localhost:{port}") == 204


def test_put_with_a_foreign_host_is_refused(server: AtelierServer) -> None:
    status, _, _ = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps(GOOD).encode(),
        headers={"Content-Type": "application/json"},
        host="evil.example.com",
    )
    assert status == 403
    assert request(server, "GET", "/api/state")[0] == 204


def test_put_from_another_origin_is_refused(server: AtelierServer) -> None:
    assert put_json(server, GOOD, Origin="https://evil.example.com") == 403
    assert request(server, "GET", "/api/state")[0] == 204


def test_put_rejects_invalid_state(server: AtelierServer) -> None:
    status, _, body = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps({"version": 2, "items": {"__proto__": {}}}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert status == 400 and b"forbidden" in body


@pytest.mark.parametrize(
    "body",
    [
        b"{not json",
        b'{"version": 2, "version": 2}',
        b'{"version": NaN}',
        b"\xff\xfe",
        b"[" * 100000,
    ],
)
def test_put_rejects_non_json(server: AtelierServer, body: bytes) -> None:
    status, _, _ = request(
        server, "PUT", "/api/state", body=body, headers={"Content-Type": "application/json"}
    )
    assert status == 400


def test_put_requires_json_content_type(server: AtelierServer) -> None:
    status, _, _ = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps(GOOD).encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert status == 415


def test_put_rejects_oversized_body_without_reading_it(server: AtelierServer) -> None:
    status, _, _ = request(
        server,
        "PUT",
        "/api/state",
        body=b"",
        headers={"Content-Type": "application/json", "Content-Length": str(MAX_BODY + 1)},
    )
    assert status == 413


@pytest.mark.parametrize("length", [None, "abc", "-1", "²", "1" * 5000, "1234567890"])
def test_put_requires_a_valid_length(server: AtelierServer, length: str | None) -> None:
    headers = {"Content-Type": "application/json"}
    if length is not None:
        headers["Content-Length"] = length
    status, _, _ = request(server, "PUT", "/api/state", headers=headers)
    assert status == 411


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/state"), ("DELETE", "/api/state"), ("OPTIONS", "/api/state"), ("PUT", "/")],
)
def test_other_methods_are_not_allowed(server: AtelierServer, method: str, path: str) -> None:
    status, headers, _ = request(server, method, path, body=b"")
    assert status == 405
    assert "access-control-allow-methods" not in headers


def test_corrupt_server_copy_gives_an_error_once_then_empty(
    server: AtelierServer, tmp_path: Path
) -> None:
    store = server.store
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{broken", encoding="utf-8")
    status, _, body = request(server, "GET", "/api/state")
    assert status == 500 and b"moved to" in body
    assert request(server, "GET", "/api/state")[0] == 204
    assert list(store.path.parent.glob("tracking.json.corrupt-*"))


def test_write_failure_is_a_500(server: AtelierServer, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(state: dict[str, Any], **_kw: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(server.store, "write", boom)
    assert put_json(server, GOOD) == 500


def test_log_lines_never_include_bodies(
    server: AtelierServer, capsys: pytest.CaptureFixture[str]
) -> None:
    put_json(server, _item(note="very private note"))
    assert "very private" not in capsys.readouterr().err


# ---- revisions: a stale copy never overwrites a newer one (final review I4) -------------------


def test_get_sends_a_revision_that_changes_with_every_save(server: AtelierServer) -> None:
    status, headers, _ = request(server, "GET", "/api/state")
    empty = headers["etag"]
    assert status == 204 and empty.startswith('"')
    assert put_json(server, GOOD) == 204
    status, headers, _ = request(server, "GET", "/api/state")
    assert status == 200 and headers["etag"] != empty
    first = headers["etag"]
    assert put_json(server, _item(level="replied")) == 204
    assert etag(server) not in (empty, first)


def test_put_answers_with_the_new_revision(server: AtelierServer) -> None:
    status, headers, _ = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps(GOOD).encode(),
        headers={"Content-Type": "application/json", "If-Match": etag(server)},
    )
    assert status == 204 and headers["etag"] == etag(server)


def test_put_without_if_match_is_refused(server: AtelierServer) -> None:
    status, _, body = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps(GOOD).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert status == 428 and b"If-Match" in body
    assert request(server, "GET", "/api/state")[0] == 204


def test_put_with_a_stale_revision_is_refused_and_keeps_the_newer_copy(
    server: AtelierServer,
) -> None:
    stale = etag(server)  # tab A reads
    assert put_json(server, GOOD) == 204  # tab B saves
    newer = etag(server)
    status, headers, body = request(
        server,
        "PUT",
        "/api/state",
        body=json.dumps(_item(level="interested")).encode(),
        headers={"Content-Type": "application/json", "If-Match": stale},
    )
    assert status == 412 and b"changed" in body
    assert headers["etag"] == newer
    assert json.loads(request(server, "GET", "/api/state")[2]) == GOOD


def test_if_match_may_list_several_revisions(server: AtelierServer) -> None:
    assert put_json(server, GOOD, **{"If-Match": f'"nope", {etag(server)}'}) == 204


def test_store_write_checks_the_revision_atomically(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    _, empty = store.read_with_revision()
    rev = store.write(GOOD, if_match=empty)
    assert store.read_with_revision() == (GOOD, rev)
    with pytest.raises(StaleRevision) as info:
        store.write(_item(level="replied"), if_match=empty)
    assert info.value.current == rev
    assert store.read() == GOOD


# ---- /api/status ------------------------------------------------------------------------------


@pytest.fixture
def status_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    srv = make_server(
        site, make_store(tmp_path), port=0, status_path=tmp_path / "local" / "status.json"
    )
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_status_is_read_fresh_on_every_request(
    status_server: AtelierServer, tmp_path: Path
) -> None:
    status, headers, body = request(status_server, "GET", "/api/status")
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert headers["cache-control"] == "no-store"
    assert json.loads(body)["state"] == "missing"
    path = tmp_path / "local" / "status.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"version": 1, "weak": {"items": ["slow"]}}), encoding="utf-8")
    out = json.loads(request(status_server, "GET", "/api/status")[2])
    assert out["state"] == "ok" and out["weak"]["items"] == ["slow"]
    path.write_text("{bad", encoding="utf-8")
    assert json.loads(request(status_server, "GET", "/api/status")[2])["state"] == "invalid"


def test_status_carries_the_refresh_health_line(
    status_server: AtelierServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tz = timezone(timedelta(hours=-6))
    monkeypatch.setattr(server_mod, "local_now", lambda: datetime(2026, 12, 19, 12, tzinfo=tz))
    out = json.loads(request(status_server, "GET", "/api/status")[2])
    assert out["refresh"]["state"] == "unknown"
    local = tmp_path / "local"
    local.mkdir(exist_ok=True)
    done = datetime(2026, 12, 19, 9, 2, tzinfo=tz).isoformat()
    (local / "refresh-status.json").write_text(
        json.dumps({"version": 1, "last": {"finished": done, "ok": True}}), encoding="utf-8"
    )
    out = json.loads(request(status_server, "GET", "/api/status")[2])
    assert out["refresh"]["text"] == "refreshed today 9:02am · next 9:00am tomorrow"


def test_local_now_is_aware() -> None:
    assert server_mod.local_now().tzinfo is not None


def test_status_without_a_path_is_missing(server: AtelierServer) -> None:
    status, _, body = request(server, "GET", "/api/status")
    assert status == 200 and json.loads(body)["state"] == "missing"


def test_status_needs_our_host(status_server: AtelierServer) -> None:
    status, _, _ = request(status_server, "GET", "/api/status", host="evil.example:80")
    assert status == 403


# ---- /api/kit (v8: the To do page's application panel) ----------------------------------------

KIT_TEXT = "# Kit\n\n## Exactly what they ask\n\n- Why us? (250 words)\n"


@pytest.fixture
def kit_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    kits = tmp_path / "local" / "applications"
    kits.mkdir(parents=True)
    (kits / "kit.md").write_text(KIT_TEXT, encoding="utf-8")
    (tmp_path / "local" / "secret.md").write_text("# secret\n", encoding="utf-8")
    (kits / "link.md").symlink_to(tmp_path / "local" / "secret.md")
    srv = make_server(site, make_store(tmp_path), port=0, kits_dir=kits)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_a_kit_is_served_as_json(kit_server: AtelierServer) -> None:
    status, headers, body = request(kit_server, "GET", "/api/kit?name=kit.md")
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert headers["cache-control"] == "no-store"
    out = json.loads(body)
    assert out["title"] == "Kit"
    assert out["questions"][0]["limit"] == "250 words"


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?name=",
        "?name=..%2Fsecret.md",
        "?name=../secret.md",
        "?name=%2Fetc%2Fpasswd",
        "?name=kit.md&name=other.md",
        "?other=kit.md",
        "?name=kit.txt",
    ],
)
def test_a_bad_kit_name_is_refused(kit_server: AtelierServer, query: str) -> None:
    status, _, body = request(kit_server, "GET", "/api/kit" + query)
    assert status == 400
    assert "secret" not in body.decode()


def test_a_symlinked_kit_is_refused(kit_server: AtelierServer) -> None:
    status, _, body = request(kit_server, "GET", "/api/kit?name=link.md")
    assert status == 400 and b"secret" not in body


def test_a_missing_kit_is_404(kit_server: AtelierServer) -> None:
    status, _, body = request(kit_server, "GET", "/api/kit?name=gone.md")
    assert status == 404 and json.loads(body)["error"].startswith("no such kit")


def test_without_a_kits_folder_there_are_no_kits(server: AtelierServer) -> None:
    assert request(server, "GET", "/api/kit?name=kit.md")[0] == 404


def test_kits_need_our_host_and_origin(kit_server: AtelierServer) -> None:
    assert request(kit_server, "GET", "/api/kit?name=kit.md", host="evil.example:80")[0] == 403
    status, _, _ = request(
        kit_server,
        "GET",
        "/api/kit?name=kit.md",
        headers={"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert status == 403


# ---- /api/inbox ---------------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16


@pytest.fixture
def inbox_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    from atelier.inbox import Inbox

    inbox = Inbox(tmp_path / "local" / "inbox", ingest=lambda: {"ingested": []})
    srv = make_server(site, make_store(tmp_path), port=0, inbox=inbox)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def token(srv: AtelierServer) -> str:
    status, headers, body = request(srv, "GET", "/api/inbox")
    assert status == 200 and headers["cache-control"] == "no-store"
    value: str = json.loads(body)["token"]
    return value


def upload(
    srv: AtelierServer,
    name: str = "shot.png",
    data: bytes = PNG,
    change: dict[str, str | None] | None = None,
) -> tuple[int, dict[str, Any]]:
    port = srv.server_address[1]
    headers: dict[str, str | None] = {
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/octet-stream",
        "X-Atelier-Token": token(srv),
        "X-Atelier-Filename": name,
        "X-Atelier-Modified": "1765000000000",
        "Sec-Fetch-Site": "same-origin",
    }
    headers.update(change or {})
    sent = {k: v for k, v in headers.items() if v is not None}
    status, _, body = request(srv, "POST", "/api/inbox", body=data, headers=sent)
    try:
        return status, json.loads(body)
    except ValueError:
        return status, {"text": body.decode()}


def test_inbox_listing_has_a_token_and_the_queue(inbox_server: AtelierServer) -> None:
    status, _, body = request(inbox_server, "GET", "/api/inbox")
    out = json.loads(body)
    assert status == 200
    assert len(out["token"]) > 30
    assert out["screenshots"] == [] and out["pages"] == 0


def test_inbox_upload_is_stored(inbox_server: AtelierServer, tmp_path: Path) -> None:
    status, out = upload(inbox_server, "Screen%20Shot%20%E2%80%93%201.png")
    assert status == 201
    assert out["saved"] == [{"name": "Screen Shot _ 1.png", "kind": "screenshot"}]
    target = tmp_path / "local" / "inbox" / "screenshots" / "Screen Shot _ 1.png"
    assert target.read_bytes() == PNG
    listing = json.loads(request(inbox_server, "GET", "/api/inbox")[2])
    assert [s["name"] for s in listing["screenshots"]] == ["Screen Shot _ 1.png"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-Atelier-Token": None}, 403),
        ({"X-Atelier-Token": "guess"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": "multipart/form-data; boundary=x"}, 415),
        ({"X-Atelier-Filename": None}, 400),
        ({"X-Atelier-Filename": "%ZZ"}, 400),
        ({"X-Atelier-Modified": "soon"}, 400),
        ({"Content-Length": "lots"}, 411),
        ({"Content-Length": "²"}, 411),
        ({"Content-Length": "1" * 5000}, 411),
        ({"Content-Length": "-5"}, 411),
        ({"X-Atelier-Filename": "a" * 3001}, 400),
    ],
)
def test_inbox_upload_guards(
    inbox_server: AtelierServer, tmp_path: Path, change: dict[str, str | None], code: int
) -> None:
    status, _ = upload(inbox_server, change=change)
    assert status == code
    assert not (tmp_path / "local" / "inbox" / "screenshots").exists()


def test_inbox_upload_from_a_foreign_host_is_refused(inbox_server: AtelierServer) -> None:
    status, _, _ = request(inbox_server, "POST", "/api/inbox", body=PNG, host="evil:80")
    assert status == 403
    status, _, _ = request(inbox_server, "GET", "/api/inbox", host="evil:80")
    assert status == 403


def test_inbox_upload_without_a_modified_time_is_fine(inbox_server: AtelierServer) -> None:
    status, _ = upload(inbox_server, change={"X-Atelier-Modified": None})
    assert status == 201


def test_inbox_refuses_bad_files_with_a_reason(inbox_server: AtelierServer) -> None:
    status, out = upload(inbox_server, "notes.txt", b"hello")
    assert status == 415
    assert "not a type" in out["error"]
    status, out = upload(inbox_server, "fake.png", b"GIF89a")
    assert status == 400
    assert "does not look like" in out["error"]


def test_inbox_refuses_oversized_bodies_unread(
    inbox_server: AtelierServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    import atelier.server as server_mod

    monkeypatch.setattr(server_mod, "MAX_UPLOAD", 10)
    status, out = upload(inbox_server)
    assert status == 413
    assert "larger than" in out["error"]


def test_inbox_page_upload_runs_ingest(inbox_server: AtelierServer) -> None:
    html = b"<!DOCTYPE html><p>x</p>"
    status, out = upload(inbox_server, "Jobs.html", html)
    assert status == 201
    assert out["ingest"] == {"ingested": []}


def test_inbox_write_failure_is_a_500(
    inbox_server: AtelierServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atelier.inbox import Inbox

    def boom(*_: Any) -> dict[str, Any]:
        raise OSError("disk full")

    monkeypatch.setattr(Inbox, "save", boom)
    status, out = upload(inbox_server)
    assert status == 500 and "disk full" in out["error"]


def test_inbox_without_an_inbox_is_404(server: AtelierServer) -> None:
    assert request(server, "GET", "/api/inbox")[0] == 404
    assert request(server, "POST", "/api/inbox", body=b"")[0] == 404


def test_inbox_accepts_a_long_encoded_name(inbox_server: AtelierServer) -> None:
    # A Handshake title of ~300 non-ASCII characters percent-encodes to well over 1000.
    name = "%E2%80%93" * 350 + ".png"
    status, out = upload(inbox_server, name)
    assert status == 201, out


def _raw_upload(srv: AtelierServer, length: int, body: bytes, *, half_close: bool) -> str:
    import socket

    port = srv.server_address[1]
    tok = token(srv)
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    head = (
        "POST /api/inbox HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
        "Content-Type: application/octet-stream\r\n"
        f"X-Atelier-Token: {tok}\r\nX-Atelier-Filename: slow.png\r\n"
        f"Content-Length: {length}\r\n\r\n"
    )
    sock.sendall(head.encode() + body)
    if half_close:
        sock.shutdown(socket.SHUT_WR)
    got = b""
    while chunk := sock.recv(4096):  # headers and body may come in separate packets
        got += chunk
    sock.close()
    return got.decode(errors="replace")


def test_inbox_short_body_is_refused_and_nothing_is_saved(
    inbox_server: AtelierServer, tmp_path: Path
) -> None:
    reply = _raw_upload(inbox_server, len(PNG) + 50, PNG, half_close=True)
    assert " 400 " in reply.split("\r\n")[0] and "incomplete" in reply
    assert not (tmp_path / "local" / "inbox" / "screenshots").exists()


def test_inbox_upload_has_a_total_read_deadline(
    inbox_server: AtelierServer, tmp_path: Path
) -> None:
    import socket
    import time

    inbox_server.upload_deadline = 0.5
    port = inbox_server.server_address[1]
    tok = token(inbox_server)
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    head = (
        "POST /api/inbox HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
        "Content-Type: application/octet-stream\r\n"
        f"X-Atelier-Token: {tok}\r\nX-Atelier-Filename: slow.png\r\n"
        "Content-Length: 1000\r\n\r\n"
    )
    start = time.monotonic()
    sock.sendall(head.encode() + PNG[:4])
    try:
        for _ in range(4):  # a trickle that never finishes inside the deadline
            time.sleep(0.2)
            sock.sendall(b"x")
    except OSError:
        pass
    reply = sock.recv(4096).decode(errors="replace")
    sock.close()
    assert reply.startswith(("HTTP/1.0 408", "HTTP/1.1 408")), reply
    assert time.monotonic() - start < 3
    assert not (tmp_path / "local" / "inbox" / "screenshots").exists()


def test_inbox_upload_then_ingest_end_to_end(site: Path, tmp_path: Path) -> None:
    from atelier.inbox import Inbox

    calls: list[list[str]] = []
    folder = tmp_path / "local" / "inbox"

    def ingest() -> dict[str, Any]:
        calls.append(sorted(p.name for p in folder.iterdir() if p.is_file()))
        return {"ingested": calls[-1]}

    srv = make_server(site, make_store(tmp_path), port=0, inbox=Inbox(folder, ingest=ingest))
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        status, out = upload(srv, "Jobs%20page.mhtml", b"MIME-Version: 1.0\r\n\r\nx")
        assert status == 201, out
        assert calls == [["Jobs page.mhtml"]]
        assert out["ingest"] == {"ingested": ["Jobs page.mhtml"]}
        assert (folder / "Jobs page.mhtml").stat().st_mode & 0o777 == 0o600
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


# ---- smart filters: /api/expand and /api/smart_filters -------------------------------------------


class ExpandRunner:
    def __init__(self, answer: str = '{"terms": ["machine learning", "neural networks"]}') -> None:
        self.answer = answer
        self.calls = 0
        self.gate: threading.Event | None = None
        self.started = threading.Event()

    def __call__(self, prompt: str, **_options: object) -> str:
        self.calls += 1
        self.started.set()
        if self.gate is not None:
            self.gate.wait(5)
        return self.answer


@pytest.fixture
def smart(tmp_path: Path) -> Any:
    from atelier.smart_filters import SmartFilters

    return SmartFilters(tmp_path / "local" / "smart_filters.json", ExpandRunner())


@pytest.fixture
def smart_server(site: Path, tmp_path: Path, smart: Any) -> Iterator[AtelierServer]:
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def smart_token(srv: AtelierServer) -> str:
    status, headers, body = request(srv, "GET", "/api/smart_filters")
    assert status == 200 and headers["cache-control"] == "no-store"
    value: str = json.loads(body)["token"]
    return value


def expand(
    srv: AtelierServer,
    payload: object = None,
    change: dict[str, str | None] | None = None,
    raw: bytes | None = None,
    path: str = "/api/expand",
) -> tuple[int, dict[str, str], dict[str, Any]]:
    port = srv.server_address[1]
    headers: dict[str, str | None] = {
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "X-Atelier-Token": smart_token(srv),
        "Sec-Fetch-Site": "same-origin",
    }
    headers.update(change or {})
    sent = {k: v for k, v in headers.items() if v is not None}
    body = raw if raw is not None else json.dumps(payload or {"interest": "Robotics"}).encode()
    status, got, data = request(srv, "POST", path, body=body, headers=sent)
    try:
        return status, got, json.loads(data)
    except ValueError:
        return status, got, {"text": data.decode()}


def test_expand_returns_terms_then_serves_the_cache(smart_server: AtelierServer) -> None:
    status, _, out = expand(smart_server)
    assert status == 200
    assert out == {
        "interest": "robotics",
        "terms": ["robotics", "machine learning", "neural networks"],
        "cached": False,
        "source": "ai",
        "note": None,
    }
    status, _, again = expand(smart_server, {"interest": "robotics"})
    assert status == 200 and again["cached"] is True and again["source"] == "cache"
    status, _, listing = request(smart_server, "GET", "/api/smart_filters")
    got = json.loads(listing)
    assert got["expansions"] == {"robotics": ["robotics", "machine learning", "neural networks"]}
    assert got["limits"] == {"interest": 39, "terms": 40, "term": 39}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-Atelier-Token": None}, 403),
        ({"X-Atelier-Token": "guess"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
        ({"Content-Length": "lots"}, 411),
        ({"Content-Length": "99999"}, 413),
    ],
)
def test_expand_guards(
    smart_server: AtelierServer, smart: Any, change: dict[str, str | None], code: int
) -> None:
    status, _, _ = expand(smart_server, change=change)
    assert status == code
    assert smart.cached() == {}


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"interest": "ai", "interest": "x"}',
        b"[]",
        b'{"interest": 5}',
        b'{"interest": ""}',
        b'{"interest": "ai", "more": 1}',
        json.dumps({"interest": "x" * 80}).encode(),
        b"\xff\xfe",
    ],
)
def test_expand_refuses_bad_bodies(smart_server: AtelierServer, body: bytes) -> None:
    status, _, out = expand(smart_server, raw=body)
    assert status == 400
    assert "error" in out


def test_expand_from_a_foreign_host_is_refused(smart_server: AtelierServer) -> None:
    status, _, _ = request(smart_server, "POST", "/api/expand", body=b"{}", host="evil:80")
    assert status == 403
    status, _, _ = request(smart_server, "GET", "/api/smart_filters", host="evil:80")
    assert status == 403


def test_expand_short_body_is_refused(smart_server: AtelierServer) -> None:
    smart_server.expand_deadline = 0.3
    status, _, _ = expand(smart_server, change={"Content-Length": "40"}, raw=b'{"interest":"ai"}')
    assert status == 400


def test_expand_without_smart_filters_is_404(server: AtelierServer) -> None:
    assert request(server, "GET", "/api/smart_filters")[0] == 404
    port = server.server_address[1]
    status, _, _ = request(
        server,
        "POST",
        "/api/expand",
        body=b'{"interest": "ai"}',
        headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
    )
    assert status == 404


def test_expand_is_rate_limited(site: Path, tmp_path: Path) -> None:
    from atelier.smart_filters import SmartFilters

    smart = SmartFilters(tmp_path / "sf.json", ExpandRunner(), rate=(1, 60.0))
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        assert expand(srv, {"interest": "ai"})[0] == 200
        status, headers, out = expand(srv, {"interest": "quantum"})
        assert status == 429
        assert 1 <= int(headers["retry-after"]) <= 60
        assert "try again" in out["error"]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_only_one_expansion_runs_at_a_time(site: Path, tmp_path: Path) -> None:
    from atelier.smart_filters import SmartFilters

    runner = ExpandRunner()
    runner.gate = threading.Event()
    smart = SmartFilters(tmp_path / "sf.json", runner)
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    first: list[int] = []
    try:
        slow = threading.Thread(target=lambda: first.append(expand(srv)[0]))
        slow.start()
        assert runner.started.wait(5)
        status, headers, out = expand(srv, {"interest": "quantum"})
        assert status == 429 and headers["retry-after"] == "5"
        assert "running" in out["error"]
        runner.gate.set()
        slow.join(5)
        assert first == [200]
        assert runner.calls == 1
    finally:
        runner.gate.set()
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_expand_falls_back_when_the_answer_is_unusable(site: Path, tmp_path: Path) -> None:
    from atelier.smart_filters import SmartFilters

    smart = SmartFilters(tmp_path / "sf.json", ExpandRunner("no json here"))
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        status, _, out = expand(srv, {"interest": "neuroscience"})
        assert status == 200
        assert out["source"] == "fallback" and out["cached"] is False
        assert "neurobiology" in out["terms"]
        assert out["note"] == "the AI answer was not a usable term list"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_get_on_expand_and_post_elsewhere_are_not_allowed(smart_server: AtelierServer) -> None:
    assert request(smart_server, "GET", "/api/expand")[0] == 404
    status, _, _ = request(smart_server, "POST", "/api/state", body=b"{}")
    assert status == 405


# ---- search by meaning: /api/expand-search ---------------------------------------------------------

MEANING = '{"terms": [{"term": "circuits", "weight": 0.9}, {"term": "probing", "weight": 0.4}]}'


@pytest.fixture
def meaning_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    from atelier.meaning_search import MeaningSearch
    from atelier.smart_filters import SmartFilters

    smart = SmartFilters(tmp_path / "local" / "smart_filters.json", ExpandRunner(MEANING))
    meaning = MeaningSearch(smart, tmp_path / "local" / "search_expansions.json")
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart, meaning=meaning)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


# ---- /api/kits (the To do page's Apply list) ---------------------------------------------------


@pytest.fixture
def kits_list_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:
    kits = tmp_path / "local" / "applications"
    kits.mkdir(parents=True)
    (kits / "2026-12-20-kit.md").write_text(KIT_TEXT, encoding="utf-8")
    (kits / "README.md").write_text("# readme\n", encoding="utf-8")
    (tmp_path / "local" / "secret.md").write_text("# secret\n", encoding="utf-8")
    (kits / "2026-12-21-link.md").symlink_to(tmp_path / "local" / "secret.md")
    srv = make_server(site, make_store(tmp_path), port=0, kits_dir=kits)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def search_expand(
    srv: AtelierServer, query: str = "Mechanistic interpretability", **kw: Any
) -> tuple[int, dict[str, str], dict[str, Any]]:
    return expand(srv, {"query": query}, path="/api/expand-search", **kw)


def test_expand_search_returns_weighted_terms_then_the_cache(meaning_server: AtelierServer) -> None:
    status, headers, out = search_expand(meaning_server)
    assert status == 200 and headers["cache-control"] == "no-store"
    assert out == {
        "query": "mechanistic interpretability",
        "terms": [
            {"term": "mechanistic interpretability", "weight": 1.0},
            {"term": "circuits", "weight": 0.9},
            {"term": "probing", "weight": 0.4},
        ],
        "cached": False,
        "source": "ai",
        "note": None,
    }
    status, _, again = search_expand(meaning_server, "mechanistic   interpretability?")
    assert status == 200 and again["cached"] is True and again["source"] == "cache"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-Atelier-Token": "guess"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Length": "lots"}, 411),
        ({"Content-Length": "99999"}, 413),
    ],
)
def test_expand_search_guards(
    meaning_server: AtelierServer, change: dict[str, str | None], code: int
) -> None:
    assert search_expand(meaning_server, change=change)[0] == code


@pytest.mark.parametrize(
    "body",
    [b"nope", b"[]", b'{"interest": "ai"}', b'{"query": 5}', b'{"query": "ok", "x": 1}', b"\xff"],
)
def test_expand_search_refuses_bad_bodies(meaning_server: AtelierServer, body: bytes) -> None:
    status, _, out = expand(meaning_server, raw=body, path="/api/expand-search")
    assert status == 400 and "error" in out


def test_expand_search_short_body_is_refused(meaning_server: AtelierServer) -> None:
    meaning_server.expand_deadline = 0.3
    status, _, _ = expand(
        meaning_server,
        change={"Content-Length": "40"},
        raw=b'{"query":"ai"}',
        path="/api/expand-search",
    )
    assert status == 400


def test_expand_search_is_404_without_the_service(smart_server: AtelierServer) -> None:
    assert search_expand(smart_server)[0] == 404


def test_expand_search_busy_and_rate_limited(site: Path, tmp_path: Path) -> None:
    from atelier.meaning_search import MeaningSearch
    from atelier.smart_filters import SmartFilters

    runner = ExpandRunner(MEANING)
    smart = SmartFilters(tmp_path / "sf.json", runner, rate=(1, 60.0))
    meaning = MeaningSearch(smart, tmp_path / "ms.json")
    srv = make_server(site, make_store(tmp_path), port=0, smart=smart, meaning=meaning)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        assert search_expand(srv, "first topic")[0] == 200
        status, headers, out = search_expand(srv, "second topic")
        assert status == 429 and 1 <= int(headers["retry-after"]) <= 60
        assert "try again" in out["error"]
        assert smart._busy.acquire(blocking=False)
        status, headers, _ = search_expand(srv, "third topic")
        smart._busy.release()
        assert status == 429 and headers["retry-after"] == "5"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_the_kits_are_listed_as_json(kits_list_server: AtelierServer) -> None:
    status, headers, body = request(kits_list_server, "GET", "/api/kits")
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert headers["cache-control"] == "no-store"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    [kit] = json.loads(body)["kits"]
    assert kit["slug"] == "2026-12-20-kit" and kit["deadline"] == "2026-12-20"
    assert b"secret" not in body


def test_the_kit_list_ignores_a_query_and_is_empty_without_a_folder(
    kits_list_server: AtelierServer, server: AtelierServer
) -> None:
    assert request(kits_list_server, "GET", "/api/kits?name=../secret.md")[0] == 200
    status, _, body = request(server, "GET", "/api/kits")
    assert status == 200 and json.loads(body) == {"kits": []}


def test_the_kit_list_is_read_only(kits_list_server: AtelierServer) -> None:
    for method in ("PUT", "POST", "DELETE"):
        status, _, _ = request(kits_list_server, method, "/api/kits", body=b"{}")
        assert status in (403, 404, 405, 411, 415)


def test_the_kit_list_needs_our_host_and_origin(kits_list_server: AtelierServer) -> None:
    assert request(kits_list_server, "GET", "/api/kits", host="evil.example:80")[0] == 403
    for headers in (
        {"Origin": "http://evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"},
    ):
        assert request(kits_list_server, "GET", "/api/kits", headers=headers)[0] == 403
    ok = {"Origin": f"http://127.0.0.1:{kits_list_server.server_address[1]}"}
    assert request(kits_list_server, "GET", "/api/kits", headers=ok)[0] == 200


@pytest.mark.parametrize("turn", ["show", "hide", ""])
def test_your_turn_of_a_verdict_is_saved(turn: str) -> None:
    state = _item(worth=turn, worth_at="2026-12-22T20:00:00.000Z", series="0123456789abcdef")
    assert validate_state(state) == state
