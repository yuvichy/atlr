"""People with no profile summary still get rated, on what we can find.

For each active researcher whose profile has no summary, this step collects

* their OpenAlex author record: main topics and most cited recent works
  (``atelier.collectors.openalex.author_overview``), and
* the text of their home or lab page, fetched through the polite ``Fetcher`` (robots.txt, the
  address guard, spacing; never a raw request). A lab page keeps its opening text; a profile
  page on a roster site (``contact_url``) keeps the text from the person's name on, and is
  dropped when it never names them (a division's program page, not their profile: its first
  1500 characters used to be all navigation).

The result is cached in ``data/thin_enrichment.json`` and handed to
``atelier.me.evidence.evidence_person``. A person for whom both sources come back empty is
listed in ``empty`` and keeps a null fit (never a guess). New people are picked up on every
refresh; a cached entry is looked at again after ``RECHECK_EMPTY_DAYS`` (nothing found) or
``RECHECK_DAYS`` (something found), and at once when its profile-page text does not name the
person (cached before that check existed). ``waiting`` lists the people never looked up:
``atelier me evidence`` leaves them for after their lookup instead of rating them empty.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from atelier.collectors.fetch import Fetcher, page_text
from atelier.collectors.openalex import RateLimited, author_overview, author_urls
from atelier.me.files import VERSION, read_json, write_json
from atelier.me.text import redact, squash
from atelier.models import Opportunity, OppType, SourceFailure, given_name

RECHECK_DAYS = 120
RECHECK_EMPTY_DAYS = 14
SINCE_YEARS = 4
MAX_PAGES = 2
MAX_PAGE_TEXT = 1500
Cache = dict[str, dict[str, Any]]
_NAME_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_SUFFIXES = frozenset(["jr", "sr", "ii", "iii", "iv", "phd", "md"])


@dataclass
class ThinReport:
    looked_at: int = 0
    found: int = 0
    empty: list[str] = field(default_factory=list)  # names with nothing from either source
    stopped: bool = False  # OpenAlex rate limit: the rest wait for the next run


def thin_people(items: Iterable[Opportunity]) -> list[Opportunity]:
    """Active researchers whose profile has no summary."""
    return [
        i
        for i in items
        if i.type is OppType.LAB
        and (i.research_active is not False)
        and not ((i.profile.summary if i.profile else None) or "").strip()
    ]


def load_cache(path: Path) -> Cache:
    raw = read_json(path)
    entries = raw.get("entries") if raw else None
    if not isinstance(entries, dict):
        return {}
    return {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)}


def save_cache(path: Path, cache: Cache) -> None:
    write_json(path, {"version": VERSION, "entries": cache})


def _name(item: Opportunity) -> str:
    return item.contact_name or item.title


def _surname(name: str) -> str:
    """The family name: the last word before a comma ("Example, Azra"), else the last word,
    leaving out suffixes such as "Jr."; empty when it is a single letter."""
    head = name.split(",")[0] if "," in name else name
    words = [w for w in _NAME_WORD.findall(head) if w.casefold() not in _SUFFIXES]
    return words[-1] if words and len(words[-1]) > 1 else ""


def person_text(text: str, name: str) -> str:
    """``text`` from the first mention of the person's family name (at most ``MAX_PAGE_TEXT``
    characters), or "" when the page never names them."""
    surname = _surname(name)
    found = re.search(re.escape(surname), text, re.IGNORECASE) if surname else None
    return text[found.start() : found.start() + MAX_PAGE_TEXT] if found else ""


def _lab_pages(item: Opportunity) -> list[str]:
    urls = [
        item.profile.lab_url if item.profile else None,
        item.contacts.lab_url if item.contacts else None,
    ]
    return [u for u in urls if u and u.startswith("https://")]


def _kept_page(text: str, item: Opportunity) -> str:
    """Cached page text worth using: all of it when the person has a lab page (which need not
    name them) or when it names them, else "" (a program page). Kept whole, not re-cut, so a
    usable cached text does not change and nobody is rated again for it."""
    return text if _lab_pages(item) or person_text(text, _name(item)) else ""


def _due(entry: dict[str, Any] | None, today: date, item: Opportunity) -> bool:
    if entry is None:
        return True
    page = str(entry.get("page_text") or "")
    if page and not _kept_page(page, item):
        return True
    try:
        checked = date.fromisoformat(str(entry.get("checked")))
    except ValueError:
        return True
    found = bool(entry.get("topics") or entry.get("works") or entry.get("page_text"))
    return today - checked >= timedelta(days=RECHECK_DAYS if found else RECHECK_EMPTY_DAYS)


def _pages(item: Opportunity) -> list[str]:
    urls = [*_lab_pages(item), item.contact_url]
    return list(dict.fromkeys(u for u in urls if u and u.startswith("https://")))[:MAX_PAGES]


def _page_text(item: Opportunity, fetcher: Fetcher) -> str:
    labs = _lab_pages(item)
    for url in _pages(item):
        try:
            text = squash(redact(page_text(fetcher.text(item.title, url))))
        except (SourceFailure, httpx.HTTPError):
            continue
        text = text[:MAX_PAGE_TEXT] if url in labs else person_text(text, _name(item))
        if text:
            return text
    return ""


def enrich_thin(
    items: Iterable[Opportunity],
    cache: Cache,
    *,
    openalex: httpx.Client,
    fetcher: Fetcher,
    today: date,
    warnings: list[str],
    budget: int = 200,
    log: Callable[[str], None] = lambda _: None,
) -> tuple[Cache, ThinReport]:
    """``cache`` with the due people looked up (at most ``budget`` this run) and a report. A
    failed OpenAlex lookup is not cached as empty, so it is retried next run; after an HTTP
    429 no more are asked. Emptiness is judged on the whole cache, not just this run."""
    out = dict(cache)
    report = ThinReport()
    thin = thin_people(items)
    todo = [i for i in thin if _due(out.get(i.id), today, i)][:budget]
    failures: list[str] = []
    for item in todo:
        report.looked_at += 1
        topics: tuple[str, ...] = ()
        works: tuple[str, ...] = ()
        ok = True
        if not report.stopped:
            try:
                topics, works = author_overview(
                    openalex,
                    given_name(item) or "",  # nothing is asked about somebody only a mail names
                    author_urls(item),
                    since_year=today.year - SINCE_YEARS,
                )
            except RateLimited as exc:
                report.stopped, ok = True, False
                failures.append(str(exc))
            except SourceFailure as exc:
                ok = False
                failures.append(str(exc))
        else:
            ok = False
        text = _page_text(item, fetcher)
        if ok or text:
            out[item.id] = {
                "topics": list(topics),
                "works": list(works),
                "page_text": text,
                "checked": today.isoformat(),
            }
        log(f"thin: {item.title}")
    if failures:
        warnings.append(
            f"People with no summary: {len(failures)} OpenAlex lookups failed (first: "
            f"{failures[0]}){'; stopped after the rate limit' if report.stopped else ''}"
        )
    for item in thin:
        e = out.get(item.id)
        if e is not None and not (e["topics"] or e["works"] or e["page_text"]):
            report.empty.append(item.contact_name or item.title)
        elif e is not None:
            report.found += 1
    return out, report


def extra_for(cache: Cache, item: Opportunity) -> dict[str, Any] | None:
    """What ``evidence_person`` takes for ``item`` (None when nothing usable was found; page
    text that does not name the person is left out)."""
    e = cache.get(item.id)
    if not e:
        return None
    page = _kept_page(str(e.get("page_text") or ""), item)
    if not (e.get("topics") or e.get("works") or page):
        return None
    return {"topics": e.get("topics") or [], "works": e.get("works") or [], "page_text": page}


def waiting(items: Iterable[Opportunity], cache: Cache) -> list[Opportunity]:
    """People with no summary whose lookup has never been tried (no cache entry)."""
    return [i for i in thin_people(items) if i.id not in cache]
