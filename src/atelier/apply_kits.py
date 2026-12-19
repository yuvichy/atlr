"""The To do page's "Apply" list: every application kit in ``local/applications`` as JSON.

Each kit gives its slug, title, deadline (the ``YYYY-MM-DD`` that starts the file name), the
form link and its ``##`` sections. A section is a list of typed blocks (paragraph, list item,
heading, code line) whose text is split into runs (plain, bold, italic, code, http(s) link).
The page builds its nodes from those runs with ``textContent``, so nothing here is HTML and
nothing needs escaping or sanitizing on the way out: a ``javascript:`` link is never a link.

This module only reshapes the user's own kit text. It never writes or rewrites an answer.

Safety is the kit reader's (``atelier.kits``): one plain ``.md`` name per file, no symlinks, a
size cap, UTF-8 only. A kit that fails any check is left out of the list, never an error. Lists,
sections and lines are capped here as well.
"""

import json
import os
import re
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from atelier.kits import (
    _CHECK,
    _LIST,
    KitError,
    _find,
    _first_url,
    _read,
    plain,
    valid_name,
)
from atelier.site import clean_text

MAX_KITS = 60
MAX_SECTIONS = 40
MAX_BLOCKS = 300
MAX_TEXT = 2000
MAX_TOTAL_BYTES = 4_000_000

_DUE = re.compile(r"^\s*[-*+]\s+\*\*due:?\*\*:?\s*(.*)$", re.IGNORECASE)
_AIM = re.compile(r"^\s*[-*+]\s+\*\*aim:?\*\*:?\s*(.*)$", re.IGNORECASE)
MAX_NOTE = 1000
_DATED = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_ESCAPED = re.compile(r"\\([\\*_`#\[\]()!|-])")
_INLINE = re.compile(
    r"\[(?P<ltext>[^\]]+)\]\((?P<lurl>[^)\s]+)\)"
    r"|(?P<url>https?://[^\s<>()\"'`]+)"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|`(?P<code>[^`]+)`"
    r"|(?<![\w*])\*(?P<ital>[^\s*](?:[^*]*[^\s*])?)\*(?![\w*])"
    r"|(?<![\w])_(?P<ital2>[^\s_](?:[^_]*[^\s_])?)_(?![\w])"
)
_HTTP = re.compile(r"https?://[^\s<>\"'`]+")


def _run(text: str, flags: dict[str, bool], href: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"t": _ESCAPED.sub(r"\1", text)}
    out.update(flags)
    if href is not None:
        out["href"] = href
    return out


def runs(text: str, flags: dict[str, bool] | None = None) -> list[dict[str, Any]]:
    """Inline Markdown as runs: ``{"t": text}`` plus ``b``, ``i``, ``code`` or ``href``."""
    flags = flags or {}
    out: list[dict[str, Any]] = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.group("lurl") is not None and _HTTP.fullmatch(m.group("lurl")) is None:
            continue  # a javascript:, mailto: or relative target stays literal text
        if m.start() > pos:
            out.append(_run(text[pos : m.start()], flags))
        pos = m.end()
        if m.group("lurl") is not None:
            out.append(_run(m.group("ltext"), flags, m.group("lurl")))
        elif m.group("url") is not None:
            url = m.group("url").rstrip(".,;:")
            out.append(_run(url, flags, url))
            pos -= len(m.group("url")) - len(url)
        elif m.group("bold") is not None:
            out.extend(runs(m.group("bold"), {**flags, "b": True}))
        elif m.group("code") is not None:
            out.append(_run(m.group("code"), {**flags, "code": True}))
        else:
            out.extend(runs(m.group("ital") or m.group("ital2"), {**flags, "i": True}))
    if pos < len(text):
        out.append(_run(text[pos:], flags))
    return out


def _block(kind: str, level: int, text: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": kind, "level": level}
    out.update(extra)
    out["runs"] = [{"t": text}] if kind == "pre" else runs(text)
    return out


def _blocks(lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    fenced = False
    for line in lines:
        text = clean_text(line.rstrip())[:MAX_TEXT]
        if line.strip().startswith("```"):
            fenced = not fenced
        elif fenced:
            if text.strip():
                out.append(_block("pre", 0, text))
        elif not text.strip():
            continue
        elif (m := _HEADING.match(text)) is not None:
            out.append(_block("h", 0, m.group(2).strip()))
        elif (m := _LIST.match(line.rstrip())) is not None:
            level = min(len(m.group(1).expandtabs(4)) // 2, 3)
            body = clean_text(m.group(2))[:MAX_TEXT].strip()
            extra: dict[str, Any] = {"ordered": line.lstrip()[:1].isdigit()}
            box = _CHECK.match(body)
            if box:
                body = box.group(2)
                extra["checked"] = box.group(1) != " "
            out.append(_block("li", level, body, **extra))
        else:
            out.append(_block("p", 0, text.strip()))
    return out[:MAX_BLOCKS]


def _without_stamps(lines: list[str]) -> list[str]:
    """Without the Due and Aim lines: the page shows them formatted, and a copy leaves them out."""
    return [ln for ln in lines if not (_DUE.match(ln) or _AIM.match(ln))]


def _split(text: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """The H1 title and each ``##`` section as (title, lines), in file order."""
    title = ""
    sections: list[tuple[str, list[str]]] = []
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEADING.match(line)
        if m and len(m.group(1)) == 1 and not title and not sections:
            title = plain(m.group(2))
        elif m and len(m.group(1)) == 2:
            sections.append((plain(m.group(2)), []))
        elif sections:
            sections[-1][1].append(line)
    return title, sections


def _deadline(name: str) -> str | None:
    m = _DATED.match(name)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _chicago() -> tzinfo:
    try:
        return ZoneInfo("America/Chicago")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-6))


def _stamp(pattern: re.Pattern[str], glance: list[str]) -> tuple[str | None, str]:
    """The first line of ``pattern`` whose first word is an ISO 8601 instant with an offset: that
    instant (normalised) and the words after it."""
    for line in glance:
        m = pattern.match(line)
        words = plain(m.group(1)).split() if m else []
        if not words:
            continue
        try:
            at = datetime.fromisoformat(words[0])
        except ValueError:
            continue
        if at.tzinfo is not None:
            return at.isoformat(), " ".join(words[1:])[:300]
    return None, ""


def _due(name: str, glance: list[str]) -> tuple[str | None, bool, str]:
    """The instant the kit is due, as ISO 8601 with an offset, whether the kit said so, and the
    words after it.

    ``- **Due:** 2026-12-19T18:00-06:00`` in "At a glance" is exact; only its first token is read
    (text after it is for you). Without a usable one (no line, no offset, not ISO) the filename's
    day ends at 23:59 Chicago time. No filename date either: no due instant.
    """
    at, rest = _stamp(_DUE, glance)
    if at is not None:
        return at, True, rest
    day = _deadline(name)
    if day is None:
        return None, False, ""
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, 23, 59, tzinfo=_chicago()).isoformat(), False, ""


def _note(lines: list[str]) -> str:
    for line in lines:
        m = re.match(r"^\s*[-*+]\s+\*\*deadline:?\*\*:?\s*(.*)$", line, re.IGNORECASE)
        if m:
            text = plain(m.group(1), MAX_NOTE + 200)
            if len(text) <= MAX_NOTE:
                return text
            return text[:MAX_NOTE].rsplit(" ", 1)[0] + "…"
    return ""


def parse_kit(name: str, text: str) -> dict[str, Any]:
    title, sections = _split(text)
    keyed: dict[str, list[str]] = {}
    for sec_title, lines in sections:
        keyed.setdefault(sec_title.lower(), lines)
    slug = name.removesuffix(".md")
    glance = _find(keyed, "at a glance")
    due, exact, due_note = _due(name, glance)
    aim, _ = _stamp(_AIM, glance)
    return {
        "slug": slug,
        "name": name,
        "title": title or slug,
        "deadline": _deadline(name),
        "due": due,
        "due_exact": exact,
        "due_note": due_note,
        "aim": aim,
        "deadline_note": _note(glance),
        "form_url": _first_url(_find(keyed, "submit steps"))
        or _first_url([ln for ln in glance if "link:" in ln.lower()]),
        "sections": [
            {"title": sec_title, "blocks": _blocks(_without_stamps(lines))}
            for sec_title, lines in sections[:MAX_SECTIONS]
        ],
    }


def _by_name(name: str) -> tuple[bool, str, str]:
    day = _deadline(name)
    return (day is None, day or "", name)


def _by_due(kit: dict[str, Any]) -> tuple[bool, datetime, str]:
    due = kit["due"]
    return (
        due is None,
        datetime.fromisoformat(due) if due else datetime.max.replace(tzinfo=UTC),
        kit["slug"],
    )


def list_kits(folder: Path) -> list[dict[str, Any]]:
    """Kits from ``folder``, soonest due first (undated last).

    Which files are read is decided from the names alone (date prefix, then slug), so a folder
    full of files costs at most ``MAX_KITS`` reads; the whole answer stays under
    ``MAX_TOTAL_BYTES``.
    """
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    names = sorted((n for n in names if n.lower() != "readme.md" and valid_name(n)), key=_by_name)
    kits: list[dict[str, Any]] = []
    total = 0
    for name in names[:MAX_KITS]:
        try:
            kit = parse_kit(name, _read(folder, name))
        except KitError:
            continue
        total += len(json.dumps(kit))
        if total > MAX_TOTAL_BYTES:
            break
        kits.append(kit)
    kits.sort(key=_by_due)
    return kits
