"""What the You page says you want: the summary of your own words that the ratings read
(``local/me/summaries/interests.md``), shown as it is, and your word that it is right.

The file is private Markdown, written with you: ``## `` headings over ``- `` bullets, where
``[S]`` marks what you said and ``[I]`` what Claude inferred. Nothing here writes or rewrites it.
The page shows each heading with the lead of each bullet (the words before its first mark, else
the bullet itself). A heading marked ``[I]`` as a whole is Claude's own list of open questions,
not something you want, so it is left out.

``local/me/about.json`` holds your confirmation: ``{"version": 1, "key", "at"}``. The key is a
hash of the text, so an edited summary asks again."""

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.me.files import VERSION, read_json, write_json
from atelier.me.text import squash

ABOUT_FILE = "about.json"
MAX_SECTIONS = 12
MAX_POINTS = 40
MAX_TEXT = 400
_HEADING = re.compile(r"^##\s+(?:\d+[.)]\s*)?(.+)$")
_MARK = re.compile(r"\[[SI](?:[ ,][^\]\[]{0,60})?\]")
_THEY = re.compile(r"\bthey\b", re.IGNORECASE)


def _plain(text: str) -> str:
    """Without the marks and Markdown emphasis, whitespace squashed."""
    return squash(_MARK.sub(" ", text).replace("**", "").replace("`", "")).replace(" :", ":")


def _cut(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    return text[:MAX_TEXT].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _point(text: str) -> dict[str, str]:
    """``{lead, text}``: the words before the first mark, and the whole line (the same words
    when the line starts with its mark, has none, or the mark follows a label)."""
    whole = _plain(text)
    mark = _MARK.search(text)
    # "Likes [S]: building, ..." is one sentence: its lead is the whole of it
    label = mark is not None and text[mark.end() :].lstrip().startswith(":")
    lead = _plain(text[: mark.start()]).rstrip(" .;:") if mark and not label else ""
    return {"lead": _cut(lead or whole), "text": _cut(whole)}


def sections(text: str) -> list[dict[str, Any]]:
    """``[{title, points: [{lead, text}]}]`` of a summary, in its own order."""
    out: list[dict[str, Any]] = []
    points: list[dict[str, str]] | None = None
    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            title = heading[1]
            points = []
            if not title.rstrip().endswith("[I]"):
                name = _THEY.sub("you", _plain(title))  # the file speaks about you; the page to you
                out.append({"title": name, "points": points})
        elif points is not None and line.strip() and not line.startswith("#"):
            points.append(_point(line.strip().removeprefix("- ")))
    kept = [{**s, "points": s["points"][:MAX_POINTS]} for s in out if s["points"]]
    return kept[:MAX_SECTIONS]


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _text(summary: Path) -> str | None:
    try:
        return summary.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def read_about(root: Path, summary: Path) -> dict[str, Any] | None:
    """``{key, sections, confirmed}`` for the page (``confirmed``: when you said this very text
    is right, else None), or None when there is no summary."""
    text = _text(summary)
    if text is None:
        return None
    found = sections(text)
    if not found:
        return None
    saved = read_json(root / ABOUT_FILE) or {}
    key = _key(text)
    at = saved.get("at") if saved.get("key") == key else None
    return {"key": key, "sections": found, "confirmed": at if isinstance(at, str) else None}


def confirm_about(root: Path, summary: Path, key: str, now: datetime) -> dict[str, Any]:
    """Save that the summary with ``key`` is right. A ValueError when the file has changed since
    the page read it: you would be confirming words you have not seen."""
    text = _text(summary)
    if text is None or _key(text) != key:
        raise ValueError("the summary has changed since this page read it; look at it again")
    write_json(root / ABOUT_FILE, {"version": VERSION, "key": key, "at": now.isoformat()})
    out = read_about(root, summary)
    if out is None:
        raise ValueError("the summary has nothing to confirm")
    return out
