"""``local/status.json``: the work report on the Status tab and the verified deadlines that the
Deadlines tab pins, read fresh by ``atelier serve`` on every request (``GET /api/status``).

Why JSON and not Markdown: the page needs structure Markdown only implies (what is "now" and
what is "later", the first step of each later item, paths that get a copy button, the
deadline each note belongs to). JSON says it outright, is easy to write after each unit of
work, and a mistake in it can be named precisely instead of silently rendering wrong.

The format (version 1; every key optional)::

    {
      "version": 1,
      "updated": "2026-11-06T08:25:00-06:00",
      "needs_you": [{"title": "Rope", "text": "buy forty ...", "later": false,
                     "optional": false, "first_step": "open `rope.txt`"}],
      "did": [{"when": "Nov 4-5", "items": ["Mended ...", "Oiled ..."]}],
      "weak": {"note": "on the workbench", "items": ["..."]},
      "setup": [{"label": "Knots", "path": "~/harbor/.../knots.md"}],
      "details": [{"label": "Log", "path": "~/harbor/.../log.md"}],
      "deadlines": {
        "recommendation": "Row to the lighthouse first. ...",
        "aside": "The autumn regatta is over. ...",
        "verified": [{"id": "<item id from data.json>", "short": "Lantern Week",
                      "date": "2027-03-02", "confirmed": true,
                      "mentor": "yes" | "no" | "unknown", "note": "Bring a lantern"}]
      }
    }

Text in backticks is shown as code. Reading is lenient: a missing file is ``state:
"missing"``; unreadable JSON, a newer version, a symlink or a file over ``MAX_STATUS_BYTES`` is
``state: "invalid"`` with ``error``; a bad section or entry is dropped and named in
``problems`` while the rest still shows. Text loses control and format characters (bidi
overrides, zero-width) and is capped; the page renders it with textContent only, and paths are
never links.
"""

import json
import os
import stat
from datetime import date, datetime
from pathlib import Path
from typing import Any

from atelier.site import clean_text

STATUS_VERSION = 1
MAX_STATUS_BYTES = 256 * 1024
MAX_ENTRIES = 100
SHORT = 300
LONG = 2000
MENTOR = ("yes", "no", "unknown")
TOP_KEYS = frozenset(
    {"version", "updated", "needs_you", "did", "weak", "setup", "details", "deadlines"}
)


def empty_status(state: str, error: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "state": state,
        "updated": None,
        "needs_you": [],
        "did": [],
        "weak": {"note": "", "items": []},
        "setup": [],
        "details": [],
        "deadlines": {"recommendation": "", "aside": "", "verified": []},
        "problems": [],
    }
    if error:
        out["error"] = error
    return out


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    return clean_text(value)[:limit]


def _opt_text(raw: dict[str, Any], key: str, limit: int, where: str, probs: list[str]) -> str:
    if key not in raw:
        return ""
    value = _text(raw[key], limit)
    if value is None:
        probs.append(f"{where}: {key} is not text")
        return ""
    return value


def _flag(raw: dict[str, Any], key: str, default: bool) -> bool:
    value = raw.get(key, default)
    return value if isinstance(value, bool) else default


def _entries(raw: object, name: str, probs: list[str]) -> list[Any]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        probs.append(f"{name}: not a list, so it is not shown")
        return []
    if len(raw) > MAX_ENTRIES:
        probs.append(f"{name}: only the first {MAX_ENTRIES} entries are shown")
    return raw[:MAX_ENTRIES]


def _needs_you(raw: object, probs: list[str]) -> list[dict[str, Any]]:
    out = []
    for n, entry in enumerate(_entries(raw, "needs_you", probs), 1):
        where = f"needs_you {n}"
        title = _text(entry.get("title"), SHORT) if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or title is None:
            probs.append(f"{where}: needs a title (text); left out")
            continue
        out.append(
            {
                "title": title,
                "text": _opt_text(entry, "text", LONG, where, probs),
                "later": _flag(entry, "later", False),
                "optional": _flag(entry, "optional", False),
                "first_step": _opt_text(entry, "first_step", LONG, where, probs),
            }
        )
    return out


def _strings(raw: object, name: str, probs: list[str]) -> list[str]:
    out = []
    for n, value in enumerate(_entries(raw, name, probs), 1):
        text = _text(value, LONG)
        if text is None:
            probs.append(f"{name} {n}: not text; left out")
        else:
            out.append(text)
    return out


def _did(raw: object, probs: list[str]) -> list[dict[str, Any]]:
    out = []
    for n, entry in enumerate(_entries(raw, "did", probs), 1):
        if not isinstance(entry, dict):
            probs.append(f"did {n}: not an object; left out")
            continue
        out.append(
            {
                "when": _opt_text(entry, "when", SHORT, f"did {n}", probs),
                "items": _strings(entry.get("items"), f"did {n} items", probs),
            }
        )
    return out


def _weak(raw: object, probs: list[str]) -> dict[str, Any]:
    if raw is None:
        return {"note": "", "items": []}
    if not isinstance(raw, dict):
        probs.append("weak: not an object, so it is not shown")
        return {"note": "", "items": []}
    return {
        "note": _opt_text(raw, "note", SHORT, "weak", probs),
        "items": _strings(raw.get("items"), "weak", probs),
    }


def _paths(raw: object, name: str, probs: list[str]) -> list[dict[str, str]]:
    out = []
    for n, entry in enumerate(_entries(raw, name, probs), 1):
        label = _text(entry.get("label"), SHORT) if isinstance(entry, dict) else None
        path = _text(entry.get("path"), LONG) if isinstance(entry, dict) else None
        if label is None or path is None:
            probs.append(f"{name} {n}: needs a label and a path (text); left out")
            continue
        out.append({"label": label, "path": path})
    return out


def _day(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return len(value) == 10


def _verified(raw: object, probs: list[str]) -> list[dict[str, Any]]:
    out = []
    for n, entry in enumerate(_entries(raw, "deadlines verified", probs), 1):
        where = f"deadlines verified {n}"
        item_id = _text(entry.get("id"), SHORT) if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or not item_id:
            probs.append(f"{where}: needs the item id; left out")
            continue
        day = _opt_text(entry, "date", 10, where, probs)
        if day and not _day(day):
            probs.append(f"{where}: date must be YYYY-MM-DD; left out")
            continue
        mentor = entry.get("mentor", "unknown")
        if mentor not in MENTOR:
            probs.append(f"{where}: mentor must be yes, no or unknown; left out")
            continue
        out.append(
            {
                "id": item_id,
                "short": _opt_text(entry, "short", SHORT, where, probs),
                "date": day,
                "confirmed": _flag(entry, "confirmed", True),
                "mentor": mentor,
                "note": _opt_text(entry, "note", SHORT, where, probs),
            }
        )
    return out


def _deadlines(raw: object, probs: list[str]) -> dict[str, Any]:
    if raw is None:
        return {"recommendation": "", "aside": "", "verified": []}
    if not isinstance(raw, dict):
        probs.append("deadlines: not an object, so it is not used")
        return {"recommendation": "", "aside": "", "verified": []}
    return {
        "recommendation": _opt_text(raw, "recommendation", LONG, "deadlines", probs),
        "aside": _opt_text(raw, "aside", LONG, "deadlines", probs),
        "verified": _verified(raw.get("verified"), probs),
    }


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _no_constants(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _read(path: Path) -> bytes:
    """The file's bytes; ValueError for a symlink, a non-file or an oversized file."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("not a plain file (symbolic links are not followed)")
    if info.st_size > MAX_STATUS_BYTES:
        raise ValueError(f"too large (over {MAX_STATUS_BYTES // 1024} KB)")
    return path.read_bytes()


def _updated(raw: object, path: Path, probs: list[str]) -> str:
    if isinstance(raw, str):
        try:
            datetime.fromisoformat(raw)
            return raw[:40]
        except ValueError:
            probs.append("updated: not an ISO date; the file's time is shown instead")
    elif raw is not None:
        probs.append("updated: not an ISO date; the file's time is shown instead")
    return datetime.fromtimestamp(os.stat(path).st_mtime).astimezone().isoformat()


def load_status(path: Path) -> dict[str, Any]:
    """The page's view of ``path`` (see the module docstring); never raises for bad content."""
    if not path.exists() and not path.is_symlink():
        return empty_status("missing")
    try:
        raw = json.loads(
            _read(path).decode("utf-8"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_no_constants,
        )
    except (OSError, ValueError, RecursionError) as exc:
        return empty_status("invalid", f"{path.name} could not be read: {exc}")
    if not isinstance(raw, dict):
        return empty_status("invalid", f"{path.name} must hold a JSON object")
    if raw.get("version", STATUS_VERSION) != STATUS_VERSION:
        return empty_status(
            "invalid", f"{path.name} is version {raw.get('version')!r}; this build reads 1"
        )
    probs: list[str] = []
    for key in sorted(set(raw) - TOP_KEYS):
        probs.append(f"{clean_text(key)[:SHORT]}: not a known section; ignored")
    out = empty_status("ok")
    out.update(
        updated=_updated(raw.get("updated"), path, probs),
        needs_you=_needs_you(raw.get("needs_you"), probs),
        did=_did(raw.get("did"), probs),
        weak=_weak(raw.get("weak"), probs),
        setup=_paths(raw.get("setup"), "setup", probs),
        details=_paths(raw.get("details"), "details", probs),
        deadlines=_deadlines(raw.get("deadlines"), probs),
        problems=probs,
    )
    return out
