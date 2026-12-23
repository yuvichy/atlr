"""Application kits for the To do page: ``local/applications/<kit>.md`` read into the parts the
panel shows. These are the questions (with any word or character limit), what is still needed,
the link to the real form, the AI-use policy and the overlaps that the folder's ``README.md``
lists for this program.

Kits are Markdown files written while preparing applications. They share these headings:
"At a glance", "Exactly what they ask", "What I need from you" (or
"Still to do"), "Submit steps" and sometimes
"AI-use policy". A kit without them still shows its list items as questions.

Nothing here drafts an answer: the page shows the questions, and the user writes every answer.

Safety: a kit name is one plain ``.md`` file name. It has no slash, no ``..`` and no leading
dot, and is at most 120 characters. The file is opened with ``O_NOFOLLOW | O_NONBLOCK`` and must be a regular
file of at most ``MAX_KIT_BYTES``. Control and format characters are removed from every string,
and lists and lines are capped.
"""

import os
import re
import stat
from pathlib import Path
from typing import Any

from atelier.site import clean_text

MAX_KIT_BYTES = 256 * 1024
MAX_LINE = 600
MAX_ITEMS = 200

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*\.md")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST = re.compile(r"^(\s*)(?:[-*+]|\d{1,3}[.)])\s+(.*)$")
_CHECK = re.compile(r"^\[([ xX])\]\s+(.*)$")
_URL = re.compile(r"https?://[^\s<>()\"'`]+")
_UNITS = r"(?:words?|characters?|chars|sentences?)"
_NUM = r"\d[\d,]*"
_LIMIT = re.compile(
    rf"(?:max(?:imum)?|up to|at most)\s+{_NUM}\s*{_UNITS}"
    rf"|{_NUM}\s*(?:[–-]|to)\s*{_NUM}\s*{_UNITS}"
    rf"|{_NUM}\s*{_UNITS}"
    r"|no (?:word |character )?limit(?: shown)?",
    re.IGNORECASE,
)
_ALL_FORMS = re.compile(r"\ball (?:\w+ )?(?:forms|applications)\b", re.IGNORECASE)
_COMMON = frozenset(
    {
        "the",
        "and",
        "for",
        "new",
        "summer",
        "spring",
        "winter",
        "autumn",
        "fall",
        "stage",
        "general",
        "application",
        "program",
        "programme",
        "course",
        "travel",
        "grant",
        "impact",
        "london",
        "nyc",
    }
)


class KitError(ValueError):
    """A kit that cannot be shown; ``missing`` tells a 404 from a refusal."""

    def __init__(self, message: str, *, missing: bool = False) -> None:
        super().__init__(message)
        self.missing = missing


def valid_name(name: str) -> bool:
    """One plain ``.md`` file name inside the folder: no path, no ``..``, no hidden file."""
    return len(name) <= 120 and _NAME.fullmatch(name) is not None


def _read(folder: Path, name: str) -> str:
    # O_NONBLOCK: a named pipe opens at once (and fails the regular-file check) instead of
    # blocking a server thread; it changes nothing for a regular file.
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(folder / name, flags)
    except FileNotFoundError:
        raise KitError(f"no such kit: {name}", missing=True) from None
    except OSError:
        # ELOOP (a symlink under O_NOFOLLOW), ENOTDIR (the folder is a file) and the like.
        raise KitError(f"{name} is not a plain file (symbolic links are not followed)") from None
    try:
        info = os.fstat(fd)
        # one name, ours: a hard link to a file elsewhere or a file another user planted is not a kit
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise KitError(f"{name} is not a plain file (symbolic links are not followed)")
        if info.st_size > MAX_KIT_BYTES:
            raise KitError(f"{name} is too large (over {MAX_KIT_BYTES // 1024} KB)")
        data = os.read(fd, MAX_KIT_BYTES + 1)
    finally:
        os.close(fd)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise KitError(f"{name} is not UTF-8 text") from None


def plain(text: str, limit: int = MAX_LINE) -> str:
    """Markdown inline marks removed: bold, code, links (their text kept), escapes."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"\\([\\*_`#\[\]()!-])", r"\1", text)
    text = re.sub(r"\s+\*$", "", text.rstrip())
    return clean_text(text).strip()[:limit]


def _limit(text: str) -> str:
    m = _LIMIT.search(text)
    return m.group(0) if m else ""


def _sections(text: str) -> tuple[str, dict[str, list[str]], list[str]]:
    """The H1 title, the lines under each H2 (keyed by lower-case heading) and the lines that
    come before any H2."""
    title = ""
    sections: dict[str, list[str]] = {}
    current: list[str] = []
    top = current
    for line in text.splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1 and not title:
            title = plain(m.group(2))
            continue
        if m and len(m.group(1)) == 2:
            current = sections.setdefault(plain(m.group(2)).lower(), [])
            continue
        current.append(line)
    return title, sections, top


def _find(sections: dict[str, list[str]], start: str) -> list[str]:
    for key, lines in sections.items():
        if key.startswith(start):
            return lines
    return []


def _questions(lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        m = _LIST.match(line)
        if m:
            kind, level, raw = "item", min(len(m.group(1).expandtabs(4)) // 2, 3), m.group(2)
        else:
            raw = line.strip()
            kind, level = ("head" if raw.startswith("**") else "note"), 0
        text = plain(raw)
        if text:
            out.append({"text": text, "kind": kind, "limit": _limit(text), "level": level})
    return out[:MAX_ITEMS]


def _needed(lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in lines:
        m = _LIST.match(line)
        if not m:
            continue
        raw, done = m.group(2), False
        c = _CHECK.match(raw)
        if c:
            raw, done = c.group(2), c.group(1) != " "
        text = plain(raw)
        if text:
            out.append({"text": text, "done": done})
    return out[:MAX_ITEMS]


def _first_url(lines: list[str]) -> str | None:
    for line in lines:
        m = _URL.search(line)
        if m:
            return m.group(0).rstrip(".,;:")
    return None


def _tokens(title: str) -> set[str]:
    """The distinctive words of a program's title ("QUILL", "QTP", "Brightline")."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", title)
    return {w for w in words if any(c.isupper() for c in w) and w.lower() not in _COMMON}


def _overlaps(folder: Path, title: str) -> list[dict[str, str]]:
    try:
        text = _read(folder, "README.md")
    except KitError:
        return []
    _, sections, _ = _sections(text)
    tokens = _tokens(title)
    out: list[dict[str, str]] = []
    for line in _find(sections, "overlaps"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not line.lstrip().startswith("|"):
            continue
        theme, where = plain(cells[0]), plain(cells[1])
        if set(where) <= set("-: ") or theme.lower() == "theme":
            continue
        named = any(re.search(rf"\b{re.escape(t)}\b", where) for t in tokens)
        if named or _ALL_FORMS.search(where):
            out.append({"theme": theme, "where": where})
    return out[:MAX_ITEMS]


def load_kit(folder: Path, name: str) -> dict[str, Any]:
    """The panel's view of ``folder/name``; ``KitError`` for a bad name or unreadable file."""
    if not valid_name(name):
        raise KitError("not a kit name (one .md file in local/applications)")
    title, sections, top = _sections(_read(folder, name))
    asked = _find(sections, "exactly what they ask")
    needed = _find(sections, "what i need") or _find(sections, "still to do")
    known = asked or needed or _find(sections, "submit")
    return {
        "name": name,
        "title": title or name,
        "questions": _questions(asked if known else top),
        "needed": _needed(needed),
        "form_url": _first_url(_find(sections, "submit steps"))
        or _first_url([ln for ln in _find(sections, "at a glance") if "link:" in ln.lower()]),
        "policy": [plain(ln) for ln in _find(sections, "ai-use policy") if ln.strip()][:MAX_ITEMS],
        "overlaps": _overlaps(folder, title),
    }
