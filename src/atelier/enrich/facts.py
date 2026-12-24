"""Dated recent work and citations for every person, the ones that matter most first.

Until 2026-12-22 a work had a date only when the topic sweep happened to find it, and everything
found was thrown away at the next full run. That sweep and one search per person also used up
OpenAlex's free day ($1), so the runs after it found nothing at all: no person had a dated work.
Now (DESIGN 59):

* people are looked up by who they are, not by topic: starred and other marked people first, then
  those rated 5 and 4, then lab leaders, then everybody by score;
* this happens before the sweep, and names are searched for twenty at a time;
* what was found stays on the person through every full run (``keep_facts``), with the day it was
  looked up. A person is asked for again after ``RECHECK_DAYS``.

**Whose works.** Authors are found by name among the people OpenAlex last saw at the university
or a partner, and taken only when their topics share words with what atlr already knows of the
person (departments, fields, profile, an author linked before): a namesake in another department
is not taken. A linked author is always used, but never alone: it is often the small half of a
split record (three papers of someone with 280). Of one name's records, those that share a main
topic with the best one are the same person. Only works that name the person here are kept
(``openalex.person_works``).

**Nobody is called idle by mistake.** An empty list is believed only when no paper of the window
names anybody here with that surname and first initial. Whoever cannot be told stays unknown and
is counted; an empty list with a day means "looked, and there is nothing".
"""

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, NamedTuple

import httpx

from atelier.collectors.faculty import normalized_name
from atelier.collectors.openalex import (
    PersonWorks,
    RateLimited,
    apply_author_stats,
    author_stats,
    author_urls,
    authors_named,
    person_works,
    published_here_as,
    window_start,
)
from atelier.models import (
    Enrichment,
    Opportunity,
    OppType,
    SourceFailure,
    given_name,
    merge_extras,
)

RECHECK_DAYS = 30
CHUNK = 80  # people per round: two name searches, their numbers, then one works list each
MAX_FAILURES = 3  # in a row: OpenAlex is down, stop asking
TOP_FITS = (5, 4)
MAIN_TOPICS_OF_BEST = 5
NEAR = 0.5
SMALL_SHARE = 0.1  # a record this much smaller than the main one changes no number
_WORD = re.compile(r"[^\W\d_]{5,}")
_STEM = 7  # "neuroscience" and "neuroscientific", "economics" and "economy"
# Words of any department or topic: sharing one says nothing about who somebody is.
_ANYBODY = frozenset(
    w[:_STEM]
    for w in _WORD.findall(
        """about across advanced analysis applications applied approaches based center chicago
        college committee current department development different directory division early
        effects faculty focus general groups institute interdisciplinary joint management methods
        model modeling models other outcomes people practice processes professor program research
        school science sciences scientific social studies study system systems techniques
        technology their theory these through topics treatment university using various where
        which works"""
    )
)


# ---- who comes first ----------------------------------------------------------------------


def _own_ids(item: Opportunity) -> tuple[str, ...]:
    return (item.id, *item.former_ids, *item.merged_ids)


def lookup_order(
    items: Iterable[Opportunity],
    *,
    marked: Collection[str],
    fits: Mapping[str, int | None],
    leaders: Collection[str],
) -> list[Opportunity]:
    """People in the order they are looked up: marked (a star, a status, a note), fit 5, fit 4,
    lab leaders, everybody else by score. A mark or rating under a former or merged id counts."""

    def rank(item: Opportunity) -> tuple[int, float, str]:
        ids = _own_ids(item)
        fit = max((f for i in ids if (f := fits.get(i)) is not None), default=0)
        if any(i in marked for i in ids):
            at = 0
        elif fit in TOP_FITS:
            at = 1 + TOP_FITS.index(fit)
        else:
            at = 3 if item.id in leaders else 4
        return at, -item.score, item.id

    return sorted((i for i in items if i.type is OppType.LAB), key=rank)


def works_due(item: Opportunity, today: date) -> bool:
    checked = item.extras.works_checked if item.extras is not None else None
    return checked is None or today - checked >= timedelta(days=RECHECK_DAYS)


# ---- which OpenAlex author ----------------------------------------------------------------


def _stems(texts: Iterable[str]) -> set[str]:
    return {w[:_STEM] for t in texts for w in _WORD.findall(t.casefold())} - _ANYBODY


def _known_words(item: Opportunity) -> set[str]:
    """What atlr knows of the person's subject, from their pages, never from a name search."""
    p = item.profile
    about = (p.summary, p.one_liner, p.own_words, *p.tags) if p is not None else ()
    found = item.contacts.title if item.contacts is not None else None
    texts = (*item.departments, *item.fields, *item.recent_works, *about, found)
    return _stems(t for t in texts if t)


def _topics(record: Mapping[str, Any]) -> tuple[list[str], set[str]]:
    """The record's topics by name, most works first, and the words of their names, subfields
    and fields."""
    rows = record.get("topics")
    names: list[str] = []
    texts: list[str] = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or not isinstance(name := row.get("display_name"), str):
            continue
        names.append(name)
        texts.append(name)
        for level in ("subfield", "field"):
            inner = row.get(level)
            if isinstance(inner, dict) and isinstance(inner.get("display_name"), str):
                texts.append(inner["display_name"])
    return names, _stems(texts)


class Authors(NamedTuple):
    """One person's author URLs; ``sure`` False: two large records of the name are both likely
    and share no main topic, so their citations are not added up."""

    urls: tuple[str, ...]
    sure: bool = True


def _works(record: Mapping[str, Any]) -> int:
    n = record.get("works_count")
    return n if isinstance(n, int) else 0


def pick_authors(
    item: Opportunity,
    records: Sequence[Mapping[str, Any]],
    rivals: Iterable[Opportunity] = (),
) -> Authors:
    """The authors who are this person: the ones linked before, and of ``records`` (all of
    the person's name, all here) those whose topics share the most words with what is known of
    them, nearly as many (``NEAR``), or a main topic with the best. Only the linked ones when no
    topic fits, or when the best fits one of ``rivals`` (other people of the directory with this
    name) as well."""
    linked = author_urls(item)
    known = _known_words(item)
    for record in records:
        if record["id"] in linked:
            known |= _topics(record)[1]
    scored = [(len(known & words), names, r) for r in records for names, words in (_topics(r),)]
    fits, topics, best = max(scored, key=lambda s: s[0], default=(0, [], {}))
    theirs = _topics(best)[1]
    if fits <= max((len(_known_words(r) & theirs) for r in rivals), default=0):
        return Authors(linked)
    main = set(topics[:MAIN_TOPICS_OF_BEST])
    chosen = [
        (_works(r), set(names[:MAIN_TOPICS_OF_BEST]), r["id"])
        for n, names, r in scored
        if r is best or n >= max(2, NEAR * fits) or main & set(names[:3])
    ]
    most, core, _ = max(chosen, key=lambda c: c[0])
    sure = all(core & names or n <= SMALL_SHARE * most for n, names, _ in chosen)
    return Authors(tuple(dict.fromkeys((*linked, *(url for _, _, url in chosen)))), sure)


# ---- looking people up --------------------------------------------------------------------


@dataclass
class FactsReport:
    """What one round of lookups did, for one line on the Status page."""

    asked: int = 0
    dated: int = 0  # people with at least one dated work now
    quiet: int = 0  # looked up, nothing in the window
    unknown: int = 0  # no OpenAlex author that is surely theirs, or only works from elsewhere
    left: int = 0  # due, not asked: the budget, or OpenAlex stopped
    stopped: str | None = None

    def line(self) -> str:
        said = (
            f"Recent work: {self.asked} people looked up, {self.dated} with a dated work, "
            f"{self.quiet} with none in 24 months, {self.unknown} not told apart; "
            f"{self.left} wait for the next refresh"
        )
        return f"{said} (stopped: {self.stopped})" if self.stopped else said


def _with_works(item: Opportunity, found: PersonWorks, today: date) -> Opportunity:
    old = item.extras or Enrichment()
    return replace(
        item,
        extras=replace(
            old,
            recent_works_dated=found.dated,
            last_work_date=found.dated[0].date if found.dated else old.last_work_date,
            works_24mo=found.total,
            works_checked=today,
        ),
    )


def _with_numbers(
    client: httpx.Client,
    items: list[Opportunity],
    authors: Mapping[str, Authors],
    today: date,
    warnings: list[str],
) -> list[Opportunity]:
    """Citations, h-index and the last year with any work, from each person's authors when they
    are sure. An author found by name is used, never written among the person's own links."""
    urls = {i.id: authors[i.id].urls if authors[i.id].sure else () for i in items}
    every = [u for found in urls.values() for u in found]
    stats = author_stats(client, every, warnings=warnings, today=today)
    asked = [replace(i, source_urls=urls[i.id]) for i in items]
    counted = apply_author_stats(asked, stats, today=today)
    return [replace(i, extras=c.extras) for i, c in zip(items, counted, strict=True)]


def look_up_works(
    client: httpx.Client,
    items: Sequence[Opportunity],
    today: date,
    *,
    order: Sequence[Opportunity],
    budget: int | None = None,
    save: Callable[[list[Opportunity]], None] = lambda _items: None,
    warnings: list[str],
) -> tuple[list[Opportunity], FactsReport]:
    """``items`` with dated works, citations and the day they were read, for at most ``budget``
    people who are due, in ``order``. ``save`` gets everything after each round, so a long run that
    stops keeps what it found. After an HTTP 429 nothing more is asked."""
    now = {i.id: i for i in items}
    report = FactsReport()
    # somebody only a mail names is not searched for: the name may be the mail's words
    due = [i for i in order if works_due(i, today) and given_name(i)]
    chosen = due if budget is None else due[: max(budget, 0)]
    same_name: dict[str, list[Opportunity]] = {}
    for item in order:
        same_name.setdefault(_name(item), []).append(item)
    failures = 0
    for at in range(0, len(chosen), CHUNK):
        people = [now[i.id] for i in chosen[at : at + CHUNK]]
        try:
            authors = _authors(client, people, same_name)
            people = _with_numbers(client, people, authors, today, warnings)
        except SourceFailure as exc:
            report.stopped = str(exc)
            break
        for person in people:
            mine = authors[person.id]
            if not mine.urls:
                report.asked += 1
                report.unknown += 1
                continue
            try:
                found = person_works(client, mine.urls, today)
                told = found.total > 0 or not (
                    not mine.sure
                    or found.elsewhere
                    or published_here_as(client, given_name(person) or "", today)
                )
            except SourceFailure as exc:
                failures += 1
                if isinstance(exc, RateLimited) or failures >= MAX_FAILURES:
                    report.stopped = str(exc)
                    break
                continue
            failures = 0
            report.asked += 1
            if not told:
                report.unknown += 1  # a namesake's record, half of a split one, or a new post
                continue
            now[person.id] = _with_works(person, found, today)
            report.dated += bool(found.dated)
            report.quiet += not found.total
        save([now[i.id] for i in items])
        if report.stopped:
            break
    report.left = len(due) - report.asked
    if report.stopped:
        warnings.append(report.line())
    return [now[i.id] for i in items], report


def _name(item: Opportunity) -> str:
    return normalized_name(item.contact_name or item.title)


def _authors(
    client: httpx.Client,
    people: Sequence[Opportunity],
    same_name: Mapping[str, Sequence[Opportunity]],
) -> dict[str, Authors]:
    """Each person's OpenAlex authors (``pick_authors``). Of people with one name, those on no
    UChicago page (usually a second record of the one who is) never stand in the way of those who
    are."""
    records = authors_named(client, sorted({given_name(i) or "" for i in people}))
    out: dict[str, Authors] = {}
    for person in people:
        rivals = [
            r
            for r in same_name[_name(person)]
            if r.id != person.id and (r.in_directory or not person.in_directory)
        ]
        found = records[given_name(person) or ""]
        out[person.id] = pick_authors(person, found, rivals)
    return out


# ---- keeping what was found ----------------------------------------------------------------


def keep_facts(
    items: Iterable[Opportunity], previous: Iterable[Opportunity], today: date
) -> list[Opportunity]:
    """A full run builds every person anew: each gets back the dated works, grants and numbers
    the last run knew (matched by id, also a former or merged one), without grants that ended."""
    held: dict[str, Enrichment] = {}
    for old in previous:
        if old.type is OppType.LAB and old.extras is not None:
            for key in _own_ids(old):
                held.setdefault(key, old.extras)
    out: list[Opportunity] = []
    for item in items:
        old_extras = next((held[k] for k in _own_ids(item) if k in held), None)
        if item.type is OppType.LAB and old_extras is not None:
            now = item.extras or Enrichment()
            merged = merge_extras(now, old_extras) or now
            item = replace(
                item,
                extras=replace(
                    merged,
                    grants=tuple(g for g in merged.grants if g.end >= today),
                    h_index=old_extras.h_index if now.h_index is None else now.h_index,
                    citations=old_extras.citations if now.citations is None else now.citations,
                ),
            )
        out.append(item)
    return out


# ---- what the page and the export read (research_contract) --------------------------------

MAX_RECENT = 5
_DAYS = {
    "recent": "works_checked",
    "grants": "grants_checked_on",
    "citations": "citations_checked",
}
_FOUND = {"recent": "recent_works_dated", "grants": "grants", "citations": "citations"}


def _newest(rows: Iterable[Mapping[str, Any]], since: str) -> list[dict[str, Any]]:
    kept: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row["date"] >= since:
            kept.setdefault((row["what"], row["date"]), dict(row))
    return sorted(kept.values(), key=lambda r: r["date"], reverse=True)[:MAX_RECENT]


def _person_days(item: Mapping[str, Any]) -> dict[str, str]:
    extras = item.get("extras") or {}
    days = {fact: extras[key] for fact, key in _DAYS.items() if extras.get(key)}
    profile = item.get("profile") or {}
    if profile.get("checked") and not profile.get("stub"):
        days["awards"] = profile["checked"]
    return days


def _has(item: Mapping[str, Any], fact: str) -> bool:
    source, key = ("profile", "awards") if fact == "awards" else ("extras", _FOUND[fact])
    return bool((item.get(source) or {}).get(key))


def _lab_days(leaders: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """A lab's fact is known when a leader has it, or when every leader was looked up and none
    does; its day is the oldest of the days it rests on."""
    days: dict[str, str] = {}
    each = [_person_days(p) for p in leaders]
    for fact in (*_DAYS, "awards"):
        having = [
            d[fact] for p, d in zip(leaders, each, strict=True) if fact in d and _has(p, fact)
        ]
        every = [d[fact] for d in each if fact in d]
        if having or (every and len(every) == len(leaders)):
            days[fact] = min(having or every)
    return days


def fill_facts(payload: dict[str, Any], today: date) -> None:
    """``recent`` and ``checked_facts`` of every person and lab of ``payload``, from what was
    looked up. What the directory already says stays; the newest dated items of both come first,
    none older than 24 months and none without a page. Call it when ``labs`` is in."""
    since = window_start(today).isoformat()
    people = {i["id"]: i for i in payload["items"] if i["type"] == "lab"}
    for item in people.values():
        works = (item.get("extras") or {}).get("recent_works_dated") or ()
        found = [
            {"date": w["date"], "what": w["title"], "url": w["url"]} for w in works if w.get("url")
        ]
        item["recent"] = _newest([*item.get("recent", ()), *found], since)
        item["checked_facts"] = {**item.get("checked_facts", {}), **_person_days(item)}
    for lab in payload.get("labs", ()):
        leaders = [people[i] for i in lab["leaders"] if i in people]
        theirs = [r for p in leaders for r in p["recent"]]
        lab["recent"] = _newest([*lab["recent"], *theirs], since)
        lab["checked_facts"] = {**lab["checked_facts"], **_lab_days(leaders)}
