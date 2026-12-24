"""What to remind the user of: one list, for the notifications of the Mac app and the calendar.

``things`` reads the programs of the site's data together with the user's marks (by every id a
program had, ``atelier.marks``): what each is, how far the user is with it, and its date. ``own`` is
what has a notice of its own: applications that are not in yet and starred programs. ``closing`` is
what else closes this week, for one summary: the programs that the page lists while "worth it" is on.
The grant that could pay the trip to a program of the user's own (DESIGN 70) is a thing beside it, with
its own day and its own tick.

The app gets both from ``GET /api/reminders`` and decides only when to say them
(app/macos/Logic.swift). The rules are the page's; each names the function of site/app.js it follows.
"""

import json
import plistlib
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from atelier.deadline_time import instant_from_iso
from atelier.kind import is_calendar
from atelier.kit_links import Kit, kits_of
from atelier.marks import Mark, current_marks, is_sent, stage_of
from atelier.state import atomic_write_json
from atelier.worth import TURNS, has_started

Item = Mapping[str, Any]
Names = Mapping[str, Mapping[str, Any]]

DATED = ("real", "unconfirmed")
WEEK = 7  # days: the page's "Closing this week"
NIGHT_ENDS = 6  # a deadline before 6 AM belongs to the evening before (site/when.js)
ENTRY = "entry"  # the type of what the user added by hand
GRANT = "grant"  # the type of a grant's to-do; its marks are under "grant:<id of the program>"
APPLICATIONS, TO_DO = "Applications", "To do"
_MAX_TITLE = 300
_NO_PICK = ("", "none", "no", "skip", "hidden", "false")  # rec_level (REC_NONE in site/app.js)
# A title that names only a role has its organisation in front (GENERIC_TITLE).
_ROLE = re.compile(
    r"volunteers?|volunteering|expressions? of interest|eoi|general (?:application|interest)"
    r"|interest form|open (?:call|application)|call for (?:applications|proposals|papers)"
    r"|applications?|apply(?: now)?|join us|careers?"
    r"|(?:chapter|group|club) (?:leaders?|leads?|organi[sz]ers?)"
    r"|(?:research )?(?:interns?|internships?|assistants?|fellows?|fellowships?)"
    r"|ambassadors?|mentors?",
    re.IGNORECASE,
)

# TALK_TYPES and TALK_TITLE
_TALKS = ("seminar", "talk", "lecture", "colloquium", "info_session", "panel")
_TALK = re.compile(
    r"\b(?:talks?|seminars?|colloqui(?:um|a)|lectures?|speaker series|grand rounds"
    r"|info(?:rmation)? sessions?|coffee hour)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Due:
    """A date: its day, and the moment when that is stated."""

    day: date
    at: datetime | None = None

    def end(self) -> datetime:
        return self.at or datetime.combine(self.day + timedelta(days=1), time()).astimezone()

    def over(self, now: datetime) -> bool:
        return self.end() <= now


NOTIFY_HOUR = 9
HOURS_TO_ACT = timedelta(hours=3)  # the last reminder leaves at least that (Logic.swift)


def last_morning(due: Due) -> date:
    """The day whose 9:00 here is the last reminder: for a deadline at 8:00, or in the night, the day
    before."""
    if due.at is None:
        return due.day
    latest = (due.at - HOURS_TO_ACT).astimezone()
    return latest.date() - timedelta(days=int(latest.hour < NOTIFY_HOUR))


@dataclass(frozen=True)
class Thing:
    """A program, with how far the user is with it."""

    item: Item  # as it is now: of several rounds, the next one still open
    mark: Mark
    kit: Mark = field(default_factory=dict)  # the user's marks on its kit
    stage: str = ""  # the user's, else the data's
    date: Due | None = None
    target: Due | None = None  # the date the user set
    later: tuple[Due, ...] = ()  # the rounds after ``date``
    was: tuple[str, ...] = ()  # other ids it was announced under
    word: str = ""  # the user's latest word on whether it (or a date of its event) is worth it
    event_off: bool = False  # it, or another date of its event, is marked not doing
    whose: "Thing | None" = None  # a grant: the program of the user's own that it pays the trip to

    @property
    def id(self) -> str:
        return str(self.item["id"])

    @property
    def title(self) -> str:
        if self.whose is not None:
            return f"Grant for {self.whose.title}"
        name = str(self.item.get("title") or "Opportunity")
        org = str(self.item.get("organisation") or "")
        alone = org and _ROLE.fullmatch(name) and not name.lower().startswith(org.lower())
        return (f"{org}: {name}" if alone else name)[:_MAX_TITLE]

    @property
    def sent(self) -> bool:
        return is_sent(self.stage)

    @property
    def off(self) -> bool:
        """Marked not doing, or dismissed with ``atlr dismiss``; a grant also with its program."""
        dismissed = self.item.get("status") == "dismissed"
        gone = self.whose is not None and self.whose.off
        return bool(self.mark.get("nfm") or self.kit.get("nfm") or dismissed or gone)

    @property
    def application(self) -> bool:
        return bool(self.item.get("application")) or self.stage != ""

    @property
    def mine(self) -> bool:
        chosen = self.application or bool(self.mark.get("star")) or self.target is not None
        return chosen or self.whose is not None


def day_of(value: object) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if isinstance(value, str) else None
    except ValueError:
        return None


def grant_of(item: Item) -> Mapping[str, Any]:
    """The grant that could pay the trip to ``item`` and has to be applied for; {} for none."""
    worth = item.get("worth")
    grant = worth.get("grant") if isinstance(worth, Mapping) else None
    return grant if isinstance(grant, Mapping) and not grant.get("automatic") else {}


def _to_do(item: Item) -> Item | None:
    """The to-do of its grant (``grantEntries``), when there is a real day to apply by. A mark on it
    counts under every id the program had."""
    if day_of(grant_of(item).get("by")) is None:
        return None
    before = [f"grant:{i}" for name in ("former_ids", "merged_ids") for i in item.get(name) or ()]
    return {"id": f"grant:{item['id']}", "type": GRANT, "former_ids": before, "of": item["id"]}


def turned(item: Item, now: datetime) -> Item:
    """``item`` with its next round still open, when the one it shows is over (``turnRounds``)."""
    rounds = _rounds(item)
    shown = [due for due, _ in rounds if due.day == day_of(item.get("deadline"))]
    if not shown or not all(due.over(now) for due in shown):
        return item
    ahead = [(due, at) for due, at in rounds if due.day > shown[0].day and not due.over(now)]
    if not ahead:
        return item
    due, at = ahead[0]
    read = {**_read(item), "deadline_at": at, "deadline_note": None}
    status = "active" if item.get("status") == "past" else item.get("status")
    return {**item, "deadline": due.day.isoformat(), "assessment": read, "status": status}


def _rounds(item: Item) -> list[tuple[Due, object]]:
    """The rounds of a program, in order of time, each with its moment as the data write it."""
    return [
        (Due(day, instant_from_iso(r.get("at"), day)), r.get("at"))
        for r in item.get("rounds") or ()
        if (day := day_of(r.get("day")))
    ]


def _later(item: Item) -> tuple[Due, ...]:
    """The rounds after the one that ``item`` shows."""
    shown = day_of(item.get("deadline"))
    days = [due for due, _ in _rounds(item)]
    return tuple(d for d in days if d.day > shown) if shown in {d.day for d in days} else ()


def _read(item: Item) -> Mapping[str, Any]:
    """What was read of its deadline on its page (``assessment``), or nothing."""
    found = item.get("assessment")
    return found if isinstance(found, Mapping) else {}


def _date(item: Item) -> Due | None:
    """The program's own date; a rolling placeholder is none."""
    day = day_of(item.get("deadline"))
    if day is None or item.get("deadline_kind") not in DATED:
        return None
    return Due(day, instant_from_iso(_read(item).get("deadline_at"), day))


def _kit_date(kit: Kit) -> Due | None:
    """The moment of the kit's own "Due:" line, else the day in its file's name."""
    at = instant_from_iso(kit.get("due"), None) if kit.get("due_exact") else None
    day = at.date() if at else day_of(kit.get("deadline"))
    return Due(day, at) if day else None


def _with_kit(date: Due | None, kit: Kit | None) -> Due | None:
    """The earlier of the program's date and its kit's; a kit that is more than a day off was written
    for another round and says nothing about this one (``kitRowDue``)."""
    other = _kit_date(kit) if kit else None
    if date is None or other is None:
        return date or other
    return date if abs((other.day - date.day).days) > 1 else min(date, other, key=Due.end)


def _other_ids(items: list[Item], state: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """The other ids under which each item was announced: its earlier ones and its copies', and, for
    a copy that is listed on its own again, those of the program it was folded into."""
    out = {
        str(i["id"]): (*(i.get("former_ids") or ()), *(i.get("merged_ids") or ())) for i in items
    }
    for item_id, mark in (state.get("items") or {}).items():
        came = mark.get("moved_from") or () if isinstance(mark, dict) else ()
        for old in came:
            if old in out and old != item_id:
                out[old] = (*out[old], item_id, *out.get(item_id, ()))
    return out


def _words(items: list[Item], marks: Mapping[str, Mark]) -> tuple[dict[str, str], set[str]]:
    """By event (an item that is none is its own): the user's latest word on whether it is worth it,
    and which have a date marked not doing. A mark outlives the date it was given on."""
    event = {str(i["id"]): str(i.get("series") or i["id"]) for i in items}
    off: set[str] = set()
    latest: dict[str, tuple[str, str]] = {}
    for item_id, mark in marks.items():
        key = event.get(item_id) or str(mark.get("series") or item_id)
        if mark.get("nfm"):
            off.add(key)
        if mark.get("worth_at"):
            said = (str(mark["worth_at"]), str(mark.get("worth") or ""))
            latest[key] = max(latest.get(key, said), said)
    return {key: word for key, (_, word) in latest.items()}, off


def _entries(state: Mapping[str, Any]) -> list[Item]:
    """What the user added by hand, without the people."""
    return [
        {"id": m["id"], "title": m.get("title"), "type": ENTRY, "source_urls": [m.get("url")]}
        for m in state.get("manual") or ()
        if isinstance(m, dict) and isinstance(m.get("id"), str) and m.get("kind") != "person"
    ]


def _gone(known: list[Item], marks: Mapping[str, Mark], names: Names) -> list[Item]:
    """The programs that left the list and have a date of the user's: it stays theirs."""
    here = {i["id"] for i in known}
    out: list[Item] = []
    for item_id, mark in marks.items():
        said = names.get(item_id) or {}
        if (
            item_id in here
            or item_id.startswith(("kit:", "manual:", "grant:"))
            or not mark.get("due")
        ):
            continue
        if said.get("kind") != "person":
            name = said.get("name") or "A program that is no longer listed"
            out.append({"id": item_id, "title": name, "type": ENTRY, "opens": "status"})
    return out


def things(
    items: Iterable[Item],
    state: Mapping[str, Any] | None,
    now: datetime,
    *,
    names: Names | None = None,
    kits: Iterable[Kit] = (),
) -> list[Thing]:
    """Every program of ``items`` (as in data.json) as it is at ``now``, with the user's marks, what
    the user added, the applications that have only a kit, and the grants for a trip to one of the
    user's own. ``names``: what the last refresh knew of
    marks whose program is gone (``orphans`` in data.json). ``kits``: ``apply_kits.list_kits``."""
    items = [i for i in items if isinstance(i.get("id"), str)] + _entries(state or {})
    items += [to_do for i in items if (to_do := _to_do(i)) is not None]
    marks = current_marks(items, state)
    items += _gone(items, marks, names or {})
    kits = list(kits)
    of_program = kits_of(kits, (i for i in items if i.get("type") not in ("lab", ENTRY, GRANT)))
    used = {kit["slug"] for kit in of_program.values()}
    for one in kits:
        if one["slug"] not in used:
            alone = {"id": f"kit:{one['slug']}", "title": one["title"], "type": ENTRY}
            items.append({**alone, "apply_url": one.get("form_url"), "opens": "applications"})
            of_program[f"kit:{one['slug']}"] = one
    was = _other_ids(items, state or {})
    words, off = _words(items, marks)
    out = []
    for given in items:
        if given.get("type") in ("lab", GRANT):
            continue
        item, mark = turned(given, now), marks.get(given["id"], {})
        kit = of_program.get(given["id"])
        kit_id = f"kit:{kit['slug']}" if kit else ""
        target = day_of(mark.get("due"))
        event = str(given.get("series") or given["id"])
        out.append(
            Thing(
                item=item,
                mark=mark,
                kit=marks.get(kit_id, {}),
                stage=stage_of(given, mark.get("app"), marks.get(kit_id, {}) if kit else None),
                date=_with_kit(_date(item), kit),
                target=Due(target) if target else None,
                later=_later(item),
                was=(*was[given["id"]], *([kit_id] if kit_id not in ("", given["id"]) else ())),
                word=words.get(event, ""),
                event_off=event in off,
            )
        )
    mine = {t.id: t for t in out if t.mine}
    for item in items:
        if item.get("type") == GRANT and (whose := mine.get(item["of"])):
            day, mark = day_of(grant_of(whose.item)["by"]), marks.get(item["id"], {})
            date = Due(day) if day else None
            out.append(Thing(item, mark, date=date, was=was[item["id"]], whose=whose))
    return out


# -- the programs, also when their file cannot be read -------------------------------------------------

PROGRAMS_FILE = "programs.last-good.json"
# What the calendar and the reminders read of an item; data.json itself is some 50 MB.
_READ = [
    "id",
    "title",
    "type",
    "status",
    "organisation",
    "deadline",
    "deadline_kind",
    "date_role",
    "rounds",
    "assessment",
    "open_status",
    "former_ids",
    "merged_ids",
    "application",
    "stage",
    "kit",
    "rec_level",
    "worth",
    "series",
    "opp_type",
    "category",
    "sources",
    "speakers",
    "origin",
    "source_urls",
    "apply_url",
    "contact_name",
    "contact_url",
    "contact_email",
]
Programs = tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]


class ProgramList:
    """The items of ``data_json`` with what the reminders read of each, the names of marks whose
    program is gone, and a notice. A file that cannot be read, or has no items any more, gives way to
    the last good copy (``good``), and the notice says so. Read again only when it changed."""

    def __init__(self, data_json: Path, good: Path) -> None:
        self.data_json = data_json
        self.good = good
        self._tag: tuple[int, int] | None = None
        self._last: Programs = ([], {}, "")
        self._lock = threading.Lock()

    def _fresh(self) -> dict[str, Any]:
        payload = json.loads(self.data_json.read_text(encoding="utf-8"))
        raw = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise ValueError("data.json holds no items")  # noqa: TRY004
        items = [{k: i[k] for k in _READ if k in i} for i in raw if isinstance(i, dict)]
        names = payload.get("orphans")
        made = str(payload.get("generated_at") or "")[:10]
        return {"items": items, "names": names if isinstance(names, dict) else {}, "made": made}

    def read(self) -> Programs:
        """(items, names, notice); none yet is empty. ValueError when it cannot be read and there is
        no good copy."""
        with self._lock:
            try:
                stat = self.data_json.stat()
                tag = (stat.st_mtime_ns, stat.st_size)
            except FileNotFoundError:
                tag = None
            if tag is not None and tag == self._tag:
                return self._last
            self._tag, self._last = tag, self._choose(tag)
            return self._last

    def _good(self) -> dict[str, Any] | None:
        try:
            old = json.loads(self.good.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return old if isinstance(old, dict) and old.keys() >= {"items", "names", "made"} else None

    def _choose(self, tag: tuple[int, int] | None) -> Programs:
        old = self._good()
        try:
            new = None if tag is None else self._fresh()
        except ValueError:
            if not old:
                raise
            new = None
        if new and (new["items"] or not old):
            if new != old:
                atomic_write_json(self.good, new)
            return new["items"], new["names"], ""
        if not old:
            return [], {}, ""
        since = f" of {old['made']}" if old["made"] else ""
        notice = (
            "The list of programs could not be read. What atlr announces is from its last good "
            f"copy{since}, until the next refresh."
        )
        return old["items"], old["names"], notice

    def notice(self) -> str:
        """The notice alone, for a page that has nothing else to do with a broken list."""
        try:
            return self.read()[2]
        except (OSError, ValueError):
            return "The list of programs could not be read, and there is no copy: nothing is announced."


# -- the setting, and what the app says of itself ----------------------------------------------------

SUMMARIES = ("off", "daily", "weekly")
PERMISSIONS = ("granted", "denied", "unanswered")
_KEPT = {"summary": SUMMARIES, "permission": PERMISSIONS, "login": ("on", "off")}
_DEFAULTS = {"summary": "daily", "permission": "", "login": "on"}
FILE_NAME = "reminders.json"


def read_settings(path: Path) -> dict[str, str]:
    """``local/reminders.json``: how often the summary comes (``summary``), whether the app starts with
    the Mac (``login``), and whether macOS lets it announce anything (``permission``, as the app last
    said; "" if it never did). What cannot be read is the default."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    kept = raw if isinstance(raw, dict) else {}
    return {
        name: str(kept[name]) if kept.get(name) in values else _DEFAULTS[name]
        for name, values in _KEPT.items()
    }


def keep_setting(path: Path, change: object) -> None:
    """Save one or both of the settings; ValueError for anything else."""
    if not isinstance(change, dict) or not change:
        raise ValueError("nothing to keep")
    for name, value in change.items():
        if value not in _KEPT.get(name, ()):
            raise ValueError(f"not a value of {name[:40]!r}")
    kept = {name: value for name, value in read_settings(path).items() if value}
    atomic_write_json(path, {**kept, **change})


APP_LABEL = "com.atelier.app"  # the job that opens the Mac app at login (``setLogin``, Logic.swift)


def login_gone(agents: Path | None) -> str:
    """The app that the login job in ``agents`` (~/Library/LaunchAgents) opens, when it is not there
    any more ("~/Applications/atlr.app"): then nothing is announced after the next login. Else ""."""
    if agents is None:
        return ""
    try:
        job = plistlib.loads((agents / f"{APP_LABEL}.plist").read_bytes())
        args = job["ProgramArguments"] if job["Label"] == APP_LABEL else []
        app = Path(args[args.index("-a") + 1])
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return ""  # no job, or none that the app wrote
    home = agents.parent.parent
    if app.exists():
        return ""
    return f"~/{app.relative_to(home)}" if app.is_relative_to(home) else str(app)


# -- a notice of its own ----------------------------------------------------------------------------


LATE = timedelta(days=7)  # so long the app can say "was due" when the Mac was off on the day


def _when(due: Due) -> dict[str, Any]:
    return {"day": due.day.isoformat(), "at": due.at.isoformat() if due.at else None}


def _dates(thing: Thing) -> list[tuple[Due, str]]:
    """Every date of it with the words that stand under its name, soonest first; of two on one day the
    program's. Of a grant what is to be done by then."""
    if thing.whose is not None and thing.date is not None:
        day, amount = thing.date.day, grant_of(thing.whose.item).get("amount")
        return [(thing.date, f"apply by {day:%b} {day.day}" + (f", {amount}" if amount else ""))]
    page = APPLICATIONS if thing.application else TO_DO
    dates = [(due, page) for due in (thing.date, *thing.later) if due is not None]
    if thing.target is not None:
        dates.append((thing.target, f"{page} · your own date" if dates else page))
    by_day: dict[date, tuple[Due, str]] = {}
    for due, words in dates:
        by_day.setdefault(due.day, (due, words))
    return sorted(by_day.values(), key=lambda d: d[0].end())


def own(
    found: Iterable[Thing], now: datetime, *, back: timedelta = timedelta()
) -> list[dict[str, Any]]:
    """What has a notice of its own, soonest first: ``{id, title, dates, day, at, section, open, was,
    added}``. ``dates``: all that are ahead, the user's, the program's and its later rounds (and those
    over since ``back``), each ``{day, at, section}``; the first one stands in the row too. ``added``:
    the user typed it in."""
    rows = []
    for t in found:
        if not t.mine or t.off or t.sent or t.mark.get("done"):
            continue
        dates = [(due, words) for due, words in _dates(t) if due.end() + back > now]
        if not dates:
            continue
        said = [{**_when(due), "section": words} for due, words in dates]
        opens = t.item.get("opens") or f"item={quote(t.id, safe=':')}"
        more = {"open": opens, "was": list(t.was), "added": t.id.startswith("manual:")}
        rows.append(
            (
                dates[0][0].end(),
                t.id,
                {"id": t.id, "title": t.title, "dates": said, **said[0], **more},
            )
        )
    return [row for _, _, row in sorted(rows, key=lambda r: r[:2])]


# -- the one summary --------------------------------------------------------------------------------


def _days_left(due: Due, now: datetime) -> int:
    """As the page counts (``dayCount`` in site/when.js)."""
    end = (due.at or datetime.combine(due.day, time(12))).astimezone()
    day = end.date() - timedelta(days=1 if due.at and end.hour < NIGHT_ENDS else 0)
    return max(0, (day - now.astimezone().date()).days)


def _is_over(item: Item) -> bool:
    """Its applications are closed, whatever its date says (``isOverItem``)."""
    return item.get("open_status") == "closed" and item.get("deadline_kind") != "unconfirmed"


def _is_talk(item: Item) -> bool:
    """A talk or campus event, which the page does not list among the programs (``isTalk``)."""
    if item.get("type") != "event":
        return False
    kind, origin = item.get("opp_type"), item.get("origin")
    named = origin != "catalogue" and _TALK.search(str(item.get("title") or "")) is not None
    return is_calendar(dict(item)) or kind in _TALKS or (origin, kind) == ("ai", "other") or named


def _worth_it(thing: Thing) -> bool:
    """Whether the page lists it while "worth it" is on (``verdict`` in site/worth.js): by the
    user's word, else what they started, else the rules; before anything was judged, a pick."""
    if thing.word in TURNS:
        return thing.word == "show"
    judged = thing.item.get("worth")
    if not judged:
        return str(thing.item.get("rec_level") or "").lower() not in _NO_PICK
    return bool(judged["rule"]["show"]) or has_started([thing.mark])


def closing(found: Iterable[Thing], now: datetime) -> list[dict[str, Any]]:
    """What else closes this week, soonest first: ``{id, title, day, at}``. A program that the page
    lists while "worth it" is on, that is not the user's own and not finished; an event that repeats
    once, and not when one of its dates was dismissed. Never what takes place on its day."""
    rows: dict[str, tuple[datetime, str, dict[str, Any]]] = {}
    for t in found:
        if t.mine or t.off or t.event_off or t.mark.get("done") or t.date is None:
            continue
        if t.date.over(now) or _days_left(t.date, now) > WEEK or _is_over(t.item):
            continue
        if t.item.get("date_role") == "happens" or _is_talk(t.item):
            continue
        if _worth_it(t):
            event = str(t.item.get("series") or t.id)
            row = (t.date.end(), t.id, {"id": t.id, "title": t.title, **_when(t.date)})
            rows[event] = min(rows.get(event, row), row, key=lambda r: r[:2])
    return [row for _, _, row in sorted(rows.values(), key=lambda r: r[:2])]
