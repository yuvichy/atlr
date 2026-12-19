"""``local/me`` storage: safe uploads of resumes and writing samples, their text, removal."""

import json
import os
import stat
from datetime import datetime
from pathlib import Path

import pytest

from atelier.me.files import private_dir, read_json, write_json
from atelier.me.materials import (
    MAX_BYTES,
    MAX_FILES,
    MaterialError,
    Materials,
    MissingMaterial,
    UnsupportedMaterial,
)

NOW = datetime(2026, 12, 19, 10, 0)


def _docx() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", "<w/>")
    return buf.getvalue()


DOCX = _docx()
PDF = b"%PDF-1.7\n" + b"\0" * 20


def make(tmp_path: Path, **kw: object) -> Materials:
    return Materials(tmp_path / "local" / "me", clock=lambda: NOW, **kw)  # type: ignore[arg-type]


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_add_a_text_file_writes_private_files_and_an_index(tmp_path: Path) -> None:
    m = make(tmp_path)
    out = m.add("My Resume.md", "resume", b"# Ada\nI built a spiking network.")
    assert out == [
        {
            "name": "My Resume.md",
            "kind": "resume",
            "bytes": 32,
            "uploaded": NOW.isoformat(),
            "text_chars": 32,
        }
    ]
    root = tmp_path / "local" / "me"
    assert mode(root) == 0o700 and mode(root / "materials") == 0o700
    assert mode(root / "materials" / "My Resume.md") == 0o600
    assert mode(root / "materials.json") == 0o600
    assert json.loads((root / "materials.json").read_text())["version"] == 1
    assert m.listing() == out


def test_texts_returns_what_was_extracted(tmp_path: Path) -> None:
    m = make(tmp_path)
    m.add("a.txt", "writing", b"hello there")
    ((entry, text),) = m.texts()
    assert entry["name"] == "a.txt" and text == "hello there"


def test_names_are_never_reused(tmp_path: Path) -> None:
    m = make(tmp_path)
    m.add("a.txt", "other", b"one")
    out = m.add("a.txt", "other", b"two")
    assert [e["name"] for e in out] == ["a.txt", "a (2).txt"]
    assert sorted(t for _, t in m.texts()) == ["one", "two"]


def test_docx_and_pdf_use_the_extractor(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def fake(path: Path, ext: str) -> str:
        calls.append((path.name, ext))
        return "extracted"

    m = make(tmp_path, extract=fake)
    m.add("cv.docx", "resume", DOCX)
    m.add("cv.pdf", "resume", PDF)
    assert calls == [("cv.docx", ".docx"), ("cv.pdf", ".pdf")]


@pytest.mark.parametrize(
    ("name", "data", "kind", "error"),
    [
        ("a.exe", b"MZ", "other", UnsupportedMaterial),
        ("a.txt", b"", "other", MaterialError),
        ("a.pdf", b"<html>", "resume", MaterialError),
        ("a.docx", b"%PDF-1", "resume", MaterialError),
        ("a.docx", b"PK\x03\x04junk", "resume", MaterialError),
        ("a.txt", b"bin\0ary", "other", MaterialError),
        ("a.txt", b"\xff\xfe", "other", MaterialError),
        ("a.txt", b"fine", "cv", MaterialError),
        ("a.txt", b"x" * (MAX_BYTES + 1), "other", MaterialError),
    ],
)
def test_bad_uploads_are_refused(
    tmp_path: Path, name: str, data: bytes, kind: str, error: type[Exception]
) -> None:
    m = make(tmp_path)
    with pytest.raises(error):
        m.add(name, kind, data)
    assert m.listing() == []
    assert not list((tmp_path / "local" / "me" / "materials").glob("*"))


def test_a_file_with_no_readable_text_is_removed_again(tmp_path: Path) -> None:
    from atelier.me.extract import ExtractError

    def fail(path: Path, ext: str) -> str:
        raise ExtractError("no text could be read from x")

    m = make(tmp_path, extract=fail)
    with pytest.raises(MaterialError, match="no text"):
        m.add("scan.pdf", "resume", PDF)
    assert m.listing() == []
    assert not list((tmp_path / "local" / "me" / "materials").glob("*"))


def test_at_most_thirty_files(tmp_path: Path) -> None:
    m = make(tmp_path)
    for n in range(MAX_FILES):
        m.add(f"f{n}.txt", "other", b"x")
    with pytest.raises(MaterialError, match="at most"):
        m.add("one-more.txt", "other", b"x")


def test_remove_deletes_the_file_its_text_and_the_entry(tmp_path: Path) -> None:
    m = make(tmp_path)
    m.add("a.txt", "other", b"one")
    m.add("b.txt", "other", b"two")
    assert [e["name"] for e in m.remove("a.txt")] == ["b.txt"]
    root = tmp_path / "local" / "me"
    assert not (root / "materials" / "a.txt").exists()
    assert not (root / "text" / "a.txt.txt").exists()


@pytest.mark.parametrize("name", ["nope.txt", "../x", "", "a/b.txt"])
def test_remove_unknown_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(MissingMaterial):
        make(tmp_path).remove(name)


def test_a_symlinked_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "me").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(MaterialError, match="symbolic link"):
        make(tmp_path).add("a.txt", "other", b"x")
    assert not list((tmp_path / "elsewhere").iterdir())


def test_a_damaged_index_reads_as_empty(tmp_path: Path) -> None:
    m = make(tmp_path)
    m.add("a.txt", "other", b"x")
    (tmp_path / "local" / "me" / "materials.json").write_text("{nope")
    assert m.listing() == []
    (tmp_path / "local" / "me" / "materials.json").write_text(
        '{"version":1,"files":[1,{"name":2}]}'
    )
    assert m.listing() == []


def test_texts_skips_entries_whose_text_vanished(tmp_path: Path) -> None:
    m = make(tmp_path)
    m.add("a.txt", "other", b"x")
    (tmp_path / "local" / "me" / "text" / "a.txt.txt").unlink()
    assert m.texts() == []


# -- files helpers ----------------------------------------------------------------------------


def test_json_helpers(tmp_path: Path) -> None:
    path = tmp_path / "d" / "x.json"
    assert read_json(path) is None
    write_json(path, {"version": 1, "a": 2})
    assert read_json(path) == {"version": 1, "a": 2}
    assert mode(path) == 0o600
    path.write_text("[1]")
    assert read_json(path) is None
    path.write_text("{bad")
    assert read_json(path) is None
    path.write_text('{"version": 2}')
    assert read_json(path) is None


def test_private_dir_fixes_the_mode(tmp_path: Path) -> None:
    d = tmp_path / "x"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)
    private_dir(d)
    assert mode(d) == 0o700


@pytest.mark.parametrize(
    "bad", ["../evil.txt", "a/b.txt", "a..txt", ".hid.txt", "x.exe", "a\\b.txt"]
)
def test_names_in_a_tampered_index_are_not_trusted(tmp_path: Path, bad: str) -> None:
    m = make(tmp_path)
    m.add("ok.txt", "other", b"x")
    index = tmp_path / "local" / "me" / "materials.json"
    data = json.loads(index.read_text())
    data["files"].append({**data["files"][0], "name": bad})
    index.write_text(json.dumps(data))
    assert [e["name"] for e in m.listing()] == ["ok.txt"]
    with pytest.raises(MissingMaterial):
        m.remove(bad)
    assert [e["name"] for e, _ in m.texts()] == ["ok.txt"]
