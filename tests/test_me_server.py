"""``/api/me`` over HTTP: the inbox's checks (loopback Host, our Origin, a per-process token, a
non-simple content type) in front of the materials, jobs and apply endpoints."""

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_me_service import World
from test_server import make_store, request

from atelier.me.files import write_json
from atelier.me.learn import _empty
from atelier.server import AtelierServer, make_server

DOCX = b"PK\x03\x04" + b"\0" * 20


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def srv(tmp_path: Path, world: World) -> Iterator[AtelierServer]:
    site = tmp_path / "site"
    site.mkdir()
    from atelier.inbox import Inbox

    server = make_server(
        site,
        make_store(tmp_path),
        port=0,
        me=world.service(),
        inbox=Inbox(tmp_path / "local" / "inbox"),
    )
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def get_state(srv: AtelierServer) -> dict[str, Any]:
    status, headers, body = request(srv, "GET", "/api/me")
    assert status == 200 and headers["cache-control"] == "no-store"
    out: dict[str, Any] = json.loads(body)
    return out


def test_what_was_learned_is_said_by_the_private_api(srv: AtelierServer, world: World) -> None:
    assert json.loads(request(srv, "GET", "/api/me/learned")[2]) == {"said": {}, "unmatched": []}
    said = [{"id": "s1", "text": "you put birdsong above tides", "from": ["starred Lab 20"]}]
    run = {"id": "r1", "at": "2026-12-22T09:00:00-05:00", "moved": 2, "said": said, "shown": []}
    write_json(
        world.root / "learned.json",
        {**_empty(), "runs": [{**run, "order": {"5": []}}], "unmatched": ["Kite Lab"]},
    )
    status, headers, body = request(srv, "GET", "/api/me/learned")
    assert status == 200 and headers["cache-control"] == "no-store"
    assert json.loads(body) == {"said": {"r1": said}, "unmatched": ["Kite Lab"]}
    evil = {"Origin": "https://evil.example.com"}
    assert request(srv, "GET", "/api/me/learned", headers=evil)[0] == 403


def send(
    srv: AtelierServer,
    method: str,
    path: str,
    body: bytes | None = None,
    *,
    ctype: str | None = "application/json",
    change: dict[str, str | None] | None = None,
) -> tuple[int, dict[str, Any]]:
    port = srv.server_address[1]
    headers: dict[str, str | None] = {
        "Origin": f"http://127.0.0.1:{port}",
        "X-Atelier-Token": get_state(srv)["token"],
        "Sec-Fetch-Site": "same-origin",
        "Content-Type": ctype,
    }
    headers.update(change or {})
    sent = {k: v for k, v in headers.items() if v is not None}
    status, _, raw = request(srv, method, path, body=body, headers=sent)
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, {"text": raw.decode()}


def put_file(
    srv: AtelierServer,
    name: str = "resume.md",
    data: bytes = b"I built spiking networks\nand more",
    kind: str = "resume",
    change: dict[str, str | None] | None = None,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str | None] = {"X-Atelier-Filename": name, "X-Atelier-Kind": kind}
    headers.update(change or {})
    return send(
        srv, "POST", "/api/me/materials", data, ctype="application/octet-stream", change=headers
    )


def test_get_me_is_the_contract_shape(srv: AtelierServer) -> None:
    out = get_state(srv)
    assert set(out) == {
        "token",
        "materials",
        "suggestions",
        "about",
        "areas",
        "moved",
        "ratings_summary",
        "jobs",
    }
    assert out["materials"] == [] and out["suggestions"] is None


def test_D155_confirming_the_summary_needs_its_key(srv: AtelierServer, world: World) -> None:
    file = world.root / "summaries" / "interests.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("## Likes\n- kites\n", encoding="utf-8")
    assert srv.me is not None
    srv.me.summary_path = file
    key = get_state(srv)["about"]["key"]
    assert send(srv, "POST", "/api/me/about", b'{"key": 3}')[0] == 400
    assert send(srv, "POST", "/api/me/about", b"{}", ctype="text/plain")[0] == 415
    status, out = send(srv, "POST", "/api/me/about", b'{"key": "stale"}')
    assert status == 400 and "has changed" in out["error"]
    status, out = send(srv, "POST", "/api/me/about", json.dumps({"key": key}).encode())
    assert status == 200 and out["about"]["confirmed"]
    assert get_state(srv)["about"]["confirmed"]


def test_upload_list_and_delete(srv: AtelierServer) -> None:
    status, out = put_file(srv, "My%20Resume.md")
    assert status == 201 and out["materials"][0]["name"] == "My Resume.md"
    assert get_state(srv)["materials"][0]["kind"] == "resume"
    status, out = send(srv, "DELETE", "/api/me/materials/My%20Resume.md", ctype=None)
    assert status == 200 and out["materials"] == []
    status, out = send(srv, "DELETE", "/api/me/materials/My%20Resume.md", ctype=None)
    assert status == 404


def test_the_x_filename_and_x_kind_aliases_work(srv: AtelierServer) -> None:
    status, out = put_file(
        srv,
        change={
            "X-Atelier-Filename": None,
            "X-Atelier-Kind": None,
            "X-Filename": "a.txt",
            "X-Kind": "writing",
        },
    )
    assert status == 201 and out["materials"][0]["kind"] == "writing"
    status, out = put_file(srv, "b.txt", change={"X-Atelier-Kind": None})
    assert out["materials"][1]["kind"] == "other"


def test_the_inbox_token_is_not_accepted_for_writes(srv: AtelierServer) -> None:
    inbox_token = json.loads(request(srv, "GET", "/api/inbox")[2])["token"]
    status, _ = put_file(srv, change={"X-Atelier-Token": inbox_token})
    assert status == 403


@pytest.mark.parametrize(
    ("name", "data", "kind", "code"),
    [
        ("a.exe", b"MZ", "other", 415),
        ("a.pdf", b"<html>", "resume", 400),
        ("a.txt", b"fine", "cv", 400),
        ("a.txt", b"", "other", 400),
    ],
)
def test_bad_uploads_have_reasons(
    srv: AtelierServer, name: str, data: bytes, kind: str, code: int
) -> None:
    status, out = put_file(srv, name, data, kind)
    assert status == code and out["error"]


def test_upload_guards(srv: AtelierServer) -> None:
    cases: list[tuple[dict[str, str | None], int]] = [
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-Atelier-Token": "nope"}, 403),
        ({"X-Atelier-Token": None}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"X-Atelier-Filename": "bad%ZZ"}, 400),
        ({"X-Atelier-Filename": None}, 400),
    ]
    for change, code in cases:
        extra = {k: v for k, v in change.items()}
        headers: dict[str, str | None] = {"X-Atelier-Filename": "a.txt", "X-Atelier-Kind": "other"}
        headers.update(extra)
        status, _ = send(
            srv,
            "POST",
            "/api/me/materials",
            b"hello",
            ctype=headers.pop("Content-Type", "application/octet-stream"),
            change=headers,
        )
        assert status == code, change
    assert get_state(srv)["materials"] == []


def test_a_foreign_host_and_a_cross_origin_read_are_refused(srv: AtelierServer) -> None:
    assert request(srv, "GET", "/api/me", host="evil:80")[0] == 403
    port = srv.server_address[1]
    status, _, _ = request(srv, "GET", "/api/me", headers={"Origin": "http://evil.example"})
    assert status == 403 and port


def test_oversized_and_incomplete_uploads(
    srv: AtelierServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atelier import server

    monkeypatch.setattr(server, "ME_MAX_UPLOAD", 10)
    status, _ = put_file(srv, "a.txt", b"x" * 11)
    assert status == 413
    monkeypatch.undo()
    srv.upload_deadline = 0.2
    status, _ = put_file(srv, "a.txt", b"hello", change={"Content-Length": "9"})
    assert status == 400


def test_a_missing_content_length_is_refused(srv: AtelierServer) -> None:
    status, _ = send(srv, "POST", "/api/me/rate", None, change={"Transfer-Encoding": "chunked"})
    assert status in (400, 411)


def test_suggest_and_apply_round_trip(srv: AtelierServer, world: World) -> None:
    put_file(srv)
    put_file(srv, "notes.txt", b"no rocks please", "writing")
    status, out = send(srv, "POST", "/api/me/suggest", b"{}")
    assert status == 202 and out["running"] is True
    world_service = srv.me
    assert world_service is not None
    world_service.wait()
    items = get_state(srv)["suggestions"]["items"]
    assert len(items) == 2
    body = json.dumps({"ids": [items[0]["id"]], "action": "apply"}).encode()
    status, out = send(srv, "POST", "/api/me/suggestions/apply", body)
    assert status == 200 and out["tiers"] == {"core": 4, "maybe": 5, "off-topic": 6}
    assert out["items"][0]["status"] == "applied"


def test_suggest_from_corrections_and_a_bad_source(srv: AtelierServer, world: World) -> None:
    status, out = send(srv, "POST", "/api/me/suggest", b'{"from": "elsewhere"}')
    assert status == 400 and "corrections" in out["error"]
    status, out = send(srv, "POST", "/api/me/suggest", b'{"from": "corrections"}')
    assert status == 202 and out["started"] is True
    assert srv.me is not None
    srv.me.wait()
    assert "Correct" in get_state(srv)["jobs"]["suggest"]["error"]  # none made yet


def test_rate_starts_a_job(srv: AtelierServer) -> None:
    status, out = send(srv, "POST", "/api/me/rate", b"")
    assert status == 202 and out["running"] is True
    assert srv.me is not None
    srv.me.wait()
    assert get_state(srv)["ratings_summary"]["rated"] == 12


@pytest.mark.parametrize(
    "body",
    [
        b"[1]",
        b"{bad",
        b'{"ids": "x", "action": "apply"}',
        b'{"ids": []}',
        b'{"ids": [], "action": "boom"}',
    ],
)
def test_apply_bad_bodies(srv: AtelierServer, body: bytes) -> None:
    status, out = send(srv, "POST", "/api/me/suggestions/apply", body)
    assert status == 400 and out["error"]


def test_an_oversized_json_body_and_unknown_routes(srv: AtelierServer) -> None:
    status, _ = send(srv, "POST", "/api/me/rate", b" " * (64 * 1024 + 1))
    assert status == 413
    assert send(srv, "POST", "/api/me/nothing", b"{}")[0] == 404
    assert send(srv, "POST", "/api/me/rate", b"{}", ctype="text/plain")[0] == 415
    assert send(srv, "DELETE", "/api/state", ctype=None)[0] == 405
    assert send(srv, "DELETE", "/api/me/materials/a%2Fb%ZZ", ctype=None)[0] == 400


def test_without_a_service_everything_is_404(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    server = make_server(site, make_store(tmp_path), port=0)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        hdr = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
        assert request(server, "GET", "/api/me")[0] == 404
        assert request(server, "POST", "/api/me/rate", body=b"{}", headers=hdr)[0] == 404
        assert request(server, "DELETE", "/api/me/materials/a.txt", headers=hdr)[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_a_failing_disk_is_a_500(srv: AtelierServer, monkeypatch: pytest.MonkeyPatch) -> None:
    assert srv.me is not None

    def boom(*a: object, **k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(srv.me.materials, "add", boom)
    assert put_file(srv)[0] == 500
    monkeypatch.setattr(srv.me.materials, "remove", boom)
    assert send(srv, "DELETE", "/api/me/materials/a.txt", ctype=None)[0] == 500


def test_delete_from_a_foreign_host_is_refused(srv: AtelierServer) -> None:
    assert request(srv, "DELETE", "/api/me/materials/a.txt", host="evil:80")[0] == 403
