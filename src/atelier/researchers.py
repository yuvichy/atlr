"""Research activity and the researchers-only view (``[researchers]`` in the profile).

A person (LAB item) is **research-active** when any signal fires:

* at least ``min_recent_works`` OpenAlex works since ``since_year`` (looked up per person by
  ``lookup_works``, cached in ``data/contacts.json``), or that many recent works already
  listed on the item (they come from the OpenAlex window);
* a lab link from their own pages (``LAB_FROM_PAGE``, or the AI profile's lab URL); a link
  found only by web search is unverified and does not count (``lab_page_counts``);
* an active NSF/NIH grant (``grant_counts``);
* research wording on their profile page (``profile_text_counts``).

``research_active`` is False only when OpenAlex answered, the profile page was read, and no
signal fired; anything unknown stays None. With ``only_active`` on, ``researchers_only``
moves the False people out of the site into ``data/non_research_faculty.json``, except anyone
the user tracks (star, status, note, ...; ``faculty_check.tracked_ids``, matched on current,
former and merged ids). An unreadable tracking file moves nobody.
"""

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import httpx

from atelier.collectors.openalex import author_urls, recent_work_counts
from atelier.enrich.contacts import ContactCache, Entry, cache_key
from atelier.models import LAB_FROM_PAGE, Opportunity, OppType
from atelier.profile import Researchers
from atelier.state import STATE_VERSION, atomic_write_json

NON_RESEARCH_FILE = Path("data") / "non_research_faculty.json"


def since_year(today: date, config: Researchers) -> int:
    """The first calendar year that counts as recent (``recent_years`` including this one)."""
    return today.year - config.recent_years + 1


def _evidence(
    item: Opportunity, entry: Entry | None, config: Researchers, today: date
) -> list[str]:
    found: list[str] = []
    first = since_year(today, config)
    if entry is not None and entry.works is not None and entry.works >= config.min_recent_works:
        found.append(f"{entry.works} works since {first} (OpenAlex)")
    elif len(item.recent_works) >= config.min_recent_works:
        found.append(f"{len(item.recent_works)} recent works listed")
    contacts = entry.contacts if entry is not None else None
    if config.lab_page_counts:
        lab = (
            contacts.lab_url
            if contacts is not None and contacts.lab_status == LAB_FROM_PAGE
            else None
        ) or (item.profile.lab_url if item.profile is not None else None)
        if lab:
            found.append(f"lab page: {lab}")
    if config.grant_counts and item.extras is not None and item.extras.grants:
        grant = item.extras.grants[0]
        found.append(f"active {grant.source} grant: {grant.title}")
    if config.profile_text_counts and contacts is not None and contacts.research_text:
        found.append("profile describes research")
    return found


def research_signal(
    item: Opportunity, entry: Entry | None, config: Researchers, today: date
) -> tuple[bool | None, tuple[str, ...]]:
    """(research_active, research_evidence) for one person (see the module docstring)."""
    found = _evidence(item, entry, config, today)
    if found:
        return True, tuple(found)
    answered = entry is not None and entry.works is not None and entry.contacts.page_read
    return (False if answered else None), ()


def mark_research(
    items: Iterable[Opportunity], cache: ContactCache, config: Researchers, today: date
) -> list[Opportunity]:
    """Every person with ``research_active`` and ``research_evidence`` set; others as given."""
    out: list[Opportunity] = []
    for item in items:
        if item.type is not OppType.LAB:
            out.append(item)
            continue
        key = cache_key(item)
        active, evidence = research_signal(item, cache.get(key) if key else None, config, today)
        out.append(replace(item, research_active=active, research_evidence=evidence))
    return out


def _due(entry: Entry, today: date, config: Researchers) -> bool:
    checked = entry.works_checked
    return checked is None or today - checked > timedelta(days=config.max_age_days)


def lookup_works(
    client: httpx.Client,
    items: Iterable[Opportunity],
    cache: ContactCache,
    config: Researchers,
    today: date,
    *,
    warnings: list[str],
) -> ContactCache:
    """The cache with OpenAlex recent-work counts for people who have a cache entry, no other
    signal and no fresh count (at most ``budget`` people per run). A failed lookup leaves the
    count unknown (retried next run)."""
    wanted: dict[str, tuple[str, tuple[str, ...]]] = {}
    left = 0
    for item in items:
        key = cache_key(item) if item.type is OppType.LAB else None
        entry = cache.get(key) if key else None
        if key is None or entry is None or not _due(entry, today, config):
            continue
        if _evidence(item, replace(entry, works=None), config, today):
            continue
        if len(wanted) >= config.budget:
            left += 1
            continue
        wanted[key] = (item.contact_name or item.title, author_urls(item))
    if left:
        warnings.append(
            f"Research activity: per-run budget reached; {left} OpenAlex lookups left for later"
        )
    if not wanted:
        return dict(cache)
    counts = recent_work_counts(
        client, wanted, since_year=since_year(today, config), warnings=warnings
    )
    new = dict(cache)
    for key, works in counts.items():
        if works is not None:
            new[key] = replace(new[key], works=works, works_checked=today)
    return new


def _ids(item: Opportunity) -> set[str]:
    return {item.id, *item.former_ids, *item.merged_ids}


def researchers_only(
    items: list[Opportunity],
    tracked: set[str] | None,
    config: Researchers,
    warnings: list[str],
) -> tuple[list[Opportunity], list[Opportunity]]:
    """(kept, moved): with ``only_active``, people marked not research-active move out unless
    tracked. ``tracked`` None (the tracking file was unreadable) moves nobody."""
    if not config.only_active:
        return list(items), []
    if tracked is None:
        warnings.append(
            "Researchers only: could not read your tracking file, so nobody was moved to "
            "data/non_research_faculty.json this run"
        )
        return list(items), []
    kept: list[Opportunity] = []
    moved: list[Opportunity] = []
    for item in items:
        quiet = item.type is OppType.LAB and item.research_active is False
        (moved if quiet and not _ids(item) & tracked else kept).append(item)
    return kept, moved


def save_non_research(
    path: Path, moved: Iterable[Opportunity], today: date, config: Researchers
) -> None:
    """Write the moved people (id, name, page, departments, title, reason)."""
    reason = (
        f"fewer than {config.min_recent_works} OpenAlex works since "
        f"{since_year(today, config)}, no lab link, no active grant and no research described "
        "on the profile page"
    )
    people = [
        {
            "id": item.id,
            "name": item.contact_name or item.title,
            "url": item.contact_url,
            "departments": list(item.departments),
            "title": item.contacts.title if item.contacts is not None else None,
            "reason": reason,
        }
        for item in moved
    ]
    atomic_write_json(
        path, {"version": STATE_VERSION, "saved": today.isoformat(), "people": people}
    )
