"""D157: your past writing can be browsed, privately (``GET /api/writing``; invented pieces)."""

import json
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
from test_apply_details import DOC_ID, NOT_YOURS, PDF_ID, SLIDES_ID, UNSURE, write_writing
from test_server import make_store, request, site  # noqa: F401 - the site fixture
from test_server_apply import start

from atelier.server import AtelierServer, make_server
from atelier.writing import library, piece_text


def test_every_piece_is_listed_yours_first_newest_first(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    raw = json.loads((writing / "catalog.json").read_text())
    raw["pieces"][0].update(date="2026-11-02", words=640, kind="essay", target="Kite Society")
    raw["pieces"][2].update(date="2026-12-01T10:00:00Z", words=True)
    raw["pieces"][3]["title"] = " "
    (writing / "catalog.json").write_text(json.dumps(raw))
    got = library(writing)
    assert [p["id"] for p in got][:2] == [SLIDES_ID, DOC_ID]
    assert got[-1]["id"] == NOT_YOURS and got[-1]["author"] == "not user"
    essay = got[1]
    assert (essay["title"], essay["kind"], essay["target"]) == (
        "Essay one",
        "essay",
        "Kite Society",
    )
    assert (essay["date"], essay["words"], essay["drafts"]) == ("2026-11-02", 640, 3)
    assert essay["url"] == f"https://docs.google.com/document/d/{DOC_ID}/edit" and essay["readable"]
    assert got[0]["words"] is None and got[0]["date"] == "2026-12-01"
    by_id = {p["id"]: p for p in got}
    assert by_id[UNSURE]["title"] == "untitled" and by_id[UNSURE]["author"] == "uncertain"
    assert by_id[NOT_YOURS]["readable"] is False and by_id[NOT_YOURS]["url"] is None


def test_a_piece_reads_as_saved_and_nothing_else_does(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    assert piece_text(writing, DOC_ID) == "Body"
    assert piece_text(writing, UNSURE) == "no front matter"
    assert piece_text(writing, NOT_YOURS) is None  # listed, but its text is not saved
    (writing / "docs" / "stray.md").write_text("private")
    for name in ("stray", "../catalog", "", "..\\x"):  # only what the catalogue lists
        assert piece_text(writing, name) is None
    (writing / "docs" / f"{PDF_ID}.md").unlink()
    (writing / "docs" / f"{PDF_ID}.md").symlink_to(writing / "catalog.json")
    assert piece_text(writing, PDF_ID) is None


def test_an_id_with_a_path_in_it_opens_nothing(tmp_path: Path) -> None:
    writing = write_writing(tmp_path)
    (writing / "catalog.json").write_text(
        json.dumps({"pieces": [{"canonical_id": "../secret", "title": "x"}]})
    )
    (writing / "secret.md").write_text("private")
    assert piece_text(writing, "../secret") is None


def test_no_catalogue_is_an_empty_library(tmp_path: Path) -> None:
    assert library(tmp_path) == []


@pytest.fixture
def srv(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:  # noqa: F811
    writing = write_writing(tmp_path)
    yield from start(make_server(site, make_store(tmp_path), port=0, writing_dir=writing))


@pytest.fixture
def plain(site: Path, tmp_path: Path) -> Iterator[AtelierServer]:  # noqa: F811
    yield from start(make_server(site, make_store(tmp_path), port=0))


def test_the_route_lists_and_opens(srv: AtelierServer) -> None:
    status, headers, body = request(srv, "GET", "/api/writing")
    assert status == 200 and headers["cache-control"] == "no-store"
    assert len(json.loads(body)["pieces"]) == 5
    status, _, body = request(srv, "GET", f"/api/writing?id={quote(DOC_ID)}")
    assert status == 200 and json.loads(body) == {"id": DOC_ID, "text": "Body"}
    assert request(srv, "GET", "/api/writing?id=nope")[0] == 404


def test_the_route_is_read_only_and_ours(srv: AtelierServer, plain: AtelierServer) -> None:
    assert request(plain, "GET", "/api/writing")[0] == 404
    assert request(srv, "GET", "/api/writing", headers={"Origin": "http://evil.example"})[0] == 403
    assert request(srv, "GET", "/api/writing", host="evil.example")[0] in (400, 403)
    assert request(srv, "POST", "/api/writing", body=b"{}")[0] in (403, 404, 405, 411, 415)


def test_a_damaged_catalogue_is_a_500_without_its_text(srv: AtelierServer, tmp_path: Path) -> None:
    (tmp_path / "writing" / "catalog.json").write_text("{private words")
    status, _, body = request(srv, "GET", "/api/writing")
    assert status == 500 and b"private" not in body
