"""Saved records of yours that match no item any more, re-attached to the person they were for.

Your stars, statuses and notes live in ``local/tracking.json`` keyed by item id. When the
pipeline folds one person's records into one (an OpenAlex author into a directory entry), the
folded record's id must stay on the survivor as a ``merged_id`` so the page can move the saved
record over (``site/app.js``, "re-keyed items"). Runs before that was true lost some ids, so a
saved record matched nothing and the Status page listed it as an orphan.

``repair_tracking_orphans`` finds those records and, when exactly one current item is
unambiguously the same person (a shared page URL and the same name or OpenAlex author, else
the same name and a shared work; for programs a URL of theirs alone or the same title, only on
the same date: see ``_place``), adds the old id to that item's ``merged_ids``. The old record's identity comes
from earlier state files kept in ``local/backups`` (read only when an orphan exists). The
tracking file itself is never written here: ``atelier serve`` owns it, and the page moves the
record on its next load. An orphan nobody can place stays an orphan (the page lists it).
"""

import json
import os
import re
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

OWN_PREFIXES = ("kit:", "grant:")  # the To do page's own records, never orphans


def _known(items: Iterable[Opportunity]) -> set[str]:
    return {i for item in items for i in (item.id, *item.former_ids, *item.merged_ids)}


def find_orphans(tracking: Path, items: list[Opportunity]) -> list[str]:
    """Ids of saved records (sorted) that are no item's id, former id or merged id, no entry
    of your own and no mark of To do's own (a kit, a grant). An unreadable or oddly shaped file has none."""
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
    return sorted(i for i in ids if i not in known and not i.startswith(OWN_PREFIXES))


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


MIN_WORK_WORDS = 4  # a shorter title ("Editorial", "Erratum") is shared by many people


def _work(title: str) -> str | None:
    words = title.casefold().split()
    return " ".join(words) if len(words) >= MIN_WORK_WORDS else None


def _same_person_evidence(old: dict[str, Any], item: Opportunity) -> bool:
    """A shared work title of at least ``MIN_WORK_WORDS`` words (as ``faculty._related``): two
    people of one name are told apart by what they wrote. Shared fields are no evidence: most
    people in an area share them."""
    works = {w for w in map(_work, _strs(old.get("recent_works"))) if w}
    return bool(works & set(map(_work, item.recent_works)))


def _authors(keys: set[str]) -> set[str]:
    return {k for k in keys if OPENALEX_HOST in urlsplit(k.split(":", 1)[1]).netloc}


def _place_person(
    old: dict[str, Any], items: list[Opportunity], skip: frozenset[str]
) -> int | None:
    listed = {k.split(":", 1)[1] for k in skip}
    urls = _strs(old.get("source_urls"))
    mine = _profiles(urls, listed)
    keys = _keys(True, urls, skip)
    name = normalized_name(str(old.get("title", "")))
    labs = [n for n, i in enumerate(items) if i.type is OppType.LAB]

    def clash(at: int) -> bool:
        """Two OpenAlex authors, or a profile of the old record the candidate lacks."""
        theirs = _keys(True, items[at].source_urls, skip)
        a, b = _authors(keys), _authors(theirs)
        return bool(a and b and not a & b) or bool(mine - _profiles(items[at].source_urls, listed))

    by_url = [n for n in labs if keys & _keys(True, items[n].source_urls, skip)]
    if by_url:
        if len(by_url) != 1:
            return None
        at = by_url[0]
        shared = keys & _keys(True, items[at].source_urls, skip)
        # a shared page alone may be a lab or department page: the same name, or the same
        # OpenAlex author, must say it is the same person
        named = bool(name) and normalized_name(items[at].title) == name
        return at if (named or _authors(shared)) and not clash(at) else None
    if mine:  # it had a directory profile of its own: only that can place it
        return None
    if not name or " " not in name:
        return None
    by_name = [n for n in labs if normalized_name(items[n].title) == name]
    if len(by_name) != 1 or clash(by_name[0]):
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
    # never across differing dates, nor an undated record onto a dated one: another
    # occurrence or cycle (an old "applied" must not land on a live new cycle)
    same = [n for n, i in enumerate(items) if i.type.value == kind and i.deadline == when]
    keys = _keys(False, _strs(old.get("source_urls")), skip)
    # a URL on any other current item (a series or listing page) identifies nothing, and an
    # event goes by its title only: one series page carries many talks on one date
    by_url = [n for n, i in enumerate(items) if keys & _keys(False, i.source_urls, skip)]
    title = title_key(str(old.get("title", "")))
    if title is None:
        return None
    if by_url and kind != OppType.EVENT.value:
        # one page often carries several programs: a shared page needs the same title too
        at = by_url[0]
        ok = len(by_url) == 1 and at in same and title_key(items[at].title) == title
        return at if ok else None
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
    left out) with the same name or the same OpenAlex author; never two different OpenAlex
    authors or an old directory profile the candidate lacks; only an old record with no
    directory profile of its own falls back to the same name, and then only with a shared work
    of ``MIN_WORK_WORDS`` words. Programs: never one whose date has passed, only the same date
    (or both undated), never an undated event; then a URL no other current item has (not for
    events) with the same title, else the same title (``title_key``) and the same date or organisation."""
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
    """``items`` with each placeable orphan id added (first: newest) to its item's
    ``merged_ids`` while there is room under ``MAX_FORMER_IDS`` (an existing merged id is never
    pushed out: it would become the next run's orphan), and the ``{orphan id: item id}`` map of
    what was placed. ``skip``: listing-page keys that identify nobody
    (``pipeline._listing_urls``)."""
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
        have = out[at].merged_ids
        room = max(MAX_FORMER_IDS - len(have), 0)
        new = [i for i in dict.fromkeys(ids) if i not in have][:room]
        if new:
            out[at] = replace(out[at], merged_ids=(*new, *have))
            fixed.update(dict.fromkeys(new, out[at].id))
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


def _read_json(path: Path) -> Any:
    """``path`` parsed, or None when it is missing, unreadable or not JSON."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _one_liners(profiles: Path, wanted: set[str]) -> dict[str, str]:
    """The checked one-liner (``one_liner_key`` set, as the page shows them) of each wanted id
    in ``data/profiles.json``."""
    data = _read_json(profiles)
    cache = data.get("profiles") if isinstance(data, dict) else None
    out: dict[str, str] = {}
    for key in wanted:
        entry = cache.get(key) if isinstance(cache, dict) else None
        if not isinstance(entry, dict) or not entry.get("one_liner_key"):
            continue
        line = entry.get("one_liner")
        if isinstance(line, str) and line.strip():
            out[key] = line.strip()
    return out


def _survivors(dedupe: Path) -> dict[str, str]:
    """``{folded id: survivor id}`` from ``data/people_dedupe.json``'s merges."""
    data = _read_json(dedupe)
    merged = data.get("merged") if isinstance(data, dict) else None
    out: dict[str, str] = {}
    for m in merged if isinstance(merged, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("survivor"), str):
            continue
        for i in _strs(m.get("ids")):
            if i != m["survivor"]:
                out[i] = m["survivor"]
    return out


def _middle_initials(name: str) -> list[str]:
    """The one-letter words between a name's first and last ("Corin A. B. Halloway" -> a, b)."""
    words = re.sub(r"[\W_]+", " ", name.casefold()).split()
    return [w for w in words[1:-1] if len(w) == 1]


def _name_match(was: str, now: str) -> str | None:
    """How two names with one matching key (``normalized_name``) match, in words the Status page
    shows beside both (P11 QA: "same name" under "Corin A. Halloway" and "Corin Halloway" read as
    false); None when they name two people (two different middle initials)."""
    if was.strip() == now.strip():
        return "same name"
    a, b = _middle_initials(was), _middle_initials(now)
    if a and b and a != b:
        return None
    if a and not b:
        return "same name without the middle initial" + ("s" if len(a) > 1 else "")
    if b and not a:
        return "same name with a middle initial"
    return "same name, written differently"


def orphan_notes(
    tracking: Path,
    items: list[Opportunity],
    backups: Path,
    profiles: Path,
    dedupe: Path,
) -> dict[str, dict[str, Any]]:
    """What the Status page can say about each orphaned saved record, in words (P11,
    DESIGN.md 43): ``{orphan id: {"name", "kind", "one_liner", "move_to", "evidence"}}``.

    ``name`` and ``kind`` ("person" or "program") come from the newest earlier state file that
    has the id (``local/backups``), ``one_liner`` from ``data/profiles.json`` (checked ones
    only); each is "" when unknown. ``move_to`` names the one current person the record may
    belong to, only with evidence: ``data/people_dedupe.json`` folded the id into that person
    (``evidence`` "merged"), or exactly one current person has the same name (``evidence`` says
    how: "same name", "same name without the middle initial", …; two different middle initials
    are two people, so no move). A why text that mentions someone is never evidence. The page only offers
    the move; nothing moves until you press Enter. No orphans: an empty dict, nothing read."""
    orphans = find_orphans(tracking, items)
    if not orphans:
        return {}
    wanted = set(orphans)
    history = load_history(backups, wanted)
    lines = _one_liners(profiles, wanted)
    survivors = _survivors(dedupe)
    current = {i.id for i in items}
    people: dict[str, list[str]] = defaultdict(list)
    titles: dict[str, str] = {}
    for item in items:
        if item.type is OppType.LAB:
            people[normalized_name(item.title)].append(item.id)
            titles[item.id] = item.title
    out: dict[str, dict[str, Any]] = {}
    for key in orphans:
        old = history.get(key) or {}
        name = str(old.get("title") or "").strip()
        kind = "" if not old else "person" if old.get("type") == OppType.LAB.value else "program"
        move_to: str | None = None
        evidence = ""
        if survivors.get(key) in current:
            move_to, evidence = survivors[key], "merged"
        elif kind == "person":
            norm = normalized_name(name)
            same = people.get(norm, []) if " " in norm else []
            how = _name_match(name, titles[same[0]]) if len(same) == 1 else None
            if how:
                move_to, evidence = same[0], how
        out[key] = {
            "name": name,
            "kind": kind,
            "one_liner": lines.get(key, ""),
            "move_to": move_to,
            "evidence": evidence,
        }
    return out
