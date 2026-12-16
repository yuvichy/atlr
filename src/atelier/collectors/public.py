"""Public-pages collector, source registry and contact enrichment.

Sources are public UChicago pages listed in ``sources.toml``. All requests go through the polite
``Fetcher`` in ``atelier.collectors.fetch`` (robots.txt, delay, generic User-Agent). Gated, manual
and hint-less sources are never requested by this module.
"""

import hashlib
import logging
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser, LexborNode, SelectolaxError

from atelier.collectors.fetch import DEFAULT_DELAY, Fetcher, RobotsDisallowed, page_text
from atelier.eligibility import eligibility_tags
from atelier.models import (
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
    from_snapshot,
    make_id,
    make_opportunity,
    opportunity_id,
)

AUTOMATIONS = ("auto", "manual")
# How an opportunity page is parsed: item headings with their following siblings, or the rows of
# a key-dates table (one program per row, the date from its "Deadline" column).
LAYOUTS = ("headings", "table")
# Where an item under a heading takes its page from: the first link of its heading or text on the
# source's own site, or only the link on the heading itself (in, on or around it), on any site.
LINKS = ("site", "heading")
FETCHES = ("http", "browser")
# Sites a browser source may log in to (``login``), with the page ``atelier browser-login`` opens.
LOGIN_SITES: dict[str, str] = {"handshake": "https://uchicago.joinhandshake.com/login"}
# The only sources that may skip robots.txt (``robots_override``) are the ones the user approved
# by name in this file, next to ``sources.toml`` (``robots_override = ["name", ...]``). It lives
# with the user's private data; the flag on any other source is refused at load.
APPROVALS_FILE = "approvals.toml"
# The code side of the same approval: SHA-256 digests (``override_digest``) of each approved
# source's name and URL. A robots_override source must be named in approvals.toml *and* listed
# here, so editing the data folder alone cannot switch robots.txt off (nor repoint an approved
# name to another URL), while the names themselves stay out of the public code.
APPROVED_OVERRIDE_DIGESTS: frozenset[str] = frozenset(
    {
        "2283ec3d60d9925dc20f3ffd81492c09af50355b7f25cfbcbb7bf1c6c2b9314f",
        "81e57ee30d0a6278346b13ede4bf45ae44e88fbd5090f8338242b1d8df6ba9eb",
        "d2b4c8a14f219a71d5946c44555d1e0cf8fe9411c8231859d9aed04192348c2e",
        "103c6e5a69bf84e59416d998c9469f062107938bbeb4c07fd429ede865b6b155",
        "388882c13d45c0fdb48443b0502bd5430484af19b80985952b3e8aa90a881b2e",
    }
)
# Directory adapters for people lists that are not HTML cards (see collectors/faculty.py).
ADAPTERS = ("cqe_json", "manual_roster")
# Listing adapters of opportunity browser sources (see collectors/listings.py).
LISTING_ADAPTERS = ("handshake_jobs", "ccrf_search")
# JSON API adapters of opportunity sources fetched over plain HTTP (see collectors/devpost.py).
API_ADAPTERS = ("devpost_api", "nsf_reu_api", "eighty_k_api", "ea_board_api", "mlh_events")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Source:
    """A public (or gated) page.

    ``selector_hint`` is a CSS selector for item headings (opportunity sources) or
    ``"card :: name :: link"`` (faculty directories, ``kind == LAB``); None means the page is
    left to the AI discovery collector. Items parsed from the page inherit ``fields`` (topical
    tags for ranking) and ``general`` (open to students of every field). ``links`` (one of LINKS)
    says where an item's own page is found.

    Faculty directories may also set ``pages`` (extra URLs of a paginated list), ``adapter``
    (one of ADAPTERS, instead of ``selector_hint``, for a people feed that is not HTML) and
    ``note`` (shown in the coverage panel, e.g. why a page is checked by hand). The adapter
    ``manual_roster`` reads ``roster`` (a TOML file next to ``sources.toml``, resolved to an
    absolute path at load) instead of fetching ``url``: people captured by hand from a page
    that cannot be read automatically.

    ``fetch = "browser"`` sources are never requested over HTTP (they keep ``automation =
    "manual"``); the opt-in browser step (collectors/browser.py) renders them in Chrome.
    ``robots_override`` (browser only) skips the robots.txt check after an explicit user
    approval; ``login`` (browser only) names the LOGIN_SITES entry the pages need; ``pages``
    lists extra URLs of the same source (lab directories and browser sources). An opportunity
    browser source may name one of LISTING_ADAPTERS as ``adapter`` (a deterministic parser of
    its listing pages, collectors/listings.py).

    ``disciplines`` (a ``[source.disciplines]`` table: field tag -> keywords) tells a bulk API
    adapter (``nsf_reu_api``) which records to keep and how to tag them; a record that matches no
    keyword is dropped. Empty: keep everything.
    """

    name: str
    url: str
    kind: OppType
    gated: bool
    selector_hint: str | None
    automation: str
    fields: tuple[str, ...] = ()
    general: bool = False
    pages: tuple[str, ...] = ()
    adapter: str | None = None
    note: str | None = None
    fetch: str = "http"
    robots_override: bool = False
    login: str | None = None
    layout: str = "headings"
    roster: Path | None = None
    disciplines: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Set only by ``load_sources`` for a source named in ``approvals.toml``: the browser step
    # skips robots.txt only when both this and ``robots_override`` are true.
    override_approved: bool = False
    links: str = "site"


class BrowserReader(Protocol):
    """The rendered pages of the browser step (collectors/browser.py ``BrowserPages``)."""

    def readable(self, source: Source) -> bool: ...

    def pages(self, name: str) -> Mapping[str, str]: ...

    def text(self, name: str, url: str) -> str: ...

    def snapshot(self, name: str, url: str) -> date | None: ...

    def oldest_snapshot(self, name: str) -> date | None: ...

    def from_saved(self, name: str) -> bool: ...


def load_sources(path: Path) -> list[Source]:
    """Read and validate ``sources.toml``; raise ValueError naming the bad entry."""
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    entries = data.get("source")
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected an array of [[source]] tables")  # noqa: TRY004
    base = path.resolve().parent
    approved = load_approvals(base / APPROVALS_FILE)
    sources: list[Source] = []
    for index, entry in enumerate(entries, start=1):
        sources.append(_parse_source(entry, index, base, approved))
    names = [s.name for s in sources]
    for name in names:
        if names.count(name) > 1:
            raise ValueError(f"duplicate source name {name!r}")
    return sources


def load_approvals(path: Path) -> frozenset[str]:
    """The source names the user approved for ``robots_override`` (none when the file is
    absent); raise ValueError on a malformed file."""
    if not path.exists():
        return frozenset()
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    names = data.get("robots_override", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError(f"{path}: robots_override must be a list of source names")
    return frozenset(names)


def override_digest(name: str, url: str) -> str:
    """The APPROVED_OVERRIDE_DIGESTS entry of a source: SHA-256 of its name and URL."""
    return hashlib.sha256(f"{name}\n{url}".encode()).hexdigest()


def _parse_source(
    entry: object, index: int, base: Path | None = None, approved: frozenset[str] = frozenset()
) -> Source:
    if not isinstance(entry, dict):
        raise ValueError(f"source #{index}: must be a table")  # noqa: TRY004
    label = f"source #{index} ({entry.get('name')!r})"
    name = _required_str(entry, "name", label)
    allow_http = entry.get("allow_http", False)
    if not isinstance(allow_http, bool):
        raise ValueError(f"{label}: allow_http must be true or false")  # noqa: TRY004
    schemes = ("https", "http") if allow_http else ("https",)
    url = _required_str(entry, "url", label)
    pages = entry.get("pages", [])
    if _has_userinfo(url) or (
        isinstance(pages, list) and any(_has_userinfo(p) for p in pages if isinstance(p, str))
    ):
        raise ValueError(f"{label}: url must not carry a user name or password")
    if not _web_url(url, schemes):
        raise ValueError(f"{label}: url must be an https URL, got {url!r}")
    kind_text = _required_str(entry, "kind", label)
    try:
        kind = OppType(kind_text)
    except ValueError:
        raise ValueError(f"{label}: unknown kind {kind_text!r}") from None
    gated = entry.get("gated", False)
    if not isinstance(gated, bool):
        raise ValueError(f"{label}: gated must be true or false")  # noqa: TRY004
    automation = entry.get("automation", "auto")
    if automation not in AUTOMATIONS:
        raise ValueError(f"{label}: automation must be one of {AUTOMATIONS}")
    hint = entry.get("selector_hint")
    if hint is not None and (not isinstance(hint, str) or not hint.strip()):
        raise ValueError(f"{label}: selector_hint must be a non-empty string when given")
    fields = entry.get("fields", [])
    if not isinstance(fields, list) or not all(isinstance(f, str) and f.strip() for f in fields):
        raise ValueError(f"{label}: fields must be a list of non-empty strings")
    general = entry.get("general", False)
    if not isinstance(general, bool):
        raise ValueError(f"{label}: general must be true or false")  # noqa: TRY004
    fetch, robots_override, login = _browser_settings(entry, label, gated, automation, approved)
    if (
        not isinstance(pages, list)
        or not all(isinstance(p, str) and _web_url(p, schemes) for p in pages)
        or (pages and kind is not OppType.LAB and fetch != "browser")
    ):
        raise ValueError(
            f"{label}: pages must be a list of https URLs on a lab directory or browser source"
        )
    adapter = entry.get("adapter")
    lab = kind is OppType.LAB
    if adapter is not None and (
        hint is not None
        or (lab and adapter not in ADAPTERS)
        or (
            not lab
            and not (adapter in LISTING_ADAPTERS and fetch == "browser")
            and not (adapter in API_ADAPTERS and fetch == "http" and automation == "auto")
        )
    ):
        raise ValueError(
            f"{label}: adapter must be one of {ADAPTERS} on a lab directory, one of "
            f"{LISTING_ADAPTERS} on a browser source, or one of {API_ADAPTERS} on an automatic "
            "http source, without selector_hint"
        )
    roster = _roster(entry, label, adapter, base)
    note = entry.get("note")
    if note is not None and (not isinstance(note, str) or not note.strip()):
        raise ValueError(f"{label}: note must be a non-empty string when given")
    layout = entry.get("layout", "headings")
    if layout not in LAYOUTS or (layout == "table" and (hint is None or kind is OppType.LAB)):
        raise ValueError(
            f"{label}: layout must be one of {LAYOUTS}; a table needs selector_hint and is not "
            "a lab directory"
        )
    links = entry.get("links", "site")
    if links not in LINKS or (links == "heading" and (hint is None or lab or layout == "table")):
        raise ValueError(
            f'{label}: links must be one of {LINKS}; "heading" needs selector_hint and the '
            "headings layout, and is not for a lab directory"
        )
    return Source(
        name,
        url,
        kind,
        gated,
        hint,
        automation,
        tuple(fields),
        general,
        tuple(pages),
        adapter,
        note,
        fetch,
        robots_override,
        login,
        layout,
        roster,
        _disciplines(entry, label),
        robots_override,
        links,
    )


def _disciplines(entry: dict[str, Any], label: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    raw = entry.get("disciplines", {})
    if not isinstance(raw, dict) or not all(
        isinstance(k, str)
        and k.strip()
        and isinstance(v, list)
        and v
        and all(isinstance(w, str) and w.strip() for w in v)
        for k, v in raw.items()
    ):
        raise ValueError(f"{label}: disciplines must map each field to a list of keywords")
    return tuple((k, tuple(v)) for k, v in raw.items())


def _roster(entry: dict[str, Any], label: str, adapter: object, base: Path | None) -> Path | None:
    """The ``roster`` file of a ``manual_roster`` directory: a relative path inside the
    directory of ``sources.toml``; refused on any other source."""
    value = entry.get("roster")
    if (adapter == "manual_roster") != (value is not None):
        raise ValueError(f"{label}: roster is required by, and only allowed with, manual_roster")
    if value is None:
        return None
    root = base if base is not None else Path.cwd()
    target = (root / value).resolve() if isinstance(value, str) and value.strip() else None
    if target is None or not target.is_relative_to(root.resolve()):
        raise ValueError(f"{label}: roster must be a relative path inside the repository")
    return target


def _browser_settings(
    entry: dict[str, Any], label: str, gated: bool, automation: str, approved: frozenset[str]
) -> tuple[str, bool, str | None]:
    fetch = entry.get("fetch", "http")
    if fetch not in FETCHES:
        raise ValueError(f"{label}: fetch must be one of {FETCHES}")
    browser = fetch == "browser"
    if browser and automation != "manual":
        raise ValueError(f'{label}: a fetch = "browser" source keeps automation = "manual"')
    robots_override = entry.get("robots_override", False)
    if not isinstance(robots_override, bool) or (robots_override and not browser):
        raise ValueError(f'{label}: robots_override must be true or false, on fetch = "browser"')
    if robots_override and entry.get("name") not in approved:
        raise ValueError(
            f"{label}: robots_override is only allowed on the sources the user approved in "
            f"{APPROVALS_FILE}: {', '.join(sorted(approved)) or '(none)'}"
        )
    if robots_override and (
        override_digest(entry["name"], entry["url"]) not in APPROVED_OVERRIDE_DIGESTS
    ):
        raise ValueError(
            f"{label}: robots_override also needs this name and URL approved in the code "
            "(APPROVED_OVERRIDE_DIGESTS in collectors/public.py); the data folder alone cannot "
            "skip robots.txt"
        )
    login = entry.get("login")
    if login is not None and (login not in LOGIN_SITES or not browser):
        raise ValueError(
            f'{label}: login must be one of {tuple(LOGIN_SITES)}, on fetch = "browser"'
        )
    if browser and gated and login is None:
        raise ValueError(f"{label}: a gated browser source needs login")
    return fetch, robots_override, login


def _has_userinfo(url: str) -> bool:
    """A ``user:password@`` (or ``:password@``) part in the URL: never a source's own login."""
    return "@" in urlsplit(url).netloc


def _web_url(url: str, schemes: tuple[str, ...]) -> bool:
    """An absolute URL with one of ``schemes`` (``allow_http = true`` permits plain http for
    hosts whose https is broken; robots.txt is still honoured)."""
    parts = urlsplit(url)
    return parts.scheme in schemes and bool(parts.netloc)


def _required_str(entry: dict[str, Any], key: str, label: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: {key} is required and must be a non-empty string")
    return value


def _norm_text(text: str) -> str:
    return " ".join(text.split())


# ---- opportunity pages --------------------------------------------------------------

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_DATE = r"(?P<month>[A-Za-z]{3,9})\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<year>\d{4})\b"
_CUE = (
    r"\b(?P<cue>deadline(?:\s+to\s+apply|\s+for\s+applications)?|due|apply\s+by"
    r"|applications?\s+(?:close[sd]?|are\s+due)"
    r"|applications?\s+(?:are\s+)?(?:open|accepted)\b[^.]{0,40}?\buntil)\b"
)
# Between the cue and the date: at most ~40 characters, no sentence end.
_DEADLINE_RE = re.compile(_CUE + r"(?P<gap>[^.]{0,40}?)" + _DATE, re.IGNORECASE)
# A gap with one of these words describes something else (the programme, an event): skip it.
_CLAUSE_WORDS = re.compile(
    r"\b(?:runs?|begins?|starts?|held|events?|programs?|from|through|until)\b", re.IGNORECASE
)
_GAP_DATE = re.compile(
    r"\b(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?\s+\d{1,2}\b"
    r"|\b\d{1,2}/\d{1,2}\b",
    re.IGNORECASE,
)
# Only these may sit between cue and date for the deadline to count as REAL.
_LINKING_GAP = re.compile(r"[\s:]*(?:(?:is|on|by)\b[\s:]*)*", re.IGNORECASE)
# A bare "deadline" or "due" names an application only right after "application(s)".
_BARE_CUES = ("deadline", "due")
_APPLICATION_LEAD = re.compile(r"\bapplications?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class DeadlineMention:
    """One date stated as a deadline: ``application`` when the cue names an application
    ("application deadline", "apply by", "applications close"); a bare "deadline" or "due"
    (final reports, a deposit) does not."""

    when: date
    quote: str
    kind: DeadlineKind
    application: bool
    bare_due: bool


def deadline_mentions(text: str, pattern: re.Pattern[str] = _DEADLINE_RE) -> list[DeadlineMention]:
    """Every date stated as a deadline in ``text``, in order (see ``parse_deadline``)."""
    found: list[DeadlineMention] = []
    for match in pattern.finditer(text):
        gap = match["gap"]
        month = _MONTHS.get(match["month"].lower())
        if month is None or _CLAUSE_WORDS.search(gap) or _GAP_DATE.search(gap):
            continue
        try:
            when = date(int(match["year"]), month, int(match["day"]))
        except ValueError:
            continue
        kind = DeadlineKind.REAL if _LINKING_GAP.fullmatch(gap) else DeadlineKind.UNCONFIRMED
        cue = " ".join(match["cue"].lower().split())
        lead = bool(_APPLICATION_LEAD.search(text[max(0, match.start() - 20) : match.start()]))
        application = cue not in _BARE_CUES or lead
        found.append(
            DeadlineMention(when, match.group(0), kind, application, cue == "due" and not lead)
        )
    return found


def parse_deadline(text: str, today: date) -> tuple[date, str, DeadlineKind] | None:
    """The date stated as a deadline, with its quote and kind: the earliest one on or after
    ``today`` (a past cycle's date must not archive a current item), else the latest.

    REAL only when the cue and the date are joined by ``:``, "is", "on" or "by"; any other
    words in between give UNCONFIRMED. A gap that mentions the programme or an event, or holds
    another date, is not a deadline at all.
    """
    return _next_deadline(deadline_mentions(text), today)


def _next_deadline(
    mentions: list[DeadlineMention], today: date
) -> tuple[date, str, DeadlineKind] | None:
    found = [(m.when, m.quote, m.kind) for m in mentions]
    if not found:
        return None
    upcoming = [f for f in found if f[0] >= today]
    return min(upcoming, key=lambda f: f[0]) if upcoming else max(found, key=lambda f: f[0])


# "Kite Contest | May 16, 2027 - Register by February 28, 2027": a list that writes the when and
# the how after a bar. Only there do "register by" and "submit by" name the application.
_NOTE_CUE = r"\b(?P<cue>(?:apply|register|submit|sign\s+up)\s+by)\b"
_NOTE_DEADLINE_RE = re.compile(_NOTE_CUE + r"(?P<gap>[^.]{0,40}?)" + _DATE, re.IGNORECASE)
_NOTE_RE = re.compile(
    r"(?P<name>[^|]*[^|\s])\s*\|\s*(?P<note>.*\b(?:TBA|spring|summer|autumn|fall|winter|"
    + "|".join(sorted(_MONTHS, key=len, reverse=True))
    + r")\b.*)",
    re.IGNORECASE,
)


def _heading_note(title: str) -> tuple[str, str | None]:
    """The name and the note of a heading that says when after a bar; (title, None) else."""
    match = _NOTE_RE.fullmatch(title)
    return (match["name"], match["note"]) if match else (title, None)


def _item_nodes(heading: LexborNode, hint: str) -> list[LexborNode]:
    nodes: list[LexborNode] = []
    node = heading.next
    while node is not None and not node.css_matches(hint):
        nodes.append(node)
        node = node.next
    return nodes


def _item_url(page_url: str, heading: LexborNode, body: list[LexborNode]) -> str:
    host = urlsplit(page_url).netloc
    scopes = [heading, *[n for n in body if n.tag != "-text"]]
    for scope in scopes:
        for link in scope.css("a[href]") + ([scope] if scope.tag == "a" else []):
            href = (link.attributes.get("href") or "").strip()
            target = urljoin(page_url, href)
            if urlsplit(target).scheme in ("http", "https") and urlsplit(target).netloc == host:
                return target
    return page_url


# Sites of application forms and sign-in job boards: such a link says where to apply, it is not
# the program's page.
_FORM_SITES = re.compile(
    r"(?:.*\.)?(?:joinhandshake\.com|wufoo\.com|submittable\.com|forms\.gle|forms\.office\.com"
    r"|forms\.cloud\.microsoft)",
    re.IGNORECASE,
)


def _heading_url(page_url: str, heading: LexborNode) -> str:
    """The link in, on or around the heading (a card that is one link), on any site."""
    links = heading.css("a[href]")
    node: LexborNode | None = heading
    while node is not None:
        if node.tag == "a":
            links.append(node)
        node = node.parent
    for link in links:
        target = urljoin(page_url, (link.attributes.get("href") or "").strip())
        if _web_url(target, ("https", "http")) and not _has_userinfo(target):
            return target
    return page_url


_DATE_RE = re.compile(_DATE, re.IGNORECASE)


def _cell_dates(cell: LexborNode) -> list[tuple[date, str]]:
    """Every full date in a table cell, with the text of the paragraph (or line) holding it."""
    parts = cell.css("p") or [cell]
    found: list[tuple[date, str]] = []
    for part in parts:
        text = _norm_text(part.text(separator=" "))
        for m in _DATE_RE.finditer(text):
            month = _MONTHS.get(m["month"].lower())
            if month is None:
                continue
            try:
                found.append((date(int(m["year"]), month, int(m["day"])), text))
            except ValueError:
                continue
    return found


def _pick(found: list[tuple[date, str]], today: date) -> tuple[date, str] | None:
    """The earliest date on or after ``today``, else the latest (as ``parse_deadline``)."""
    if not found:
        return None
    upcoming = [f for f in found if f[0] >= today]
    return min(upcoming, key=lambda f: f[0]) if upcoming else max(found, key=lambda f: f[0])


def _row_links(page_url: str, cell: LexborNode) -> list[tuple[str, str]]:
    links: list[tuple[str, str]] = []
    for a in cell.css("a[href]"):
        target = urljoin(page_url, (a.attributes.get("href") or "").strip())
        if urlsplit(target).scheme in ("http", "https"):
            # "National Labs (Argonne," and "Fermi)" name "Argonne" and "Fermi"
            text = _norm_text(a.text()).rsplit("(", 1)[-1]
            links.append((text.strip(" ,()[]"), target))
    return links


def _parse_table_items(html: str, source: Source, hint: str, today: date) -> list[Opportunity]:
    """One item per program row of each key-dates table matched by ``hint``.

    The header row names the columns; the first one whose name contains "deadline" holds the
    dates (the earliest upcoming one wins, e.g. a priority deadline). A row's name is its first
    cell; its link is the item's own page (a cell with several links gives one item per link,
    titled "name: link text"). Rows without a link are grouped under the heading above their
    table (e.g. the cycles of one grant). Tables without a deadline column are ignored.
    """
    try:
        tree = LexborHTMLParser(html)
        nodes = tree.css(f"h1, h2, h3, h4, {hint}")
    except SelectolaxError as exc:
        raise SourceFailure(f"cannot parse {source.url}: {exc}") from exc
    rows: dict[str, tuple[str | None, list[tuple[date, str]]]] = {}
    heading: str | None = None
    for node in nodes:
        if not node.css_matches(hint):
            heading = _norm_text(node.text()) or heading
            continue
        trs = node.css("tr")
        header = [_norm_text(c.text()).lower() for c in trs[0].css("th")] if trs else []
        column = next((i for i, name in enumerate(header) if "deadline" in name), None)
        if column is None:
            continue
        for tr in trs[1:]:
            cells = tr.css("td")
            name = _norm_text(cells[0].text(separator=" ")) if cells else ""
            if not name or len(cells) <= column:
                continue
            found = [
                (when, f"{name}, {header[column].title()}: {text}")
                for when, text in _cell_dates(cells[column])
            ]
            links = _row_links(source.url, cells[0])
            targets: list[tuple[str, str | None]]
            if len(links) > 1:
                targets = [(f"{name}: {text}", url) for text, url in links]
            elif links:
                targets = [(name, links[0][1])]
            else:
                targets = [(heading or name, None)]
            for title, url in targets:
                rows.setdefault(title, (url, []))[1].extend(found)
    items: list[Opportunity] = []
    for title, (url, dates) in rows.items():
        picked = _pick(dates, today)
        deadline = picked[0] if picked else None
        items.append(
            make_opportunity(
                id=opportunity_id(
                    source.kind,
                    title,
                    date=deadline,
                    key_url=url,
                    scope=None if url else canonical_url(source.url),
                ),
                type=source.kind,
                title=title,
                today=today,
                source_urls=(url or source.url,),
                deadline=deadline,
                deadline_kind=DeadlineKind.REAL if picked else DeadlineKind.NONE,
                evidence_quote=picked[1] if picked else None,
                fields=source.fields,
                sources=(source.name,),
                general=source.general,
            )
        )
    if not items:
        raise SourceFailure(f"no key-dates table matched {hint!r} on {source.url}")
    return items


def _parse_items(html: str, source: Source, hint: str, today: date) -> list[Opportunity]:
    if source.layout == "table":
        return _parse_table_items(html, source, hint, today)
    try:
        tree = LexborHTMLParser(html)
        headings = tree.css(hint)
    except SelectolaxError as exc:
        raise SourceFailure(f"cannot parse {source.url}: {exc}") from exc
    parsed: list[tuple[str, str, tuple[date, str, DeadlineKind] | None, str, str | None]] = []
    forms: dict[str, str] = {}  # title -> where to apply
    for heading in headings:
        # "Travel Grant:" before its text
        title, note = _heading_note(_norm_text(heading.text()).rstrip(" :|"))
        if not title:
            continue
        body = _item_nodes(heading, hint)
        text = _norm_text(" ".join(node.text(separator=" ") for node in body))
        if source.links == "heading":
            url = _heading_url(source.url, heading)
            if _FORM_SITES.fullmatch(urlsplit(url).hostname or ""):
                forms.setdefault(title, url)
                url = source.url
        else:
            url = _item_url(source.url, heading, body)
        noted = _next_deadline(deadline_mentions(note or "", _NOTE_DEADLINE_RE), today)
        parsed.append((title, url, noted or parse_deadline(text, today), text, note))
    url_counts = Counter(p[1] for p in parsed)
    items: list[Opportunity] = []
    for title, url, found, text, note in parsed:
        # Only a link that belongs to this item alone identifies it: not the listing page
        # (fallback) and not a link shared by several headings (e.g. one "Apply" portal).
        own_page = url != source.url and url_counts[url] == 1
        deadline = found[0] if found else None
        item = make_opportunity(
            id=opportunity_id(
                source.kind,
                title,
                date=deadline,
                key_url=url if own_page else None,
                scope=canonical_url(source.url),  # used only when there is no own page
            ),
            type=source.kind,
            title=title,
            today=today,
            source_urls=(url,),
            deadline=deadline,
            deadline_kind=found[2] if found else DeadlineKind.NONE,
            evidence_quote=found[1] if found else None,
            fields=source.fields,
            restrictions=eligibility_tags(text),
            sources=(source.name,),
            general=source.general,
        )
        form = forms.get(title)
        items.append(
            replace(item, description=note, apply_url=form, apply_source="page" if form else None)
        )
    if not items:
        raise SourceFailure(f"no items matched {hint!r} on {source.url}")
    return items


def _parse_pages(
    pages: Mapping[str, str], source: Source, hint: str, today: date
) -> list[Opportunity]:
    """Items of every page (each parsed as its own listing); fails only when none has any."""
    found: list[Opportunity] = []
    problem: SourceFailure | None = None
    for url, html in pages.items():
        try:
            found += _parse_items(html, replace(source, url=url), hint, today)
        except SourceFailure as exc:
            problem = exc
    if not found and problem is not None:
        raise problem
    return found


SKIP_REASONS = ("needs_ai", "manual", "gated")


def _skip_reason(source: Source) -> str | None:
    """Why an opportunity source is not fetched here: "gated" (login; check by hand),
    "manual" (automation forbidden; the AI step may read it), "needs_ai" (no deterministic
    selector). None means the page is parsed."""
    if source.gated:
        return "gated"
    if source.automation != "auto":
        return "manual"
    if source.selector_hint is None:
        return "needs_ai"
    return None


def collect_public(
    client: httpx.Client,
    sources: list[Source],
    today: date,
    *,
    delay: float = DEFAULT_DELAY,
    browser: BrowserReader | None = None,
) -> tuple[list[Opportunity], list[str], list[tuple[str, str]]]:
    """Parse opportunity pages.

    Returns ``(items, failed, skipped)``: every parsed item (duplicates included; dedup is
    ``merge_duplicates``'s job), the names of sources that failed or were blocked by
    robots.txt, and ``(name, reason)`` for each source not fetched, with reason in
    SKIP_REASONS. One failing source never stops the others; the log tells robots blocks
    ("robots.txt disallows") from fetch failures ("fetch failed"). Faculty directories
    (``kind == LAB``) belong to ``enrich_contacts`` and are neither fetched nor reported here.
    Browser sources that ``browser`` read this run are parsed from the rendered page (or left
    to the AI step, "needs_ai", when they have no selector); unread ones are skipped as usual.
    A source with pages taken from a copy (a Wayback Machine snapshot, or a page the user saved)
    is parsed as of the oldest copy's date and its items are marked (``models.from_snapshot``). A browser source with a listing
    ``adapter`` is parsed from every page read for it; when no page gives an item it goes to
    the AI step ("needs_ai").
    """
    from atelier.collectors.devpost import API_PARSERS as devpost_parsers
    from atelier.collectors.ea_board import API_PARSERS as ea_board_parsers
    from atelier.collectors.eighty_k import API_PARSERS as eighty_k_parsers
    from atelier.collectors.listings import LISTING_ADAPTERS as listing_parsers
    from atelier.collectors.mlh import API_PARSERS as mlh_parsers
    from atelier.collectors.nsf_reu import API_PARSERS as nsf_parsers

    api_parsers = {
        **devpost_parsers,
        **nsf_parsers,
        **eighty_k_parsers,
        **ea_board_parsers,
        **mlh_parsers,
    }
    fetcher = Fetcher(client, delay)
    items: list[Opportunity] = []
    failed: list[str] = []
    skipped: list[tuple[str, str]] = []
    for source in sources:
        if source.kind is OppType.LAB:
            continue
        if source.adapter in API_ADAPTERS and not source.gated:
            try:
                items.extend(api_parsers[source.adapter](fetcher, source, today))
            except RobotsDisallowed:  # already logged by the fetcher
                failed.append(source.name)
            except SourceFailure as exc:
                log.warning("%s: fetch failed: %s", source.name, exc)
                failed.append(source.name)
            except Exception:
                # One adapter must never take down the others (a hostile or odd response).
                log.exception("%s: adapter crashed; source marked failed", source.name)
                failed.append(source.name)
            continue
        read: Callable[[str, str], str] = fetcher.text
        taken: date | None = None
        saved = False
        if browser is not None and browser.readable(source):
            reason, read = None, browser.text
            taken = browser.oldest_snapshot(source.name)
            saved = browser.from_saved(source.name)
            if source.adapter in listing_parsers:
                listed = listing_parsers[source.adapter](browser.pages(source.name), source, today)
                if taken is not None:
                    listed = [from_snapshot(i, taken, today, saved=saved) for i in listed]
                items.extend(listed)
                if not listed:
                    skipped.append((source.name, "needs_ai"))
                continue
        else:
            reason = _skip_reason(source)
        if reason is not None or source.selector_hint is None:
            skipped.append((source.name, reason or "needs_ai"))
            continue
        try:
            rendered = browser.pages(source.name) if read is not fetcher.text and browser else {}
            if rendered and source.url not in rendered:  # copies the user saved, own URLs
                found = _parse_pages(rendered, source, source.selector_hint, taken or today)
            else:
                html = read(source.name, source.url)
                found = _parse_items(html, source, source.selector_hint, taken or today)
            if taken is not None:  # a copy: parsed as of its date, unconfirmed
                found = [from_snapshot(i, taken, today, saved=saved) for i in found]
            items.extend(found)
        except RobotsDisallowed:  # already logged by the fetcher
            failed.append(source.name)
        except SourceFailure as exc:
            log.warning("%s: fetch failed: %s", source.name, exc)
            failed.append(source.name)
    return items, failed, skipped


# ---- contact enrichment -------------------------------------------------------------


@dataclass(frozen=True)
class _Person:
    name: str
    url: str
    email: str | None  # a card email that already passed the name check
    card_text: str
    source: Source


def _name_key(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", ascii_only.casefold()).split())


def _mailto(node: LexborNode | LexborHTMLParser) -> list[str]:
    emails: list[str] = []
    for link in node.css('a[href^="mailto:"]'):
        address = (link.attributes.get("href") or "")[len("mailto:") :].split("?")[0].strip()
        if "@" in address:
            emails.append(address.lower())
    return emails


def _directory(source: Source, fetcher: Fetcher) -> list[_Person]:
    parts = (source.selector_hint or "").split("::")
    if len(parts) != 3:
        return []
    card_sel, name_sel, link_sel = (p.strip() for p in parts)
    try:
        tree = LexborHTMLParser(fetcher.text(source.name, source.url))
        cards = tree.css(card_sel)
    except SourceFailure as exc:
        if not isinstance(exc, RobotsDisallowed):  # that case is logged by the fetcher
            log.warning("%s: fetch failed: %s", source.name, exc)
        return []
    except SelectolaxError as exc:  # bad selector in the registry
        log.warning("%s: cannot parse directory: %s", source.name, exc)
        return []
    people: list[_Person] = []
    for card in cards:
        name_node = card.css_first(name_sel)
        link_node = card.css_first(link_sel)
        href = link_node.attributes.get("href") if link_node is not None else None
        if name_node is None or not href or not _norm_text(name_node.text()):
            continue
        name = _norm_text(name_node.text())
        emails = {e for e in _mailto(card) if _belongs_to(e, name)}
        people.append(
            _Person(
                name,
                urljoin(source.url, href.strip()),
                next(iter(emails)) if len(emails) == 1 else None,
                _norm_text(card.text(separator=" ")),
                source,
            )
        )
    return people


def _belongs_to(email: str, name: str) -> bool:
    """The address's local part must contain the person's first or last name."""
    local = re.sub(r"[^a-z]", "", email.split("@")[0])
    tokens = _name_key(name).split()
    return any(len(t) >= 3 and t in local for t in (tokens[0], tokens[-1]))


def _profile(person: _Person, fetcher: Fetcher) -> tuple[str, str | None] | None:
    """Text and own public email of the person's page (same host as the directory only)."""
    if urlsplit(person.url).netloc != urlsplit(person.source.url).netloc:
        return None
    try:
        html = fetcher.text(person.source.name, person.url)
    except SourceFailure as exc:
        if not isinstance(exc, RobotsDisallowed):
            log.warning("%s: profile fetch failed: %s", person.source.name, exc)
        return None
    tree = LexborHTMLParser(html)
    own = {e for e in _mailto(tree) if _belongs_to(e, person.name)}
    text = page_text(html)
    return text, next(iter(own)) if len(own) == 1 else None


# Words that say nothing about a person's topic: academic boilerplate plus English stopwords.
# They never count as keywords, whether they come from fields or from work titles.
_GENERIC_WORDS = frozenset(
    """
    research researcher researchers university chicago uchicago department departments school
    college institute center centre program programme lab labs laboratory group professor
    faculty student students phd postdoc science sciences scientific study studies theory
    theoretical applied application applications method methods model models modeling modelling
    data system systems new novel using based toward towards analysis approach approaches
    overview introduction review education interests interest work project projects
    a about above after again all also an and any are as at be because been before being below
    between both but by can did do does doing down during each few for from further had has have
    having he her here hers him his how i if in into is it its just me more most my no nor not of
    off on once only or other our out over own same she should so some such than that the their
    them then there these they this those through to too under until up very was we were what
    when where which while who whom why will with within without would you your
    """.split()  # noqa: SIM905
)


def _keywords(item: Opportunity) -> set[str]:
    """Lower-case topical phrases/words describing the person's research.

    item.fields give a phrase (if it has at least one non-generic word) plus its non-generic
    words of 4+ letters; recent work titles give non-generic words of 6+ letters.
    """
    words: set[str] = set()
    for field in item.fields:
        parts = _name_key(field).split()
        topical = [w for w in parts if w not in _GENERIC_WORDS]
        if topical:
            words.add(" ".join(parts))
            words.update(w for w in topical if len(w) >= 4)
    for title in item.recent_works:
        words.update(w for w in _name_key(title).split() if len(w) >= 6 and w not in _GENERIC_WORDS)
    return words


def _corroborates(keywords: set[str], text: str) -> bool:
    """Whole-word, case-insensitive match of any keyword in ``text``."""
    haystack = f" {_name_key(text)} "
    return any(f" {k} " in haystack for k in keywords)


def _contact_email(person: _Person, item: Opportunity, fetcher: Fetcher) -> str | None:
    """Attach an email only when the card or profile text shares research keywords with the
    item, so a same-named faculty member is not mistaken for an unrelated author."""
    keywords = _keywords(item)
    if not keywords:
        return None
    email, text = person.email, person.card_text
    if not (email and _corroborates(keywords, text)):
        profile = _profile(person, fetcher)
        if profile is not None:
            text = f"{text} {profile[0]}"
            email = email or profile[1]
    return email if email and _corroborates(keywords, text) else None


def _needs_contact(item: Opportunity) -> bool:
    return (
        item.type is OppType.LAB
        and item.contact_name is None
        and item.contact_url is None
        and item.contact_email is None
    )


def enrich_contacts(
    client: httpx.Client,
    items: list[Opportunity],
    sources: list[Source],
    *,
    delay: float = DEFAULT_DELAY,
) -> list[Opportunity]:
    """Add contact_name/url/email to people (LAB) by exact name match in faculty directories.

    Only names that match exactly one directory entry (case, accents and punctuation ignored)
    are enriched with name and page. An email is added only when it is printed publicly on the
    directory card or the person's own page, its local part contains their first or last name,
    and the card/page text shares a keyword (whole word) with ``item.fields``/``recent_works``
    (corroboration against same-name collisions); nothing is guessed. A matched item gets
    ``in_directory=True`` and is re-keyed by its contact page (id contract in models.py).
    Unmatched, ambiguous or failing lookups return the item unchanged; no item is ever dropped.
    ``sources`` is the loaded registry (the caller passes it; no path is assumed).
    """
    if not any(_needs_contact(i) for i in items):
        return list(items)
    directories = [
        s
        for s in sources
        if s.kind is OppType.LAB and s.automation == "auto" and not s.gated and s.selector_hint
    ]
    fetcher = Fetcher(client, delay)
    index: dict[str, list[_Person]] = {}
    for source in directories:
        for person in _directory(source, fetcher):
            index.setdefault(_name_key(person.name), []).append(person)
    result: list[Opportunity] = []
    for item in items:
        matches = index.get(_name_key(item.title), []) if _needs_contact(item) else []
        if len({m.url for m in matches}) != 1:  # none, or ambiguous: never guess
            result.append(item)
            continue
        person = matches[0]
        email = _contact_email(person, item, fetcher)
        result.append(
            replace(
                item,
                # a lab with a known contact page is keyed by it (models.py id contract)
                id=make_id(item.title, key_url=person.url),
                contact_name=person.name,
                contact_url=person.url,
                contact_email=email,
                in_directory=True,
            )
        )
    return result
