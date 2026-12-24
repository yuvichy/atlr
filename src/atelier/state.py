"""Persistent state: JSON load/save, dismissals, and carry-over between runs.

State lives under ``data/`` and ``local/``, both gitignored (it holds personal dismissals).
"""

import json
import os
import re
import tempfile
from collections import Counter
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import fields, is_dataclass, replace
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.models import (
    LAB_CHECKS,
    LAB_SIGNALS,
    LAB_STATUSES,
    UNDERGRAD_POLICIES,
    Contacts,
    DatedWork,
    DeadlineClaim,
    DeadlineKind,
    DigestItem,
    Enrichment,
    Grant,
    LabCrawl,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    Round,
    Status,
    canonical_url,
    make_opportunity,
)
from atelier.normalize import PROGRAM_PAGES, claims_of, title_words, with_claims

STATE_VERSION = 1
MAX_FORMER_IDS = 16  # aliases kept per item (newest first)
DEFAULT_STATE_PATH = Path("data/state.json")
DEFAULT_DISMISSED_PATH = Path("local/dismissed.json")

_DATE_FIELDS = {
    "deadline",
    "first_seen",
    "last_checked",
    "source_snapshot",
    "page_changed",
    "starts",
}
_TUPLE_FIELDS = {
    "source_urls",
    "fields",
    "restrictions",
    "recent_works",
    "sources",
    "departments",
}
_OPT_TEXT_FIELDS = frozenset(
    {
        "faculty_check",
        "faculty_status",
        "faculty_note",
        "status_note",
        "category",
        "organisation",
        "description",
        "eligibility",
        "first_year",
        "verified",
        "open_status",
        "cadence",
        "rec_level",
        "rec_why",
        "fit_tier",
        "fit_why",
        "stage",
        "kit",
        "opp_type",
        "apply_url",
        "apply_source",
    }
)
_ENUM_FIELDS: dict[str, type[Enum]] = {
    "type": OppType,
    "deadline_kind": DeadlineKind,
    "status": Status,
}


# ---- serialisation ----------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """JSON-ready copy: dataclasses as objects of their fields, enums by value, dates ISO,
    tuples as lists (recursively)."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    return value


def _to_json(item: Opportunity) -> dict[str, Any]:
    out: dict[str, Any] = _plain(item)
    out["reading"] = None  # site-only: derived from data/readings.json when the site is written
    out["assessment"] = None  # site-only: derived from the reading when the site is written
    return out


# ---- strict readers (raise KeyError/ValueError/TypeError on malformed data) --------------


def _opt_text(value: object, what: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise TypeError(f"{what} is not a string")
    return value


def _flag(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{what} must be true or false")
    return value


def _text(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} is not a string")
    return value


def _opt_int(value: object, what: str) -> int | None:
    if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
        raise TypeError(f"{what} is not an integer")
    return value


def _number(value: object, what: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError(f"{what} is not a number")
    return float(value)


def _obj(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{what} is not an object")
    return value


def _list(value: object, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{what} is not a list")
    return value


def _str_tuple(value: object, what: str) -> tuple[str, ...]:
    return tuple(_text(v, what) for v in _list(value, what))


def _pairs(value: object, what: str) -> tuple[tuple[str, str], ...]:
    out: list[tuple[str, str]] = []
    for raw in _list(value, what):
        pair = _str_tuple(raw, what)
        if len(pair) != 2:
            raise ValueError(f"{what} entry is not a [url, status] pair")
        out.append((pair[0], pair[1]))
    return tuple(out)


def _quote(raw: object) -> Quote:
    obj = _obj(raw, "quote")
    return Quote(_text(obj["text"], "quote text"), _text(obj["url"], "quote url"))


def _digest_item(raw: object) -> DigestItem:
    obj = _obj(raw, "digest item")
    return DigestItem(_text(obj["text"], "digest text"), _text(obj["url"], "digest url"))


def _grant(raw: object) -> Grant:
    obj = _obj(raw, "grant")
    return Grant(
        source=_text(obj["source"], "grant source"),
        title=_text(obj["title"], "grant title"),
        amount=_opt_int(obj["amount"], "grant amount"),
        end=date.fromisoformat(_text(obj["end"], "grant end")),
        url=_text(obj["url"], "grant url"),
        fiscal_year=_opt_int(obj.get("fiscal_year"), "grant fiscal_year"),
    )


def _dated_work(raw: object) -> DatedWork:
    obj = _obj(raw, "dated work")
    return DatedWork(
        title=_text(obj["title"], "dated work title"),
        date=date.fromisoformat(_text(obj["date"], "dated work date")),
        url=_opt_text(obj.get("url"), "dated work url"),
    )


def _claim(raw: object) -> DeadlineClaim:
    obj = _obj(raw, "deadline claim")
    return DeadlineClaim(
        deadline=date.fromisoformat(_text(obj["deadline"], "claim deadline")),
        kind=DeadlineKind(obj["kind"]),
        quote=_opt_text(obj["quote"], "claim quote"),
        url=_text(obj["url"], "claim url"),
        source=_text(obj["source"], "claim source"),
    )


def _part(raw: object) -> tuple[str, float, str]:
    entry = _list(raw, "prestige part")
    if len(entry) != 3:
        raise ValueError("prestige part is not [component, contribution, value]")
    return (
        _text(entry[0], "prestige component"),
        _number(entry[1], "prestige contribution"),
        _text(entry[2], "prestige value"),
    )


# Added after profiles were first stored: missing in older files, read as their defaults.
_OPTIONAL_PROFILE_FIELDS = frozenset(
    {
        "email",
        "title",
        "awards",
        "digest",
        "digest_key",
        "digest_checked",
        "one_liner",
        "one_liner_key",
        "one_liner_model",
        "one_liner_tried",
        "stub",
        "quote_year",
        "departure_claim",
    }
)
# Before ``LabProfile.stub`` existed a stub profile was marked by this check date.
_LEGACY_STUB_CHECKED = "2000-01-01"
_PROFILE_TEXT_FIELDS = (
    "lab_url",
    "summary",
    "own_words",
    "own_words_url",
    "undergrad_quote",
    "undergrad_quote_url",
    "strict_rule_quote",
    "strict_rule_url",
    "email",
    "digest_key",
    "one_liner",
    "one_liner_key",
    "one_liner_model",
    "one_liner_tried",
    "departure_claim",
)


def profile_to_json(profile: LabProfile) -> dict[str, Any]:
    """The JSON object for one profile (dates ISO, tuples as lists, quotes as objects)."""
    out: dict[str, Any] = _plain(profile)
    return out


def profile_from_json(raw: object) -> LabProfile | None:
    """The profile stored in ``raw`` (None for null). Raises KeyError/ValueError/TypeError on a
    malformed profile: a missing key, a text field that is neither a string nor null, tags that
    are not a list of strings, an unknown undergrad_policy, a bad date or a malformed quote or
    digest item. Fields added later (email, title, awards, digest*) may be missing."""
    if raw is None:
        return None
    obj = _obj(raw, "profile")
    defaults = {f.name: _plain(f.default) for f in fields(LabProfile)}
    values: dict[str, Any] = {
        f.name: obj.get(f.name, defaults[f.name])
        if f.name in _OPTIONAL_PROFILE_FIELDS
        else obj[f.name]
        for f in fields(LabProfile)
    }
    for name in _PROFILE_TEXT_FIELDS:
        _opt_text(values[name], f"profile {name}")
    if values["undergrad_policy"] not in UNDERGRAD_POLICIES:
        raise ValueError(f"unknown undergrad_policy {values['undergrad_policy']!r}")
    values["tags"] = _str_tuple(values["tags"], "profile tags")
    if "stub" not in obj:
        values["stub"] = values["checked"] == _LEGACY_STUB_CHECKED and not values["summary"]
    values["stub"] = _flag(values["stub"], "profile stub")
    values["quote_year"] = _opt_int(values["quote_year"], "profile quote_year")
    values["checked"] = date.fromisoformat(values["checked"])
    values["title"] = None if values["title"] is None else _quote(values["title"])
    values["awards"] = tuple(_quote(q) for q in _list(values["awards"], "profile awards"))
    values["digest"] = tuple(_digest_item(d) for d in _list(values["digest"], "profile digest"))
    if values["digest_checked"] is not None:
        values["digest_checked"] = date.fromisoformat(values["digest_checked"])
    return LabProfile(**values)


def lab_crawl_to_json(crawl: LabCrawl) -> dict[str, Any]:
    """The JSON object for one lab crawl (date ISO, tuples as lists)."""
    out: dict[str, Any] = _plain(crawl)
    out["evidence_kind"] = crawl.evidence_kind  # derived: read by the site, ignored on load
    return out


def _web_url(value: str, what: str) -> str:
    """``value`` if it is an http(s) address: the site makes these into links."""
    if urlsplit(value).scheme not in ("http", "https"):
        raise ValueError(f"{what} is not an http(s) address")
    return value


def lab_crawl_from_json(raw: object) -> LabCrawl | None:
    """The lab crawl stored in ``raw`` (None for null). Raises KeyError/ValueError/TypeError
    when a required field is missing or has the wrong type or an unknown signal or status."""
    if raw is None:
        return None
    obj = _obj(raw, "lab crawl")
    signal, status = _text(obj["signal"], "signal"), _text(obj["status"], "status")
    if signal not in LAB_SIGNALS:
        raise ValueError(f"unknown lab signal {signal!r}")
    if status not in LAB_STATUSES:
        raise ValueError(f"unknown lab status {status!r}")
    check = _text(obj.get("lab_check", "unverified"), "lab check")
    if check not in LAB_CHECKS:
        raise ValueError(f"unknown lab check {check!r}")
    members = _opt_int(obj.get("members"), "lab crawl members")
    lab_url = _web_url(_text(obj["lab_url"], "lab crawl url"), "lab crawl url")
    source = _opt_text(obj.get("source_url"), "lab crawl source_url")
    if source is not None:
        _web_url(source, "lab crawl source_url")
    return LabCrawl(
        lab_url=lab_url,
        checked=date.fromisoformat(_text(obj["checked"], "lab crawl checked")),
        status=status,
        signal=signal,
        evidence=_opt_text(obj.get("evidence"), "lab crawl evidence"),
        source_url=source,
        undergrads=_opt_int(obj.get("undergrads", 0), "lab crawl undergrads") or 0,
        alumni_undergrads=_opt_int(obj.get("alumni_undergrads", 0), "lab crawl alumni") or 0,
        members=members,
        pages=_opt_int(obj.get("pages", 0), "lab crawl pages") or 0,
        read=_str_tuple(obj.get("read", []), "lab crawl read"),
        title=_opt_text(obj.get("title"), "lab crawl title"),
        about=_opt_text(obj.get("about"), "lab crawl about"),
        themes=_str_tuple(obj.get("themes", []), "lab crawl themes"),
        flags=_str_tuple(obj.get("flags", []), "lab crawl flags"),
        by=_text(obj.get("by", "code"), "lab crawl by"),
        lab_name=_opt_text(obj.get("lab_name"), "lab crawl lab_name"),
        lab_check=check,
    )


def extras_to_json(extras: Enrichment) -> dict[str, Any]:
    """The JSON object for one enrichment (dates ISO, tuples as lists)."""
    out: dict[str, Any] = _plain(extras)
    return out


def extras_from_json(raw: object) -> Enrichment | None:
    """The enrichment stored in ``raw`` (None for null). Missing keys take their defaults (so
    files written before a field existed load); a value of the wrong type raises
    KeyError/ValueError/TypeError."""
    if raw is None:
        return None
    obj = _obj(raw, "extras")
    base = Enrichment()
    grants_checked = obj.get("grants_checked", False)
    if not isinstance(grants_checked, bool):
        raise TypeError("extras grants_checked is not a boolean")
    prestige = obj.get("prestige")
    return Enrichment(
        title=_opt_text(obj.get("title"), "extras title"),
        h_index=_opt_int(obj.get("h_index"), "extras h_index"),
        citations=_opt_int(obj.get("citations"), "extras citations"),
        grants=tuple(_grant(g) for g in _list(obj.get("grants", []), "extras grants")),
        awards=tuple(_quote(q) for q in _list(obj.get("awards", []), "extras awards")),
        similar=_str_tuple(obj.get("similar", []), "extras similar"),
        collaborators=_str_tuple(obj.get("collaborators", []), "extras collaborators"),
        talks=_str_tuple(obj.get("talks", []), "extras talks"),
        funding_routes=_str_tuple(obj.get("funding_routes", []), "extras funding_routes"),
        digest=tuple(_digest_item(d) for d in _list(obj.get("digest", []), "extras digest")),
        prestige=base.prestige if prestige is None else _number(prestige, "extras prestige"),
        prestige_parts=tuple(
            _part(p) for p in _list(obj.get("prestige_parts", []), "extras prestige_parts")
        ),
        grants_checked=grants_checked,
        last_work_date=_opt_date(obj.get("last_work_date"), "extras last_work_date"),
        last_work_year=_opt_int(obj.get("last_work_year"), "extras last_work_year"),
        works_24mo=_opt_int(obj.get("works_24mo"), "extras works_24mo"),
        recent_works_dated=tuple(
            _dated_work(w)
            for w in _list(obj.get("recent_works_dated", []), "extras recent_works_dated")
        ),
        large_collab=_flag(obj.get("large_collab", False), "extras large_collab"),
        works_checked=_opt_date(obj.get("works_checked"), "extras works_checked"),
        grants_checked_on=_opt_date(obj.get("grants_checked_on"), "extras grants_checked_on"),
        citations_checked=_opt_date(obj.get("citations_checked"), "extras citations_checked"),
    )


def _opt_date(value: object, what: str) -> date | None:
    text = _opt_text(value, what)
    return None if text is None else date.fromisoformat(text)


_CONTACT_TEXT_FIELDS = (
    "email",
    "email_url",
    "lab_url",
    "lab_status",
    "page_url",
    "title",
    "lab_name",
    "lab_name_status",
    "undergrads",
    "undergrad_quote",
    "research_lab_url",
    "research_email",
)


def contacts_from_json(raw: object) -> Contacts | None:
    """The contacts stored in ``raw`` (None for null). Missing keys take their defaults; a
    value of the wrong type raises TypeError/ValueError."""
    if raw is None:
        return None
    obj = _obj(raw, "contacts")
    page_read, research = obj.get("page_read", False), obj.get("research_text", False)
    if not isinstance(page_read, bool) or not isinstance(research, bool):
        raise TypeError("contacts page_read/research_text is not a boolean")
    checked = _opt_text(obj.get("checked"), "contacts checked")
    texts = {k: _opt_text(obj.get(k), f"contacts {k}") for k in _CONTACT_TEXT_FIELDS}
    for k in ("email_url", "lab_url", "page_url", "research_lab_url"):  # web links only
        if texts[k] is not None and urlsplit(texts[k] or "").scheme not in ("http", "https"):
            texts[k] = None
    if texts["undergrads"] is not None and texts["undergrads"] not in LAB_SIGNALS:
        raise ValueError(f"unknown contacts undergrads {texts['undergrads']!r}")
    return Contacts(
        **texts,
        page_read=page_read,
        research_text=research,
        checked=None if checked is None else date.fromisoformat(checked),
    )


def _round(value: object) -> Round:
    if not isinstance(value, dict):
        raise TypeError("a round is not an object")
    at = _opt_text(value.get("at"), "at")
    if at is not None:
        datetime.fromisoformat(at)
    return Round(date.fromisoformat(value["day"]), str(value.get("word", "")), at)


def _opt_bool(value: object, what: str) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise TypeError(f"{what} is not a boolean")
    return value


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
        elif f.name == "extras":
            value = extras_from_json(value)
        elif f.name == "lab_crawl":
            value = lab_crawl_from_json(value)
        elif f.name in ("former_ids", "merged_ids"):
            value = _str_tuple(value, f.name)
        elif f.name == "link_status":
            value = _pairs(value, "link_status")
        elif f.name == "deadline_claims":
            value = tuple(_claim(c) for c in _list(value, "deadline_claims"))
        elif f.name == "rounds":
            value = tuple(_round(r) for r in _list(value, "rounds"))
        elif f.name in _OPT_TEXT_FIELDS:
            value = _opt_text(value, f.name)
        elif f.name == "contacts":
            value = contacts_from_json(value)
        elif f.name == "research_active":
            value = _opt_bool(value, f.name)
        elif f.name in ("research_evidence", "speakers"):
            value = _str_tuple(value, f.name)
        elif f.name == "application":
            value = _flag(value, f.name)
        elif f.name in ("reading", "assessment"):
            continue
        changes[f.name] = value
    return replace(base, **changes)


# ---- file handling ----------------------------------------------------------------------


def back_up_corrupt(path: Path, today: date, warnings: list[str]) -> Path:
    """Move an unusable file aside to ``<name>.corrupt-<date>`` (numeric suffix if taken),
    record a warning naming the backup, and return it."""
    stem = f"{path.name}.corrupt-{today.isoformat()}"
    backup = path.with_name(stem)
    n = 0
    while backup.exists():
        n += 1
        backup = path.with_name(f"{stem}.{n}")
    os.replace(path, backup)
    warnings.append(f"{path} was unreadable or corrupt; moved to {backup} and starting empty")
    return backup


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` via a temp file in the same directory, fsync, then ``os.replace`` (a
    reader never sees a half-written file; on failure the old file stays and no temp is left)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` as JSON atomically (see ``atomic_write_bytes``)."""
    atomic_write_bytes(path, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"))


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


def identity_keys(is_lab: bool, source_urls: Iterable[str], contact_url: str | None) -> set[str]:
    """Canonical key URLs: contact_url plus source_urls for labs, source_urls otherwise.
    Labs only meet labs (same spaces as ``normalize.merge_duplicates``)."""
    space = "lab" if is_lab else "item"
    urls = [*source_urls]
    if is_lab and contact_url:
        urls.append(contact_url)
    return {f"{space}:{canonical_url(u)}" for u in urls}


def _url_keys(item: Opportunity) -> set[str]:
    return identity_keys(item.type is OppType.LAB, item.source_urls, item.contact_url)


def is_dismissed(item: Opportunity, dismissed: AbstractSet[str]) -> bool:
    """Whether the user dismissed ``item`` under its id or one it had before. A merged id never
    counts: a dismissed copy must not hide the program."""
    return item.id in dismissed or any(f in dismissed for f in item.former_ids)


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


_RETITLE_MIN_WORDS = 3


def _hosts(item: Opportunity) -> set[str]:
    return {h for u in item.source_urls if (h := (urlsplit(u).hostname or "").lower())}


def _retitled_copy(prev: Opportunity, current: list[Opportunity]) -> int | None:
    """The index of the one current item that a stale AI item is an earlier copy of, if any.

    The AI words a title differently from run to run, which changes the id, so last run's copy
    would be carried as stale beside this run's. Conservative: only an AI-found non-lab item
    that is not dismissed, and only when exactly one current non-lab item shares a site and the
    exact date with it and one title's significant words (at least three) contain the other's.
    """
    if prev.origin != "ai" or prev.type is OppType.LAB or prev.status is Status.DISMISSED:
        return None
    words = set(title_words(prev.title))
    hosts = _hosts(prev)
    found: list[int] = []
    for ci, c in enumerate(current):
        if c.type is OppType.LAB or c.deadline != prev.deadline or not hosts & _hosts(c):
            continue
        other = set(title_words(c.title))
        if min(len(words), len(other)) >= _RETITLE_MIN_WORDS and (words <= other or other <= words):
            found.append(ci)
    return found[0] if len(found) == 1 else None


def _merged_ids(prev: Opportunity, cur: Opportunity) -> tuple[str, ...]:
    """``cur``'s merged ids, then the matched previous item's, never ``cur.id``, capped."""
    ids = dict.fromkeys((*cur.merged_ids, *prev.merged_ids))
    ids.pop(cur.id, None)
    return tuple(ids)[:MAX_FORMER_IDS]


def _absorb(kin: Opportunity, copy: Opportunity, today: date) -> Opportunity:
    """``kin`` with an earlier wording ``copy`` folded in (``_retitled_copy``): its ids become
    former ids, the earlier first_seen is kept (so ``kin`` is not new), and its deadline
    claims join ``kin``'s (``with_claims``: sources that disagree keep their claims; when they
    agree, program-page claims are kept)."""
    ids = dict.fromkeys((*kin.former_ids, copy.id, *copy.former_ids))
    ids.pop(kin.id, None)
    folded = replace(
        kin,
        former_ids=tuple(ids)[:MAX_FORMER_IDS],
        first_seen=min(kin.first_seen, copy.first_seen),
        new=False,
    )
    out = with_claims(folded, (*claims_of(kin), *claims_of(copy)), today)
    if out.deadline_claims:
        return out
    # The copies agree. A program page's claim (it filled a date the listing lacks) is kept,
    # as ``refresh_deadline`` keeps it, so a later re-read of the dateless listing cannot
    # wipe the date.
    pages = tuple(
        dict.fromkeys(
            c for c in (*kin.deadline_claims, *copy.deadline_claims) if c.source == PROGRAM_PAGES
        )
    )
    return replace(out, deadline_claims=pages) if pages else out


def _former_ids(prev: Opportunity, cur: Opportunity) -> tuple[str, ...]:
    """The ids ``cur`` was known by before: the matched previous item's id (when it differs)
    and its own former ids, newest first, never ``cur.id``, capped at ``MAX_FORMER_IDS``."""
    ids = dict.fromkeys((*cur.former_ids, prev.id, *prev.former_ids))
    ids.pop(cur.id, None)
    return tuple(ids)[:MAX_FORMER_IDS]


_MOVED = r"(?:re-?scheduled|postponed|new date|date changed|moved)"
_SAYS_MOVED = re.compile(rf"^\W*{_MOVED}\b\W*|[\s\-\u2013\u2014:(\[]+{_MOVED}\b\W*$", re.IGNORECASE)
JUST_OVER = timedelta(days=7)  # so long a title may say that an event of before was moved


def _name(item: Opportunity) -> str:
    """The title without what says that it was moved ("RESCHEDULED: ")."""
    return " ".join(_SAYS_MOVED.sub("", item.title).lower().split())


def _one_each(items: Iterable[Opportunity]) -> dict[str, Opportunity]:
    """The items by name, without those whose name another one has too."""
    found = list(items)
    count = Counter(_name(i) for i in found)
    return {_name(i): i for i in found if count[_name(i)] == 1}


def follow_moved(
    items: list[Opportunity],
    previous: Iterable[Opportunity],
    read: AbstractSet[str],
    today: date,
) -> list[Opportunity]:
    """``items`` with each event that was moved to another date recognised as the one it was. An
    event's id has its date in it, so a moved one comes back as a new item, while the old one stays
    beside it with the old date, or is gone; your star on it, and its reminder, stayed there.

    The same event: one of that name was ahead of ``today`` in ``previous`` (or was to take place in
    the last days, when the title says that it was moved), exactly one of that name was read now
    (``read``: the ids that this run's sources gave), on the same page, and the old date is not among
    them. A name with several dates repeats: each is left alone. The old id becomes a former id, so
    your marks follow; a dismissal stays."""
    events = [p for p in previous if p.type is OppType.EVENT and p.deadline]
    ahead = _one_each(p for p in events if p.deadline and p.deadline > today)
    recent = _one_each(p for p in events if p.deadline and p.deadline >= today - JUST_OVER)
    now = _one_each(i for i in items if i.type is OppType.EVENT and i.id in read and i.deadline)
    same: dict[str, Opportunity] = {}
    for name, new in now.items():
        old = ahead.get(name) or (recent.get(name) if _SAYS_MOVED.search(new.title) else None)
        if old and old.id not in read and _url_keys(old) & _url_keys(new):
            same[new.id] = old
    gone = {old.id for old in same.values()}
    return [
        replace(
            i,
            former_ids=_former_ids(same[i.id], i),
            first_seen=min(i.first_seen, same[i.id].first_seen),
            new=False,
            status=Status.DISMISSED if same[i.id].status is Status.DISMISSED else i.status,
        )
        if i.id in same
        else i
        for i in items
        if i.id not in gone
    ]


def keep_marked(
    items: list[Opportunity],
    previous: Iterable[Opportunity],
    marked: AbstractSet[str],
    today: date,
) -> list[Opportunity]:
    """``items`` with the events that the user marked and no source lists any more, until their date:
    one can be missing from a calendar once and come back with another date (``follow_moved``). The
    date is unconfirmed then."""
    here = {i for item in items for i in (item.id, *item.former_ids, *item.merged_ids)}
    return items + [
        replace(p, stale=True, new=False, deadline_kind=DeadlineKind.UNCONFIRMED)
        for p in previous
        if p.type is OppType.EVENT
        and p.status is Status.ACTIVE
        and p.id not in here
        and p.deadline is not None
        and p.deadline >= today
        and not marked.isdisjoint((p.id, *p.former_ids, *p.merged_ids))
    ]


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

    Matching is one-to-one. An id match claims a previous item first, then a former-id match
    (a merged copy's previous item). Then, for current
    items still unmatched, a canonical key URL held by exactly one previous and exactly one
    current item may match a not-yet-claimed previous item, unless the URL is in
    ``listing_urls`` or the dates differ (see ``_compatible``). A match carries first_seen
    and dismissal and clears ``new`` (recomputed as "no match", never copied). It also
    records the previous id (and the previous item's former ids) in ``former_ids`` when the
    id changed, so tracking keyed by an old id can follow the item (``_former_ids``). Dismissed (by
    id, by a former id or via the matched previous item) always wins. A previous item whose id
    is a current item's former id (a merged duplicate) is not carried on its own; one whose id
    is a current item's merged id is neither matched nor carried, and its dismissal never
    reaches that item (unless that item matched no previous item by id or former id and the URL
    match below is unambiguous and its only one: then only its first_seen is handed over, as for a re-keyed
    person: never its dismissal or its id as a former id) (``merged_ids`` are kept from the matched previous item). Current items are never stale.
    Unmatched previous items are handled by ``_vanished``; a stale one that is an earlier AI
    wording of a current item (``_retitled_copy``) becomes that item's former id instead. Order: current items as given,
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
    # A merged duplicate (a merged id) lives on in its item, but hands over nothing here: it
    # is never matched (its dismissal must not reach the item) and never carried on its own.
    merged = {m for c in current for m in c.merged_ids}
    merged_only = {i for i, p in enumerate(previous) if p.id in merged and i not in taken}
    taken |= merged_only
    # Then a former id: a copy merged into this item last run or this run hands over its
    # first_seen and dismissal (newest former id first).
    for ci, c in enumerate(current):
        if ci in claimed:
            continue
        for former in c.former_ids:
            pi = prev_by_id.get(former)
            if pi is not None and pi not in taken:
                claimed[ci] = pi
                taken.add(pi)
                break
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
                and (pi not in taken or (pi in merged_only and previous[pi].id in c.merged_ids))
                and _compatible(previous[pi], c)
            ):
                pairs.add((ci, pi))
    # a merged duplicate stands in only for a person with no URL pair of their own: never
    # let it make their real earlier record ambiguous
    own = {ci for ci, pi in pairs if pi not in merged_only}
    pairs = {(ci, pi) for ci, pi in pairs if pi not in merged_only or ci not in own}
    per_cur = Counter(ci for ci, _ in pairs)
    per_prev = Counter(pi for _, pi in pairs)
    for ci, pi in sorted(pairs):
        if per_cur[ci] == 1 and per_prev[pi] == 1:
            claimed[ci] = pi
            taken.add(pi)

    result: list[Opportunity] = []
    for ci, c in enumerate(current):
        m = previous[claimed[ci]] if ci in claimed else None
        # matched through a merged id: only first_seen is handed over, never a dismissal
        via_merged = m is not None and m.id in c.merged_ids
        gone = (
            is_dismissed(c, dismissed)
            or c.status is Status.DISMISSED
            or (
                m is not None
                and not via_merged
                and (m.id in dismissed or m.status is Status.DISMISSED)
            )
        )
        result.append(
            replace(
                c,
                new=m is None,
                stale=False,
                first_seen=c.first_seen if m is None else min(c.first_seen, m.first_seen),
                status=Status.DISMISSED if gone else c.status,
                former_ids=c.former_ids if m is None or via_merged else _former_ids(m, c),
                merged_ids=c.merged_ids if m is None else _merged_ids(m, c),
            )
        )

    # A previous item whose id a current item lists as a former id (a merged copy) lives on in
    # that item: it is never carried separately.
    absorbed = {f for c in current for f in c.former_ids}
    for i, p in enumerate(previous):
        if i not in taken and p.id not in absorbed:
            kept = _vanished(p, today, dismissed, unavailable)
            if kept is None:
                continue
            at = _retitled_copy(kept, current) if kept.stale and kept.id not in dismissed else None
            if at is None:
                result.append(kept)
            else:  # an earlier wording of a current item: it lives on as a former id
                result[at] = _absorb(result[at], kept, today)
    return result
