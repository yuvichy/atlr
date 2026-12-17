"""Persistent state: JSON load/save, dismissals, and carry-over between runs.

State lives under ``data/`` and ``local/``, both gitignored (it holds personal dismissals).
"""

import json
import os
import tempfile
from collections import Counter
from dataclasses import fields, replace
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any

from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    Status,
    canonical_url,
    make_opportunity,
)

STATE_VERSION = 1
DEFAULT_STATE_PATH = Path("data/state.json")
DEFAULT_DISMISSED_PATH = Path("local/dismissed.json")

_DATE_FIELDS = {"deadline", "first_seen", "last_checked"}
_TUPLE_FIELDS = {
    "source_urls",
    "fields",
    "restrictions",
    "recent_works",
    "sources",
}
_ENUM_FIELDS: dict[str, type[Enum]] = {
    "type": OppType,
    "deadline_kind": DeadlineKind,
    "status": Status,
}


# ---- serialisation ----------------------------------------------------------------------


def _to_json(item: Opportunity) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(Opportunity):
        value = getattr(item, f.name)
        if isinstance(value, Enum):
            value = value.value
        elif isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, tuple):
            value = list(value)
        out[f.name] = value
    return out


def _from_json(raw: dict[str, Any]) -> Opportunity:
    """Build an item; missing keys take ``make_opportunity`` defaults, unknown keys are ignored.
    Raises KeyError/ValueError/TypeError on malformed data (the caller treats it as corrupt)."""
    base = make_opportunity(
        type=OppType(raw["type"]),
        title=raw["title"],
        today=date.today(),
        id=raw.get("id"),
    )
    changes: dict[str, Any] = {}
    for f in fields(Opportunity):
        if f.name not in raw:
            continue
        value = raw[f.name]
        if f.name in _ENUM_FIELDS:
            value = _ENUM_FIELDS[f.name](value)
        elif f.name in _DATE_FIELDS and value is not None:
            value = date.fromisoformat(value)
        elif f.name in _TUPLE_FIELDS:
            value = tuple(value)
        changes[f.name] = value
    return replace(base, **changes)


# ---- file handling ----------------------------------------------------------------------


def _back_up_corrupt(path: Path) -> None:
    """Move an unusable file aside to ``<name>.corrupt-<date>`` (numeric suffix if taken)."""
    backup = path.with_name(f"{path.name}.corrupt-{date.today().isoformat()}")
    n = 0
    while backup.exists():
        n += 1
        backup = path.with_name(f"{path.name}.corrupt-{date.today().isoformat()}.{n}")
    os.replace(path, backup)


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load_versioned(path: Path, key: str) -> list[Any] | None:
    """Return the list stored under ``key``, ``None`` if the file is missing. A file that is
    unreadable, not valid JSON, of the wrong shape or version is backed up and gives ``[]``."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            raise ValueError("unsupported state shape or version")
        values = data[key]
        if not isinstance(values, list):
            raise TypeError(f"{key} is not a list")
        return values
    except (OSError, ValueError, KeyError, TypeError):
        _back_up_corrupt(path)
        return []


def load_state(path: Path) -> list[Opportunity]:
    """Read the state file. Missing file: ``[]``. Corrupt file: backed up, ``[]``."""
    raw_items = _load_versioned(path, "items")
    if not raw_items:
        return []
    try:
        return [_from_json(r) for r in raw_items]
    except (KeyError, ValueError, TypeError, AttributeError):
        _back_up_corrupt(path)
        return []


def save_state(path: Path, items: list[Opportunity]) -> None:
    """Atomically write the state (temp file in the same directory, then ``os.replace``)."""
    _atomic_write(path, {"version": STATE_VERSION, "items": [_to_json(i) for i in items]})


def load_dismissed(path: Path) -> set[str]:
    """Read dismissed ids (``local/dismissed.json``). Missing: empty. Corrupt: backed up, empty."""
    ids = _load_versioned(path, "dismissed")
    if not ids:
        return set()
    if not all(isinstance(i, str) for i in ids):
        _back_up_corrupt(path)
        return set()
    return set(ids)


def save_dismissed(path: Path, ids: set[str]) -> None:
    _atomic_write(path, {"version": STATE_VERSION, "dismissed": sorted(ids)})


# ---- carry-over -------------------------------------------------------------------------


def _url_keys(item: Opportunity) -> set[str]:
    """Canonical key URLs: contact_url plus source_urls for labs, source_urls otherwise.
    Labs only meet labs (same spaces as ``normalize.merge_duplicates``)."""
    space = "lab" if item.type is OppType.LAB else "item"
    urls = [*item.source_urls]
    if item.type is OppType.LAB and item.contact_url:
        urls.append(item.contact_url)
    return {f"{space}:{canonical_url(u)}" for u in urls}


def _vanished(
    item: Opportunity, today: date, dismissed: set[str], unavailable: set[str]
) -> Opportunity | None:
    """Decide what happens to a previous item that has no current match."""
    out: Opportunity | None
    # An item with empty ``sources`` is never covered by ``unavailable`` (all([]) would be
    # vacuously true, so it is excluded explicitly): it follows the date rules below.
    if item.sources and all(s in unavailable for s in item.sources):
        out = item  # carried unchanged, old last_checked kept
    elif item.deadline is not None and item.deadline_kind in (
        DeadlineKind.REAL,
        DeadlineKind.UNCONFIRMED,
    ):
        out = replace(item, new=False)
        if item.deadline >= today:
            out = replace(out, stale=True, deadline_kind=DeadlineKind.UNCONFIRMED)
        # a passed date is kept; apply_status archives it
    else:
        return None  # placeholder or undated: dropped
    if out.id in dismissed:
        out = replace(out, status=Status.DISMISSED)
    return out


def carry_over(
    previous: list[Opportunity],
    current: list[Opportunity],
    today: date,
    *,
    dismissed: set[str],
    unavailable: set[str],
) -> list[Opportunity]:
    """Merge last run's state into this run's items.

    A current item matches a previous one by id, or by a canonical key URL held by exactly
    one previous and exactly one current item (listing pages shared by many never match).
    A match carries the earliest ``first_seen`` and dismissal, and clears ``new`` (which is
    recomputed as "no match", never copied). Dismissed (by id or via a matched previous id)
    always wins. Current items are never stale. Previous items with no match are handled by
    ``_vanished``. Order: current items as given, then vanished items in previous order.
    """
    prev_by_id: dict[str, int] = {}
    for i, p in enumerate(previous):
        prev_by_id.setdefault(p.id, i)
    prev_keys = [_url_keys(p) for p in previous]
    cur_keys = [_url_keys(c) for c in current]
    prev_count = Counter(k for ks in prev_keys for k in ks)
    cur_count = Counter(k for ks in cur_keys for k in ks)
    prev_by_key = {k: i for i, ks in enumerate(prev_keys) for k in ks if prev_count[k] == 1}

    matched: set[int] = set()
    result: list[Opportunity] = []
    for c, keys in zip(current, cur_keys, strict=True):
        hits: set[int] = set()
        if c.id in prev_by_id:
            hits.add(prev_by_id[c.id])
        hits.update(prev_by_key[k] for k in keys if cur_count[k] == 1 and k in prev_by_key)
        matched |= hits
        matches = [previous[i] for i in sorted(hits)]
        is_dismissed = (
            c.id in dismissed
            or c.status is Status.DISMISSED
            or any(m.id in dismissed or m.status is Status.DISMISSED for m in matches)
        )
        c = replace(
            c,
            new=not matches,
            stale=False,
            first_seen=min([c.first_seen, *(m.first_seen for m in matches)]),
            status=Status.DISMISSED if is_dismissed else c.status,
        )
        result.append(c)

    for i, p in enumerate(previous):
        if i not in matched:
            kept = _vanished(p, today, dismissed, unavailable)
            if kept is not None:
                result.append(kept)
    return result
