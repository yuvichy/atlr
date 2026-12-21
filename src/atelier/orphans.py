"""Saved records of yours that match no item any more, re-attached to the person they were for.

Your stars, statuses and notes live in ``local/tracking.json`` keyed by item id. When the
pipeline folds one person's records into one (an OpenAlex author into a directory entry), the
folded record's id must stay on the survivor as a ``merged_id`` so the page can move the saved
record over (``site/app.js``, "re-keyed items"). Runs before that was true lost some ids, so a
saved record matched nothing and the Status page listed it as an orphan.

``repair_tracking_orphans`` finds those records and, when exactly one current item is
unambiguously the same person (a shared page URL, else the same name; for programs the same
title and type), adds the old id to that item's ``merged_ids``. The old record's identity comes
from earlier state files kept in ``local/backups`` (read only when an orphan exists). The
tracking file itself is never written here: ``atelier serve`` owns it, and the page moves the
record on its next load. An orphan nobody can place stays an orphan (the page lists it).
"""

import json
import stat
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.collectors.faculty import normalized_name
from atelier.models import Opportunity, OppType, canonical_url
from atelier.normalize import title_key, title_words
from atelier.state import MAX_FORMER_IDS, _url_keys, identity_keys

KIT_PREFIX = "kit:"  # the To do page's own records, never orphans


def _known(items: Iterable[Opportunity]) -> set[str]:
    return {i for item in items for i in (item.id, *item.former_ids, *item.merged_ids)}


def find_orphans(tracking: Path, items: list[Opportunity]) -> list[str]:
    """Ids of saved records (sorted) that are no item's id, former id or merged id, no entry
    of your own and no kit mark. An unreadable or oddly shaped file has none."""
    try:
        data = json.loads(tracking.read_text(encoding="utf-8"))
        records, manual = data["items"], data.get("manual", [])
        mine = {m["id"] for m in manual}
        ids = list(records)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    known = _known(items) | mine
    return sorted(i for i in ids if i not in known and not i.startswith(KIT_PREFIX))


MAX_HISTORY_BYTES = 64 * 1024 * 1024  # a state file bigger than this is not read
OPENALEX_HOST = "openalex.org"
MIN_SHARED_FIELDS = 2  # one shared field ("physics") is no evidence of one person


def _state_files(backups: Path) -> list[Path]:
    """Regular state files one level under ``backups`` (``state.json*`` and ``*/state.json``),
    newest first; symlinks, directories and huge files are skipped."""
    found = [*backups.glob("state.json*"), *backups.glob("*/state.json")]
    out: list[tuple[float, Path]] = []
    for p in found:
        try:
            st = p.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_HISTORY_BYTES:
            out.append((st.st_mtime, p))
    return [p for _, p in sorted(out, key=lambda t: (t[0], str(t[1])), reverse=True)]


def load_history(backups: Path, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """Earlier copies of the ``wanted`` ids from the state files under ``backups`` (the
    newest file first wins); files that cannot be read are skipped."""
    found: dict[str, dict[str, Any]] = {}
    if not wanted or not backups.is_dir():
        return found
    for path in _state_files(backups):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))["items"]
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


def _keys(kind: str, rec: dict[str, Any], skip: frozenset[str]) -> set[str]:
    contact = rec.get("contact_url")
    return (
        identity_keys(
            kind == OppType.LAB.value,
            _strs(rec.get("source_urls")),
            contact if isinstance(contact, str) else None,
        )
        - skip
    )


def _directory_urls(urls: Iterable[str]) -> set[str]:
    """Canonical page URLs that are not an OpenAlex author page: a person's directory profile."""
    return {c for c in map(canonical_url, urls) if OPENALEX_HOST not in urlsplit(c).netloc}


def _record_urls(rec: dict[str, Any]) -> list[str]:
    contact = rec.get("contact_url")
    return [*_strs(rec.get("source_urls")), *([contact] if isinstance(contact, str) else [])]


def _same_person_evidence(old: dict[str, Any], item: Opportunity) -> bool:
    """A shared work title, or at least ``MIN_SHARED_FIELDS`` shared fields: two people of one
    name are told apart by what they work on."""
    works = {" ".join(w.casefold().split()) for w in _strs(old.get("recent_works"))}
    if works & {" ".join(w.casefold().split()) for w in item.recent_works}:
        return True
    shared = {f.casefold() for f in _strs(old.get("fields"))} & {f.casefold() for f in item.fields}
    return len(shared) >= MIN_SHARED_FIELDS


def _place_person(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str]
) -> int | None:
    kind = OppType.LAB.value
    listed = {k.split(":", 1)[1] for k in skip}
    mine = _directory_urls(_record_urls(old)) - listed
    keys = _keys(kind, old, skip)
    labs = [n for n, i in enumerate(items) if i.type is OppType.LAB]

    def clash(n: int) -> bool:
        """Both have a directory profile and no profile in common: two different people."""
        theirs = _directory_urls(_record_urls_of(items[n])) - listed
        return bool(mine and theirs and not mine & theirs)

    by_url = [n for n in labs if keys & _url_keys(items[n])]
    if by_url:
        at = by_url[0] if len(by_url) == 1 else None
        return None if at is None or clash(at) else at
    if mine:  # it had a directory profile of its own: only that can place it
        return None
    name = normalized_name(str(old.get("title", "")))
    if not name or " " not in name:
        return None
    by_name = [n for n in labs if normalized_name(items[n].title) == name]
    if len(by_name) != 1:
        return None
    at = by_name[0]
    return None if clash(at) or not _same_person_evidence(old, items[at]) else at


def _record_urls_of(item: Opportunity) -> list[str]:
    return [*item.source_urls, *([item.contact_url] if item.contact_url else [])]


def _place_program(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str]
) -> int | None:
    kind = str(old.get("type"))
    same = [n for n, i in enumerate(items) if i.type.value == kind]
    keys = _keys(kind, old, skip)
    by_url = [n for n in same if keys & _url_keys(items[n])]
    if by_url:
        return by_url[0] if len(by_url) == 1 else None
    title = title_key(str(old.get("title", "")))
    if title is None:
        return None
    deadline, org = old.get("deadline"), title_words(str(old.get("organisation") or ""))
    found = [
        n
        for n in same
        if title_key(items[n].title) == title
        and (
            (isinstance(deadline, str) and str(items[n].deadline) == deadline)
            or (org and title_words(items[n].organisation or "") == org)
        )
    ]
    return found[0] if len(found) == 1 else None


def _place(old: dict[str, Any], items: list[Opportunity], skip: frozenset[str]) -> int | None:
    """Index of the one current item that is the person (or program) ``old`` described, or
    None. People: a shared page URL (``state.identity_keys``, listing pages left out) unless
    the two have different directory profiles; only an old record with no directory profile of
    its own falls back to the same name, and then only with a shared work or fields. Programs:
    a shared URL, else the same title (``title_key``) and the same deadline or organisation."""
    if old.get("type") == OppType.LAB.value:
        return _place_person(old, items, skip)
    return _place_program(old, items, skip)


def repair_orphans(
    items: list[Opportunity],
    orphans: list[str],
    history: dict[str, dict[str, Any]],
    skip: frozenset[str] = frozenset(),
) -> tuple[list[Opportunity], dict[str, str]]:
    """``items`` with each placeable orphan id added (first, so it survives the cap) to its
    item's ``merged_ids``, and the ``{orphan id: item id}`` map of what was placed. ``skip``:
    listing-page keys that identify nobody (``pipeline._listing_urls``)."""
    add: dict[int, list[str]] = defaultdict(list)
    for old_id in orphans:
        old = history.get(old_id)
        try:
            at = None if old is None else _place(old, items, skip)
        except ValueError:  # an unparsable URL in an old file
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
) -> list[Opportunity]:
    """The pipeline step: ``items`` (the same list when nothing needed or could be repaired)
    with orphaned saved records attached to their people, and a note in ``warnings``."""
    orphans = find_orphans(tracking, items)
    if not orphans:
        return items
    skip = frozenset(f"{s}:{canonical_url(u)}" for u in listing_urls for s in ("lab", "item"))
    out, fixed = repair_orphans(items, orphans, load_history(backups, set(orphans)), skip)
    if not fixed:
        return items
    warnings.append(f"Saved records re-attached to the person they belong to: {len(fixed)}")
    return out
