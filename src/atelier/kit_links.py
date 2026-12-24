"""Which program an application's kit is about, as the page tells it (``kitsBySlug`` and
``kitListing`` in site/app.js): the one whose data name the kit (``recommend.toml``), else the one
program that the words of the kit's slug pick out. ``tests/test_reminders_browser.py`` holds the two
against each other."""

import itertools
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

Kit = Mapping[str, Any]
Item = Mapping[str, Any]

# Words that tell nothing in a title, and words that name no one program.
_NOISE = frozenset(
    [
        "the",
        "of",
        "and",
        "for",
        "a",
        "an",
        "in",
        "on",
        "to",
        "at",
        "course",
        "program",
        "programme",
        "application",
        "apply",
    ]
)
_GENERIC = frozenset(
    [
        "research",
        "summer",
        "winter",
        "spring",
        "fall",
        "autumn",
        "fellowship",
        "fellowships",
        "fellow",
        "fellows",
        "program",
        "programs",
        "grant",
        "grants",
        "award",
        "awards",
        "scholarship",
        "scholarships",
        "scholar",
        "scholars",
        "internship",
        "internships",
        "intern",
        "school",
        "institute",
        "undergraduate",
        "undergrad",
        "student",
        "students",
        "college",
        "university",
        "project",
        "projects",
        "funding",
        "prize",
        "camp",
        "workshop",
        "lab",
    ]
)
_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})-")


def _tokens(text: object) -> set[str]:
    """Lower-case words, accents dropped, and each pair of neighbours joined ("x lab" -> "xlab")."""
    plain = unicodedata.normalize("NFD", str(text or "").lower())
    plain = "".join(c for c in plain if not "\u0300" <= c <= "\u036f")
    words = [w for w in re.split(r"[^a-z0-9]+", plain) if w]
    return {*words, *(a + b for a, b in itertools.pairwise(words))}


def _host(url: object) -> str:
    text = re.sub(r"^[a-z]+://", "", str(url or "").lower())
    return re.split(r"[/?#]", re.sub(r"^www\.", "", text), maxsplit=1)[0]


def _hosts(item: Item) -> set[str]:
    urls = (item.get("apply_url"), *(item.get("source_urls") or ()))
    return {host for url in urls if (host := _host(url))}


def _distinct(word: str) -> bool:
    return len(word) >= 4 and word not in _GENERIC


def _only(items: list[Item]) -> Item | None:
    return items[0] if len(items) == 1 else None


def _listing(kit: Kit, programs: list[Item]) -> Item | None:
    slug = str(kit["slug"])
    want = [
        w
        for w in _DAY.sub("", slug, count=1).split("-")
        if len(w) > 1 and w not in _NOISE and not w.isdigit()
    ]
    if len(want) < 2 or not any(map(_distinct, want)):
        return None
    dated = _DAY.match(slug)
    day = dated[1] if dated else None

    def on_day(item: Item) -> bool:
        return day is not None and str(item.get("deadline") or "").startswith(day)

    def of_host(item: Item) -> set[str]:
        return set().union(*map(_tokens, _hosts(item)))

    words = [(item, _tokens(item.get("title")) | of_host(item)) for item in programs]
    hits = [item for item, has in words if all(w in has for w in want)]
    if not hits and len(want) >= 3:
        # none has every word: the one that has all but one, and is due on the kit's day or lives on
        # the site of its form
        site = _host(kit.get("form_url"))
        near = []
        for item, has in words:
            got = [w for w in want if w in has]
            here = on_day(item) or (site != "" and site in _hosts(item))
            if here and len(got) == len(want) - 1 and any(map(_distinct, got)):
                near.append(item)
        return _only(near)
    # two rounds of one program: the one due on the kit's own day, else the one whose site carries a
    # word that picks out a program
    hosted = [i for i in hits if any(_distinct(w) and w in of_host(i) for w in want)]
    return _only(hits) or _only([i for i in hits if on_day(i)]) or _only(hosted)


def kits_of(kits: Iterable[Kit], programs: Iterable[Item]) -> dict[str, Kit]:
    """The kit of each program that has one, by the program's id."""
    programs = list(programs)
    by_name = {str(k["name"]): k for k in kits}
    out = {str(i["id"]): by_name[i["kit"]] for i in programs if i.get("kit") in by_name}
    named = {i["kit"] for i in programs if i.get("kit")}
    free = [i for i in programs if not i.get("kit")]
    for name, kit in by_name.items():
        found = None if name in named else _listing(kit, free)
        if found is not None:
            out[str(found["id"])] = kit
            free.remove(found)
    return out
