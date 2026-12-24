"""Faculty sweep: every person on every faculty directory, plus coverage rows.

Directories are the ``kind = "lab"`` entries of ``sources.toml``. Each is read through the polite
``Fetcher`` (robots.txt on every hop, delay between requests, generic User-Agent), either with a
``selector_hint`` or with an ``adapter`` for people feeds that are not HTML cards:

* ``"card :: name :: link"``: one person per card; the name's whitespace is collapsed and the link
  is resolved against the page URL. A card whose link is missing, a fragment (``#``), not
  http(s) (``mailto:``), or the listing page itself becomes a name-only person.
* ``"card :: name"``: a names-only list (e.g. a catalog ``<li>Name, Department</li>``): the name
  is the text before the first comma. The name selector may match the card itself.
* ``adapter = "cqe_json"``: the Chicago Quantum Exchange people feed (see ``_cqe_people``).
* ``adapter = "manual_roster"``: a TOML file of people captured by hand from a directory that
  cannot be read automatically (``_roster_people``); nothing is fetched.

A directory with ``pages`` whose last listed page is as full as its first is followed past
them (``page=N`` -> ``page=N+1``) until a page is empty, fails or adds nobody new, at most
``MAX_EXTRA_PAGES``; a full last page without a page number is flagged in the coverage note.

Name-only people have no contact page; their id is the name scoped by the canonical listing URL
(models.py id contract). The same person on several directories is one record whose
``departments`` lists every directory: records join when their canonical profile URLs are equal,
or when their normalized names (``normalized_name``) are equal and the profile links share a
host or the directories' fields overlap (``_same_person``), except that a name listed
with two different profile URLs on one directory means two people and is never merged by name.

Every lab directory gets one ``Coverage`` row (ok, failed, empty or skipped); manual or gated
non-directory sources get a "skipped" row too, so the coverage panel lists everything that has
to be checked by hand. One directory failing never stops the others.
"""

import json
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser, LexborNode, SelectolaxError

from atelier.collectors.browser import BrowserPages, BrowserResult
from atelier.collectors.fetch import DEFAULT_DELAY, Fetcher
from atelier.collectors.public import Source
from atelier.models import (
    Coverage,
    CoverageStatus,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
    from_snapshot,
    make_id,
    make_opportunity,
    named_apart_from_mail,
    only_mail,
    opportunity_id,
)
from atelier.netguard import public_url
from atelier.normalize import RECENT_WORKS_CAP

# ---- names -------------------------------------------------------------------------------

_TITLES = frozenset({"prof", "professor", "dr", "mr", "mrs", "ms"})
# Trailing suffixes and degrees (medical directories list "Name, MD PhD" or "Name, MBBS").
# Ambiguous ones that are also surnames ("Do", "Ms") are left alone.
_SUFFIXES = frozenset(
    {
        "jr",
        "sr",
        "phd",
        "md",
        "mbbs",
        "mph",
        "msc",
        "dds",
        "dmd",
        "mbchb",
        "facp",
        "frcp",
        "mba",
        "msw",
        "edd",
        "drph",
    }
)


def normalized_name(name: str) -> str:
    """The matching key for a person's name. Rule (applied identically everywhere):

    1. drop parenthesised parts ("Rowena (Wena) Example" -> "Rowena Example");
    2. strip accents (NFKD combining marks) and casefold; letters NFKD cannot decompose
       ("ø", "ł") and non-Latin scripts are kept as they are;
    3. every run of non-word characters (punctuation, hyphens, underscores) becomes one space
       (Unicode-aware, so "王伟" keeps a real key);
    4. drop leading titles (prof, professor, dr, mr, mrs, ms) and trailing suffixes and degrees
       (jr, sr, phd, md, mbbs, mph, msc, dds, dmd, mbchb, facp, frcp, mba, msw, edd, drph);
    5. drop single-letter tokens except the first and last (middle initials).

    Matching on this key is exact; there is no fuzzy matching, so nicknames ("Ed" vs "Edward")
    and reordered names do not match. An empty key (e.g. "Dr." alone) never matches anything.
    """
    text = re.sub(r"\([^)]*\)", " ", name)
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    tokens = re.sub(r"[\W_]+", " ", plain).split()
    while tokens and tokens[0] in _TITLES:
        tokens.pop(0)
    while tokens and tokens[-1] in _SUFFIXES:
        tokens.pop()
    if len(tokens) > 2:
        tokens = [tokens[0], *(t for t in tokens[1:-1] if len(t) > 1), tokens[-1]]
    return " ".join(tokens)


# ---- is it a person's name? --------------------------------------------------------------

# Words no person's name on a directory page contains: a list, a group or a page title.
_NOT_NAME_WORDS = frozenset(
    {
        "directory",
        "directories",
        "group",
        "groups",
        "members",
        "faculty",
        "research",
        "program",
        "programs",
        "undergraduate",
        "undergraduates",
        "student",
        "students",
        "roster",
        "committee",
        "partial",
        "laboratory",
        "laboratories",
        "lab",
        "labs",
    }
)
MAX_NAME_TOKENS = 6
_NAME_TAIL = re.compile(r"\s+[\u2013\u2014-]\s+")


def _given_family(tokens: list[str]) -> bool:
    """At least a given and a family name, each starting with a capital (or an uncased script
    such as Chinese, where one token is a whole name); small particles may sit between."""
    if len(tokens) == 1:
        return not tokens[0][0].isupper() and not tokens[0][0].islower()
    first, last = tokens[0][0], tokens[-1][0]
    return (first.isupper() or not first.islower()) and (last.isupper() or not last.islower())


def is_person_name(name: str) -> bool:
    """False for text that is clearly not a person's name (a list, a directory, a group, a
    page title): it contains a word like "faculty", "directory" or "members", has more than
    ``MAX_NAME_TOKENS`` words before the first comma (a degree list after it is fine), or is
    not a given name plus a family name."""
    head = re.sub(r"\([^)]*\)", " ", name).split(",")[0]
    tokens = [t for t in re.split(r"\s+", head.strip()) if t]
    if not tokens or len(tokens) > MAX_NAME_TOKENS:
        return False
    if any(re.sub(r"\W", "", t).casefold() in _NOT_NAME_WORDS for t in tokens):
        return False
    if not any(c.isalpha() for c in head):
        return False
    return _given_family(tokens)


def split_name_tail(name: str) -> tuple[str, tuple[str, ...]] | None:
    """The person's name and topic hints from a roster entry, or None when it is not a person.
    "Jordan Vale, MD MPH - Example Imaging & AI" gives ("Jordan Vale, MD MPH", ("Example Imaging
    & AI",)); a lab-first entry "NOVA Lab - Robin Ashgrove (Psychology)" is turned around
    (name "Robin Ashgrove", hints "NOVA Lab" and "Psychology"). The text after a spaced dash
    is the topic; a parenthesised part of a lab-first entry is its department."""
    clean = re.sub(r"\s+[\u2013\u2014-]$", "", " ".join(name.split()))
    parts = _NAME_TAIL.split(clean, maxsplit=1)
    if len(parts) == 1:
        return (clean, ()) if is_person_name(clean) else None
    head, tail = parts
    if is_person_name(head):
        hint = re.sub(r"\s*\([^)]*\)\s*$", "", tail).strip()
        return head, ((hint,) if hint else ())
    bare = re.sub(r"\([^)]*\)", " ", tail).strip()
    if not is_person_name(bare):
        return None
    dept = re.findall(r"\(([^)]*)\)", tail)
    return " ".join(bare.split()), tuple(h for h in (head.strip(), *(d.strip() for d in dept)) if h)


def _collapse(text: str) -> str:
    return " ".join(text.split())


# ---- people from one directory -----------------------------------------------------------


@dataclass(frozen=True)
class _Card:
    name: str
    url: str | None  # absolute profile link; None for name-only people
    source: Source
    department: str
    extra_fields: tuple[str, ...] = ()
    snapshot: date | None = None  # read from a copy of this date (Wayback or saved by you)
    saved: bool = False  # that copy is one the user saved


def _link(page_url: str, href: str | None) -> str | None:
    """Absolute profile URL, or None when the link does not identify a person page."""
    href = (href or "").strip()
    if not href or href.startswith("#"):
        return None
    try:
        target = urljoin(page_url, href)
        if urlsplit(target).scheme not in ("http", "https"):
            return None
        if canonical_url(target.split("#")[0]) == canonical_url(page_url):
            return None
    except ValueError:  # malformed URL (e.g. "http://[bad"): treat as no link
        return None
    return target


def _html_cards(source: Source, page_url: str, html: str) -> list[_Card]:
    parts = [p.strip() for p in (source.selector_hint or "").split("::")]
    if len(parts) not in (2, 3) or not all(parts):
        raise SourceFailure(f"malformed selector_hint {source.selector_hint!r}")
    card_sel, name_sel = parts[0], parts[1]
    link_sel = parts[2] if len(parts) == 3 else None
    try:
        nodes = LexborHTMLParser(html).css(card_sel)
        cards: list[_Card] = []
        for node in nodes:
            name_node = node.css_first(name_sel)  # lexbor: the card itself may match
            name = _collapse(name_node.text()) if name_node is not None else ""
            if link_sel is None:
                name = name.split(",")[0].strip()
            person = split_name_tail(name) if name else None
            if person is None:
                continue
            link_node = node.css_first(link_sel) if link_sel is not None else None
            href = _href(link_node)
            cards.append(_Card(person[0], _link(page_url, href), source, source.name, person[1]))
    except SelectolaxError as exc:
        raise SourceFailure(f"invalid selector in {source.selector_hint!r}: {exc}") from exc
    return cards


def _href(node: LexborNode | None) -> str | None:
    return node.attributes.get("href") if node is not None else None


# Chicago Quantum Exchange feed: {"items": [{"name", "group", "positions", "link": {"href"},
# "tags": [...]}, ...]}. Only UChicago people are kept: the UChicago group, or any group whose
# positions mention UChicago (joint appointees listed under Argonne or Fermilab).
_CQE_UCHICAGO_GROUP = "The University of Chicago"
_UCHICAGO = re.compile(r"\bUChicago\b|University of Chicago", re.IGNORECASE)
_JOINT_LABS = (
    ("Argonne", re.compile(r"\bArgonne\b", re.IGNORECASE)),
    ("Fermilab", re.compile(r"\bFermilab\b|\bFermi National\b", re.IGNORECASE)),
)


def _feed_fail(msg: str) -> SourceFailure:
    return SourceFailure(f"unexpected feed shape: {msg}")


def _opt_str(person: dict[str, Any], key: str) -> str:
    value = person.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _feed_fail(f"{key} is not a string")
    return value


def _cqe_people(source: Source, text: str) -> list[_Card]:
    """UChicago people from the CQE feed. A joint Argonne/Fermilab appointment (named in the
    positions or implied by the group) is recorded in the department, e.g.
    "Chicago Quantum Exchange (Argonne)". Any change of shape raises SourceFailure."""
    try:
        body = json.loads(text)
    except ValueError as exc:
        raise _feed_fail("not JSON") from exc
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise _feed_fail("no items list")
    cards: list[_Card] = []
    for person in items:
        if not isinstance(person, dict):
            raise _feed_fail("item is not an object")
        name = _collapse(_opt_str(person, "name"))
        if not name:
            raise _feed_fail("item without a name")
        group, positions = _opt_str(person, "group"), _opt_str(person, "positions")
        link = person.get("link")
        if link is not None and not isinstance(link, dict):
            raise _feed_fail("link is not an object")
        href = _opt_str(link, "href") if link is not None else ""
        tags = person.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            raise _feed_fail("tags is not a list of strings")
        if group != _CQE_UCHICAGO_GROUP and not _UCHICAGO.search(positions):
            continue
        labs = [lab for lab, pattern in _JOINT_LABS if pattern.search(f"{group} {positions}")]
        department = f"{source.name} ({', '.join(labs)})" if labs else source.name
        card = split_name_tail(name)
        if card is None:
            continue
        hints = tuple(dict.fromkeys((*card[1], *(t for t in tags if t))))
        cards.append(_Card(card[0], _link(source.url, href), source, department, hints))
    return cards


def _roster_text(person: dict[str, Any], key: str, where: str) -> str:
    value = person.get(key, "")
    if not isinstance(value, str):
        raise SourceFailure(f"roster {where}: {key} is not a string")
    return _collapse(value)


def _roster_people(source: Source) -> tuple[list[_Card], date, str]:
    """People from a ``manual_roster`` TOML file: ``captured`` (date of the capture),
    optional ``note``, and ``[[person]]`` tables with ``name`` and optionally ``title``,
    ``department`` (their home department, kept as a topical tag), ``profile_url`` (public
    https, else the person is name-only) and ``interests`` (list of strings). Returns the
    cards, the capture date and the note. Any bad shape raises SourceFailure."""
    if source.roster is None:
        raise SourceFailure("manual_roster source has no roster file")
    try:
        with source.roster.open("rb") as fh:
            body = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SourceFailure(f"cannot read roster {source.roster.name}: {exc}") from exc
    captured = body.get("captured")
    people = body.get("person")
    if not isinstance(captured, date) or not isinstance(people, list):
        raise SourceFailure("roster needs a captured date and [[person]] tables")
    cards: list[_Card] = []
    for n, person in enumerate(people, 1):
        if not isinstance(person, dict):
            raise SourceFailure(f"roster person {n} is not a table")
        name = _roster_text(person, "name", f"person {n}")
        if not name:
            raise SourceFailure(f"roster person {n} has no name")
        href = _roster_text(person, "profile_url", name)
        if href and not public_url(href, https_only=True):
            raise SourceFailure(f"roster {name}: profile_url is not a public https URL")
        interests = person.get("interests", [])
        if not isinstance(interests, list) or not all(isinstance(i, str) for i in interests):
            raise SourceFailure(f"roster {name}: interests must be a list of strings")
        home = _roster_text(person, "department", name)
        split = split_name_tail(name)
        if split is None:
            continue
        name, hints = split
        tags = tuple(
            dict.fromkeys(_collapse(i) for i in [home, *hints, *interests] if _collapse(i))
        )
        cards.append(
            _Card(name, _link(source.url, href), source, source.name, tags, snapshot=captured)
        )
    note = body.get("note")
    return cards, captured, note.strip() if isinstance(note, str) else ""


def _roster_sweep(source: Source) -> tuple[list[_Card], Coverage]:
    try:
        found, captured, note = _roster_people(source)
    except SourceFailure as exc:
        return [], Coverage(source.name, source.url, "failed", 0, str(exc))
    cards = _dedup(found)
    text = f"manual capture dated {captured.isoformat()}" + (f"; {note}" if note else "")
    if not cards:
        return [], Coverage(source.name, source.url, "empty", 0, text)
    return cards, Coverage(source.name, source.url, "ok", len(cards), text)


def _dedup(cards: list[_Card]) -> list[_Card]:
    """One card per person within a directory: same canonical link, or same name without one."""
    seen: set[str] = set()
    out: list[_Card] = []
    for card in cards:
        name_key = normalized_name(card.name) or f"raw:{card.name}"  # empty keys never collide
        key = f"url:{canonical_url(card.url)}" if card.url else f"name:{name_key}"
        if key not in seen:
            seen.add(key)
            out.append(card)
    return out


_SKIP_NOTES = {
    "gated": "needs a login; check by hand",
    "manual": "automated reading not allowed; check by hand",
    "no_selector": "no selector or adapter configured; check by hand",
}


def _skip_reason(source: Source) -> str | None:
    if source.gated:
        return "gated"
    if source.automation != "auto":
        return "manual"
    if source.kind is OppType.LAB and source.selector_hint is None and source.adapter is None:
        return "no_selector"
    return None


def _browser_row(source: Source, result: BrowserResult) -> Coverage:
    """The row of a browser source that is not swept here: an opportunity page or a directory
    without selector (both go to the AI step), or one the browser could not read."""
    status: CoverageStatus
    if result.status == "ok":
        status = "ok"
        # an opportunity page with a selector or a listing adapter
        parsed = source.selector_hint is not None or source.adapter is not None
        note = result.note if parsed else f"{result.note}; items extracted by the AI step"
    else:
        status = "failed" if result.status == "failed" else "skipped"
        note = result.note
    return Coverage(source.name, source.url, status, 0, note)


# Pages followed past a paginated directory's listed ``pages`` when the last one is full.
MAX_EXTRA_PAGES = 20
_PAGE_PARAM = re.compile(r"([?&]page=)(\d+)(?=&|$)")


def _read_page(source: Source, fetcher: Fetcher | BrowserPages, url: str) -> list[_Card]:
    text = fetcher.text(source.name, url)
    if source.adapter == "cqe_json":
        found = _cqe_people(source, text)
    else:
        found = _html_cards(source, url, text)
    taken, saved = None, False
    if isinstance(fetcher, BrowserPages):
        taken = fetcher.snapshot(source.name, url)
        saved = fetcher.from_saved(source.name)
    return [replace(c, snapshot=taken, saved=saved) for c in found]


def _follow(
    source: Source, fetcher: Fetcher | BrowserPages, last: str, cards: list[_Card]
) -> tuple[list[_Card], int, str]:
    """Pages after ``last`` (``page=N`` -> ``page=N+1`` ...) until one fails, is empty or adds
    nobody new (some sites repeat a page past the end), at most ``MAX_EXTRA_PAGES``. Returns
    the new cards, the pages read and a coverage note ("" when the list ended)."""
    match = _PAGE_PARAM.search(last)
    if match is None:
        return [], 0, "the last page was full, more may exist"
    start = int(match.group(2))
    known = len(_dedup(cards))
    more: list[_Card] = []
    for n in range(1, MAX_EXTRA_PAGES + 1):
        url = f"{last[: match.start(2)]}{start + n}{last[match.end(2) :]}"
        try:
            found = _read_page(source, fetcher, url)
        except (SourceFailure, ValueError):
            return more, n - 1, ""  # past the end (e.g. HTTP 404): the list ended
        if len(_dedup([*cards, *more, *found])) == known:
            return more, n, ""
        more.extend(found)
        known = len(_dedup([*cards, *more]))
    return more, MAX_EXTRA_PAGES, f"stopped after {MAX_EXTRA_PAGES} more pages; check by hand"


def _sweep_source(source: Source, fetcher: Fetcher | BrowserPages) -> tuple[list[_Card], Coverage]:
    urls = (source.url, *source.pages)
    cards: list[_Card] = []
    counts: list[int] = []
    errors: list[str] = []
    for url in urls:
        try:
            found = _read_page(source, fetcher, url)
            cards.extend(found)
            counts.append(len(found))
        except SourceFailure as exc:
            errors.append(str(exc))
            counts.append(0)
        except ValueError as exc:  # defensive: unexpected data must not stop the sweep
            errors.append(f"cannot read {url}: {exc}")
            counts.append(0)
    extra, read, warning = 0, 0, ""
    if source.pages and 0 < counts[0] <= counts[-1]:
        more, read, warning = _follow(source, fetcher, urls[-1], cards)
        cards.extend(more)
        extra = read
    cards = _dedup(cards)
    status: CoverageStatus
    swept = len(urls) + extra
    notes = [f"swept {swept} pages" if swept > 1 else ""]
    if read:
        notes[0] += " (followed past the listed pages)"
    if warning:
        notes.append(warning)
    if errors:
        status, note = "failed", "; ".join(errors)
    elif not cards:
        status, note = "empty", "no person cards matched"
    else:
        status, note = "ok", "; ".join(n for n in notes if n)
    return cards, Coverage(source.name, source.url, status, len(cards), note)


# ---- merging across directories ----------------------------------------------------------


# Words too generic to make two directories' fields overlap ("data science", "computer science").
_GENERIC_FIELD_WORDS = frozenset({"and", "of", "the", "science", "sciences", "studies"})


def _field_words(card: _Card) -> set[str]:
    words = {w for f in (*card.source.fields, *card.extra_fields) for w in f.casefold().split()}
    return words - _GENERIC_FIELD_WORDS


def _same_person(a: _Card, b: _Card) -> bool:
    """Two same-name cards are one person: same directory, profile links on one host, or
    overlapping departments (a shared word in the directories' fields). A shared path alone
    is no evidence: departments reuse one page template on their own hosts (Chemistry and
    Philosophy both use /faculty/<name>). Otherwise they are two people (e.g. "Azra Example" in
    Chemistry and in Medicine)."""
    if a.source.name == b.source.name:
        return True
    if a.url and b.url and _site(a.url) == _site(b.url):
        return True
    return bool(_field_words(a) & _field_words(b))


def _groups(cards: list[_Card]) -> list[list[_Card]]:
    """Union-find: same canonical link, or same normalized name when ``_same_person`` says
    so, unless one directory lists that name with two different links (two people). Groups
    are ordered by first card."""
    parent = list(range(len(cards)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def unite(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        parent[max(ri, rj)] = min(ri, rj)

    by_url: dict[str, int] = {}
    by_name: dict[str, list[int]] = {}
    for i, card in enumerate(cards):
        if card.url:
            unite(by_url.setdefault(canonical_url(card.url), i), i)
        by_name.setdefault(normalized_name(card.name), []).append(i)
    for key, members in by_name.items():
        if not key:  # an empty name key never merges anything
            continue
        links: dict[str, set[str]] = {}
        for i in members:
            url = cards[i].url
            if url:
                links.setdefault(cards[i].source.name, set()).add(canonical_url(url))
        if all(len(urls) == 1 for urls in links.values()):
            for n, i in enumerate(members):
                for j in members[n + 1 :]:
                    if _same_person(cards[i], cards[j]):
                        unite(i, j)
    grouped: dict[int, list[_Card]] = {}
    for i, card in enumerate(cards):
        grouped.setdefault(find(i), []).append(card)
    return list(grouped.values())


def _union(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _site(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def _own_site(card: _Card) -> bool:
    """The card links a page on its own listing's site (a department's own directory), not a
    page on another site that a secondary listing points to (often a guessed slug)."""
    return card.url is not None and _site(card.url) == _site(card.source.url)


def _primary(group: list[_Card]) -> _Card:
    """The card that names the record: the first own-site linked card, else the first linked
    card, else the first card. Deterministic for a given registry order, and the own-site rule
    makes it independent of which listing comes first."""
    linked = [c for c in group if c.url]
    own = [c for c in linked if _own_site(c)]
    return (own or linked or group)[0]


def _record(group: list[_Card], today: date) -> Opportunity:
    """One LAB record: the primary card (``_primary``) gives the name, contact page and id;
    its link is the first source URL, then the others in registry order."""
    primary = _primary(group)
    urls: dict[str, str] = {}
    for card in (primary, *group):
        if card.url:
            urls.setdefault(canonical_url(card.url), card.url)
    if primary.url:
        record_id = make_id(primary.name, key_url=primary.url)
        source_urls = tuple(urls.values())
    else:
        scope = canonical_url(primary.source.url)
        record_id = opportunity_id(OppType.LAB, primary.name, scope=scope)
        source_urls = (primary.source.url,)
    item = make_opportunity(
        id=record_id,
        type=OppType.LAB,
        title=primary.name,
        today=today,
        source_urls=source_urls,
        fields=_union([f for c in group for f in (*c.source.fields, *c.extra_fields)]),
        contact_name=primary.name,
        contact_url=primary.url,
        sources=_union([c.source.name for c in group]),
        origin="directory",
    )
    item = replace(item, in_directory=True, departments=_union([c.department for c in group]))
    taken = [c.snapshot for c in group]
    if any(t is None for t in taken):  # listed on a live page somewhere
        return item
    saved = all(c.saved for c in group)
    return from_snapshot(item, min(t for t in taken if t is not None), today, saved=saved)


def collect_faculty(
    client: httpx.Client,
    sources: list[Source],
    today: date,
    *,
    delay: float = DEFAULT_DELAY,
    browser: BrowserPages | None = None,
) -> tuple[list[Opportunity], list[Coverage]]:
    """Sweep every lab directory into one LAB record per person, with coverage rows.

    Records: ``contact_name``, ``contact_url`` (profile link), ``departments`` (every directory
    the person is on), the directories' ``fields``, ``in_directory=True``,
    ``origin="directory"``; ids follow the models.py contract (canonical profile URL, else the
    name scoped by the listing). Coverage: one row per lab directory in registry order (ok with
    its people count; failed with the reason, keeping people from pages that did load; empty;
    skipped for manual, gated or selector-less directories, which are never requested), then a
    skipped row for each manual or gated non-directory source.

    Browser sources (``browser`` given, the source attempted this run): a directory the browser
    read is swept from its rendered pages like any other (no selector: an "ok" row, its people
    come from the AI step); every other browser source gets a row with the browser's outcome
    (ok, failed, or skipped such as "needs login").
    """
    fetcher = Fetcher(client, delay)
    cards: list[_Card] = []
    coverage: list[Coverage] = []
    extra: list[Coverage] = []
    for source in sources:
        if source.adapter == "manual_roster":
            found, row = _roster_sweep(source)
            cards.extend(found)
            coverage.append(row)
            continue
        result = browser.result(source.name) if browser is not None else None
        if browser is not None and result is not None and source.fetch == "browser":
            swept = source.kind is OppType.LAB and result.status == "ok"
            if swept and (source.selector_hint is not None or source.adapter is not None):
                found, row = _sweep_source(source, browser)
                cards.extend(found)
                coverage.append(row)
            else:
                (coverage if source.kind is OppType.LAB else extra).append(
                    _browser_row(source, result)
                )
            continue
        reason = _skip_reason(source)
        if source.kind is not OppType.LAB:
            if reason is not None:
                extra.append(Coverage(source.name, source.url, "skipped", 0, _note(source, reason)))
            continue
        if reason is not None:
            coverage.append(Coverage(source.name, source.url, "skipped", 0, _note(source, reason)))
            continue
        found, row = _sweep_source(source, fetcher)
        cards.extend(found)
        coverage.append(row)
    return [_record(g, today) for g in _groups(cards)], coverage + extra


def _words(item: Opportunity) -> set[str]:
    words = {w for f in (*item.fields, *item.departments) for w in f.casefold().split()}
    return words - _GENERIC_FIELD_WORDS


def _joins(person: Opportunity, new: Opportunity) -> bool:
    """Whether two records of one name are one person, as a full sweep has it: a person known only
    from publications (``link_publications``), profile links on one host, or directories whose
    fields overlap (``_same_person``)."""
    if not person.in_directory:
        return True
    if (
        person.contact_url
        and new.contact_url
        and _site(person.contact_url) == _site(new.contact_url)
    ):
        return True
    return bool(_words(person) & _words(new))


def _in_place_of(mailed: Opportunity, listed: Opportunity) -> Opportunity:
    """The directory's record of a person, instead of the one a mail of the user's made: what was noted
    on that row follows through ``merged_ids``."""
    old = (mailed.id, *mailed.former_ids, *mailed.merged_ids)
    joined = replace(
        listed,
        fields=_union([*listed.fields, *mailed.fields]),
        sources=_union([*listed.sources, *mailed.sources]),
        source_urls=_union([*listed.source_urls, *mailed.source_urls]),
        merged_ids=_union([*listed.merged_ids, *(i for i in old if i != listed.id)]),
        first_seen=min(listed.first_seen, mailed.first_seen),
        new=mailed.new,
    )
    return named_apart_from_mail(joined, (listed, mailed))


def join_people(
    known: list[Opportunity], found: list[Opportunity]
) -> tuple[list[Opportunity], list[Opportunity]]:
    """The people of a directory read between two full sweeps: (``known``, where whoever was there
    already has the new directory added and keeps the rest, the people nobody had). A record that only a
    mail made gives way to the directory's (``_in_place_of``). They are matched
    by their profile link, else by a name that one record on either side has (``_joins``)."""
    out = list(known)
    by_link: dict[str, int] = {}
    by_name: dict[str, list[int]] = {}
    for n, person in enumerate(out):
        if person.type is OppType.LAB:
            if person.contact_url:
                by_link.setdefault(canonical_url(person.contact_url), n)
            by_name.setdefault(normalized_name(person.title), []).append(n)
    names = Counter(normalized_name(f.title) for f in found)
    new: list[Opportunity] = []
    for f in found:
        key = normalized_name(f.title)
        at = by_link.get(canonical_url(f.contact_url)) if f.contact_url else None
        same = by_name.get(key, [])
        if at is None and _usable(key) and len(same) == names[key] == 1 and _joins(out[same[0]], f):
            at = same[0]
        if at is None:
            new.append(f)
            continue
        person = out[at]
        if only_mail(person):  # nobody's own record: the directory's takes its place
            out[at] = _in_place_of(person, f)
            continue
        joined = replace(
            person,
            in_directory=True,
            origin=person.origin if person.in_directory else f.origin,
            contact_url=person.contact_url or f.contact_url,
            departments=_union([*person.departments, *f.departments]),
            fields=_union([*person.fields, *f.fields]),
            sources=_union([*person.sources, *f.sources]),
            source_urls=_union([*person.source_urls, *f.source_urls]),
        )
        out[at] = named_apart_from_mail(joined, (person, f))
    return out, new


def _note(source: Source, reason: str) -> str:
    return source.note or _SKIP_NOTES[reason]


# ---- linking publications ----------------------------------------------------------------


# Author names OpenAlex uses for unresolved or placeholder authors: never a person.
JUNK_NAME_KEYS = frozenset({"anonymous", "unknown", "et al", "others"})


def _initial_signature(key: str) -> tuple[str, str] | None:
    tokens = key.split()
    return (tokens[0][0], tokens[-1]) if len(tokens) >= 2 else None


def name_resolver(keys: Iterable[str]) -> Callable[[str], str]:
    """A function from a name to its matching key: ``normalized_name``, except that a name
    whose first token is an initial ("E. E. Zorn" -> "e zorn") becomes the one full-name key
    among ``keys`` with the same first letter and surname ("elias zorn"). With no such key,
    or two or more ("Azra Example" and "Anna Example" for "A. Example"), the initials are kept
    as they are: a name is never guessed and a bare surname never matches."""
    full: dict[tuple[str, str], set[str]] = {}
    for key in keys:
        sig = _initial_signature(key)
        if sig is not None and len(key.split()[0]) > 1:
            full.setdefault(sig, set()).add(key)

    def resolve(name: str) -> str:
        key = normalized_name(name)
        sig = _initial_signature(key)
        if sig is None or len(key.split()[0]) > 1:
            return key
        found = full.get(sig, set())
        return next(iter(found)) if len(found) == 1 else key

    return resolve


def _usable(key: str) -> bool:
    return bool(key) and key not in JUNK_NAME_KEYS


def _is_initials(key: str) -> bool:
    return _initial_signature(key) is not None and len(key.split()[0]) == 1


MIN_SHARED_COAUTHORS = 2


def _related(
    one: Opportunity, others: list[Opportunity], coauthors: Mapping[str, Collection[str]]
) -> bool:
    """Evidence that an initials record ("M. Tse") is the same person as ``others`` ("Melisende
    Tse"): a shared work title (OpenAlex often splits one work into versions) or at least
    ``MIN_SHARED_COAUTHORS`` shared coauthors (one is weak: a big lab's PI co-authors with
    many people). Two records listed together on one work are two people: never related."""
    mine = set(one.source_urls)
    theirs = {u for o in others for u in o.source_urls}
    if any(t in coauthors.get(m, ()) for m in mine for t in theirs):
        return False
    titles = {" ".join(w.casefold().split()) for w in one.recent_works}
    if titles & {" ".join(w.casefold().split()) for o in others for w in o.recent_works}:
        return True
    near = {c for m in mine for c in coauthors.get(m, ())} - mine - theirs
    shared = near & {c for t in theirs for c in coauthors.get(t, ())}
    return len(shared) >= MIN_SHARED_COAUTHORS


_STOP_WORDS = frozenset(
    {"about", "after", "between", "from", "into", "their", "there", "these", "through", "under"}
    | {"using", "with", "without", "which", "study", "based", "approach", "analysis", "case"}
)
MIN_SHARED_WORDS = 2


def _title_words(item: Opportunity) -> set[str]:
    words = (w for t in item.recent_works for w in re.findall(r"[a-z]{5,}", t.casefold()))
    return {w for w in words if w not in _STOP_WORDS}


def _same_author(
    one: Opportunity, two: Opportunity, coauthors: Mapping[str, Collection[str]]
) -> bool:
    """Evidence that two OpenAlex author ids with one name are one person (different people
    share names: "Azra Example" in physics and in materials). All of them are UChicago
    authors by construction, so the institution holds; what is needed is topic evidence: a
    shared work title, a shared coauthor, or a shared topic with at least ``MIN_SHARED_WORDS``
    content words in common between their work titles. Two records listed together on one
    work are two people."""
    mine, theirs = set(one.source_urls), set(two.source_urls)
    if any(t in coauthors.get(m, ()) for m in mine for t in theirs):
        return False
    titles = {" ".join(w.casefold().split()) for w in one.recent_works}
    if titles & {" ".join(w.casefold().split()) for w in two.recent_works}:
        return True
    near = {c for m in mine for c in coauthors.get(m, ())} - mine - theirs
    if near & {c for t in theirs for c in coauthors.get(t, ())}:
        return True
    if not set(one.fields) & set(two.fields):
        return False
    return len(_title_words(one) & _title_words(two)) >= MIN_SHARED_WORDS


def _clusters(
    group: list[tuple[int, Opportunity]], coauthors: Mapping[str, Collection[str]]
) -> list[list[tuple[int, Opportunity]]]:
    """The records of one name split into people (``_same_author``, transitively)."""
    parent = list(range(len(group)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_, a) in enumerate(group):
        for j in range(i + 1, len(group)):
            if _same_author(a, group[j][1], coauthors):
                parent[find(j)] = find(i)
    out: dict[int, list[tuple[int, Opportunity]]] = {}
    for i, entry in enumerate(group):
        out.setdefault(find(i), []).append(entry)
    return list(out.values())


def _fold(group: list[Opportunity], previous_ids: Collection[str] = ()) -> Opportunity:
    """One record for OpenAlex records of one person, named by (first match): the record
    whose id was last run's id (``previous_ids``, so a new variant never re-keys the person),
    then a full-name record, then the smallest OpenAlex URL. The others' ids become merged
    ids."""

    if len(group) == 1:
        return group[0]

    def order(item: Opportunity) -> tuple[bool, bool, str]:
        first = normalized_name(item.title).split()[0]  # usable keys only: never empty
        return (item.id not in previous_ids, len(first) == 1, min(item.source_urls, default=""))

    head, *rest = sorted(group, key=order)
    joined = replace(
        head,
        recent_works=_union([w for g in (head, *rest) for w in g.recent_works])[:RECENT_WORKS_CAP],
        fields=_union([f for g in (head, *rest) for f in g.fields]),
        source_urls=_union([u for g in (head, *rest) for u in g.source_urls]),
        sources=_union([x for g in (head, *rest) for x in g.sources]),
        merged_ids=_union([*head.merged_ids, *(i for g in rest for i in (g.id, *g.merged_ids))]),
    )
    return named_apart_from_mail(joined, (head, *rest))


def dedupe_authors(
    authors: list[Opportunity],
    known_keys: Iterable[str] = (),
    *,
    coauthors: Mapping[str, Collection[str]] | None = None,
    previous_ids: Collection[str] = (),
) -> list[Opportunity]:
    """Fold OpenAlex name variants of one person into one record.

    OpenAlex often splits a person into several author ids ("Elias E. Zorn", "Elias
    Zorn", "E.E. Zorn"). Records with the same ``normalized_name`` are one person; an
    initials record joins the one full name it resolves to (``name_resolver`` over the
    authors' own names plus ``known_keys``, e.g. directory names) only with evidence
    (``_related``: a shared work title or coauthor; ``coauthors``: coauthor URLs per author
    URL). Records of one name merge only with topic evidence (``_same_author``: a shared work
    or coauthor, or shared topic and title words); otherwise they are different people with
    the same name. Empty and placeholder names ("Anonymous") never merge. The folded record keeps last
    run's id when one of its records had it (``_fold``). Output order: each person at the
    position of their first record.
    """
    links = coauthors or {}
    resolve = name_resolver([*known_keys, *(normalized_name(a.title) for a in authors)])
    groups: dict[str, list[tuple[int, Opportunity]]] = {}
    initials: list[tuple[int, Opportunity]] = []
    for n, author in enumerate(authors):
        key = normalized_name(author.title)
        if not _usable(key):
            groups[f"\0{n}"] = [(n, author)]
        elif _is_initials(key):
            initials.append((n, author))
        else:
            groups.setdefault(key, []).append((n, author))
    for n, author in initials:
        key = full = resolve(author.title)
        if full not in groups or not _related(author, [a for _, a in groups[full]], links):
            key = normalized_name(author.title)
        groups.setdefault(key, []).append((n, author))
    people: list[list[tuple[int, Opportunity]]] = []
    for g in groups.values():
        people.extend(_clusters(g, links) if len(g) > 1 else [g])
    ordered = sorted(people, key=lambda g: min(n for n, _ in g))
    return [_fold([a for _, a in sorted(g, key=lambda x: x[0])], previous_ids) for g in ordered]


def link_publications(
    directory: list[Opportunity],
    openalex: list[Opportunity],
    *,
    coauthors: Mapping[str, Collection[str]] | None = None,
    previous_ids: Collection[str] = (),
) -> list[Opportunity]:
    """Attach OpenAlex authors to directory people by name.

    Name variants are folded first (``dedupe_authors``). An author whose ``normalized_name``
    is exactly one directory person's is merged into that person (recent works, fields,
    sources and the OpenAlex URLs are added; the directory id, name and contact stay). An
    initials author ("E. E. Zorn") whose initials fit exactly one directory person's full
    name is merged only when it shares a work title or coauthor with what that person already
    has (``_related``), so a student "M. Tse" never joins professor "Melisende Tse". The author's own
    id and the ids of variants folded into it become ``merged_ids`` (``carry_over``'s URL match
    cannot carry them when the person already had a record), so their stars and notes follow but
    a not-for-me on a variant never hides the person. A name shared by two or more directory people is ambiguous:
    nothing is merged and both people and the author are kept. Unmatched and ambiguous
    authors are returned after the directory, in input order, with ``in_directory=False``
    ("found via publications").
    """
    links = coauthors or {}
    people = list(directory)
    index: dict[str, list[int]] = {}
    for i, person in enumerate(people):
        key = normalized_name(person.title)
        if _usable(key):  # an empty key never links
            index.setdefault(key, []).append(i)
    authors = dedupe_authors(openalex, known_keys=index, coauthors=links, previous_ids=previous_ids)
    resolve = name_resolver([*index, *(normalized_name(a.title) for a in authors)])
    unlinked: list[tuple[int, Opportunity]] = []
    deferred: list[tuple[int, Opportunity]] = []
    claims: dict[int, list[tuple[int, Opportunity]]] = {}
    proven: set[int] = set()  # initials authors with evidence against the directory person
    for n, author in enumerate(authors):
        if resolve(author.title) != normalized_name(author.title):
            deferred.append((n, author))  # initials expanded to a full name: needs evidence
            continue
        matches = index.get(normalized_name(author.title), [])
        if len(matches) != 1:
            unlinked.append((n, replace(author, in_directory=False)))
            continue
        claims.setdefault(matches[0], []).append((n, author))
    for n, author in deferred:
        matches = index.get(resolve(author.title), [])
        if len(matches) != 1 or not _related(author, [people[matches[0]]], links):
            unlinked.append((n, replace(author, in_directory=False)))
            continue
        claims.setdefault(matches[0], []).append((n, author))
        proven.add(n)
    for at, found in claims.items():
        named = sorted(
            (c for c in found if c[0] not in proven),
            key=lambda c: (tuple(-v for v in _match_score(people[at], c[1])), c[0]),
        )
        # initials with evidence against this person always join; of the full-name authors
        # only the best match does (the others are other people of the same name)
        for n, author in found:
            if n in proven or (named and n == named[0][0]):
                people[at] = _attach(people[at], author)
            else:
                unlinked.append((n, replace(author, in_directory=False)))
    return people + [a for _, a in sorted(unlinked, key=lambda x: x[0])]


def _match_score(person: Opportunity, author: Opportunity) -> tuple[int, int, int]:
    """How well an OpenAlex author fits a directory person: topic words shared between the
    author's work titles and fields and the person's fields and departments, shared fields,
    and number of works."""
    own = {
        w
        for text in (*person.fields, *person.departments, *person.recent_works)
        for w in re.findall(r"[a-z]{4,}", text.casefold())
    }
    theirs = _title_words(author) | {
        w for f in author.fields for w in re.findall(r"[a-z]{4,}", f.casefold())
    }
    return (
        len(own & theirs),
        len(set(person.fields) & set(author.fields)),
        len(author.recent_works),
    )


def _attach(person: Opportunity, author: Opportunity) -> Opportunity:
    joined = replace(
        person,
        recent_works=_union([*person.recent_works, *author.recent_works])[:RECENT_WORKS_CAP],
        fields=_union([*person.fields, *author.fields]),
        source_urls=_union([*person.source_urls, *author.source_urls]),
        sources=_union([*person.sources, *author.sources]),
        merged_ids=_union([*person.merged_ids, author.id, *author.former_ids, *author.merged_ids]),
    )
    return named_apart_from_mail(joined, (person, author))
