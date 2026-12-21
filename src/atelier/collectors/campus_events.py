"""Upcoming campus and student-club events that match your interests (no sign-in anywhere).

Three kinds of source, each its own source name (a failed one keeps last run's events):

* the UChicago events calendar (events.uchicago.edu): the very records the talks collector
  read (``talks.read_calendar``; the feed is fetched once per run and shared);
* Blueprint (blueprint.uchicago.edu, Campus Labs Engage, where registered student
  organizations post events): its public RSS feed ``/events.rss`` (robots.txt disallows only
  ``/api/`` and ``/engage/``, checked 2026-12-20). The feed lists public events in a rolling
  7-day window, so it fills the "soon" end; members-only events need a sign-in and are not read;
* iCal calendars named in the events config (``[[calendar]]``): a club's public Luma calendar
  (``https://api.lu.ma/ics/get?entity=calendar&id=cal-...``) or any iCal URL you paste into
  your private copy (``local/events.toml``). Fetched politely like every page: robots.txt is
  honoured, so Google Calendar's public iCal links (robots.txt: ``Disallow: /``) are refused.
  Recurrence rules are not expanded: a repeating event counts once, on its first date.

The rules (``events.example.toml``; your copy ``local/events.toml`` replaces it) say what is
dropped and how an event is labelled; your interests come from the same places as the fit
(``local/fit.toml`` interests and ``profile.toml`` include_fields, plus the config's own
``interests``), matched with the search index's whole-word rules (``search_index.normalize``
and ``variants``) over the title, host and description:

1. drop when every category is on the drop list ("Exhibitions", "Religious and Spiritual";
   "Arts" plus "Research" stays), the host is ("Court Theatre"), or a title word is ("thesis
   defense", "grand rounds"), and when the event is further ahead than ``window_days``;
2. label it with the first ``[[campus_events.types]]`` whose keyword is in the title, else by
   its category (``type_labels``), else by a keyword in the host's name, then in the
   description, else "event";
3. keep it when an interest is in the title or host (or ``body_min_hits`` different ones in the
   description alone), when a type marked ``always`` matches the title or host (fellowship info
   sessions, hackathons, research and career fairs, study abroad), or when it comes from a
   calendar marked ``keep_all`` (a club you follow).

An event already in the list (a talk by a swept person, a catalogue or AISafety.com event: same
link, or the same day and the same title, one containing the other) is not added again, and an
event listed by several sources or groups is one item.
"""

import html
import logging
import re
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from atelier.collectors import talks
from atelier.collectors.fetch import page_text
from atelier.models import (
    Coverage,
    CoverageStatus,
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    make_id,
    make_opportunity,
)
from atelier.netguard import public_url
from atelier.search_index import normalize, variants

log = logging.getLogger(__name__)
CALENDAR_SOURCE = "UChicago campus events"
CALENDAR_HOME = talks.HOME
BLUEPRINT_SOURCE = "Blueprint student-organization events"
BLUEPRINT_RSS = "https://blueprint.uchicago.edu/events.rss"
BLUEPRINT_HOME = "https://blueprint.uchicago.edu/events"
CLUB_PREFIX = "Club calendar: "
CATEGORY = "campus_event"  # ``Opportunity.category`` of every item made here (the site reads it)
CHICAGO = ZoneInfo("America/Chicago")
SNIPPET = 240
MAX_TERMS = 400
MAX_CALENDARS = 30
MAX_ICAL_LINES = (
    200_000  # raw lines read from one calendar; the rest are ignored (feeds are <= 5 MB)
)
MAX_ICAL_EVENTS = 5_000  # VEVENT blocks read from one calendar; the rest are ignored
_SLUG = re.compile(r"[a-z][a-z0-9_]{0,19}")
_URL = re.compile(r"https?://[^\s<>\"']+")


# ---- configuration ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TypeRule:
    """``[[campus_events.types]]``: the slug shown as the event's type ("info_session" reads
    "info session"), the title words that give it, and whether such an event is always kept."""

    slug: str
    keywords: tuple[str, ...]
    always: bool = False


@dataclass(frozen=True)
class Calendar:
    """``[[calendar]]``: an iCal feed (https) with its display name, an optional page for
    people (the link when an event has none) and ``keep_all`` (every event, no interest check)."""

    name: str
    url: str
    page: str | None = None
    keep_all: bool = False

    @property
    def source(self) -> str:
        return CLUB_PREFIX + self.name


@dataclass(frozen=True)
class EventRules:
    window_days: int = 60
    body_min_hits: int = 2
    interests: tuple[str, ...] = ()
    drop_types: tuple[str, ...] = ()
    drop_groups: tuple[str, ...] = ()
    drop_words: tuple[str, ...] = ()
    type_labels: tuple[tuple[str, str], ...] = ()
    types: tuple[TypeRule, ...] = ()
    blueprint: bool = False
    calendars: tuple[Calendar, ...] = ()


def _texts(raw: Mapping[str, Any], key: str, what: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{what}: {key} must be a list of text")
    return tuple(v.strip() for v in value if v.strip())


def _flag(raw: Mapping[str, Any], key: str, what: str) -> bool:
    value = raw.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"{what}: {key} must be true or false")  # noqa: TRY004
    return value


def _https(value: object, what: str) -> str:
    if (
        not isinstance(value, str)
        or urlsplit(value).scheme != "https"
        or not urlsplit(value).hostname
    ):
        raise ValueError(f"{what} must be an https URL")
    return value


def _slug(value: object, what: str) -> str:
    if not isinstance(value, str) or not _SLUG.fullmatch(value):
        raise ValueError(f"{what} must be a short snake_case slug")
    return value


def _types(raw: object) -> tuple[TypeRule, ...]:
    if not isinstance(raw, list):
        raise ValueError("campus_events: types must be an array of tables")  # noqa: TRY004
    out: list[TypeRule] = []
    for n, spec in enumerate(raw, 1):
        what = f"campus_events.types #{n}"
        if not isinstance(spec, dict):
            raise ValueError(f"{what} must be a table")  # noqa: TRY004
        keywords = _texts(spec, "keywords", what)
        if not keywords:
            raise ValueError(f"{what}: keywords are required")
        out.append(
            TypeRule(_slug(spec.get("slug"), f"{what} slug"), keywords, _flag(spec, "always", what))
        )
    return tuple(out)


def _labels(raw: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, dict):
        raise ValueError("campus_events: type_labels must be a table")  # noqa: TRY004
    return tuple(
        (key.strip().casefold(), _slug(value, f"campus_events.type_labels {key!r}"))
        for key, value in raw.items()
    )


def _calendars(raw: object) -> tuple[Calendar, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_CALENDARS:
        raise ValueError(f"calendar must be an array of at most {MAX_CALENDARS} tables")
    out: list[Calendar] = []
    for n, spec in enumerate(raw, 1):
        what = f"calendar #{n}"
        if not isinstance(spec, dict):
            raise ValueError(f"{what} must be a table")  # noqa: TRY004
        name = spec.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError(f"{what}: name is required (at most 80 characters)")
        page = spec.get("page")
        out.append(
            Calendar(
                name.strip(),
                _https(spec.get("url"), f"{what} url"),
                None if page is None else _https(page, f"{what} page"),
                _flag(spec, "keep_all", what),
            )
        )
    if len({c.name for c in out}) < len(out):
        raise ValueError("calendar: two calendars share a name")
    return tuple(out)


def load_rules(path: Path) -> EventRules:
    """Read and validate an events config. Raises OSError (unreadable) or ValueError."""
    with path.open("rb") as fh:
        try:
            raw = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    spec: Any = raw.get("campus_events", {})
    if not isinstance(spec, dict):
        raise ValueError("campus_events must be a table")  # noqa: TRY004
    what = "campus_events"
    window = spec.get("window_days", EventRules.window_days)
    if (
        isinstance(window, bool)
        or not isinstance(window, int)
        or not 1 <= window <= talks.WINDOW_DAYS
    ):
        raise ValueError(
            f"{what}: window_days must be a whole number from 1 to {talks.WINDOW_DAYS}"
        )
    body = spec.get("body_min_hits", EventRules.body_min_hits)
    if isinstance(body, bool) or not isinstance(body, int) or not 1 <= body <= 10:
        raise ValueError(f"{what}: body_min_hits must be a whole number from 1 to 10")
    interests = _texts(spec, "interests", what)
    if len(interests) > MAX_TERMS:
        raise ValueError(f"{what}: at most {MAX_TERMS} interests")
    blueprint: Any = raw.get("blueprint", {})
    if not isinstance(blueprint, dict):
        raise ValueError("blueprint must be a table")  # noqa: TRY004
    return EventRules(
        window_days=window,
        body_min_hits=body,
        interests=interests,
        drop_types=tuple(t.casefold() for t in _texts(spec, "drop_types", what)),
        drop_groups=tuple(g.casefold() for g in _texts(spec, "drop_groups", what)),
        drop_words=_texts(spec, "drop_words", what),
        type_labels=_labels(spec.get("type_labels", {})),
        types=_types(spec.get("types", [])),
        blueprint=_flag(blueprint, "enabled", "blueprint"),
        calendars=_calendars(raw.get("calendar", [])),
    )


def rules_file(local: Path, example: Path) -> Path | None:
    """Your copy when there is one, else the shipped example, else None (no rules)."""
    return next((p for p in (local, example) if p.is_file()), None)


# ---- listings from each source ----------------------------------------------------------------


@dataclass(frozen=True)
class Listing:
    """One event from any source, ``when`` as the calendar shows it ("4:00pm", "all day")."""

    key: str  # stable identity within its source (record id, event link or iCal UID)
    source: str
    title: str
    url: str
    day: date
    when: str
    venue: str | None = None
    host: str | None = None
    text: str = ""
    categories: tuple[str, ...] = ()
    keep_all: bool = False


def _clock(moment: datetime) -> str:
    local = moment.astimezone(CHICAGO)
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d}{'am' if local.hour < 12 else 'pm'}"


def from_calendar(events: Iterable[talks.Event]) -> list[Listing]:
    """The events calendar's records as listings (its event types are the categories)."""
    return [
        Listing(
            key=f"uchicago {e.record_id}",
            source=CALENDAR_SOURCE,
            title=e.title,
            url=e.url,
            day=e.day,
            when=e.when,
            venue=e.venue,
            host=e.group,
            text=e.text,
            categories=e.types,
        )
        for e in events
    ]


def _safe_xml(text: str, what: str) -> ET.Element:
    """Parse a feed, refusing DTDs and entity declarations (no expansion tricks)."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise SourceFailure(f"{what}: a DTD in the feed is refused")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise SourceFailure(f"{what}: unreadable feed: {exc}") from exc


def _clean(value: str | None) -> str:
    return " ".join(html.unescape(value or "").split())


def _web(url: str | None) -> str | None:
    """The link when it is a public web page (no private or local address), else None."""
    return url if url and public_url(url) else None


def parse_engage_rss(text: str) -> list[Listing]:
    """Blueprint's RSS (Campus Labs Engage): every item with a title, a web link and a start;
    the start (GMT) is shown in Chicago time. Raises SourceFailure when it is not RSS."""
    root = _safe_xml(text, BLUEPRINT_SOURCE)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise SourceFailure(f"{BLUEPRINT_SOURCE}: not an RSS feed")
    out: list[Listing] = []
    for item in channel.iter("item"):
        title, link = _clean(item.findtext("title")), _web(item.findtext("link"))
        start = item.findtext("{events}start")
        if not title or link is None or not start:
            continue
        try:
            moment = parsedate_to_datetime(start)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            day, when = moment.astimezone(CHICAGO).date(), _clock(moment)
        except (TypeError, ValueError, OverflowError):  # unreadable or out-of-range date
            continue
        if (item.findtext("{events}status") or "").casefold() == "cancelled":
            continue
        body = page_text(f"<body>{item.findtext('description') or ''}</body>")
        out.append(
            Listing(
                key=link,
                source=BLUEPRINT_SOURCE,
                title=title,
                url=link,
                day=day,
                when=when,
                venue=_clean(item.findtext("{events}location")) or None,
                host=_clean(item.findtext("{events}host")) or None,
                text=body.removeprefix(title).strip(),
                categories=tuple(c for c in (_clean(x.text) for x in item.iter("category")) if c),
            )
        )
    return out


def _unfold(text: str) -> list[str]:
    """Logical lines (RFC 5545 folding undone). Pieces are joined once at the end, so a feed of
    millions of continuation lines is linear; only the first MAX_ICAL_LINES raw lines count."""
    pieces: list[list[str]] = []
    raws = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for raw in raws[:MAX_ICAL_LINES]:
        if raw[:1] in (" ", "\t") and pieces:
            pieces[-1].append(raw[1:])
        elif raw:
            pieces.append([raw])
    return ["".join(p) for p in pieces]


def _ical_text(value: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m[1] in "nN" else m[1], value)


def _property(line: str) -> tuple[str, dict[str, str], str]:
    head, _, value = line.partition(":")
    name, *params = head.split(";")
    found = {}
    for p in params:
        key, _, val = p.partition("=")
        found[key.upper()] = val.strip('"')
    return name.upper(), found, value


def _start(value: str, params: Mapping[str, str]) -> tuple[date, str] | None:
    """(day in Chicago, time text) of a DTSTART, or None when unreadable."""
    try:
        if params.get("VALUE") == "DATE" or len(value) == 8:
            return datetime.strptime(value, "%Y%m%d").date(), "all day"
        moment = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    if value.endswith("Z"):
        zone: ZoneInfo = ZoneInfo("UTC")
    else:
        try:
            zone = ZoneInfo(params.get("TZID") or "America/Chicago")
        except (ZoneInfoNotFoundError, ValueError):
            zone = CHICAGO
    try:
        local = moment.replace(tzinfo=zone).astimezone(CHICAGO)
    except (OverflowError, ValueError):  # year 1 or 9999 in UTC: out of range in Chicago
        return None
    return local.date(), _clock(local)


def parse_ical(text: str, calendar: Calendar) -> list[Listing]:
    """The events of an iCal feed (cancelled ones and ones without a title or start left out);
    the link is the event's URL, else the first link in its description, else the calendar's
    page. Raises SourceFailure when it is not a calendar."""
    lines = _unfold(text)
    if not lines or lines[0].strip().upper() != "BEGIN:VCALENDAR":
        raise SourceFailure(f"{calendar.source}: not an iCal calendar")
    out: list[Listing] = []
    event: dict[str, tuple[dict[str, str], str]] | None = None
    blocks = 0
    for line in lines:
        name, params, value = _property(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            blocks += 1
            if blocks > MAX_ICAL_EVENTS:
                break
            event = {}
        elif name == "END" and value.upper() == "VEVENT" and event is not None:
            listing = _ical_listing(event, calendar)
            if listing is not None:
                out.append(listing)
            event = None
        elif event is not None and name not in event:
            event[name] = (params, value)
    return out


def _ical_listing(
    event: Mapping[str, tuple[dict[str, str], str]], calendar: Calendar
) -> Listing | None:
    def text(key: str) -> str:
        return _ical_text(event[key][1]).strip() if key in event else ""

    title = " ".join(text("SUMMARY").split())
    start = _start(event["DTSTART"][1], event["DTSTART"][0]) if "DTSTART" in event else None
    if not title or start is None or text("STATUS").upper() == "CANCELLED":
        return None
    body = text("DESCRIPTION")
    linked = _URL.search(body)
    url = _web(text("URL")) or _web(linked[0] if linked else None) or calendar.page or calendar.url
    return Listing(
        key=text("UID") or f"{title} {start[0].isoformat()}",
        source=calendar.source,
        title=title,
        url=url,
        day=start[0],
        when=start[1],
        venue=" ".join(text("LOCATION").split()) or None,
        host=calendar.name,
        text=" ".join(_URL.sub("", body).replace("Get up-to-date information at:", "").split()),
        keep_all=calendar.keep_all,
    )


# ---- relevance --------------------------------------------------------------------------------


def interest_terms(*groups: Iterable[str]) -> tuple[str, ...]:
    """The normalised interest terms of every group, first occurrence kept, capped."""
    out = dict.fromkeys(n for g in groups for t in g if (n := normalize(t)))
    return tuple(out)[:MAX_TERMS]


def _hits(terms: Iterable[str], text: str) -> list[str]:
    padded = f" {text} "
    return [t for t in terms if any(f" {v} " in padded for v in variants(t))]


@dataclass(frozen=True)
class Verdict:
    keep: bool
    slug: str
    why: str  # the matched interests, "always listed", "a calendar you follow", or why dropped


def judge(listing: Listing, rules: EventRules, terms: tuple[str, ...]) -> Verdict:
    """Drop, label and keep (see the module doc)."""
    title, host = normalize(listing.title), normalize(listing.host or "")
    body = normalize(listing.text)
    cats = [c.casefold() for c in listing.categories]
    group = (listing.host or "").casefold()
    dropped = (
        (cats[0] if cats and all(c in rules.drop_types for c in cats) else None)
        or (group if group in rules.drop_groups else None)
        or next(iter(_hits(rules.drop_words, title)), None)
    )
    labels = dict(rules.type_labels)
    named = f"{title} | {host}"

    def first(text: str) -> TypeRule | None:
        return next((r for r in rules.types if _hits(r.keywords, text)), None)

    by_title, by_host, by_body = first(title), first(host), first(body)
    by_label = next((labels[c] for c in cats if c in labels), None)
    slug = next(
        s
        for s in (
            by_title.slug if by_title else None,
            by_label,
            by_host.slug if by_host else None,
            by_body.slug if by_body else None,
            "event",
        )
        if s
    )
    always = next((r for r in (by_title, by_host) if r is not None and r.always), None)
    if dropped:
        return Verdict(False, slug, f"dropped: {dropped}")
    if listing.keep_all:
        return Verdict(True, slug, "a calendar you follow")
    matched = _hits(terms, named)
    in_body = [t for t in _hits(terms, body) if t not in matched]
    if matched or len(in_body) >= rules.body_min_hits:
        return Verdict(True, slug, "interests: " + ", ".join((matched + in_body)[:3]))
    if always is not None:
        return Verdict(True, slug, "always listed: " + always.slug.replace("_", " "))
    return Verdict(False, slug, "no interest matched")


# ---- items ------------------------------------------------------------------------------------


def _title_key(title: str) -> str:
    return normalize(title)


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return len(short) >= 8 and f" {short} " in f" {long} "


def _known_index(known: Iterable[Opportunity]) -> tuple[set[str], dict[date, list[str]]]:
    urls: set[str] = set()
    titles: dict[date, list[str]] = {}
    for item in known:
        if item.type is not OppType.EVENT:
            continue
        urls.update(u.rstrip("/") for u in item.source_urls)
        if item.deadline is not None:
            titles.setdefault(item.deadline, []).append(_title_key(item.title))
    return urls, titles


def _snippet(text: str) -> str:
    return text if len(text) <= SNIPPET else text[:SNIPPET].rsplit(" ", 1)[0] + "…"


def _item(listing: Listing, verdict: Verdict, today: date, later: int = 0) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title=listing.title,
        today=today,
        id=make_id(f"campus event {listing.source} {listing.key}", date=listing.day),
        source_urls=(listing.url,),
        deadline=listing.day,
        deadline_kind=DeadlineKind.REAL,
        sources=(listing.source,),
    )
    again = f"also on {later} later date{'s' if later > 1 else ''}" if later else ""
    parts = (listing.when, listing.venue, again, verdict.why, _snippet(listing.text))
    return replace(
        item,
        category=CATEGORY,
        opp_type=verdict.slug,
        organisation=listing.host,
        description=" · ".join(p for p in parts if p),
        verified=today.isoformat(),
    )


@dataclass
class Tally:
    """Per source: listings read, kept, and already known (for the coverage note)."""

    read: dict[str, int] = field(default_factory=dict)
    kept: dict[str, int] = field(default_factory=dict)
    known: dict[str, int] = field(default_factory=dict)

    def add(self, what: dict[str, int], source: str) -> None:
        what[source] = what.get(source, 0) + 1


def event_items(
    listings: Iterable[Listing],
    rules: EventRules,
    terms: tuple[str, ...],
    today: date,
    *,
    known: Iterable[Opportunity] = (),
    tally: Tally | None = None,
) -> list[Opportunity]:
    """One item per kept upcoming listing within the window, ordered by date then title. A
    listing already known (``known`` events: same link, or same day and title) is skipped; a
    title listed again (another source or group, or a later date of a series or a multi-day
    workshop) is folded into its first occurrence, which says how many more dates it has."""
    tally = tally if tally is not None else Tally()
    urls, titles = _known_index(known)
    last = today + timedelta(days=rules.window_days)
    first: dict[str, tuple[Listing, Verdict]] = {}
    more: dict[str, set[date]] = {}
    for listing in sorted(listings, key=lambda x: (x.day, x.when, x.title)):
        tally.add(tally.read, listing.source)
        if not today <= listing.day <= last:
            continue
        key = _title_key(listing.title)
        if listing.url.rstrip("/") in urls or any(
            _same(key, t) for t in titles.get(listing.day, [])
        ):
            tally.add(tally.known, listing.source)
            continue
        if key in first:
            if listing.day != first[key][0].day:
                more[key].add(listing.day)
            continue
        verdict = judge(listing, rules, terms)
        if verdict.keep:
            first[key], more[key] = (listing, verdict), set()
            tally.add(tally.kept, listing.source)
    out = [
        _item(listing, verdict, today, len(more[key])) for key, (listing, verdict) in first.items()
    ]
    return sorted(out, key=lambda i: (i.deadline or today, i.title))


@dataclass(frozen=True)
class EventsRead:
    """What one read produced: the items, a coverage row per source, the sources that failed
    (their last items are kept) and the sources read (their last items are replaced)."""

    items: list[Opportunity]
    coverage: list[Coverage]
    failed: list[str]
    read: frozenset[str]


def _note(tally: Tally, source: str, extra: str) -> tuple[CoverageStatus, str]:
    kept, read = tally.kept.get(source, 0), tally.read.get(source, 0)
    known = tally.known.get(source, 0)
    tail = f"; {known} already listed" if known else ""
    status: CoverageStatus = "ok" if kept else "empty"
    return status, f"{kept} of {read} events kept{tail} ({extra})"


def collect_events(
    fetch: Callable[[str, str], str],
    calendar_events: list[talks.Event] | None,
    rules: EventRules,
    terms: tuple[str, ...],
    today: date,
    *,
    known: Iterable[Opportunity] = (),
) -> EventsRead:
    """Every source of ``rules`` through ``fetch(source name, url)`` (the polite fetcher),
    plus the events calendar's records already read (None: that read failed). A source that
    fails is listed in ``failed`` and keeps nothing; the others still count."""
    listings: list[Listing] = []
    failed: list[str] = []
    sources: list[tuple[str, str, str]] = []  # (source, home, note detail)
    if calendar_events is None:
        failed.append(CALENDAR_SOURCE)
    else:
        listings += from_calendar(calendar_events)
        sources.append((CALENDAR_SOURCE, CALENDAR_HOME, f"next {rules.window_days} days"))
    readers: list[tuple[str, str, str, Callable[[str], list[Listing]]]] = []
    if rules.blueprint:
        readers.append((BLUEPRINT_SOURCE, BLUEPRINT_RSS, BLUEPRINT_HOME, parse_engage_rss))
    for cal in rules.calendars:
        readers.append((cal.source, cal.url, cal.page or cal.url, _ical_reader(cal)))
    for source, url, home, parse in readers:
        try:
            listings += parse(fetch(source, url))
        except SourceFailure:
            failed.append(source)
            continue
        except Exception:
            # An unexpected error in one feed must not fail the other calendars.
            log.exception("%s: unexpected error reading the feed; source marked failed", source)
            failed.append(source)
            continue
        sources.append((source, home, "public feed, no sign-in"))
    tally = Tally()
    items = event_items(listings, rules, terms, today, known=known, tally=tally)
    coverage = []
    for source, home, extra in sources:
        status, note = _note(tally, source, extra)
        coverage.append(Coverage(source, home, status, 0, note))
    return EventsRead(items, coverage, failed, frozenset(s for s, _, _ in sources))


def _ical_reader(cal: Calendar) -> Callable[[str], list[Listing]]:
    return lambda text: parse_ical(text, cal)


# ---- keeping the state tidy -------------------------------------------------------------------


def is_campus_event(item: Opportunity) -> bool:
    return item.category == CATEGORY


def prune_events(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Drop campus events that are past or no longer listed (stale); other items untouched."""
    return [
        i
        for i in items
        if not (is_campus_event(i) and (i.stale or (i.deadline is not None and i.deadline < today)))
    ]


def merge_events(
    items: list[Opportunity],
    found: list[Opportunity],
    *,
    read: AbstractSet[str],
    dismissed: AbstractSet[str],
) -> list[Opportunity]:
    """``items`` with last run's campus events from the sources in ``read`` replaced by
    ``found`` (the light refresh): an event seen before keeps its first-seen date, a new one is
    marked new, dismissals stick. Events of a source that failed stay as they were."""
    before = {i.id: i for i in items if is_campus_event(i)}
    out = [i for i in items if not (is_campus_event(i) and set(i.sources) <= read)]
    kept = {i.id for i in out}
    for event in found:
        if event.id in kept:
            continue
        prev = before.get(event.id)
        event = (
            replace(event, first_seen=prev.first_seen, new=False)
            if prev
            else replace(event, new=True)
        )
        out.append(replace(event, status=Status.DISMISSED) if event.id in dismissed else event)
    return out
