"""Acceptance check: every opportunity the user already knows about must be in the state.

``known.toml`` holds ``[[known]]`` tables (see the file for the schema). An entry is found when
some item, of the entry's ``kind`` if one is given, matches it in any of these ways:

* ``url``: its canonical form equals the canonical form of one of the item's ``source_urls``
  or its ``contact_url``;
* ``title``: the normalized entry title is contained in the item's normalized title
  (``normalize_title``: accents stripped, casefolded, punctuation as spaces);
* ``professor``: for LAB items, the ``normalized_name`` of the entry equals that of the item's
  title or contact name (exact; no fuzzy matching).

Items count whatever their status (active, past or dismissed): the check is about coverage.
"""

import re
import tomllib
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from atelier.collectors.faculty import normalized_name
from atelier.models import Opportunity, OppType, canonical_url

_KEYS = frozenset({"title", "url", "professor", "kind", "note"})


@dataclass(frozen=True)
class KnownEntry:
    title: str | None = None
    url: str | None = None
    professor: str | None = None
    kind: OppType | None = None

    @property
    def label(self) -> str:
        return self.title or self.professor or self.url or ""


@dataclass(frozen=True)
class CheckResult:
    entry: KnownEntry
    matched: str | None

    @property
    def found(self) -> bool:
        return self.matched is not None


def normalize_title(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", plain).split())


def _opt_str(entry: dict[str, object], key: str, label: str) -> str | None:
    value = entry.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: {key} must be a non-empty string")
    return value.strip()


def _entry(raw: object, index: int) -> KnownEntry:
    label = f"known #{index}"
    if not isinstance(raw, dict):
        raise ValueError(f"{label}: must be a table")  # noqa: TRY004
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise ValueError(f"{label}: unknown key {unknown[0]!r}")
    title = _opt_str(raw, "title", label)
    url = _opt_str(raw, "url", label)
    professor = _opt_str(raw, "professor", label)
    _opt_str(raw, "note", label)
    kind_text = _opt_str(raw, "kind", label)
    kind = None
    if kind_text is not None:
        try:
            kind = OppType(kind_text)
        except ValueError:
            raise ValueError(f"{label}: unknown kind {kind_text!r}") from None
    if url is not None and (
        urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).netloc
    ):
        raise ValueError(f"{label}: url must be an http(s) URL")
    if title is None and url is None and professor is None:
        raise ValueError(f"{label}: needs a title, url or professor")
    return KnownEntry(title=title, url=url, professor=professor, kind=kind)


def load_known(path: Path) -> list[KnownEntry]:
    """Read and validate ``known.toml``; raise ValueError naming the bad entry."""
    if not path.is_file():
        raise FileNotFoundError(f"known list not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    entries = data.get("known", [])
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected an array of [[known]] tables")  # noqa: TRY004
    return [_entry(raw, i) for i, raw in enumerate(entries, start=1)]


def _matches(entry: KnownEntry, item: Opportunity) -> bool:
    if entry.kind is not None and item.type is not entry.kind:
        return False
    if entry.url is not None:
        urls = [*item.source_urls, *([item.contact_url] if item.contact_url else [])]
        if canonical_url(entry.url) in {canonical_url(u) for u in urls}:
            return True
    if entry.title is not None:
        needle = normalize_title(entry.title)
        if needle and needle in normalize_title(item.title):
            return True
    if entry.professor is not None and item.type is OppType.LAB:
        key = normalized_name(entry.professor)
        names = {normalized_name(item.title), normalized_name(item.contact_name or "")}
        if key and key in names:
            return True
    return False


def check_items(entries: list[KnownEntry], items: list[Opportunity]) -> list[CheckResult]:
    """One result per entry (in order): the title of the first matching item, or None."""
    return [
        CheckResult(entry, next((i.title for i in items if _matches(entry, i)), None))
        for entry in entries
    ]
