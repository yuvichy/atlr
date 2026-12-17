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
    UNDERGRAD_POLICIES,
    DeadlineKind,
    LabProfile,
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
    "departments",
}
_ENUM_FIELDS: dict[str, type[Enum]] = {
    "type": OppType,
    "deadline_kind": DeadlineKind,
    "status": Status,
}


# ---- serialisation ----------------------------------------------------------------------


def _plain(obj: Opportunity | LabProfile) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(obj):
        value = getattr(obj, f.name)
        if isinstance(value, LabProfile):
            value = _plain(value)
        elif isinstance(value, Enum):
            value = value.value
        elif isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, tuple):
            value = list(value)
        out[f.name] = value
    return out


def _to_json(item: Opportunity) -> dict[str, Any]:
    return _plain(item)


# Added after profiles were first stored: missing in older files, read as None.
_OPTIONAL_PROFILE_FIELDS = frozenset({"email"})
_PROFILE_TEXT_FIELDS = tuple(
    f.name for f in fields(LabProfile) if f.name not in ("tags", "undergrad_policy", "checked")
)


def profile_to_json(profile: LabProfile) -> dict[str, Any]:
    """The JSON object for one profile (dates ISO, tuples as lists)."""
    return _plain(profile)


def profile_from_json(raw: object) -> LabProfile | None:
    """The profile stored in ``raw`` (None for null). Raises KeyError/ValueError/TypeError on a
    malformed profile: a missing key, a text field that is neither a string nor null, tags that
    are not a list of strings, an unknown undergrad_policy or a bad date."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("profile is not an object")
    values: dict[str, Any] = {
        f.name: raw.get(f.name) if f.name in _OPTIONAL_PROFILE_FIELDS else raw[f.name]
        for f in fields(LabProfile)
    }
    for name in _PROFILE_TEXT_FIELDS:
        if values[name] is not None and not isinstance(values[name], str):
            raise TypeError(f"profile {name} is not a string")
    if values["undergrad_policy"] not in UNDERGRAD_POLICIES:
        raise ValueError(f"unknown undergrad_policy {values['undergrad_policy']!r}")
    tags = values["tags"]
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise TypeError("profile tags are not a list of strings")
    values["tags"] = tuple(tags)
    values["checked"] = date.fromisoformat(values["checked"])
    return LabProfile(**values)


def _from_json(raw: dict[str, Any], today: date) -> Opportunity:
    """Build an item; missing keys take ``make_opportunity`` defaults, unknown keys are ignored.
    Raises KeyError/ValueError/TypeError on malformed data (the caller treats it as corrupt)."""
    base = make_opportunity(
        type=OppType(raw["type"]),
        title=raw["title"],
        today=today,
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
        elif f.name == "profile":
            value = profile_from_json(value)
        changes[f.name] = value
    return replace(base, **changes)


# ---- file handling ----------------------------------------------------------------------


def back_up_corrupt(path: Path, today: date, warnings: list[str]) -> None:
    """Move an unusable file aside to ``<name>.corrupt-<date>`` (numeric suffix if taken)
    and record a warning naming the backup."""
    stem = f"{path.name}.corrupt-{today.isoformat()}"
    backup = path.with_name(stem)
    n = 0
    while backup.exists():
        n += 1
        backup = path.with_name(f"{stem}.{n}")
    os.replace(path, backup)
    warnings.append(f"{path} was unreadable or corrupt; moved to {backup} and starting empty")


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` as JSON via a temp file in the same directory, fsync, then
    ``os.replace`` (a reader never sees a half-written file)."""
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


def load_versioned[T: (list[Any], dict[str, Any])](
    path: Path, key: str, kind: type[T], today: date, warnings: list[str]
) -> T | None:
    """Return the value of type ``kind`` (list or dict) stored under ``key``, ``None`` if the
    file is missing. A file that is unreadable, not valid JSON, of the wrong shape or version
    is backed up (a warning names the backup) and gives an empty value."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            raise ValueError("unsupported state shape or version")
        values = data[key]
        if not isinstance(values, kind):
            raise TypeError(f"{key} is not a {kind.__name__}")
        return values
    except (OSError, ValueError, KeyError, TypeError):
        back_up_corrupt(path, today, warnings)
        return kind()


def load_state(path: Path, *, today: date, warnings: list[str]) -> list[Opportunity]:
    """Read the state file. Missing file: ``[]``. Corrupt file: backed up, a message naming
    the backup is appended to ``warnings``, and ``[]`` is returned. ``today`` fills missing
    first_seen/last_checked and dates the backup name."""
    raw_items = load_versioned(path, "items", list, today, warnings)
    if not raw_items:
        return []
    try:
        return [_from_json(r, today) for r in raw_items]
    except (KeyError, ValueError, TypeError, AttributeError):
        back_up_corrupt(path, today, warnings)
        return []


def save_state(path: Path, items: list[Opportunity]) -> None:
    """Atomically write the state (temp file in the same directory, then ``os.replace``)."""
    atomic_write_json(path, {"version": STATE_VERSION, "items": [_to_json(i) for i in items]})


def load_dismissed(path: Path, *, today: date, warnings: list[str]) -> set[str]:
    """Read dismissed ids (``local/dismissed.json``). Missing: empty. Corrupt: backed up, empty."""
    ids = load_versioned(path, "dismissed", list, today, warnings)
    if not ids:
        return set()
    if not all(isinstance(i, str) for i in ids):
        back_up_corrupt(path, today, warnings)
        return set()
    return set(ids)


def save_dismissed(path: Path, ids: set[str]) -> None:
    atomic_write_json(path, {"version": STATE_VERSION, "dismissed": sorted(ids)})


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
        out = replace(item, new=False)  # carried unchanged, old last_checked kept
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


def _compatible(prev: Opportunity, cur: Opportunity) -> bool:
    """May a URL match join these? Never across differing dates: two dated events are
    different occurrences, and a previous item with a real/unconfirmed date is a different
    deadline when the current date differs. Only id matches may cross differing dates."""
    if (
        prev.type is OppType.EVENT
        and cur.type is OppType.EVENT
        and prev.deadline is not None
        and cur.deadline is not None
        and prev.deadline != cur.deadline
    ):
        return False
    dated = prev.deadline is not None and prev.deadline_kind in (
        DeadlineKind.REAL,
        DeadlineKind.UNCONFIRMED,
    )
    return not (dated and prev.deadline != cur.deadline)


def carry_over(
    previous: list[Opportunity],
    current: list[Opportunity],
    today: date,
    *,
    dismissed: set[str],
    unavailable: set[str],
    listing_urls: frozenset[str] = frozenset(),
) -> list[Opportunity]:
    """Merge last run's state into this run's items.

    Matching is one-to-one. An id match claims a previous item first. Then, for current
    items still unmatched, a canonical key URL held by exactly one previous and exactly one
    current item may match a not-yet-claimed previous item, unless the URL is in
    ``listing_urls`` or the dates differ (see ``_compatible``). A match carries first_seen
    and dismissal and clears ``new`` (recomputed as "no match", never copied). Dismissed (by
    id or via the matched previous item) always wins. Current items are never stale.
    Unmatched previous items are handled by ``_vanished``. Order: current items as given,
    then vanished items in previous order.
    """
    skip = {f"{space}:{canonical_url(u)}" for u in listing_urls for space in ("lab", "item")}
    prev_keys = [_url_keys(p) - skip for p in previous]
    cur_keys = [_url_keys(c) - skip for c in current]
    prev_count = Counter(k for ks in prev_keys for k in ks)
    cur_count = Counter(k for ks in cur_keys for k in ks)
    prev_by_key = {k: i for i, ks in enumerate(prev_keys) for k in ks if prev_count[k] == 1}

    claimed: dict[int, int] = {}  # current index -> previous index
    taken: set[int] = set()
    prev_by_id: dict[str, int] = {}
    for i, p in enumerate(previous):
        prev_by_id.setdefault(p.id, i)
    for ci, c in enumerate(current):
        pi = prev_by_id.get(c.id)
        if pi is not None and pi not in taken:
            claimed[ci] = pi
            taken.add(pi)
    # URL matches must be unambiguous both ways, independent of input order: a pair counts
    # only if its current item has exactly one compatible unclaimed candidate and that
    # previous item is a candidate for exactly one current item.
    pairs: set[tuple[int, int]] = set()
    for ci, c in enumerate(current):
        if ci in claimed:
            continue
        for k in cur_keys[ci]:
            pi = prev_by_key.get(k)
            if (
                cur_count[k] == 1
                and pi is not None
                and pi not in taken
                and _compatible(previous[pi], c)
            ):
                pairs.add((ci, pi))
    per_cur = Counter(ci for ci, _ in pairs)
    per_prev = Counter(pi for _, pi in pairs)
    for ci, pi in sorted(pairs):
        if per_cur[ci] == 1 and per_prev[pi] == 1:
            claimed[ci] = pi
            taken.add(pi)

    result: list[Opportunity] = []
    for ci, c in enumerate(current):
        m = previous[claimed[ci]] if ci in claimed else None
        is_dismissed = (
            c.id in dismissed
            or c.status is Status.DISMISSED
            or (m is not None and (m.id in dismissed or m.status is Status.DISMISSED))
        )
        result.append(
            replace(
                c,
                new=m is None,
                stale=False,
                first_seen=c.first_seen if m is None else min(c.first_seen, m.first_seen),
                status=Status.DISMISSED if is_dismissed else c.status,
            )
        )

    for i, p in enumerate(previous):
        if i not in taken:
            kept = _vanished(p, today, dismissed, unavailable)
            if kept is not None:
                result.append(kept)
    return result
