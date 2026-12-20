"""Plain text from an uploaded material. No new Python dependencies: ``.md``/``.txt`` are read
directly, ``.docx`` goes through macOS ``textutil``, and ``.pdf`` through PDFKit driven by
``osascript -l JavaScript`` (``swift`` is unreliable on a Command Line Tools install whose SDK
and compiler disagree, and ``textutil`` cannot read PDFs). Both tools take the file path as an
argument, never as shell text."""

import contextlib
import io
import os
import re
import signal
import subprocess
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

MAX_TEXT = 200_000  # characters kept per material
TOOL_TIMEOUT = 30.0
MAX_UNZIPPED = 50_000_000  # a .docx that unpacks to more is refused

_PDF_SCRIPT = (
    'ObjC.import("PDFKit");'
    "function run(a){var d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(a[0]));"
    "return d?(ObjC.unwrap(d.string)||''):'';}"
)

Run = Callable[[list[str]], str]


class ExtractError(ValueError):
    """The text of a file could not be read; the message says why, for the page."""


def _run(argv: list[str]) -> str:
    """Stdout of ``argv``, read in chunks and cut off (the tool killed) after ``MAX_TEXT * 4``
    bytes, so a bomb cannot fill memory; the tool is also killed after ``TOOL_TIMEOUT``
    seconds."""
    limit = MAX_TEXT * 4
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True
        )
    except OSError as exc:
        raise ExtractError(f"could not run {argv[0]} ({type(exc).__name__})") from None
    timed_out = threading.Event()

    def kill() -> None:
        timed_out.set()
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)

    timer = threading.Timer(TOOL_TIMEOUT, kill)
    timer.start()
    chunks: list[bytes] = []
    size = 0
    capped = False
    try:
        assert proc.stdout is not None
        while chunk := proc.stdout.read(65536):
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                capped = True
                kill()
                break
    finally:
        timer.cancel()
        proc.stdout.close() if proc.stdout else None
        proc.wait()
    if timed_out.is_set() and not capped:
        raise ExtractError(f"{argv[0]} took too long")
    if proc.returncode != 0 and not capped:
        raise ExtractError(f"{argv[0]} could not read the file")
    return b"".join(chunks).decode("utf-8", errors="replace")


def check_docx(data: bytes) -> None:
    """Refuse a .docx that is not a zip or unpacks to more than ``MAX_UNZIPPED`` bytes."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            total = sum(i.file_size for i in zf.infolist())
    except zipfile.BadZipFile:
        raise ExtractError("this is not a valid docx file") from None
    if total > MAX_UNZIPPED:
        raise ExtractError(f"this docx unpacks to more than {MAX_UNZIPPED // 10**6} MB")


def clean(text: str) -> str:
    """No NULs or other control characters, lines trimmed, blank runs collapsed."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text.replace("\r\n", "\n"))
    lines = [ln.rstrip() for ln in text.replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:MAX_TEXT]


def extract_text(path: Path, ext: str, run: Run = _run) -> str:
    """The cleaned text of ``path`` (``ext``: ``.md``, ``.txt``, ``.docx`` or ``.pdf``). Raises
    ExtractError when nothing readable comes out (e.g. a scanned PDF with no text layer)."""
    if ext in (".md", ".txt"):
        try:
            raw = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raise ExtractError(f"{path.name} is not readable UTF-8 text") from None
    elif ext == ".docx":
        raw = run(["textutil", "-convert", "txt", "-stdout", str(path)])
    else:
        raw = run(["osascript", "-l", "JavaScript", "-e", _PDF_SCRIPT, str(path)])
    text = clean(raw)
    if not text:
        raise ExtractError(f"no text could be read from {path.name} (a scan or an empty file?)")
    return text
