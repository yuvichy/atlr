"""Uploaded materials (a resume, writing samples) in ``local/me/materials``.

Safety follows ``atelier.inbox``: allowlisted types each checked by their first bytes (text
files must be UTF-8), names reduced to a safe basename and never reused, files created with
``O_EXCL | O_NOFOLLOW`` and mode 600 in mode-700 folders, a symlinked folder refused. At most
``MAX_FILES`` files of ``MAX_BYTES`` each. The text is extracted once at upload
(``atelier.me.extract``) and kept in ``local/me/text`` so a later model call never re-reads or
re-parses the original; a file with no readable text is refused and removed again.
"""

import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.inbox import safe_name
from atelier.me.extract import ExtractError, check_docx, extract_text
from atelier.me.files import VERSION, UnsafePath, private_dir, read_json, write_json

MAX_BYTES = 10_000_000
MAX_FILES = 30
KINDS = ("resume", "writing", "other")
TYPES = (".pdf", ".docx", ".md", ".txt")

Extract = Callable[[Path, str], str]


class MaterialError(ValueError):
    """An upload or removal that is refused; the message says why, in words for the page."""


class UnsupportedMaterial(MaterialError):
    """A file whose name is not one of the allowed types."""


class MissingMaterial(MaterialError):
    """No uploaded file has this name."""


def _check(ext: str, data: bytes, name: str) -> None:
    if ext == ".pdf":
        ok = data.startswith(b"%PDF-")
    elif ext == ".docx":
        ok = data.startswith(b"PK\x03\x04")
        if ok:
            try:
                check_docx(data)
            except ExtractError as exc:
                raise MaterialError(f"{name}: {exc}") from None
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            ok = False
        else:
            ok = b"\0" not in data
    if not ok:
        raise MaterialError(f"{name} does not look like a {ext[1:]} file")


def _trusted(name: object) -> bool:
    if not isinstance(name, str) or "/" in name or "\\" in name:
        return False
    ext = os.path.splitext(name)[1].lower()
    return ext in TYPES and safe_name(name, ext) == name


class Materials:
    """``root`` is ``local/me``."""

    def __init__(
        self,
        root: Path,
        *,
        clock: Callable[[], datetime] = datetime.now,
        extract: Extract = extract_text,
    ) -> None:
        self.root = root
        self.clock = clock
        self.extract = extract
        self._lock = threading.Lock()

    @property
    def _files(self) -> Path:
        return self.root / "materials"

    @property
    def _text(self) -> Path:
        return self.root / "text"

    @property
    def _index(self) -> Path:
        return self.root / "materials.json"

    # -- index --

    def listing(self) -> list[dict[str, Any]]:
        raw = read_json(self._index)
        files = raw.get("files") if raw else None
        if not isinstance(files, list):
            return []
        keys = {"name", "kind", "bytes", "uploaded", "text_chars"}
        if not all(isinstance(f, dict) and keys <= set(f) for f in files):
            return []
        # A name from the file is never trusted as a path: it must be exactly what an upload
        # would have been stored as.
        return [{k: f[k] for k in sorted(keys)} for f in files if _trusted(f["name"])]

    def _save(self, files: list[dict[str, Any]]) -> None:
        write_json(self._index, {"version": VERSION, "files": files})

    def texts(self) -> list[tuple[dict[str, Any], str]]:
        """Each file's entry and extracted text, oldest first; entries whose text is gone are
        skipped."""
        out: list[tuple[dict[str, Any], str]] = []
        for entry in self.listing():
            try:
                out.append((entry, (self._text / f"{entry['name']}.txt").read_text("utf-8")))
            except (OSError, UnicodeDecodeError):
                continue
        return out

    # -- writing --

    def _create(self, folder: Path, name: str, data: bytes) -> str:
        stem, ext = os.path.splitext(name)
        n = 1
        while True:
            candidate = name if n == 1 else f"{stem} ({n}){ext}"
            try:
                fd = os.open(
                    folder / candidate,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
            except FileExistsError:
                n += 1
                continue
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            return candidate

    def add(self, raw_name: str, kind: str, data: bytes) -> list[dict[str, Any]]:
        """Store one upload and return the updated list. Raises MaterialError (or its
        subclasses) with the reason when it is refused; nothing is left behind."""
        ext = os.path.splitext(raw_name)[1].lower()
        if ext not in TYPES:
            raise UnsupportedMaterial(
                f"{raw_name or 'this file'} is not a type the materials take "
                "(.pdf, .docx, .md or .txt)"
            )
        if kind not in KINDS:
            raise MaterialError(f"kind must be one of {', '.join(KINDS)}")
        if not data:
            raise MaterialError(f"{raw_name} is empty")
        if len(data) > MAX_BYTES:
            raise MaterialError(f"{raw_name} is larger than {MAX_BYTES // 10**6} MB")
        _check(ext, data, raw_name)
        with self._lock:
            files = self.listing()
            if len(files) >= MAX_FILES:
                raise MaterialError(f"at most {MAX_FILES} files; remove one first")
            try:
                private_dir(self.root)
                name = self._create(private_dir(self._files), safe_name(raw_name, ext), data)
            except UnsafePath as exc:
                raise MaterialError(str(exc)) from None
            try:
                text = self.extract(self._files / name, ext)
                private_dir(self._text)
                self._create_text(name, text)
            except (ExtractError, OSError) as exc:
                (self._files / name).unlink(missing_ok=True)
                raise MaterialError(str(exc)) from None
            files.append(
                {
                    "name": name,
                    "kind": kind,
                    "bytes": len(data),
                    "uploaded": self.clock().isoformat(),
                    "text_chars": len(text),
                }
            )
            self._save(files)
            return self.listing()

    def _create_text(self, name: str, text: str) -> None:
        path = self._text / f"{name}.txt"
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)

    def remove(self, name: str) -> list[dict[str, Any]]:
        with self._lock:
            files = self.listing()
            if name not in {f["name"] for f in files}:
                raise MissingMaterial(f"{name or 'that file'} is not among your materials")
            (self._files / name).unlink(missing_ok=True)
            (self._text / f"{name}.txt").unlink(missing_ok=True)
            self._save([f for f in files if f["name"] != name])
            return self.listing()
