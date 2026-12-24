"""Strict dedupe against the opportunity catalogue.

``normalize.merge_duplicates`` merges copies that share an id, a canonical URL or a long
enough title on one site. Copies of a catalogued program found elsewhere (the AISafety.com feed,
a UChicago listing, the AI step) often differ in all three: "Example Fellows: Summer 2027" on
www.fellows.example.org/program/summer-2027 vs the catalogue's "Example Fellows Summer 2027"
on fellows.example.org/apply. ``fold_into_catalogue`` folds such a copy into the catalogue entry when

* the two share a site (host without "www.", never a shared hosting site such as Greenhouse
  job boards or Google Docs; a sister domain such as cooperativeai.org and cooperativeai.com
  counts), or the entry's organisation is named in the copy's title or organisation; and
* their names match: at least two significant words in common, covering at least 75% of the
  shorter name (``name_tokens``: case, accents, punctuation and stop words ignored, acronyms in
  parentheses kept, years and seasons kept so cycles stay apart; organisation words are left
  out when the organisation was the link); and
* their deadlines are no more than 14 days apart (or one is undated).

A copy whose name equals the entry's once the organisation is left out ("Example Fellows
Program" under the organisation Example) matches on that one word too, and two names that are
the same including a year ("Example Summit: London 2027") on one site match with deadlines up to
``SAME_NAME_DAYS`` apart (a catalogued event's date is the event, a feed's the application
close).

A copy that matches several entries is folded only into the one with exactly its deadline,
else left alone. The copy's id becomes a former id of the entry, so tracking saved under it
follows; its sources and URLs are merged in, never a second item.

``fold_cycles`` removes copies of one program among the other items (the feeds list a program
once undated and again per cycle, and some cohorts of one application separately). On one site
(``_sites``: its own hosts, or on shared hosting only the same URL), with the same
``base_tokens`` (``name_tokens`` without bracketed words, months, a season before a year,
"cohort" or years): an undated item folds into the program's next cycle (the soonest deadline from today,
else the latest), and items with the same deadline fold into the first. Catalogue entries and
people are never folded here; tracks with different names ("Research Track", "Applied Track")
stay apart.

An undated item with no cycle under its exact base name also folds into the next of its wider
cycles (``_wider_cycle``): an item on the same URL whose name matches (``CAMPx`` and ``CAMPx5``,
"XYZ Policy Fellowship" and its spelled-out name), or a dated item on its own site whose
title has a year and whose base name contains all of its two or more base words ("Example Security
Bootcamp (ESB)" and "Example Security Bootcamp (ESB): London, February 2027").
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit

from atelier.catalogue import SOURCE_NAME
from atelier.models import Opportunity, OppType, named_apart_from_mail
from atelier.normalize import TITLE_DEADLINE_DAYS, claims_of, merge_duplicates

SHARED_HOSTS = frozenset(
    {
        "job-boards.greenhouse.io",
        "boards.greenhouse.io",
        "jobs.ashbyhq.com",
        "jobs.lever.co",
        "docs.google.com",
        "forms.gle",
        "substack.com",
        "linktr.ee",
    }
)
# Applicant-tracking systems: each organisation gets a subdomain (acme.rippling-ats.com,
# acme.wd5.myworkdayjobs.com) holding all its separate postings, so the host says nothing about
# two postings being one program; only the same page does.
ATS_HOSTS = (
    "applytojob.com",
    "ashbyhq.com",
    "bamboohr.com",
    "breezy.hr",
    "greenhouse.io",
    "icims.com",
    "jobvite.com",
    "lever.co",
    "myworkdayjobs.com",
    "paylocity.com",
    "pinpointhq.com",
    "recruitee.com",
    "rippling-ats.com",
    "rippling.com",
    "smartrecruiters.com",
    "teamtailor.com",
    "workable.com",
)
STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "at",
        "for",
        "in",
        "of",
        "on",
        "the",
        "to",
        "with",
        "program",
        "programme",
        "programs",
    ]
)
MIN_SHARED = 2
MIN_COVER = 0.75
MONTHS = frozenset(
    [
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ]
)
SAME_NAME_DAYS = 60
_YEAR = re.compile(r"(?:19|20)\d\d")


# Every catalogue entry is compared with every program found (millions of pairs): what a name or a link says
# is worked out once. The callers get a set of their own.
_KEPT = 50_000


@lru_cache(maxsize=_KEPT)
def _name_tokens(text: str) -> frozenset[str]:
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return frozenset(w for w in re.findall(r"[a-z0-9]+", plain) if w not in STOP_WORDS)


def name_tokens(text: str) -> set[str]:
    return set(_name_tokens(text))


_SEASON_YEAR = re.compile(
    r"\b(?:spring|summer|fall|autumn|winter)\s+(?=(?:19|20)\d\d\b)", re.IGNORECASE
)
CYCLE_WORDS = frozenset(["cohort"])


@lru_cache(maxsize=_KEPT)
def _base_tokens(text: str) -> frozenset[str]:
    plain = _SEASON_YEAR.sub(" ", re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text))
    return frozenset(
        w
        for w in _name_tokens(plain)
        if w not in MONTHS and w not in CYCLE_WORDS and not _YEAR.fullmatch(w)
    )


def base_tokens(text: str) -> set[str]:
    """``name_tokens`` without words in brackets, month names, a season right before a year,
    "cohort" or years: the program's name across its cycles and cohorts."""
    return set(_base_tokens(text))


@lru_cache(maxsize=_KEPT)
def _hosts_of(urls: tuple[str, ...]) -> frozenset[str]:
    hosts = {(urlsplit(u).hostname or "").lower().removeprefix("www.") for u in urls}
    return frozenset(h for h in hosts if h and h not in SHARED_HOSTS and not _shared_suffix(h))


def _hosts(item: Opportunity) -> set[str]:
    return set(_hosts_of(tuple(item.source_urls)))


@lru_cache(maxsize=_KEPT)
def _ats_hosts(urls: tuple[str, ...]) -> frozenset[str]:
    hosts = {(urlsplit(u).hostname or "").lower() for u in urls}
    return frozenset(h for h in hosts if any(h == s or h.endswith(f".{s}") for s in ATS_HOSTS))


def ats_hosts(item: Opportunity) -> frozenset[str]:
    """The applicant-tracking hosts (``ATS_HOSTS``) among the item's pages."""
    return _ats_hosts(tuple(item.source_urls))


# Query keys an applicant-tracking link adds to say where the click came from (Workday's
# ``shared_id`` marks a share link).
_ATS_REFERRAL = re.compile(
    r"^(?:utm_\w+|src|source|gh_src|gh_jid_src|lever-source|lever-origin|ref|ref_src|trk"
    r"|shared_id)$",
    re.IGNORECASE,
)
# Hosts that serve one applicant-tracking board under two names.
_ATS_HOST_ALIASES = {"boards.greenhouse.io": "job-boards.greenhouse.io"}
# Path ends that lead to a posting's own application form.
_ATS_FORM = re.compile(r"(?:/apply|/application|/applications)+$", re.IGNORECASE)


@lru_cache(maxsize=_KEPT)
def _ats_postings(urls: tuple[str, ...]) -> frozenset[str]:
    out: set[str] = set()
    for url in urls:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower().removeprefix("www.")
        if not any(host == s or host.endswith(f".{s}") for s in ATS_HOSTS):
            continue
        host = _ATS_HOST_ALIASES.get(host, host)
        path = _ATS_FORM.sub("", parts.path.rstrip("/"))
        last = path.rsplit("/", 1)[-1]
        query = sorted(
            (k, v)
            for k, v in parse_qsl(parts.query)
            if not _ATS_REFERRAL.match(k) and not (k.lower() == "gh_jid" and v == last)
        )
        out.add(host + path + (f"?{urlencode(query)}" if query else ""))
    return frozenset(out)


def ats_postings(item: Opportunity) -> frozenset[str]:
    """The item's applicant-tracking postings (``ATS_HOSTS``), each as host, path and the
    meaningful query: "acme.rippling-ats.com/job/123" for ".../job/123/apply?src=li", so URL
    variants of one posting match and postings with other ids do not. A Greenhouse ``gh_jid``
    that repeats the id the path ends with says nothing more and is dropped."""
    return _ats_postings(tuple(item.source_urls))


def _shared_suffix(host: str) -> bool:
    return any(host == s or host.endswith(f".{s}") for s in ("substack.com", *ATS_HOSTS))


def _stems(item: Opportunity) -> set[str]:
    """``_hosts`` without the top-level domain: "cooperativeai.org" and "cooperativeai.com" are
    one organisation's sites."""
    return {h.rsplit(".", 1)[0] for h in _hosts(item) if "." in h}


def _sites(item: Opportunity) -> set[str]:
    """``_hosts``, else (only shared hosting) the item's exact URLs: one Google Doc is one
    site, a whole docs.google.com is not."""
    return _hosts(item) or {u.split("#")[0] for u in item.source_urls}


def _names_match(a: set[str], b: set[str]) -> bool:
    shared = a & b
    return len(shared) >= MIN_SHARED and len(shared) / min(len(a), len(b)) >= MIN_COVER


_ACRONYM = re.compile(r"\(\s*([A-Z][A-Z0-9&.]{1,7})\s*\)")


def _acronyms(title: str) -> set[str]:
    """Acronym labels in brackets ("(SPAR)"), which name the program."""
    return {w for m in _ACRONYM.finditer(title) for w in name_tokens(m.group(1))}


def _both_differ(a: str, b: str) -> bool:
    """Whether each name has a word of its own outside brackets (acronym labels kept), years
    and seasons (``base_tokens``): "Commons Kite Grant" and "Commons Kite Builders
    Program (... grant)" are two programs on one site."""
    ta, tb = (base_tokens(t) | _acronyms(t) for t in (a, b))
    return bool(ta - tb and tb - ta)


def _dates_close(a: Opportunity, b: Opportunity, days: int = TITLE_DEADLINE_DAYS) -> bool:
    da = {c.deadline for c in claims_of(a)}
    db = {c.deadline for c in claims_of(b)}
    if not da or not db:
        return True
    return min(abs((x - y).days) for x in da for y in db) <= days


def _catalogued(item: Opportunity) -> bool:
    return SOURCE_NAME in item.sources


def same_program(entry: Opportunity, copy: Opportunity) -> bool:
    """Whether ``copy`` (not a person, not itself catalogued) is ``entry``'s program."""
    if copy.type is OppType.LAB or _catalogued(copy):
        return False
    a, b = name_tokens(entry.title), name_tokens(copy.title)
    if (
        a == b
        and any(_YEAR.fullmatch(w) for w in a)
        and _hosts(entry) & _hosts(copy)
        and _dates_close(entry, copy, SAME_NAME_DAYS)
    ):
        return True
    if not _dates_close(entry, copy):
        return False
    a, b = name_tokens(entry.title), name_tokens(copy.title)
    if (
        (_hosts(entry) & _hosts(copy) or _stems(entry) & _stems(copy))
        and _names_match(a, b)
        and not _both_differ(entry.title, copy.title)
    ):
        return True
    org = name_tokens(entry.organisation or "")
    named = name_tokens(f"{copy.title} {copy.organisation or ''}")
    if not org or not org <= named:
        return False
    rest_a, rest_b = a - org, b - org
    return _names_match(rest_a, rest_b) or (bool(rest_a) and rest_a == rest_b)


def _pick(entries: list[Opportunity], copy: Opportunity) -> Opportunity | None:
    if len(entries) == 1:
        return entries[0]
    exact = [e for e in entries if e.deadline is not None and e.deadline == copy.deadline]
    if len(exact) == 1:
        return exact[0]
    words = name_tokens(copy.title)
    if not any(_YEAR.fullmatch(w) for w in words):
        return None  # "AI Safety Course" may be the unlabelled intensive too
    named = [e for e in entries if name_tokens(e.title) == words]
    return named[0] if len(named) == 1 else None


def fold_into_catalogue(
    items: list[Opportunity], *, today: date, listing_urls: Iterable[str] = ()
) -> tuple[list[Opportunity], int]:
    """``items`` with every copy of a catalogued program folded into its entry, and how many
    copies were folded."""
    entries = [i for i in items if _catalogued(i)]
    if not entries:
        return items, 0
    out: list[Opportunity] = []
    folded = 0
    for item in items:
        target = None
        if not _catalogued(item):
            target = _pick([e for e in entries if same_program(e, item)], item)
        if target is None:
            out.append(item)
            continue
        folded += 1
        out.append(replace(item, id=target.id, former_ids=(item.id, *item.former_ids)))
    if not folded:
        return items, 0
    return merge_duplicates(out, listing_urls=listing_urls, today=today), folded


def _cycle_key(item: Opportunity) -> frozenset[str] | None:
    """What ``fold_cycles`` groups by, or None for items it leaves alone."""
    if item.type is OppType.LAB or _catalogued(item):
        return None
    words = base_tokens(item.title)
    return frozenset(words) if words else None


def _next_cycle(dated: dict[date, int], today: date) -> int:
    """The index of the next cycle among ``dated`` (deadline -> index): the soonest deadline
    from ``today``, else the latest."""
    coming = [day for day in dated if day >= today]
    return dated[min(coming)] if coming else dated[max(dated)]


def _absorb(target: Opportunity, copy: Opportunity) -> Opportunity:
    def union(a: tuple[str, ...], b: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*a, *b)))

    joined = replace(
        target,
        sources=union(target.sources, copy.sources),
        source_urls=union(target.source_urls, copy.source_urls),
        former_ids=union(target.former_ids, (copy.id, *copy.former_ids)),
    )
    return named_apart_from_mail(joined, (target, copy))


def _urls(item: Opportunity) -> set[str]:
    return {u.split("#")[0].rstrip("/") for u in item.source_urls}


def _wider_cycle(undated: Opportunity, dated: Opportunity) -> bool:
    """Whether ``dated`` is a cycle of the program ``undated`` lists, beyond an exact base name."""
    if _urls(undated) & _urls(dated):
        return _names_match(name_tokens(undated.title), name_tokens(dated.title))
    words = base_tokens(undated.title)
    return (
        len(words) >= MIN_SHARED
        and words < base_tokens(dated.title)
        and bool(_YEAR.search(dated.title))
        and bool(_hosts(undated) & _hosts(dated))
    )


def _first_by_date(items: list[Opportunity], indices: Iterable[int]) -> dict[date, int]:
    first: dict[date, int] = {}
    for n in indices:
        day = items[n].deadline
        assert day is not None
        first.setdefault(day, n)
    return first


def fold_cycles(items: list[Opportunity], *, today: date) -> tuple[list[Opportunity], int]:
    """``items`` with the undated listing of a program folded into its next cycle and cohorts
    of one application (same deadline) folded into the first, and how many were folded."""
    target_of: dict[int, int] = {}
    groups: dict[tuple[str, frozenset[str]], list[int]] = {}
    for n, item in enumerate(items):
        key = _cycle_key(item)
        if key is None:
            continue
        for site in sorted(_sites(item)):
            groups.setdefault((site, key), []).append(n)
    for members in groups.values():
        dated = [n for n in members if items[n].deadline is not None]
        first_by_date: dict[date, int] = {}
        for n in dated:
            day = items[n].deadline
            assert day is not None
            if day in first_by_date:
                target_of.setdefault(n, first_by_date[day])
            else:
                first_by_date[day] = n
        if first_by_date:
            nxt = _next_cycle(first_by_date, today)
            for n in members:
                if items[n].deadline is None:
                    target_of.setdefault(n, nxt)
    keyed = [n for n, item in enumerate(items) if _cycle_key(item) is not None]
    for n in keyed:
        if items[n].deadline is not None or n in target_of:
            continue
        wider = [
            m for m in keyed if items[m].deadline is not None and _wider_cycle(items[n], items[m])
        ]
        if wider:
            target_of[n] = _next_cycle(_first_by_date(items, wider), today)
    if not target_of:
        return items, 0
    out = list(items)
    for n, t in sorted(target_of.items()):
        while t in target_of:  # a target that itself folds passes its copies on
            t = target_of[t]
        out[t] = _absorb(out[t], out[n])
    return [i for n, i in enumerate(out) if n not in target_of], len(target_of)
