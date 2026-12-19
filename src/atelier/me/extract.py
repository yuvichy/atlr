"""Plain text from an uploaded material. No new Python dependencies: ``.md``/``.txt`` are read
directly, ``.docx`` goes through macOS ``textutil``, and ``.pdf`` through PDFKit driven by
``osascript -l JavaScript`` (``swift`` is unreliable on a Command Line Tools install whose SDK
and compiler disagree, and ``textutil`` cannot read PDFs). Both tools take the file path as an
argument, never as shell text."""

import re
import subprocess
from collections.abc import Callable
from pathlib import Path

MAX_TEXT = 200_000  # characters kept per material
TOOL_TIMEOUT = 30.0

_PDF_SCRIPT = (
    'ObjC.import("PDFKit");'
    "function run(a){var d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(a[0]));"
    "return d?(ObjC.unwrap(d.string)||''):'';}"
)

Run = Callable[[list[str]], str]


class ExtractError(ValueError):
    """The text of a file could not be read; the message says why, for the page."""


def _run(argv: list[str]) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed tools, the path is one argv entry
            argv, capture_output=True, text=True, timeout=TOOL_TIMEOUT, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExtractError(f"could not run {argv[0]} ({type(exc).__name__})") from None
    if done.returncode != 0:
        raise ExtractError(f"{argv[0]} could not read the file")
    return done.stdout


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
