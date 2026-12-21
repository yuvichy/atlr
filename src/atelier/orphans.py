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
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from atelier.collectors.faculty import normalized_name
from atelier.models import Opportunity, OppType, canonical_url
from atelier.normalize import title_words
from atelier.state import MAX_FORMER_IDS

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


def load_history(backups: Path, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """Earlier copies of the ``wanted`` ids from the state files under ``backups`` (the
    newest-named file first wins); files that cannot be read are skipped."""
    found: dict[str, dict[str, Any]] = {}
    if not wanted or not backups.is_dir():
        return found
    files = sorted(backups.glob("**/state.json*"), key=lambda p: p.name, reverse=True)
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))["items"]
            for rec in raw:
                if isinstance(rec, dict) and rec.get("id") in wanted:
                    found.setdefault(rec["id"], rec)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if wanted <= found.keys():
            break
    return found


def _urls(urls: Iterable[object], contact: object) -> set[str]:
    return {canonical_url(u) for u in (*urls, contact) if isinstance(u, str) and u}


def _name(item_type: str, title: str) -> str:
    if item_type == OppType.LAB.value:
        return normalized_name(title)
    return " ".join(sorted(title_words(title)))


def _place(old: dict[str, Any], items: list[Opportunity]) -> int | None:
    """Index of the one current item that is the person (or program) ``old`` described: a
    shared URL decides; only without any shared URL, the same name. None when no item, or
    more than one, fits."""
    kind = str(old.get("type"))
    same = [n for n, item in enumerate(items) if item.type.value == kind]
    urls = _urls(old.get("source_urls") or (), old.get("contact_url"))
    by_url = [n for n in same if urls & _urls(items[n].source_urls, items[n].contact_url)]
    if by_url:
        return by_url[0] if len(by_url) == 1 else None
    name = _name(kind, str(old.get("title", "")))
    if not name or " " not in name and kind == OppType.LAB.value:
        return None
    by_name = [n for n in same if _name(kind, items[n].title) == name]
    return by_name[0] if len(by_name) == 1 else None


def repair_orphans(
    items: list[Opportunity], orphans: list[str], history: dict[str, dict[str, Any]]
) -> tuple[list[Opportunity], dict[str, str]]:
    """``items`` with each placeable orphan id added to its item's ``merged_ids``, and the
    ``{orphan id: item id}`` map of what was placed."""
    fixed: dict[str, str] = {}
    add: dict[int, list[str]] = defaultdict(list)
    for old_id in orphans:
        old = history.get(old_id)
        at = None if old is None else _place(old, items)
        if at is not None:
            add[at].append(old_id)
            fixed[old_id] = items[at].id
    out = list(items)
    for at, ids in add.items():
        merged = dict.fromkeys((*out[at].merged_ids, *ids))
        out[at] = replace(out[at], merged_ids=tuple(merged)[:MAX_FORMER_IDS])
    return out, fixed


def repair_tracking_orphans(
    items: list[Opportunity], tracking: Path, backups: Path, warnings: list[str]
) -> list[Opportunity]:
    """The pipeline step: ``items`` (the same list when nothing needed or could be repaired)
    with orphaned saved records attached to their people, and a note in ``warnings``."""
    orphans = find_orphans(tracking, items)
    if not orphans:
        return items
    out, fixed = repair_orphans(items, orphans, load_history(backups, set(orphans)))
    if not fixed:
        return items
    warnings.append(f"Saved records re-attached to the person they belong to: {len(fixed)}")
    return out
