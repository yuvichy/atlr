"""Strict dedupe against the opportunity catalogue.

``normalize.merge_duplicates`` merges copies that share an id, a canonical URL or a long
enough title on one site. Copies of a catalogued program found elsewhere (the AISafety.com feed,
a UChicago listing, the AI step) often differ in all three: "QUILL: Summer 2027" on
www.quillprogram.example.org/program/summer-2027 vs the catalogue's "QUILL Summer 2027" on
quillprogram.example.org/apply. ``fold_into_catalogue`` folds such a copy into the catalogue entry when

* the two share a site (host without "www.", never a shared hosting site such as Greenhouse
  job boards or Google Docs), or the entry's organisation is named in the copy's title or
  organisation; and
* their names match: at least two significant words in common, covering at least 75% of the
  shorter name (``name_tokens``: case, accents, punctuation and stop words ignored, acronyms in
  parentheses kept, years and seasons kept so cycles stay apart; organisation words are left
  out when the organisation was the link); and
* their deadlines are no more than 14 days apart (or one is undated).

A copy that matches several entries is folded only into the one with exactly its deadline,
else left alone. The copy's id becomes a former id of the entry, so tracking saved under it
follows; its sources and URLs are merged in, never a second item.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from urllib.parse import urlsplit

from atelier.catalogue import SOURCE_NAME
from atelier.models import Opportunity, OppType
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


def name_tokens(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return {w for w in re.findall(r"[a-z0-9]+", plain) if w not in STOP_WORDS}


def _hosts(item: Opportunity) -> set[str]:
    hosts = {(urlsplit(u).hostname or "").lower().removeprefix("www.") for u in item.source_urls}
    return {h for h in hosts if h and h not in SHARED_HOSTS and not h.endswith(".substack.com")}


def _names_match(a: set[str], b: set[str]) -> bool:
    shared = a & b
    return len(shared) >= MIN_SHARED and len(shared) / min(len(a), len(b)) >= MIN_COVER


def _dates_close(a: Opportunity, b: Opportunity) -> bool:
    da = {c.deadline for c in claims_of(a)}
    db = {c.deadline for c in claims_of(b)}
    if not da or not db:
        return True
    return min(abs((x - y).days) for x in da for y in db) <= TITLE_DEADLINE_DAYS


def _catalogued(item: Opportunity) -> bool:
    return SOURCE_NAME in item.sources


def same_program(entry: Opportunity, copy: Opportunity) -> bool:
    """Whether ``copy`` (not a person, not itself catalogued) is ``entry``'s program."""
    if copy.type is OppType.LAB or _catalogued(copy) or not _dates_close(entry, copy):
        return False
    a, b = name_tokens(entry.title), name_tokens(copy.title)
    if _hosts(entry) & _hosts(copy) and _names_match(a, b):
        return True
    org = name_tokens(entry.organisation or "")
    named = name_tokens(f"{copy.title} {copy.organisation or ''}")
    return bool(org) and org <= named and _names_match(a - org, b - org)


def _pick(entries: list[Opportunity], copy: Opportunity) -> Opportunity | None:
    if len(entries) == 1:
        return entries[0]
    exact = [e for e in entries if e.deadline is not None and e.deadline == copy.deadline]
    return exact[0] if len(exact) == 1 else None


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
