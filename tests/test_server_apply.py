"""GET /api/apply: what each application asks for (P17), served mode only, read-only."""

import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_apply_details import PARAPHRASE, PROMPT, write_writing
from test_server import make_store, request, site  # noqa: F401 - the site fixture

from atelier.server import AtelierServer, make_server


def start(srv: AtelierServer) -> Iterator[AtelierServer]:
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


@pytest.fixture
def apply_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:  # noqa: F811
    writing = write_writing(tmp_path)
    (site / "data.json").write_text(json.dumps({"items": [{"id": "item-a", "first_year": "no"}]}))
    yield from start(make_server(site, make_store(tmp_path), port=0, writing_dir=writing))


@pytest.fixture
def plain_server(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:  # noqa: F811
    yield from start(make_server(site, make_store(tmp_path), port=0))


def test_it_returns_the_joined_details(apply_server: AtelierServer) -> None:
    status, headers, body = request(apply_server, "GET", "/api/apply")
    assert status == 200 and headers["content-type"].startswith("application/json")
    got = json.loads(body)["apply"]
    a = got["item-a"]
    assert [p["text"] for p in a["prompts"]] == [PROMPT, PARAPHRASE]
    assert [p["paraphrase"] for p in a["prompts"]] == [False, True]
    assert a["first_year_listed"] == "no"
    assert len(a["prompts"][0]["pieces"]) == 3
    assert "why_lines" not in body.decode()


def test_without_a_writing_folder_it_is_a_404(plain_server: AtelierServer) -> None:
    assert request(plain_server, "GET", "/api/apply")[0] == 404


def test_it_is_get_only(apply_server: AtelierServer) -> None:
    for method in ("PUT", "POST", "DELETE"):
        status, _, _ = request(apply_server, method, "/api/apply", body=b"{}")
        assert status in (403, 404, 405, 411, 415)


def test_it_needs_our_host_and_origin(apply_server: AtelierServer) -> None:
    assert request(apply_server, "GET", "/api/apply", host="evil.example:80")[0] == 403
    bad = {"Origin": "http://evil.example"}
    assert request(apply_server, "GET", "/api/apply", headers=bad)[0] == 403


def test_a_broken_file_is_a_500(apply_server: AtelierServer, tmp_path: Path) -> None:
    (tmp_path / "writing" / "catalog.json").write_text("{not json")
    assert request(apply_server, "GET", "/api/apply")[0] == 500
