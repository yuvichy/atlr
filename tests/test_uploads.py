"""``local/inbox`` uploads from the site ("Add saved pages or screenshots"): saved pages go to the inbox for
``atelier ingest``, screenshots to ``inbox/screenshots`` for the next Claude session to read.
Unit tests of ``atelier.inbox``; the HTTP side is in ``test_server.py``."""

import io
import os
import stat
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from atelier.inbox import MAX_UPLOAD, Inbox, UploadError, safe_name

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 32
HTML = b"<!DOCTYPE html>\n<!-- saved from url=(0024)https://example.org/abc -->\n<p>hi</p>"
MHTML = b"From: <Saved by Blink>\r\nMIME-Version: 1.0\r\n\r\nbody"
NOW = datetime(2026, 12, 18, 15, 30)


def make(tmp_path: Path, ingest: Any = None) -> Inbox:
    return Inbox(tmp_path / "local" / "inbox", ingest=ingest, clock=lambda: NOW)


def zipped(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize(
    ("raw", "ext", "want"),
    [
        ("Handshake – Jobs.html", ".html", "Handshake _ Jobs.html"),
        ("../../etc/passwd.html", ".html", "passwd.html"),
        ("..\\..\\win.html", ".html", "win.html"),
        (".hidden.png", ".png", "hidden.png"),
        ("", ".png", "upload.png"),
        ("...", ".jpg", "upload.jpg"),
        ("a" * 300 + ".png", ".png", "a" * 100 + ".png"),
        ("x" + chr(0x202E) + chr(0) + "y.png", ".png", "x__y.png"),
        (
            "Screen Shot 2026-12-18 at 3.10.04 PM.png",
            ".png",
            "Screen Shot 2026-12-18 at 3.10.04 PM.png",
        ),
    ],
)
def test_safe_names(raw: str, ext: str, want: str) -> None:
    assert safe_name(raw, ext) == want


def test_a_screenshot_goes_to_the_reading_queue_with_mode_600(tmp_path: Path) -> None:
    inbox = make(tmp_path)
    out = inbox.save("Screen Shot.PNG", PNG, None)
    target = tmp_path / "local" / "inbox" / "screenshots" / "Screen Shot.png"
    assert target.read_bytes() == PNG
    assert mode(target) == 0o600
    assert mode(target.parent) == 0o700 and mode(target.parent.parent) == 0o700
    assert out == {
        "saved": [{"name": "Screen Shot.png", "kind": "screenshot"}],
        "skipped": [],
        "ingest": None,
    }
    assert inbox.listing()["screenshots"] == [
        {"name": "Screen Shot.png", "size": len(PNG), "added": target.stat().st_mtime}
    ]


def test_a_saved_page_is_stored_dated_and_ingested(tmp_path: Path) -> None:
    calls: list[str] = []

    def ingest() -> dict[str, Any]:
        calls.append("ingest")
        return {"ingested": [{"file": "Jobs.html"}], "skipped": [], "remaining": []}

    inbox = make(tmp_path, ingest)
    saved_ms = int(datetime(2026, 12, 17, 9, 0).timestamp() * 1000)
    out = inbox.save("Jobs.htm", HTML, saved_ms)
    target = tmp_path / "local" / "inbox" / "Jobs.html"
    assert target.read_bytes() == HTML and mode(target) == 0o600
    assert datetime.fromtimestamp(target.stat().st_mtime) == datetime(2026, 12, 17, 9, 0)
    assert calls == ["ingest"]
    assert out["ingest"] == {"ingested": [{"file": "Jobs.html"}], "skipped": [], "remaining": []}
    assert inbox.listing()["pages"] == 1


def test_D193_only_pages_newer_than_the_last_refresh_wait(tmp_path: Path) -> None:
    """D193: files stay in the inbox after they are read, and all of them were said to wait."""
    refreshed: list[datetime | None] = [None]
    inbox = Inbox(tmp_path / "local" / "inbox", clock=lambda: NOW, refreshed=lambda: refreshed[0])
    old_save = int(datetime(2026, 12, 1, 9, 0).timestamp() * 1000)
    inbox.save("a.html", HTML, None)
    inbox.save("b.html", HTML, old_save)  # saved long ago, uploaded now
    assert inbox.listing()["pages"] == 2  # no refresh yet: both wait
    refreshed[0] = datetime.now().astimezone() + timedelta(minutes=1)
    assert inbox.listing()["pages"] == 0  # a refresh after the upload has read them
    refreshed[0] = datetime.now().astimezone() - timedelta(minutes=1)
    assert inbox.listing()["pages"] == 2  # uploaded after it, whatever day the page was saved


def test_a_future_or_absurd_date_becomes_now(tmp_path: Path) -> None:
    inbox = make(tmp_path)
    inbox.save("a.mhtml", MHTML, int(datetime(2030, 1, 1).timestamp() * 1000))
    inbox.save("b.mhtml", MHTML, -5)
    for name in ("a.mhtml", "b.mhtml"):
        when = datetime.fromtimestamp((tmp_path / "local" / "inbox" / name).stat().st_mtime)
        assert when == NOW


def test_names_never_overwrite(tmp_path: Path) -> None:
    inbox = make(tmp_path)
    names = [inbox.save("shot.png", PNG, None)["saved"][0]["name"] for _ in range(3)]
    assert names == ["shot.png", "shot (2).png", "shot (3).png"]


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("notes.txt", b"hello", "not a type"),
        ("evil.svg", b"<svg/>", "not a type"),
        ("fake.png", b"GIF89a....", "does not look like"),
        ("fake.jpg", PNG, "does not look like"),
        ("page.html", b"\0\0\0binary", "does not look like"),
        ("page.html", b"just words", "does not look like"),
        ("page.mhtml", b"<html>", "does not look like"),
        ("a.zip", b"PK\x03\x04 broken", "could not be opened"),
        ("a.zip", b"not a zip", "does not look like"),
        ("empty.png", b"", "empty"),
    ],
)
def test_bad_uploads_are_refused(tmp_path: Path, name: str, data: bytes, reason: str) -> None:
    with pytest.raises(UploadError, match=reason):
        make(tmp_path).save(name, data, None)
    shots = tmp_path / "local" / "inbox" / "screenshots"
    assert not any(shots.iterdir()) if shots.exists() else True


def test_too_large_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UploadError, match="larger than"):
        make(tmp_path).save("big.png", PNG + b"\0" * MAX_UPLOAD, None)


def test_a_zip_gives_up_its_pages_and_screenshots_only(tmp_path: Path) -> None:
    calls: list[int] = []

    def ingest() -> dict[str, Any]:
        calls.append(1)
        return {"ingested": [], "skipped": []}

    inbox = make(tmp_path, ingest)
    data = zipped(
        {
            "Saved/Jobs.html": HTML,
            "Saved/Jobs_files/script.js": b"alert(1)",
            "Saved/Jobs_files/inner.html": HTML,
            "__MACOSX/._Jobs.html": b"junk",
            "../../escape.html": HTML,
            "shot.png": PNG,
            "readme.txt": b"no",
            "bad.png": b"nope",
            "dir/": b"",
        }
    )
    out = inbox.save("handshake.zip", data, None)
    names = sorted(
        p.relative_to(tmp_path / "local" / "inbox").as_posix()
        for p in (tmp_path / "local" / "inbox").rglob("*")
        if p.is_file()
    )
    assert names == ["Jobs.html", "escape.html", "screenshots/shot.png"]
    assert [s["name"] for s in out["saved"]] == ["Jobs.html", "escape.html", "shot.png"]
    skipped = {s["file"]: s["reason"] for s in out["skipped"]}
    assert set(skipped) == {"readme.txt", "bad.png"}
    assert calls == [1]
    assert not (tmp_path / "escape.html").exists()


def test_a_zip_with_nothing_usable_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UploadError, match="nothing usable"):
        make(tmp_path).save("a.zip", zipped({"a.txt": b"x"}), None)


def test_zip_bombs_and_huge_member_lists_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import atelier.inbox as mod

    monkeypatch.setattr(mod, "MAX_MEMBERS", 3)
    with pytest.raises(UploadError, match="too many files"):
        make(tmp_path).save("a.zip", zipped({f"{n}.png": PNG for n in range(4)}), None)
    monkeypatch.setattr(mod, "MAX_UNZIPPED", 100)
    with pytest.raises(UploadError, match="unpacks to more than"):
        make(tmp_path).save("b.zip", zipped({"big.png": PNG + b"\0" * 200}), None)


def test_an_encrypted_member_is_skipped(tmp_path: Path) -> None:
    data = bytearray(zipped({"shot.png": PNG, "ok.png": PNG}))
    # set the "encrypted" flag bit of the first member in its central directory entry
    at = data.find(b"PK\x01\x02")
    data[at + 8] |= 0x1
    out = make(tmp_path).save("a.zip", bytes(data), None)
    assert [s["name"] for s in out["saved"]] == ["ok.png"]
    assert out["skipped"][0]["file"] == "shot.png"


def test_ingest_failure_is_reported_not_raised(tmp_path: Path) -> None:
    def broken() -> dict[str, Any]:
        raise OSError("disk full")

    out = make(tmp_path, broken).save("a.html", HTML, None)
    assert out["ingest"] == {"error": "disk full"}
    assert (tmp_path / "local" / "inbox" / "a.html").exists()


def test_a_symlinked_inbox_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    real.mkdir()
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "inbox").symlink_to(real)
    with pytest.raises(UploadError, match="symbolic link"):
        make(tmp_path).save("a.png", PNG, None)
    assert list(real.iterdir()) == []


def test_a_planted_symlink_is_never_written_through(tmp_path: Path) -> None:
    inbox = make(tmp_path)
    inbox.save("first.png", PNG, None)
    victim = tmp_path / "victim"
    victim.write_bytes(b"keep")
    (tmp_path / "local" / "inbox" / "screenshots" / "shot.png").symlink_to(victim)
    out = inbox.save("shot.png", PNG, None)
    assert out["saved"][0]["name"] == "shot (2).png"
    assert victim.read_bytes() == b"keep"


def test_listing_of_an_empty_inbox(tmp_path: Path) -> None:
    out = make(tmp_path).listing()
    assert out["screenshots"] == [] and out["pages"] == 0
    assert out["max_bytes"] == MAX_UPLOAD
    assert ".png" in out["types"] and ".zip" in out["types"]


def test_listing_skips_what_was_already_read(tmp_path: Path) -> None:
    inbox = make(tmp_path)
    inbox.save("a.png", PNG, None)
    done = tmp_path / "local" / "inbox" / "screenshots" / "done"
    done.mkdir()
    os.replace(done.parent / "a.png", done / "a.png")
    inbox.save("b.png", PNG, None)
    assert [s["name"] for s in inbox.listing()["screenshots"]] == ["b.png"]


def test_a_damaged_member_is_skipped(tmp_path: Path) -> None:
    data = bytearray(zipped({"bad.png": PNG, "ok.png": PNG}))
    at = data.find(PNG)
    data[at + 20] ^= 0xFF  # breaks the first member's CRC
    out = make(tmp_path).save("a.zip", bytes(data), None)
    assert [s["name"] for s in out["saved"]] == ["ok.png"]
    assert "damaged" in out["skipped"][0]["reason"]


def test_a_member_whose_header_understates_its_size_is_cut_off_and_skipped(
    tmp_path: Path,
) -> None:
    # A bomb that lies: the headers say 16 bytes, the stream inflates to 2 MB. The read stops
    # at the stated size, the CRC then fails, and the member is skipped as damaged.
    big = PNG + b"\0" * 2_000_000
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("liar.png", big)
        zf.writestr("ok.png", PNG)
    data = bytearray(buf.getvalue())
    assert len(data) < 100_000  # it really is a small zip that inflates big
    local = data.find(b"PK\x03\x04")
    central = data.find(b"PK\x01\x02")
    data[local + 22 : local + 26] = (16).to_bytes(4, "little")
    data[central + 24 : central + 28] = (16).to_bytes(4, "little")
    out = make(tmp_path).save("a.zip", bytes(data), None)
    assert [s["name"] for s in out["saved"]] == ["ok.png"]
    assert out["skipped"] == [{"file": "liar.png", "reason": out["skipped"][0]["reason"]}]
    assert "damaged" in out["skipped"][0]["reason"]
    assert not (tmp_path / "local" / "inbox" / "screenshots" / "liar.png").exists()
