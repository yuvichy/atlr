"""Saved records of yours that match no item any more, re-attached to the person they were for.

Your stars, statuses and notes live in ``local/tracking.json`` keyed by item id. When the
pipeline folds one person's records into one (an OpenAlex author into a directory entry), the
folded record's id must stay on the survivor as a ``merged_id`` so the page can move the saved
record over (``site/app.js``, "re-keyed items"). Runs before that was true lost some ids, so a
saved record matched nothing and the Status page listed it as an orphan.

``repair_tracking_orphans`` finds those records and, when exactly one current item is
unambiguously the same person (a shared page URL, else the same name and a shared work; for
programs a shared URL or the same title, never across dates: see ``_place``), adds the old id to that item's ``merged_ids``. The old record's identity comes
from earlier state files kept in ``local/backups`` (read only when an orphan exists). The
tracking file itself is never written here: ``atelier serve`` owns it, and the page moves the
record on its next load. An orphan nobody can place stays an orphan (the page lists it).
"""

import json
import os
import stat
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.faculty import normalized_name
from atelier.models import Opportunity, OppType, canonical_url
from atelier.normalize import title_key, title_words
from atelier.state import MAX_FORMER_IDS, identity_keys

KIT_PREFIX = "kit:"  # the To do page's own records, never orphans


def _known(items: Iterable[Opportunity]) -> set[str]:
    return {i for item in items for i in (item.id, *item.former_ids, *item.merged_ids)}


def find_orphans(tracking: Path, items: list[Opportunity]) -> list[str]:
    """Ids of saved records (sorted) that are no item's id, former id or merged id, no entry
    of your own and no kit mark. An unreadable or oddly shaped file has none."""
    try:
        data = json.loads(tracking.read_text(encoding="utf-8"))
        records, manual = data["items"], data.get("manual", [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    if not isinstance(records, dict):
        return []
    manual = manual if isinstance(manual, list) else []
    mine = {m["id"] for m in manual if isinstance(m, dict) and isinstance(m.get("id"), str)}
    ids = [k for k in records if isinstance(k, str)]
    known = _known(items) | mine
    return sorted(i for i in ids if i not in known and not i.startswith(KIT_PREFIX))


MAX_HISTORY_BYTES = 64 * 1024 * 1024  # a state file bigger than this is not read
OPENALEX_HOST = "openalex.org"


def _state_files(backups: Path) -> list[Path]:
    """Regular state files one level under ``backups`` (``state.json*`` and ``*/state.json``),
    newest first; symlinks (to a file or a directory), directories and huge files are skipped."""
    found = [*backups.glob("state.json*"), *backups.glob("*/state.json")]
    out: list[tuple[float, Path]] = []
    for p in found:
        try:
            if p.parent != backups and p.parent.is_symlink():
                continue
            st = p.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_HISTORY_BYTES:
            out.append((st.st_mtime, p))
    return [p for _, p in sorted(out, key=lambda t: (t[0], str(t[1])), reverse=True)]


def _read_state(path: Path) -> str:
    """The text of a regular state file, never through a symlink (one swapped in after
    ``_state_files`` looked fails) and never one over ``MAX_HISTORY_BYTES``."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_HISTORY_BYTES:
            raise OSError(f"not a readable state file: {path}")
        with os.fdopen(fd, encoding="utf-8", closefd=False) as f:
            return f.read()
    finally:
        os.close(fd)


def load_history(backups: Path, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """Earlier copies of the ``wanted`` ids from the state files under ``backups`` (the
    newest file first wins); files that cannot be read are skipped."""
    found: dict[str, dict[str, Any]] = {}
    if not wanted or not backups.is_dir():
        return found
    for path in _state_files(backups):
        try:
            raw = json.loads(_read_state(path))["items"]
            for rec in raw:
                key = rec.get("id") if isinstance(rec, dict) else None
                if isinstance(key, str) and key in wanted:
                    found.setdefault(key, rec)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if wanted <= found.keys():
            break
    return found


def _strs(value: object) -> list[str]:
    """The strings of a list; anything else (a bad shape in an old file) is nothing."""
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def _keys(is_lab: bool, urls: Iterable[str], skip: frozenset[str]) -> set[str]:
    """Identity keys of page URLs (``state.identity_keys``) without the listing pages. A
    contact URL is never one: it is often a lab site or department page shared by many."""
    return identity_keys(is_lab, urls, None) - skip


def _profiles(urls: Iterable[str], listed: set[str]) -> set[str]:
    """Canonical page URLs that are not an OpenAlex author page or a listing: a person's
    directory profile."""
    found = {c for c in map(canonical_url, urls) if OPENALEX_HOST not in urlsplit(c).netloc}
    return found - listed


def _same_person_evidence(old: dict[str, Any], item: Opportunity) -> bool:
    """A shared work title (as ``faculty._related``): two people of one name are told apart by
    what they wrote. Shared fields are no evidence: most people in an area share them."""
    works = {" ".join(w.casefold().split()) for w in _strs(old.get("recent_works"))}
    return bool(works & {" ".join(w.casefold().split()) for w in item.recent_works})


def _place_person(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str]
) -> int | None:
    listed = {k.split(":", 1)[1] for k in skip}
    urls = _strs(old.get("source_urls"))
    mine = _profiles(urls, listed)
    keys = _keys(True, urls, skip)
    labs = [n for n, i in enumerate(items) if i.type is OppType.LAB]
    by_url = [n for n in labs if keys & _keys(True, items[n].source_urls, skip)]
    if by_url:
        at = by_url[0] if len(by_url) == 1 else None
        # a profile of the old record that the candidate lacks: two different people
        return None if at is None or mine - _profiles(items[at].source_urls, listed) else at
    if mine:  # it had a directory profile of its own: only that can place it
        return None
    name = normalized_name(str(old.get("title", "")))
    if not name or " " not in name:
        return None
    by_name = [n for n in labs if normalized_name(items[n].title) == name]
    if len(by_name) != 1:
        return None
    return by_name[0] if _same_person_evidence(old, items[by_name[0]]) else None


def _old_deadline(old: dict[str, Any]) -> date | None:
    """The old record's date; raises ValueError or TypeError when it cannot be read."""
    raw = old.get("deadline")
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise TypeError(f"not a date: {raw!r}")
    return date.fromisoformat(raw)


def _place_program(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str], today: date
) -> int | None:
    kind = str(old.get("type"))
    when = _old_deadline(old)
    if when is not None and when < today:
        return None  # a passed date: the next occurrence or cycle is another item
    if kind == OppType.EVENT.value and when is None:
        return None  # an undated event cannot be told from the next in its series
    # never across differing dates (as ``state._compatible``): another occurrence or cycle
    same = [
        n
        for n, i in enumerate(items)
        if i.type.value == kind and (when is None or i.deadline == when)
    ]
    keys = _keys(False, _strs(old.get("source_urls")), skip)
    by_url = [n for n in same if keys & _keys(False, items[n].source_urls, skip)]
    if by_url:
        return by_url[0] if len(by_url) == 1 else None
    title = title_key(str(old.get("title", "")))
    if title is None:
        return None
    org = title_words(str(old.get("organisation") or ""))
    found = [
        n
        for n in same
        if title_key(items[n].title) == title
        and (when is not None or (org and title_words(items[n].organisation or "") == org))
    ]
    return found[0] if len(found) == 1 else None


def _place(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str], today: date
) -> int | None:
    """Index of the one current item that is the person (or program) ``old`` described, or
    None. People: a shared source URL (``state.identity_keys``, listing pages and contact URLs
    left out) unless the old record has a directory profile the candidate lacks; only an old
    record with no directory profile of its own falls back to the same name, and then only with
    a shared work. Programs: never one whose date has passed, never across differing dates, and
    never an undated event; then a shared URL, else the same title (``title_key``) and the same
    date or organisation."""
    if old.get("type") == OppType.LAB.value:
        return _place_person(old, items, skip)
    return _place_program(old, items, skip, today)


def repair_orphans(
    items: list[Opportunity],
    orphans: list[str],
    history: dict[str, dict[str, Any]],
    skip: frozenset[str] = frozenset(),
    *,
    today: date,
) -> tuple[list[Opportunity], dict[str, str]]:
    """``items`` with each placeable orphan id added (first, so it survives the cap) to its
    item's ``merged_ids``, and the ``{orphan id: item id}`` map of what was placed. ``skip``:
    listing-page keys that identify nobody (``pipeline._listing_urls``)."""
    add: dict[int, list[str]] = defaultdict(list)
    for old_id in orphans:
        old = history.get(old_id)
        try:
            at = None if old is None else _place(old, items, skip, today)
        except (ValueError, TypeError):  # an unparsable URL or date in an old file
            at = None
        if at is not None:
            add[at].append(old_id)
    out = list(items)
    fixed: dict[str, str] = {}
    for at, ids in add.items():
        merged = tuple(dict.fromkeys((*ids, *out[at].merged_ids)))[:MAX_FORMER_IDS]
        out[at] = replace(out[at], merged_ids=merged)
        fixed.update({i: out[at].id for i in ids if i in merged})
    return out, fixed


def repair_tracking_orphans(
    items: list[Opportunity],
    tracking: Path,
    backups: Path,
    warnings: list[str],
    listing_urls: frozenset[str] = frozenset(),
    *,
    today: date,
) -> list[Opportunity]:
    """The pipeline step: ``items`` (the same list when nothing needed or could be repaired)
    with orphaned saved records attached to their people, and a note in ``warnings``."""
    orphans = find_orphans(tracking, items)
    if not orphans:
        return items
    skip = frozenset(f"{s}:{canonical_url(u)}" for u in listing_urls for s in ("lab", "item"))
    out, fixed = repair_orphans(
        items, orphans, load_history(backups, set(orphans)), skip, today=today
    )
    if not fixed:
        return items
    warnings.append(f"Saved records re-attached to the person they belong to: {len(fixed)}")
    return out
