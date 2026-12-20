"""``/api/interest-weights``: same Origin, token, content-type and size rules as ``/api/expand``."""
# ruff: noqa: F811

import json
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_server import make_store, request, site  # noqa: F401  (fixture)

from atelier.me.areas import FILE_NAME, MAX_BODY
from atelier.server import AtelierServer, make_server

API = "/api/interest-weights"
GOOD = {
    "areas": [{"name": "Tide tables", "description": "x", "weight": 1}],
    "not_interested": ["a"],
}


@pytest.fixture
def weights_path(tmp_path: Path) -> Path:
    return tmp_path / "local" / FILE_NAME


@pytest.fixture
def srv(site: Path, tmp_path: Path, weights_path: Path) -> Iterator[AtelierServer]:
    server = make_server(site, make_store(tmp_path), port=0, weights_path=weights_path)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def get(server: AtelierServer, **kw: Any) -> tuple[int, dict[str, str], Any]:
    status, headers, body = request(server, "GET", API, **kw)
    return status, headers, (json.loads(body) if body.startswith(b"{") else body)


def post(
    server: AtelierServer,
    payload: object = GOOD,
    change: dict[str, str | None] | None = None,
    raw: bytes | None = None,
) -> tuple[int, Any]:
    port = server.server_address[1]
    headers: dict[str, str | None] = {
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "X-Atelier-Token": get(server)[2]["token"],
        "Sec-Fetch-Site": "same-origin",
    }
    headers.update(change or {})
    sent = {k: v for k, v in headers.items() if v is not None}
    body = raw if raw is not None else json.dumps(payload).encode()
    status, _, data = request(server, "POST", API, body=body, headers=sent)
    return status, (json.loads(data) if data.startswith(b"{") else data)


def test_get_empty_then_round_trip(srv: AtelierServer, weights_path: Path) -> None:
    status, headers, doc = get(srv)
    assert status == 200 and headers["cache-control"] == "no-store"
    assert doc["areas"] == [] and doc["updated"] is None and doc["token"]
    status, saved = post(srv)
    assert status == 200 and saved["areas"][0]["name"] == "Tide tables"
    assert json.loads(weights_path.read_text())["not_interested"] == ["a"]
    assert get(srv)[2]["areas"] == saved["areas"]


def test_get_wrong_host_or_origin(srv: AtelierServer) -> None:
    port = srv.server_address[1]
    assert get(srv, host="evil.example")[0] in (400, 403)
    assert get(srv, headers={"Origin": "http://evil.example"})[0] == 403
    assert get(srv, headers={"Origin": f"http://127.0.0.1:{port}"})[0] == 200


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"Origin": None}, 403),
        ({"Origin": "http://evil.example"}, 403),
        ({"X-Atelier-Token": None}, 403),
        ({"X-Atelier-Token": "stale"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": None}, 415),
        ({"Content-Length": "x"}, 411),
    ],
)
def test_post_guards(srv: AtelierServer, weights_path: Path, change: Any, status: int) -> None:
    got, _ = post(srv, change=change)
    assert got == status and not weights_path.exists()


def test_post_too_large(srv: AtelierServer, weights_path: Path) -> None:
    got, _ = post(srv, raw=b" " * (MAX_BODY + 1))
    assert got == 413 and not weights_path.exists()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"areas": []},
        {"areas": [], "not_interested": [], "extra": 1},
        {"areas": "x", "not_interested": []},
        {"areas": [{"name": "a", "weight": 3}], "not_interested": []},
        {"areas": [], "not_interested": [1]},
    ],
)
def test_post_invalid(srv: AtelierServer, weights_path: Path, payload: object) -> None:
    got, body = post(srv, payload)
    assert got == 400 and body["error"] and not weights_path.exists()


@pytest.mark.parametrize("raw", [b"{", b"\xff\xfe", b"NaN"])
def test_post_bad_json(srv: AtelierServer, raw: bytes) -> None:
    assert post(srv, raw=raw)[0] == 400


def test_post_truncated_body(srv: AtelierServer, weights_path: Path) -> None:
    port = srv.server_address[1]
    token = get(srv)[2]["token"]
    head = (
        f"POST {API} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
        f"Content-Type: application/json\r\nX-Atelier-Token: {token}\r\nContent-Length: 50\r\n\r\n{{"
    )
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(head.encode())
        sock.shutdown(socket.SHUT_WR)
        assert b" 400 " in sock.recv(4096).split(b"\r\n")[0] + b" "
    assert not weights_path.exists()


def test_unconfigured_is_404(site: Path, tmp_path: Path) -> None:
    server = make_server(site, make_store(tmp_path), port=0)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        assert request(server, "GET", API)[0] == 404
        assert request(server, "POST", API, body=b"{}")[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
