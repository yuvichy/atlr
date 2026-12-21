"""Upcoming talks by swept people, from the UChicago events calendar (events.uchicago.edu, a
LiveWhale Calendar). Its public JSON feed (``/live/json/events/...``; robots.txt only
disallows ``?replytocom`` URLs, checked 2026-12-20) lists every event the university's
departments, institutes and workshops post: about 1,000 in the next 120 days, 100 per page.

Only events with a swept person as a *speaker* become items (EVENT, the talk's date as a real
deadline, ``speakers`` naming the people). A speaker is found by exact name (the
``normalized_name`` key, as everywhere else; names of one word, names shared by two swept
people and lab names never match), and only when the context says they speak:

* in the title, any whole-word mention counts, unless a host cue comes first ("hosted by",
  "host:", "organizers", "moderated by", ...) or the name is a lab's ("Name Redacted Lab");
* in the summary or description, a speaker cue is also needed: one of the six words before the
  name ("speaker", "talk by", "professor", "featuring", ...) or a position right after it
  ("Ada Example, PhD, Professor of ..."). The nearest cue wins, so "Faculty host: X. Speaker:
  Y" makes Y the speaker and not X; "by"/"with" after a host word ("hosted by") is a host cue;
* a same-named visitor is refused: when any mention is followed by an affiliation that is not
  UChicago ("(Cornell)", ", Purdue University", ", MBL"), the event is not that person's talk.

A talk listed by several groups (one record each) is one item. Past talks never enter;
``prune_talks`` drops talk items once past or no longer listed, and ``merge_talks`` replaces
last run's talks with a fresh read (the light refresh).
"""

import html
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from atelier.collectors.faculty import normalized_name
from atelier.collectors.fetch import page_text
from atelier.models import (
    Coverage,
    DeadlineKind,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    make_id,
    make_opportunity,
)
from atelier.netguard import public_url

SOURCE = "UChicago events calendar"
API = "https://events.uchicago.edu/live/json/events"
HOME = "https://events.uchicago.edu/"
FIELDS = (
    "location,summary,description,group_title,event_types"  # event_types brings the audience too
)
WINDOW_DAYS = 120
MAX_EVENTS = 5000  # the feed's own cap on one query (it pages 100 at a time)
MAX_PAGES = 40
CUE_WINDOW = 6  # words looked at before a name for a host or speaker cue
SNIPPET = 300  # characters of the abstract kept in the one-line description

_PUNCT = "(),:;|[]"
_TOKEN = re.compile(r"[^\W_]+|[(),:;|\[\]]")
_HOST = frozenset(
    [
        "host",
        "hosts",
        "hosted",
        "hosting",
        "cohost",
        "cohosted",
        "organizer",
        "organizers",
        "organiser",
        "organisers",
        "organized",
        "organised",
        "organizing",
        "moderator",
        "moderators",
        "moderated",
        "moderating",
        "chair",
        "chairs",
        "chaired",
        "introduced",
        "introduction",
        "contact",
        "contacts",
        "sponsor",
        "sponsors",
        "sponsored",
    ]
)
_SPEAKER = frozenset(
    [
        "speaker",
        "speakers",
        "presenter",
        "presenters",
        "presented",
        "presenting",
        "presents",
        "featuring",
        "features",
        "featured",
        "keynote",
        "lecturer",
        "lecture",
        "talk",
        "by",
        "with",
        "bio",
        "professor",
        "prof",
        "panelist",
        "panelists",
        "discussant",
        "guest",
        "conversation",
    ]
)
_JOINERS = frozenset({"by", "with"})  # speaker cues unless a host word comes right before
_LAB = frozenset({"lab", "labs", "laboratory", "group"})
_NOT_PEOPLE = frozenset({"lab", "labs", "laboratory", "group", "center", "institute"})
_DEGREES = frozenset(
    [
        "phd",
        "md",
        "mph",
        "ms",
        "msc",
        "ma",
        "mba",
        "jd",
        "dphil",
        "ba",
        "bs",
        "dds",
        "rn",
        "frcp",
        "facp",
        "mbbs",
        "jr",
        "sr",
        "ii",
        "iii",
    ]
)
_LOCAL = frozenset(
    {"uchicago", "chicago", "lab", "laboratory", "ttic", "argonne", "fermilab", "booth"}
)
_INSTITUTION = frozenset(
    {"university", "college", "institute", "institution", "school", "inc", "hospital"}
)
_POSITIONS = frozenset(
    [
        "professor",
        "prof",
        "assistant",
        "associate",
        "research",
        "lecturer",
        "instructor",
        "postdoc",
        "postdoctoral",
        "student",
        "candidate",
        "fellow",
        "director",
        "chair",
        "dean",
        "scientist",
    ]
)


@dataclass(frozen=True)
class Event:
    """One calendar record: ``when`` is the feed's time text ("11:00am - 12:20pm", or "all
    day"), ``text`` the summary and description as plain text."""

    record_id: int
    title: str
    url: str
    day: date
    when: str
    venue: str | None
    group: str | None
    text: str
    types: tuple[str, ...] = ()  # LiveWhale event types ("Lectures-Seminars", "Arts", ...)
    audience: tuple[str, ...] = ()  # "Undergraduate Student", "Public", ...


def page_url(today: date, page: int) -> str:
    end = today + timedelta(days=WINDOW_DAYS)
    return (
        f"{API}/start_date/{today.isoformat()}/end_date/{end.isoformat()}/max/{MAX_EVENTS}"
        f"/response_fields/{FIELDS}?page={page}"
    )


def _text(value: object) -> str:
    return " ".join(html.unescape(value).split()) if isinstance(value, str) else ""


def _labels(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(t for t in (_text(v) for v in value) if t)


def _plain(value: object) -> str:
    return page_text(f"<body>{value}</body>") if isinstance(value, str) and value else ""


def _event(raw: object) -> Event | None:
    if not isinstance(raw, dict) or raw.get("is_canceled"):
        return None
    title, url, start = _text(raw.get("title")), raw.get("url"), raw.get("date_iso")
    if not title or not isinstance(url, str) or not public_url(url):
        return None  # a link to a private or local address is dropped with its event
    if not isinstance(start, str) or not isinstance(raw.get("id"), int):
        return None
    try:
        day = date.fromisoformat(start[:10])
    except ValueError:  # one bad date skips that record only
        return None
    when = "all day" if raw.get("is_all_day") else _text(raw.get("date_time")) or start[11:16]
    return Event(
        record_id=raw["id"],
        title=title,
        url=url,
        day=day,
        when=when,
        venue=_text(raw.get("location")) or None,
        group=_text(raw.get("group_title")) or None,
        text=" ".join(t for t in (_plain(raw.get("summary")), _plain(raw.get("description"))) if t),
        types=_labels(raw.get("event_types")),
        audience=_labels(raw.get("event_types_audience")),
    )


def parse_page(text: str) -> tuple[list[Event], int]:
    """The usable events on one feed page and the feed's page count; raises SourceFailure
    when the page is not the feed's shape."""
    try:
        raw: Any = json.loads(text)
        records, pages = raw["data"], raw["meta"]["total_pages"]
        if not isinstance(records, list) or not isinstance(pages, int):
            raise TypeError("data is not a list or total_pages not a number")
        events = [e for e in map(_event, records) if e is not None]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceFailure(f"{SOURCE}: unexpected feed shape: {exc}") from exc
    return events, pages


# ---- speakers -------------------------------------------------------------------------------


def _tokens(text: str) -> list[str]:
    """Accents stripped and casefolded words, plus the punctuation that bounds an
    affiliation or a cue ("(", ")", ",", ":", ...)."""
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    return _TOKEN.findall(plain)


def _name(item: Opportunity) -> str:
    return item.contact_name or item.title


def people_names(people: Iterable[Opportunity]) -> dict[str, str]:
    """Matching key -> display name for every person whose name can be matched safely: two
    words or more, not a lab's name, and held by nobody else."""
    named = [(normalized_name(_name(p)), _name(p)) for p in people]
    count = Counter(key for key, _ in named)
    return {
        key: name
        for key, name in named
        if count[key] == 1 and len(key.split()) > 1 and not _NOT_PEOPLE & set(key.split())
    }


def _cue(tokens: list[str], start: int) -> str | None:
    """ "host", "speaker" or None: the nearest cue among the words before ``start``."""
    words = [t for t in tokens[:start] if t not in _PUNCT][-CUE_WINDOW:]
    for i in range(len(words) - 1, -1, -1):
        word = words[i]
        if word in _HOST:
            return "host"
        if word in _SPEAKER:
            return "host" if word in _JOINERS and i and words[i - 1] in _HOST else "speaker"
    return None


def _after(tokens: list[str], end: int) -> tuple[str | None, list[str]]:
    """The punctuation right after a name ("(", "," or None) and the words it introduces (up
    to the closing bracket or the next punctuation; at most eight)."""
    if end >= len(tokens) or tokens[end] not in "(,":
        return None, []
    words: list[str] = []
    for t in tokens[end + 1 :]:
        if t in _PUNCT:
            break
        words.append(t)
    return tokens[end], words[:8]


def _external(words: list[str]) -> bool:
    """An affiliation that is not UChicago's: names another institution, or is not a degree
    or a position."""
    if _LOCAL & set(words):
        return False
    if _INSTITUTION & set(words):
        return True
    rest = [w for w in words if w not in _DEGREES]
    return bool(rest) and rest[0] not in _POSITIONS


def _position_follows(tokens: list[str], end: int) -> bool:
    """A position right after the name, past commas and degrees ("X, PhD Professor of")."""
    rest = [t for t in tokens[end:] if t != ","]
    rest = [t for t in rest[:4] if t not in _DEGREES]
    return bool(rest) and (rest[0] in _POSITIONS or rest[0] == "is")


def _mentions(tokens: list[str], key: list[str]) -> Iterable[tuple[int, int]]:
    n = len(key)
    for i in range(len(tokens) - n + 1):
        if tokens[i : i + n] == key:
            yield i, i + n


def _verdict(tokens: list[str], start: int, end: int, *, needs_cue: bool) -> str:
    """ "speaker", "external" (a same-named visitor), or "no" for one mention."""
    sep, words = _after(tokens, end)
    if words and _external(words):
        return "external"
    if end < len(tokens) and tokens[end] in _LAB:
        return "no"
    cue = _cue(tokens, start)
    if cue == "host":
        return "no"
    if needs_cue and cue is None and not (sep != "(" and _position_follows(tokens, end)):
        return "no"
    return "speaker"


def speakers_of(event: Event, names: Mapping[str, str]) -> tuple[str, ...]:
    """The display names of the swept people speaking at ``event``, in order of mention."""
    parts = [(_tokens(event.title), False), (_tokens(event.text), True)]
    found: list[tuple[int, int, str]] = []
    for key, name in names.items():
        split = key.split()
        verdicts = [
            (n, start, _verdict(tokens, start, end, needs_cue=needs_cue))
            for n, (tokens, needs_cue) in enumerate(parts)
            for start, end in _mentions(tokens, split)
        ]
        if any(v == "external" for _, _, v in verdicts):
            continue
        spoken = [(n, start) for n, start, v in verdicts if v == "speaker"]
        if spoken:
            found.append((*min(spoken), name))
    return tuple(name for _, _, name in sorted(found))


# ---- items ----------------------------------------------------------------------------------


def _snippet(text: str) -> str:
    if len(text) <= SNIPPET:
        return text
    return text[:SNIPPET].rsplit(" ", 1)[0] + "…"


def _item(event: Event, speakers: tuple[str, ...], today: date) -> Opportunity:
    item = make_opportunity(
        type=OppType.EVENT,
        title=event.title,
        today=today,
        id=make_id(f"uchicago event {event.record_id}", date=event.day),
        source_urls=(event.url,),
        deadline=event.day,
        deadline_kind=DeadlineKind.REAL,
        sources=(SOURCE,),
    )
    line = " · ".join(p for p in (event.when, event.venue, _snippet(event.text)) if p)
    return replace(
        item,
        speakers=speakers,
        organisation=event.group,
        description=line,
        verified=today.isoformat(),
    )


def talk_items(
    events: Iterable[Event], people: Iterable[Opportunity], today: date
) -> list[Opportunity]:
    """One item per upcoming talk with a swept speaker (cross-listed copies folded), ordered
    by date then title."""
    names = people_names(people)
    seen: set[tuple[str, date, str]] = set()
    out: list[Opportunity] = []
    for event in sorted(events, key=lambda e: (e.day, e.when, e.record_id)):
        key = (" ".join(_tokens(event.title)), event.day, event.when)
        if event.day < today or key in seen:
            continue
        seen.add(key)
        speakers = speakers_of(event, names)
        if speakers:
            out.append(_item(event, speakers, today))
    return sorted(out, key=lambda i: (i.deadline or today, i.title))


def read_calendar(fetch: Callable[[str, str], str], today: date) -> list[Event]:
    """Every feed page through ``fetch(source name, url)`` (the polite fetcher): the calendar's
    usable events in the next ``WINDOW_DAYS`` days. A failed page raises (the caller's guard).
    Read once per run: the talks and the campus events (``collectors.campus_events``) share it."""
    events, pages = parse_page(fetch(SOURCE, page_url(today, 1)))
    for page in range(2, min(pages, MAX_PAGES) + 1):
        events += parse_page(fetch(SOURCE, page_url(today, page)))[0]
    return events


def talks_from(
    events: list[Event], people: Iterable[Opportunity], today: date
) -> tuple[list[Opportunity], Coverage]:
    """The talks of ``people`` among the calendar's ``events``, and a coverage row."""
    items = talk_items(events, people, today)
    speakers = len({s for i in items for s in i.speakers})
    who = "person" if speakers == 1 else "people"
    note = (
        f"{len(items)} talk{'' if len(items) == 1 else 's'} by {speakers} swept {who} among "
        f"{len(events)} calendar events in the next {WINDOW_DAYS} days"
    )
    return items, Coverage(SOURCE, HOME, "ok" if items else "empty", speakers, note)


def collect_talks(
    fetch: Callable[[str, str], str], people: Iterable[Opportunity], today: date
) -> tuple[list[Opportunity], Coverage]:
    """``read_calendar`` then ``talks_from``."""
    return talks_from(read_calendar(fetch, today), people, today)


# ---- keeping the state tidy -----------------------------------------------------------------


def is_talk(item: Opportunity) -> bool:
    return item.sources == (SOURCE,)


def prune_talks(items: list[Opportunity], today: date) -> list[Opportunity]:
    """Drop talk items that are past or no longer listed (stale); other items untouched."""
    return [
        i
        for i in items
        if not (is_talk(i) and (i.stale or (i.deadline is not None and i.deadline < today)))
    ]


def merge_talks(
    items: list[Opportunity], found: list[Opportunity], *, dismissed: AbstractSet[str]
) -> list[Opportunity]:
    """``items`` with last run's talks replaced by ``found`` (a successful fresh read): a talk
    seen before keeps its first-seen date, a new one is marked new, dismissals stick."""
    before = {i.id: i for i in items if is_talk(i)}
    out = [i for i in items if not is_talk(i)]
    for talk in found:
        prev = before.get(talk.id)
        talk = (
            replace(talk, first_seen=prev.first_seen, new=False)
            if prev
            else replace(talk, new=True)
        )
        out.append(replace(talk, status=Status.DISMISSED) if talk.id in dismissed else talk)
    return out
