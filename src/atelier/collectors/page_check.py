"""The catalogue page check: has an official program page changed since we last read it?

Catalogue entries tracked as "stable" or "rss" (``opportunities.toml``) have a fixed official
page. A full run re-reads a few of them through the polite ``Fetcher`` (robots.txt, rate limit;
``[page_check]`` budget and interval) and keeps a digest of each page's visible text in
``data/page_checks.json``. A digest that differs from the last one marks the page changed on
that day; the item then carries ``page_changed`` until the entry's ``verified`` date is moved
past it (``catalogue.catalogue_items``), so the user knows to re-verify the date by hand.

No date is ever scraped from the page: the check only says "this page changed". Pages with
moving parts (news tickers, counters) will be flagged more often than needed; that is noise,
never a wrong date.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from atelier.catalogue import Catalogue, PageCheckConfig
from atelier.collectors.fetch import page_text
from atelier.models import SourceFailure
from atelier.state import atomic_write_json

LABEL = "Catalogue page check"
CHECKED_TRACKS = ("stable", "rss")
VERSION = 1


@dataclass(frozen=True)
class PageState:
    """``digest`` of the page's visible text when last read on ``checked``; ``changed`` is the
    last day a read differed from the one before (None: never seen to change)."""

    digest: str
    checked: date
    changed: date | None


def _digest(html: str) -> str:
    text = " ".join(page_text(html).split())
    return hashlib.sha256(text.encode()).hexdigest()


def check_pages(
    fetch: Callable[[str], str],
    catalogue: Catalogue,
    checks: Mapping[str, PageState],
    today: date,
    *,
    config: PageCheckConfig | None = None,
) -> dict[str, PageState]:
    """The checks after re-reading the due pages: never read first, then oldest, at most
    ``budget``. ``fetch`` raises ``SourceFailure`` for a page it cannot (or may not) read; that
    page keeps its old state. Checks of pages no longer in the catalogue are dropped."""
    config = config or catalogue.page_check
    if not config.enabled:
        return dict(checks)
    urls = list(dict.fromkeys(e.url for e in catalogue.entries if e.track in CHECKED_TRACKS))
    out = {u: checks[u] for u in urls if u in checks}
    due = [
        u
        for u in urls
        if u not in checks or (today - checks[u].checked).days >= config.interval_days
    ]
    due.sort(key=lambda u: (u in checks, checks[u].checked if u in checks else date.min))
    for url in due[: config.budget]:
        try:
            digest = _digest(fetch(url))
        except SourceFailure:
            continue
        old = checks.get(url)
        if old is None:
            out[url] = PageState(digest, today, None)
        else:
            out[url] = PageState(digest, today, today if digest != old.digest else old.changed)
    return out


def changed_pages(checks: Mapping[str, PageState]) -> dict[str, date]:
    """URL -> the day the page was last seen to change."""
    return {url: s.changed for url, s in checks.items() if s.changed is not None}


def _state(raw: object) -> PageState:
    if not isinstance(raw, dict) or not isinstance(raw.get("digest"), str):
        raise TypeError("a page check needs a digest")
    changed = raw.get("changed")
    return PageState(
        raw["digest"],
        date.fromisoformat(raw["checked"]),
        date.fromisoformat(changed) if changed is not None else None,
    )


def load_checks(path: Path, *, warnings: list[str]) -> dict[str, PageState]:
    """The saved checks; a missing file is none, an unreadable or corrupt one is none plus a
    warning (it is only a cache: the next run starts a new baseline)."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise ValueError("unsupported version")
        pages = raw["pages"]
        if not isinstance(pages, dict):
            raise TypeError("pages is not an object")
        return {str(url): _state(v) for url, v in pages.items()}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(f"Catalogue page checks ({path.name}) unreadable, starting over: {exc}")
        return {}


def save_checks(path: Path, checks: Mapping[str, PageState]) -> None:
    pages = {
        url: {
            "digest": s.digest,
            "checked": s.checked.isoformat(),
            "changed": s.changed.isoformat() if s.changed else None,
        }
        for url, s in sorted(checks.items())
    }
    atomic_write_json(path, {"version": VERSION, "pages": pages})
