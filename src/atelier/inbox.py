"""Uploads from the Status page's "Add saved pages or screenshots" into ``local/inbox``.

* Saved pages (``.html``/``.htm`` from "Webpage, Complete", ``.mhtml``/``.mht`` from "Webpage,
  Single File") are written to ``local/inbox/`` where ``atelier ingest`` reads them; the server
  runs that ingest right after (under the run lock, as the command does). The ``_files``
  folder is never needed: ingest reads the page itself.
* Screenshots (``.png``, ``.jpg``/``.jpeg``) cannot be parsed by code. They go to
  ``local/inbox/screenshots/``, the reading queue: the next Claude session reads each one,
  adds what it shows, and moves it to ``screenshots/done/``. The page shows the pending count.
* A ``.zip`` is unpacked in memory: its pages and screenshots are taken (flattened to their
  base names, anything inside a ``*_files`` folder, ``__MACOSX`` or a dotfile left out); the
  zip itself is not kept.

Safety: allowlisted types only, each checked by its first bytes; names reduced to a safe
basename (no path, no leading dot, no control characters, at most 100 characters) and never
reused (``name (2).png``); files are created with ``O_EXCL | O_NOFOLLOW`` and mode 600 in
mode-700 folders, and a symlinked inbox is refused; uploads over ``MAX_UPLOAD`` and zips with
more than ``MAX_MEMBERS`` files or over ``MAX_UNZIPPED`` bytes unpacked are refused. The HTTP
checks (loopback Host, same Origin, a per-process token, a non-simple content type) are in
``atelier.server``.
"""

import io
import os
import re
import secrets
import stat
import unicodedata
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_UPLOAD = 20_000_000  # the size atelier ingest reads (saved.MAX_SAVED_BYTES)
MAX_MEMBERS = 500
MAX_UNZIPPED = 100_000_000
SCREENSHOTS = "screenshots"
PAGE_TYPES = {".html": ".html", ".htm": ".html", ".mhtml": ".mhtml", ".mht": ".mhtml"}
IMAGE_TYPES = {".png": ".png", ".jpg": ".jpg", ".jpeg": ".jpg"}
TYPES = (*PAGE_TYPES, *IMAGE_TYPES, ".zip")
_UNSAFE = re.compile(r"[^A-Za-z0-9 ._()\-]")
_EPOCH_2000 = 946_684_800  # saved dates before 2000 are not believed

IngestRun = Callable[[], dict[str, Any]]


class UploadError(ValueError):
    """An upload that is refused; the message says why, in words for the page."""


class UnsupportedType(UploadError):
    """An upload whose name is not one of the allowed types."""


def safe_name(raw: str, ext: str) -> str:
    """A safe file name for ``raw`` with extension ``ext``: the last path part, NFKC, every
    character outside letters, digits, space and ``._()-`` replaced by ``_``, no leading or
    trailing dots or spaces, the stem at most 100 characters (``upload`` when nothing is
    left)."""
    base = unicodedata.normalize("NFKC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    stem, dot, suffix = base.rpartition(".")
    if dot and "." + suffix.lower() in (*TYPES, ext):
        base = stem
    clean = _UNSAFE.sub("_", base).strip(" .")[:100].strip(" .")
    return (clean or "upload") + ext


def _looks_like(ext: str, data: bytes) -> bool:
    head = data[:8192]
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".jpg":
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".mhtml":
        return b"mime-version:" in head.lower()
    return b"\0" not in head and b"<" in head  # .html


def _kind(name: str) -> tuple[str, str]:
    """(kind, normalised extension) of an allowed upload name."""
    ext = os.path.splitext(name)[1].lower()
    if ext in PAGE_TYPES:
        return "page", PAGE_TYPES[ext]
    if ext in IMAGE_TYPES:
        return "screenshot", IMAGE_TYPES[ext]
    if ext == ".zip":
        return "zip", ".zip"
    raise UnsupportedType(
        f"{name or 'this file'} is not a type the inbox takes "
        "(saved pages .html or .mhtml, screenshots .png or .jpg, or a .zip of them)"
    )


class Inbox:
    """``directory`` is ``local/inbox``; ``ingest`` runs ``atelier ingest`` on it and returns
    its summary (None: uploads are only stored); ``refreshed`` says when the last good refresh
    began (None: never), so only pages added after it are said to wait."""

    def __init__(
        self,
        directory: Path,
        *,
        ingest: IngestRun | None = None,
        refreshed: Callable[[], datetime | None] = lambda: None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.directory = directory
        self.ingest = ingest
        self.refreshed = refreshed
        self.clock = clock
        self.token = secrets.token_urlsafe(32)

    # -- folders --

    def _folder(self, path: Path) -> Path:
        if path.is_symlink():
            raise UploadError(f"{path} is a symbolic link; nothing was written")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not stat.S_ISDIR(path.lstat().st_mode):  # pragma: no cover - a race with a planter
            raise UploadError(f"{path} is not a folder")
        os.chmod(path, 0o700)
        return path

    def _target(self, kind: str) -> Path:
        self._folder(self.directory)
        if kind == "page":
            return self.directory
        return self._folder(self.directory / SCREENSHOTS)

    # -- writing --

    def _write(self, folder: Path, name: str, data: bytes, when: float) -> str:
        stem, ext = os.path.splitext(name)
        n = 1
        while True:
            candidate = name if n == 1 else f"{stem} ({n}){ext}"
            path = folder / candidate
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                n += 1
                continue
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.utime(path, (when, when))
            return candidate

    def _when(self, modified_ms: int | None) -> float:
        """The page's own save time (the browser's lastModified) when believable, else now:
        ``atelier ingest`` dates a saved page by its file time."""
        now = self.clock().timestamp()
        if modified_ms is None:
            return now
        when = modified_ms / 1000
        return when if _EPOCH_2000 <= when <= now else now

    def _one(self, raw_name: str, data: bytes, when: float) -> dict[str, str]:
        kind, ext = _kind(raw_name)
        if not data:
            raise UploadError(f"{raw_name} is empty")
        if not _looks_like(ext, data):
            raise UploadError(f"{raw_name} does not look like a {ext[1:]} file")
        name = self._write(self._target(kind), safe_name(raw_name, ext), data, when)
        return {"name": name, "kind": kind}

    def _unzip(self, data: bytes, when: float) -> tuple[list[dict[str, str]], list[Any]]:
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise UploadError(f"the zip could not be opened ({exc})") from None
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_MEMBERS:
                raise UploadError(f"the zip holds too many files (over {MAX_MEMBERS})")
            saved: list[dict[str, str]] = []
            skipped: list[dict[str, str]] = []
            total = 0
            for info in infos:
                parts = info.filename.replace("\\", "/").split("/")
                base = parts[-1]
                if (
                    info.is_dir()
                    or not base
                    or base.startswith(".")
                    or any(p == "__MACOSX" or p.endswith("_files") for p in parts[:-1])
                ):
                    continue
                if os.path.splitext(base)[1].lower() not in (*PAGE_TYPES, *IMAGE_TYPES):
                    skipped.append({"file": base, "reason": "not a saved page or screenshot"})
                    continue
                if info.flag_bits & 0x1:
                    skipped.append({"file": base, "reason": "encrypted; not opened"})
                    continue
                total += info.file_size
                if total > MAX_UNZIPPED or info.file_size > MAX_UPLOAD:
                    raise UploadError(f"the zip unpacks to more than {MAX_UNZIPPED // 10**6} MB")
                try:
                    with zf.open(info) as fh:  # the read stops at the checked size and CRC
                        member = fh.read()
                    saved.append(self._one(base, member, when))
                except zipfile.BadZipFile as exc:
                    skipped.append({"file": base, "reason": f"damaged in the zip ({exc})"})
                except UploadError as exc:
                    skipped.append({"file": base, "reason": str(exc)})
        if not saved:
            raise UploadError("the zip has nothing usable (no saved pages or screenshots)")
        return saved, skipped

    def save(self, raw_name: str, data: bytes, modified_ms: int | None) -> dict[str, Any]:
        """Store one upload; ``{saved: [{name, kind}], skipped: [{file, reason}], ingest}``
        where ``ingest`` is the ingest summary when a page was saved (``{error}`` when it
        failed), else None. Raises UploadError when nothing could be stored."""
        if len(data) > MAX_UPLOAD:
            raise UploadError(f"{raw_name} is larger than {MAX_UPLOAD // 10**6} MB")
        when = self._when(modified_ms)
        kind, _ = _kind(raw_name)
        if kind == "zip":
            if not data.startswith(b"PK\x03\x04"):
                raise UploadError(f"{raw_name} does not look like a zip file")
            saved, skipped = self._unzip(data, when)
        else:
            saved, skipped = [self._one(raw_name, data, when)], []
        result: dict[str, Any] = {"saved": saved, "skipped": skipped, "ingest": None}
        if self.ingest is not None and any(s["kind"] == "page" for s in saved):
            try:
                result["ingest"] = self.ingest()
            except (OSError, ValueError) as exc:
                result["ingest"] = {"error": str(exc)}
        return result

    # -- reading --

    def _waiting(self, path: Path, since: datetime | None) -> bool:
        """True when the file came in after ``since``. The change time counts, not the
        modification time: an upload carries the page's own save date, which can be days old."""
        return since is None or path.stat().st_ctime > since.timestamp()

    def listing(self) -> dict[str, Any]:
        """What the page shows: the screenshots still to read, how many saved pages wait for the
        next refresh (files stay in the inbox after it, so the older ones do not count), the
        size limit, the allowed types and the upload token."""
        shots = self.directory / SCREENSHOTS
        pending = []
        if shots.is_dir() and not shots.is_symlink():
            for p in sorted(shots.iterdir()):
                if p.is_file() and not p.is_symlink() and p.suffix.lower() in IMAGE_TYPES:
                    info = p.stat()
                    pending.append({"name": p.name, "size": info.st_size, "added": info.st_mtime})
        pages = 0
        if self.directory.is_dir() and not self.directory.is_symlink():
            since = self.refreshed()
            pages = sum(
                1
                for p in self.directory.iterdir()
                if p.is_file()
                and p.suffix.lower() in (".html", ".mhtml")
                and self._waiting(p, since)
            )
        return {
            "token": self.token,
            "screenshots": pending,
            "pages": pages,
            "max_bytes": MAX_UPLOAD,
            "types": list(TYPES),
        }
