"""Research activity and the researchers-only view (``[researchers]`` in the profile).

``research_active`` says whether a person is publishing now, with dates:

* True: a dated OpenAlex work in the last 24 months (``extras.last_work_date`` or
  ``extras.works_24mo``), at least ``min_recent_works`` OpenAlex works since ``since_year``
  (looked up per person by ``lookup_works``, cached in ``data/contacts.json``) or that many
  recent works listed on the item, or an active NSF/NIH grant (``grant_counts``);
* False ("quiet"): OpenAlex answered and shows no work since ``since_year`` (the
  ``recent_years`` window: the count lookup gave 0, or the yearly counts' last work is older),
  and no active grant (a count from a name search, for a person with no linked OpenAlex
  author, never says quiet over an undated research signal: it can hit a split same-name record); also,
  as before, when OpenAlex counted fewer than ``min_recent_works``
  works, the profile page was read and no other signal fired;
* otherwise True when a strong undated research signal fires, None (unknown, never hidden)
  when only a weak one does or nothing is known.

Undated research signals (``research_evidence`` lists them; they never make a quiet person
active, but they keep a quiet person on the site). Strong (they make an unknown person
active, as before the people audit): a lab link from their own pages (``LAB_FROM_PAGE``, or
the AI profile's lab URL; a link found only by web search is unverified and does not count;
``lab_page_counts``) and research wording on their profile page (``profile_text_counts``).
Weak (they only keep the person on the site: research words are in almost any AI summary): an
AI profile summary that describes a lab or research program (``profile_text_counts``; a stub
profile written from paper titles does not count) and a listing on a research roster
(``RESEARCH_ROSTERS``, e.g. the Computational Neuroscience faculty).

People without a profile URL are keyed by name (``cache_key``); when two people in a run share
that key, its OpenAlex count could be either person's, so it is neither looked up nor used.

With ``only_active`` on, ``researchers_only`` moves a person out of the site into
``data/non_research_faculty.json`` only when ``research_active`` is False, their profile page
was read and no undated research signal fired, except anyone the user tracks (star, status,
note, ...; ``faculty_check.tracked_ids``, matched on current, former and merged ids). An
unreadable tracking file moves nobody.
"""

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import httpx

from atelier.collectors.openalex import author_urls, recent_work_counts, window_start
from atelier.enrich.contacts import ContactCache, Entry, cache_key
from atelier.models import LAB_FROM_PAGE, Contacts, Enrichment, Opportunity, OppType, given_name
from atelier.profile import Researchers
from atelier.state import STATE_VERSION, atomic_write_json

NON_RESEARCH_FILE = Path("data") / "non_research_faculty.json"
QUIET_PREFIX = "no OpenAlex work since"
# Pages that list only research faculty: a person on one is never moved off the site.
RESEARCH_ROSTERS = (
    "cns.uchicago.edu/program/faculty",
    "neuroscience.uchicago.edu/grossman-center-core-faculty",
)
_RESEARCH_WORDS = re.compile(
    r"\b(?:lab|labs|laborator\w*|group|research\w*|stud(?:y|ies|ying)|investigat\w*|"
    r"model\w*|theor\w*|experiment\w*)\b",
    re.IGNORECASE,
)
# An AI summary that says the person mainly teaches is no research signal (measured
# 2026-12-21: teaching-track summaries mention "earlier research" or "models"). "No lab to
# join" is not a negation: theorists do research without a lab.
_NOT_RESEARCH = re.compile(
    r"\b(?:teaching[- ]focused|(?:mainly|primarily|mostly) teach\w*)", re.IGNORECASE
)


def since_year(today: date, config: Researchers) -> int:
    """The first calendar year that counts as recent (``recent_years`` including this one)."""
    return today.year - config.recent_years + 1


def _roster(item: Opportunity) -> str | None:
    for url in item.source_urls:
        bare = url.split("://", 1)[-1].split("?", 1)[0].rstrip("/").lower()
        if bare.removeprefix("www.") in RESEARCH_ROSTERS:
            return url
    return None


def _ai_profile_describes_research(item: Opportunity) -> bool:
    p = item.profile
    if p is None or p.stub:
        return False
    texts = [t for t in (p.summary, p.one_liner) if t]
    return not any(_NOT_RESEARCH.search(t) for t in texts) and any(
        _RESEARCH_WORDS.search(t) for t in texts
    )


def _strong(item: Opportunity, entry: Entry | None, config: Researchers) -> list[str]:
    """Strong undated research signals (see the module docstring)."""
    found: list[str] = []
    contacts = entry.contacts if entry is not None else None
    if config.lab_page_counts:
        lab = (
            contacts.lab_url
            if contacts is not None and contacts.lab_status == LAB_FROM_PAGE
            else None
        ) or (item.profile.lab_url if item.profile is not None else None)
        if lab:
            found.append(f"lab page: {lab}")
    if config.profile_text_counts and contacts is not None and contacts.research_text:
        found.append("profile describes research")
    return found


def _weak(item: Opportunity, config: Researchers) -> list[str]:
    """Weak undated research signals: they keep a person on the site only."""
    found: list[str] = []
    if config.profile_text_counts and _ai_profile_describes_research(item):
        found.append("AI profile describes research")
    roster = _roster(item)
    if roster is not None:
        found.append(f"on a research roster: {roster}")
    return found


def _recent(item: Opportunity, entry: Entry | None, config: Researchers, today: date) -> str | None:
    """Why the person counts as publishing now, or None."""
    extras = item.extras or Enrichment()
    if extras.last_work_date is not None and extras.last_work_date >= window_start(today):
        return f"last work {extras.last_work_date.strftime('%b %Y')} (OpenAlex)"
    if extras.works_24mo:
        return f"{extras.works_24mo} works in the last 24 months (OpenAlex)"
    if entry is not None and entry.works is not None and entry.works >= config.min_recent_works:
        return f"{entry.works} works since {since_year(today, config)} (OpenAlex)"
    if len(item.recent_works) >= config.min_recent_works:
        return f"{len(item.recent_works)} recent works listed"
    return None


def _grant(item: Opportunity, config: Researchers, today: date) -> str | None:
    if not config.grant_counts or item.extras is None:
        return None
    grant = next((g for g in item.extras.grants if g.end >= today), None)
    return None if grant is None else f"active {grant.source} grant: {grant.title}"


def _quiet(
    item: Opportunity, entry: Entry | None, config: Researchers, today: date, support: bool
) -> bool:
    """OpenAlex answered and shows no work since ``since_year`` (nothing on the item says
    otherwise). A count from a name search (no linked author) can hit a split same-name
    record, so it never says quiet over other research evidence."""
    first = since_year(today, config)
    extras = item.extras or Enrichment()
    by_name = support and not author_urls(item)
    counted = entry is not None and entry.works is not None and not by_name
    yearly = extras.works_24mo is not None
    if not (counted or yearly) or len(item.recent_works) >= config.min_recent_works:
        return False
    if counted and entry is not None and entry.works:
        return False
    last = max(extras.last_work_year or 0, (extras.last_work_date or date.min).year)
    return last < first


def research_signal(
    item: Opportunity, entry: Entry | None, config: Researchers, today: date
) -> tuple[bool | None, tuple[str, ...]]:
    """(research_active, research_evidence) for one person (see the module docstring)."""
    strong = _strong(item, entry, config)
    support = (*strong, *_weak(item, config))
    now = _recent(item, entry, config, today) or _grant(item, config, today)
    if now is not None:
        return True, (now, *support)
    if _quiet(item, entry, config, today, bool(support)):
        return False, (f"{QUIET_PREFIX} {since_year(today, config)}", *support)
    if support:
        return (True if strong else None), support
    answered = entry is not None and entry.works is not None and entry.contacts.page_read
    return (False if answered else None), ()


def mark_research(
    items: Iterable[Opportunity], cache: ContactCache, config: Researchers, today: date
) -> list[Opportunity]:
    """Every person with ``research_active`` and ``research_evidence`` set; others as given.
    A count cached under a name key shared by two people is not used (module docstring)."""
    items = list(items)
    shared = _shared_name_keys(items)
    out: list[Opportunity] = []
    for item in items:
        if item.type is not OppType.LAB:
            out.append(item)
            continue
        key = cache_key(item)
        entry = cache.get(key) if key else None
        if entry is not None and key in shared:
            entry = replace(entry, works=None, works_checked=None)
        active, evidence = research_signal(item, entry, config, today)
        out.append(replace(item, research_active=active, research_evidence=evidence))
    return out


def _shared_name_keys(items: Iterable[Opportunity]) -> set[str]:
    """``name:`` cache keys that two or more different people (item ids) share."""
    ids: dict[str, set[str]] = {}
    for item in items:
        key = cache_key(item) if item.type is OppType.LAB else None
        if key is not None and key.startswith("name:"):
            ids.setdefault(key, set()).add(item.id)
    return {k for k, v in ids.items() if len(v) > 1}


def _due(entry: Entry | None, today: date, config: Researchers) -> bool:
    checked = entry.works_checked if entry is not None else None
    return checked is None or today - checked > timedelta(days=config.max_age_days)


def _known(item: Opportunity, config: Researchers, today: date) -> bool:
    """Freshness already known without a count: the yearly counts answered, or the item has
    a fresh dated work or enough recent works listed."""
    if item.extras is not None and item.extras.works_24mo is not None:
        return True
    return _recent(item, None, config, today) is not None


def lookup_works(
    client: httpx.Client,
    items: Iterable[Opportunity],
    cache: ContactCache,
    config: Researchers,
    today: date,
    *,
    warnings: list[str],
) -> ContactCache:
    """The cache with OpenAlex recent-work counts for people whose freshness is unknown and
    whose count is missing or older than ``max_age_days``: people with no other research
    signal first, then everyone else, at most ``budget`` people per run; nobody whom only a mail names. A person with no
    cache entry gets one (empty contacts) to keep the count in. A failed lookup leaves the
    count unknown (retried next run). People sharing a name key are skipped (module
    docstring)."""
    items = list(items)
    shared = _shared_name_keys(items)
    if shared:
        warnings.append(
            f"Research activity: {len(shared)} name(s) without a profile page share a name "
            "with another person; their OpenAlex counts are not looked up"
        )
    first: dict[str, tuple[str, tuple[str, ...]]] = {}
    later: dict[str, tuple[str, tuple[str, ...]]] = {}
    for item in items:
        key = cache_key(item) if item.type is OppType.LAB else None
        name = given_name(item)
        if key is None or key in shared or key in first or key in later or name is None:
            continue
        entry = cache.get(key)
        if not _due(entry, today, config) or _known(item, config, today):
            continue
        support = _strong(item, entry, config) + _weak(item, config)
        quiet = not support and _grant(item, config, today) is None
        (first if quiet else later)[key] = (name, author_urls(item))
    wanted = {**first, **later}
    chosen = dict(list(wanted.items())[: max(config.budget, 0)])
    if len(wanted) > len(chosen):
        warnings.append(
            f"Research activity: per-run budget reached; {len(wanted) - len(chosen)} OpenAlex "
            "lookups left for later"
        )
    if not chosen:
        return dict(cache)
    counts = recent_work_counts(
        client, chosen, since_year=since_year(today, config), warnings=warnings
    )
    new = dict(cache)
    for key, works in counts.items():
        if works is not None:
            old = new.get(key) or Entry(Contacts())
            new[key] = replace(old, works=works, works_checked=today)
    return new


def _ids(item: Opportunity) -> set[str]:
    return {item.id, *item.former_ids, *item.merged_ids}


def _supported(evidence: Iterable[str]) -> bool:
    return any(not e.startswith(QUIET_PREFIX) for e in evidence)


def _moves(item: Opportunity) -> bool:
    """Quiet, profile page read and no undated research signal."""
    return (
        item.type is OppType.LAB
        and item.research_active is False
        and item.contacts is not None
        and item.contacts.page_read
        and not _supported(item.research_evidence)
    )


def researchers_only(
    items: list[Opportunity],
    tracked: set[str] | None,
    config: Researchers,
    warnings: list[str],
) -> tuple[list[Opportunity], list[Opportunity]]:
    """(kept, moved): with ``only_active``, people who are not research-active (``_moves``)
    move out unless tracked. ``tracked`` None (the tracking file was unreadable) moves
    nobody."""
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
        (moved if _moves(item) and not _ids(item) & tracked else kept).append(item)
    return kept, moved


def _reason(item: Opportunity, today: date, config: Researchers) -> str:
    first = since_year(today, config)
    works = (
        f"no OpenAlex work since {first}"
        if any(e.startswith(QUIET_PREFIX) for e in item.research_evidence)
        else f"fewer than {config.min_recent_works} OpenAlex works since {first}"
    )
    return (
        f"{works}, no lab link, no active grant and no research described on the profile page "
        "or in the AI profile"
    )


def save_non_research(
    path: Path, moved: Iterable[Opportunity], today: date, config: Researchers
) -> None:
    """Write the moved people (id, name, page, departments, title, reason)."""
    people = [
        {
            "id": item.id,
            "name": item.contact_name or item.title,
            "url": item.contact_url,
            "departments": list(item.departments),
            "title": item.contacts.title if item.contacts is not None else None,
            "reason": _reason(item, today, config),
        }
        for item in moved
    ]
    atomic_write_json(
        path, {"version": STATE_VERSION, "saved": today.isoformat(), "people": people}
    )
