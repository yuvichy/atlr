"""Grants that could pay your way to an event whose own page pays nothing (DESIGN 70).

The grants are data, in the private ``local/grants.toml`` (``grants.example.toml`` says what each
line means): what each one pays, where, for whom, until when, what its page leaves open and what it
asks for. Nothing here is a fact about the world.

``offers`` says which of them could pay for one trip, the best first. What a page does not say is a
doubt (``Offer.doubts``), and a doubt makes "pays" a "may pay", never a no. A grant that rules out
research conferences is no offer for one you would only attend. For a shift or a contest there it is
a question for its office: a doubt too, but it brings nothing back (``Offer.brings_back``). A grant
whose day has passed is no offer. One that asks for a talk or a role you have not said you have
(``Offer.need``) is worth naming beside another, but does not count: it brings no program back by
itself.

The file is read as ``opportunities.toml`` is: a wrong value leaves out only the grant that holds it
and is one of ``problems``, which ends ``atlr run`` with an error and stands on the Status page.
"""

import itertools
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from atelier.catalogue import Problem
from atelier.program_facts import FORMS, SUBJECTS
from atelier.search_index import names_one

FILE_NAME = "grants.toml"
#: What a grant may say it pays: the forms of a program, and three it tells apart itself.
KINDS = (*FORMS, "workshop", "volunteer", "academic_conference")
PLACES = ("near", "home", "abroad")
CONTESTS = ("hackathon", "research_contest", "contest")
MUST = ("attend", "accepted", "present")
COVERS = ("trip", "flight")
AID = ("yes", "no", "unknown")
MAX_TEXT, MAX_LIST = 400, 200
FAR_DAYS = 330  # from here a date needs its year, as on the page (site/when.js)

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_VOLUNTEER = re.compile(r"\bvolunteers?\b", re.IGNORECASE)
_WORKSHOP = re.compile(r"\bworkshops?\b", re.IGNORECASE)


@dataclass(frozen=True)
class Me:
    """What a grant may ask about you, beside your class."""

    aid: str = "unknown"
    roles: tuple[str, ...] = ()
    presents_at: tuple[str, ...] = ()
    used: tuple[str, ...] = ()


@dataclass(frozen=True)
class TripGrant:
    id: str
    name: str
    url: str
    conditions: str
    amount: Mapping[str, int] = field(default_factory=dict)  # by place; empty: not stated
    exact: bool = False
    covers: str = "trip"
    pays: tuple[str, ...] = ()
    maybe: tuple[str, ...] = ()
    places: tuple[str, ...] = ()
    maybe_places: tuple[str, ...] = ()
    subjects: tuple[str, ...] = ()
    own_school: bool | None = None  # only what your own school runs, or never
    fee: bool = True
    must: str = "attend"
    years: tuple[int, ...] = ()
    class_of: tuple[int, ...] = ()
    aid: bool = False
    role: str | None = None
    events: tuple[str, ...] = ()  # only for these, by title or organizer; empty: any
    doubt: str | None = None  # what its page leaves open beside all this, in your words
    starts_from: date | None = None
    starts_to: date | None = None
    last_day: date | None = None
    days_before: int | None = None
    automatic: bool = False
    once: bool = False
    source: str | None = None
    asks: tuple[str, ...] = ()


@dataclass(frozen=True)
class TripGrants:
    grants: tuple[TripGrant, ...] = ()
    me: Me = Me()
    academic: tuple[str, ...] = ()
    professional: tuple[str, ...] = ()
    problems: tuple[Problem, ...] = ()


NO_GRANTS = TripGrants()


# -- the file -------------------------------------------------------------------------------------


def _table(raw: object, keys: Iterable[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("must be a table")  # noqa: TRY004
    if extra := sorted(set(raw) - set(keys)):
        raise ValueError(f"has unknown names: {', '.join(extra)}")
    return raw


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise ValueError(f"{key} must be text of at most {MAX_TEXT} characters")
    return value.strip()


def _address(raw: Mapping[str, Any], key: str) -> str:
    value = _text(raw, key)
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError(f"{key} must be an https address")
    return value


def _texts(raw: Mapping[str, Any], key: str, allowed: Iterable[str] | None = None) -> Any:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a list of text")
    found = tuple(v.strip() for v in value if v.strip())[:MAX_LIST]
    if allowed is not None and (wrong := [v for v in found if v not in set(allowed)]):
        raise ValueError(f"{key} knows no {wrong[0]!r}; use {', '.join(allowed)}")
    return found


def _choice(raw: Mapping[str, Any], key: str, allowed: tuple[str, ...], default: str) -> str:
    value = raw.get(key, default)
    if value not in allowed:
        raise ValueError(f"{key} must be one of {', '.join(allowed)}")
    return str(value)


def _switch(raw: Mapping[str, Any], key: str, default: bool = False) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")  # noqa: TRY004
    return value


def _is_whole(value: object, low: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= low


def _amount(raw: Mapping[str, Any]) -> dict[str, int]:
    value = raw.get("amount", {})
    sums = value if isinstance(value, dict) else dict.fromkeys(PLACES, value)
    if extra := sorted(set(sums) - set(PLACES)):
        raise ValueError(f"amount has unknown names: {', '.join(extra)}")
    for place, usd in sums.items():
        if not _is_whole(usd, 1):
            what = f"amount.{place}" if isinstance(value, dict) else "amount"
            raise ValueError(f"{what} must be a whole number of dollars")
    return dict(sums)


def _numbers(raw: Mapping[str, Any], key: str) -> tuple[int, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(_is_whole(v, 1) for v in value):
        raise ValueError(f"{key} must be a list of whole numbers")
    return tuple(value)


def _date(raw: Mapping[str, Any], key: str) -> date | None:
    value = raw.get(key)
    if value is not None and (not isinstance(value, date) or isinstance(value, datetime)):
        raise ValueError(f"{key} must be a date (YYYY-MM-DD)")
    return value


def _grant(raw: Mapping[str, Any]) -> TripGrant:
    keys = TripGrant.__dataclass_fields__
    _table(raw, keys)
    before = raw.get("days_before")
    if before is not None and not _is_whole(before, 0):
        raise ValueError("days_before must be a whole number of days")
    found = TripGrant(
        id=raw["id"],
        name=_text(raw, "name"),
        url=_address(raw, "url"),
        conditions=_text(raw, "conditions"),
        amount=_amount(raw),
        exact=_switch(raw, "exact"),
        covers=_choice(raw, "covers", COVERS, "trip"),
        pays=_texts(raw, "pays", KINDS),
        maybe=_texts(raw, "maybe", KINDS),
        places=_texts(raw, "places", PLACES),
        maybe_places=_texts(raw, "maybe_places", PLACES),
        subjects=_texts(raw, "subjects", SUBJECTS),
        own_school=_switch(raw, "own_school") if "own_school" in raw else None,
        fee=_switch(raw, "fee", True),
        must=_choice(raw, "must", MUST, "attend"),
        years=_numbers(raw, "years"),
        class_of=_numbers(raw, "class_of"),
        aid=_switch(raw, "aid"),
        role=_text(raw, "role") if "role" in raw else None,
        events=_texts(raw, "events"),
        doubt=_text(raw, "doubt") if "doubt" in raw else None,
        starts_from=_date(raw, "starts_from"),
        starts_to=_date(raw, "starts_to"),
        last_day=_date(raw, "last_day"),
        days_before=before,
        automatic=_switch(raw, "automatic"),
        once=_switch(raw, "once"),
        source=_address(raw, "source") if "source" in raw else None,
        asks=_texts(raw, "asks"),
    )
    if not found.pays and not found.maybe:
        raise ValueError("pays nothing: name a kind of event under pays or maybe")
    return found


def _grants(listed: object, problems: list[Problem]) -> tuple[TripGrant, ...]:
    if not isinstance(listed, list):
        problems.append(Problem(FILE_NAME, "grant must be [[grant]] tables"))
        return ()
    out: dict[str, TripGrant] = {}
    for n, raw in enumerate(listed, 1):
        slug = raw.get("id") if isinstance(raw, dict) else None
        named = isinstance(slug, str) and _SLUG.fullmatch(slug) is not None
        at = f"{FILE_NAME}, {slug if named else f'grant {n}'}"
        try:
            if not isinstance(raw, dict):
                raise ValueError("must be a table")  # noqa: TRY004
            if not named:
                raise ValueError("id must be lower-case words with hyphens")
            grant = _grant(raw)
        except ValueError as exc:
            problems.append(Problem(at, str(exc)))
            continue
        if grant.id in out:
            problems.append(Problem(at, "the first grant with this id is used"))
        else:
            out[grant.id] = grant
    return tuple(out.values())


def _me(raw: object) -> Me:
    table = _table(raw, Me.__dataclass_fields__)
    return Me(
        aid=_choice(table, "aid", AID, "unknown"),
        roles=_texts(table, "roles"),
        presents_at=_texts(table, "presents_at"),
        used=_texts(table, "used"),
    )


def load_trip_grants(path: Path) -> TripGrants:
    """Your grants from ``path``; none, and nothing changes, without the file. What is wrong in it is
    in ``problems``; the rest is used."""
    if not path.exists():
        return TripGrants()
    try:
        raw = tomllib.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:  # TOMLDecodeError and UnicodeDecodeError
        return TripGrants(problems=(Problem(FILE_NAME, f"not TOML: {exc}"),))
    problems: list[Problem] = []
    if extra := sorted(set(raw) - {"me", "events", "grant"}):
        problems.append(Problem(FILE_NAME, f"has unknown names: {', '.join(extra)}"))
    grants = _grants(raw.get("grant", []), problems)
    me = Me()
    academic: tuple[str, ...] = ()
    professional: tuple[str, ...] = ()
    try:
        me = _me(raw.get("me", {}))
        if unknown := sorted(set(me.used) - {g.id for g in grants}):
            told = f"used names no grant: {', '.join(unknown)}"
            problems.append(Problem(f"{FILE_NAME}, me", told))
        if again := [g.id for g in grants if g.id in me.used and not g.once]:
            told = "used counts only for a grant with once = true, not for: " + ", ".join(again)
            problems.append(Problem(f"{FILE_NAME}, me", told))
    except ValueError as exc:
        problems.append(Problem(f"{FILE_NAME}, me", str(exc)))
    try:
        events = _table(raw.get("events", {}), ("academic", "professional"))
        academic, professional = _texts(events, "academic"), _texts(events, "professional")
    except ValueError as exc:
        problems.append(Problem(f"{FILE_NAME}, events", str(exc)))
    return TripGrants(grants, me, academic, professional, tuple(problems))


# -- which grant could pay for one trip -----------------------------------------------------------


@dataclass(frozen=True)
class Trip:
    """What a grant asks about an event and about you: ``kind`` is one of ``KINDS``, ``names`` its
    title and organizers, ``place`` one of ``PLACES`` (None: not known), ``fee`` what it charges in
    the record's words. ``starts`` and ``closes`` (its own last day to apply) only when known."""

    kind: str
    names: tuple[str, ...] = ()
    place: str | None = None
    subjects: tuple[str, ...] = ()
    own_school: bool = False
    charges: bool | None = None
    fee: str | None = None
    starts: date | None = None
    closes: date | None = None
    year: int | None = None
    class_of: int | None = None
    unsaid: bool = False  # no page says who pays the trip
    has_a_part: bool = False  # you volunteer or compete there (``has_a_part``)


@dataclass(frozen=True)
class Offer:
    grant: TripGrant
    amount: int | None = None
    by: date | None = None  # the last day to apply, None: not known, or nothing to apply for
    by_why: str = ""  # what that day comes from, or the words in its place
    until: str = ""  # with ``by`` not known: what is known of the end, in words
    doubts: tuple[str, ...] = ()
    aid_open: bool = False  # only with need-based aid, and whether you get it is not known
    need: str | None = None  # "if you …": what you have not said you have
    against: bool = False  # its page rules out this kind of event: a question for its office

    @property
    def counts(self) -> bool:
        return self.need is None

    @property
    def brings_back(self) -> bool:
        """Whether it is a reason to list a program that is hidden because you would pay the trip."""
        return self.counts and not self.against

    @property
    def sure(self) -> bool:
        return self.counts and not self.doubts and not self.aid_open


def _named(names: Iterable[str], *texts: str) -> bool:
    """``names_one``, but a short name in capitals ("MUD") counts only in capitals: it may be an
    ordinary word."""
    names = list(names)
    short = [n for n in names if len(n) <= 5 and n.isupper()]
    if any(re.search(rf"\b{re.escape(n)}\b", text) for n in short for text in texts):
        return True
    return names_one([n for n in names if n not in short], *texts)


def event_kind(form: str, title: str, names: tuple[str, ...], config: TripGrants) -> str:
    """The form of a program as a grant would call it. A research conference (by the names you
    listed) comes first, also for a shift or a contest there; then a shift at any other event, and a
    workshop."""
    if _named(config.academic, title, *names):
        return "academic_conference"
    if form == "organizer" or _VOLUNTEER.search(title):
        return "volunteer"
    if form in ("conference", "course", "program", "other") and _WORKSHOP.search(title):
        return "workshop"
    return form


def has_a_part(form: str, title: str) -> bool:
    """Whether you do something at an event, a shift or a contest, and not only attend it."""
    return form == "organizer" or form in CONTESTS or _VOLUNTEER.search(title) is not None


def _rules_out(grant: TripGrant, trip: Trip) -> bool:
    """A shift or a contest at a research conference, and a grant that pays conferences but not
    those: its page speaks of who attends one."""
    listed = (*grant.pays, *grant.maybe)
    research = trip.kind == "academic_conference" and trip.kind not in listed
    return research and trip.has_a_part and "conference" in listed


_KIND_WORDS = {
    "course": "courses",
    "program": "programs like this",
    "volunteer": "volunteer shifts",
    "workshop": "workshops",
    "academic_conference": "research conferences",
    "conference": "conferences",
    "hackathon": "hackathons",
    "contest": "contests",
    "research_contest": "contests",
    "internship": "internships",
}


def _late(grant: TripGrant, trip: Trip, when: "_When") -> bool:
    """Whether its sign-up is still open on the day the grant wants the acceptance. A last day that is
    not before the start is the event itself."""
    closes, last = trip.closes, when.by or grant.last_day
    if grant.must == "attend" or closes is None or last is None:
        return False
    return closes > last and (trip.starts is None or closes < trip.starts)


def _doubts(grant: TripGrant, trip: Trip, config: TripGrants, when: "_When") -> tuple[str, ...]:
    out = []
    if _rules_out(grant, trip):
        out.append(
            "it does not pay for research conferences, and this is one: ask the grant office"
        )
    elif trip.kind not in grant.pays:
        out.append(f"its page does not name {_KIND_WORDS.get(trip.kind, 'this kind of event')}")
    named = names_one(config.professional, *trip.names)
    takes_all = "academic_conference" in (*grant.pays, *grant.maybe)
    if trip.kind == "conference" and not takes_all and not named:
        out.append("it does not pay for research conferences, and this may be one")
    if trip.kind == "workshop" and not takes_all and not named:
        out.append("it pays workshops that teach a skill, and this may be another kind")
    if trip.place is None and (grant.places or grant.maybe_places):
        out.append("where the event is, is not known")
    elif trip.place in grant.maybe_places:
        where = {"near": "nearby", "home": "this country", "abroad": "abroad"}[str(trip.place)]
        out.append(f"its page does not say if {where} counts")
    if trip.starts is None and (grant.starts_from or grant.starts_to):
        out.append("this round is for events of some months, and when it starts is not known")
    if grant.doubt:
        out.append(grant.doubt)
    if _late(grant, trip, when):
        out.append("you need the acceptance first, and its sign-up closes after that day")
    return tuple(out)


def _is_for(grant: TripGrant, trip: Trip, me: Me) -> bool:
    """Whether nothing rules it out: only what is known can."""
    return (
        (trip.kind in (*grant.pays, *grant.maybe) or _rules_out(grant, trip))
        and (not grant.events or names_one(grant.events, *trip.names))
        and (not grant.subjects or bool(set(grant.subjects) & set(trip.subjects)))
        and grant.own_school in (None, trip.own_school)
        and (grant.fee or not trip.charges)
        and (not grant.years or trip.year is None or trip.year in grant.years)
        and (not grant.class_of or trip.class_of is None or trip.class_of in grant.class_of)
        and (trip.starts is None or trip.starts >= (grant.starts_from or trip.starts))
        and (trip.starts is None or trip.starts <= (grant.starts_to or trip.starts))
        and not (grant.aid and me.aid == "no")
        and not (grant.once and grant.id in me.used)
        and (
            not grant.places
            or trip.place is None
            or trip.place in (*grant.places, *grant.maybe_places)
        )
    )


def _span(days: int) -> str:
    many, one = (days // 7, "week") if days and days % 7 == 0 else (days, "day")
    return f"{many} {one}{'' if many == 1 else 's'}"


def _short(day: date, today: date) -> str:
    words = f"{day:%b} {day.day}"
    return words if (day - today).days < FAR_DAYS else f"{words}, {day.year}"


_NO_DATE = "no date given"
_BEFORE = "before it starts"


@dataclass(frozen=True)
class _When:
    """The last day to apply and what it comes from: one that the grant's page gives, by a date or by
    so many days before the event. Where it gives none, or nobody knows when the event starts, there
    is no day, because a made-up one could come too late: ``why`` stands in its place, ``until``
    says what is known of the end, and after ``over`` it is too late for certain."""

    by: date | None
    why: str = ""
    until: str = ""
    over: date | None = None


def _when(grant: TripGrant, trip: Trip, today: date) -> _When:
    if grant.automatic:
        return _When(None)
    last, before = grant.last_day, grant.days_before
    closes = f"the grant itself closes {_short(last, today)}" if last else ""
    if before is None:
        if last is None:
            return _When(None, _NO_DATE)
        if trip.starts is not None and last < trip.starts:
            return _When(last, "the grant's last day", over=last)
        # that day comes after the event or may, and nobody says how long before it you have to ask
        return _When(None, _BEFORE, "" if trip.starts else closes, last)
    ahead = f"{_span(before)} {_BEFORE}" if before else f"the day {_BEFORE}"
    if trip.starts is not None:
        early = trip.starts - timedelta(days=before or 1)
        if last is not None and last <= early:
            return _When(last, "the grant's last day", over=last)
        why = f"{ahead} on {_short(trip.starts, today)}" if before else ahead
        return _When(early, why, over=early)
    # a contest starts on its own last day at the latest; of a course that day says nothing
    cap = trip.closes - timedelta(days=before) if trip.closes and trip.kind in CONTESTS else None
    if trip.closes and cap is not None and (last is None or cap < last):
        words = f"{_short(cap, today)} or earlier, as it ends {_short(trip.closes, today)}"
        return _When(None, ahead, words, cap)
    return _When(None, ahead, closes, last)


def _sum(grant: TripGrant, trip: Trip) -> int | None:
    if trip.place is None:  # not known where: the least it could be
        return min(grant.amount.values(), default=None)
    return grant.amount.get(trip.place)


def _offer(grant: TripGrant, trip: Trip, config: TripGrants, today: date) -> Offer | None:
    if not _is_for(grant, trip, config.me):
        return None
    when = _when(grant, trip, today)
    if when.over is not None and when.over < today:
        return None
    need = None
    if grant.role and grant.role not in config.me.roles:
        need = f"if you {grant.role}"
    elif grant.must == "present" and not names_one(config.me.presents_at, *trip.names):
        need = "if you present research there"
    aid_open = grant.aid and config.me.aid == "unknown"
    doubts = _doubts(grant, trip, config, when)
    amount = _sum(grant, trip)
    against = _rules_out(grant, trip)
    return Offer(grant, amount, when.by, when.why, when.until, doubts, aid_open, need, against)


def offers(config: TripGrants, trip: Trip, today: date) -> tuple[Offer, ...]:
    """The grants that could pay for ``trip`` and can still be applied for: those that count first,
    those that rule out its kind after the others, the sure ones before the maybes, and the bigger
    sum before the smaller. None for an event that has begun."""
    if trip.starts is not None and trip.starts <= today:
        return ()
    found = [o for g in config.grants if (o := _offer(g, trip, config, today)) is not None]
    order = [(not o.counts, o.against, not o.sure, -(o.amount or 0)) for o in found]
    return tuple(o for _, o in sorted(zip(order, found, strict=True), key=lambda pair: pair[0]))


# -- the words ------------------------------------------------------------------------------------

_WITH_AID = "if you get need-based aid"


def _money(offer: Offer) -> str | None:
    if offer.amount is None:
        return None
    return f"{'' if offer.grant.exact else 'up to '}${offer.amount:,}"


def phrase(offer: Offer, today: date) -> str:
    """The end of the reason a program is shown: "a grant pays up to $275 of the trip (apply by
    May 19)". It never sounds as if the trip were paid, and a doubt is said as "may"."""
    grant, money = offer.grant, _money(offer)
    what = f"{money or 'a part'} of the {grant.covers}"
    words = f"a grant {'may pay' if offer.doubts else 'pays'} {what}"
    if offer.aid_open:
        words += f" {_WITH_AID}"
    if offer.by is not None:
        return f"{words} (apply by {_short(offer.by, today)})"
    if grant.automatic or offer.by_why == _NO_DATE:
        return words
    capped = offer.until.split(", as ")[0]  # "Feb 1 or earlier"
    until = f", {capped}" if capped != offer.until else f"; {offer.until}" if offer.until else ""
    return f"{words} (apply {offer.by_why}{until})"


_DOLLARS = re.compile(r"(?<![A-Za-z])\$\s?(\d{1,3}(?:,\d{3})+|\d+)")
_OTHER_MONEY = re.compile(r"[€£¥]|[A-Za-z]\$|\b(?:EUR|GBP|CHF|CAD|AUD|JPY)\b")


def fee_usd(words: str | None) -> int | None:
    """The fee in dollars when ``words`` name one sum, or several with a plus between them; None
    when it is in other money, or which of its sums you pay is not said."""
    text = words or ""
    found = list(_DOLLARS.finditer(text))
    if not found or _OTHER_MONEY.search(text):
        return None
    between = [text[a.end() : b.start()] for a, b in itertools.pairwise(found)]
    if not all("+" in gap for gap in between):
        return None
    return sum(int(m.group(1).replace(",", "")) for m in found)


def _rest(offer: Offer, trip: Trip) -> str:
    """What stays yours to pay."""
    if trip.unsaid:
        return "no page says who pays the rest of the trip"
    if not trip.charges:
        return "you pay the rest of the trip"
    told = f" ({trip.fee})" if trip.fee else ""
    if offer.grant.covers == "flight":
        above = f"what the flight costs above ${offer.amount:,}" if offer.amount else "the flight"
        return f"you pay the fee{told} and {above}"
    usd = fee_usd(trip.fee)
    if usd is None or offer.amount is None:
        return f"you pay the rest: the fee{told} and the trip"
    if usd <= offer.amount:
        return "you pay the rest of the trip"
    return f"you pay the rest: at least ${usd - offer.amount:,} of the fee{told}, and the trip"


def _row(offer: Offer) -> str:
    """The few words that a row always has room for; how much it is stands in the details."""
    return "trip grant" if offer.sure else "maybe a trip grant"


_OPEN = "its page does not"


def _together(doubts: Iterable[str]) -> list[str]:
    """What the page leaves open in one sentence: "its page does not name courses and does not say
    if abroad counts". A doubt about something else stays its own."""
    out: list[str] = []
    for doubt in doubts:
        if out and out[-1].startswith(_OPEN) and doubt.startswith(_OPEN):
            out[-1] += f" and {doubt.removeprefix('its page ')}"
        else:
            out.append(doubt)
    return out


def _beside(offer: Offer, today: date) -> dict[str, str]:
    money = _money(offer) or "amount not stated"
    if offer.need is not None:
        words = f"{money} {offer.need}"
    else:
        words = money if offer.sure or offer.against else f"maybe, {money}"
    if when := f"by {_short(offer.by, today)}" if offer.by else offer.by_why:
        words += f", {when}"
    if offer.against:
        words += "; not for research conferences: ask its office"
    return {"name": offer.grant.name, "url": offer.grant.url, "words": words}


def for_page(found: tuple[Offer, ...], trip: Trip, today: date) -> dict[str, Any] | None:
    """What the page shows of the grants for ``trip``: the best one in full, the others in a line
    each. None when none of them counts."""
    if not found or not found[0].counts:
        return None
    best, grant = found[0], found[0].grant
    first = "You need the acceptance first. " if grant.must == "accepted" else ""
    once = " You can get it once." if grant.once else ""
    beside = [_beside(o, today) for o in found[1:]]  # two rounds of one grant may say the same
    also = [line for n, line in enumerate(beside) if line not in beside[:n]]
    return {
        "id": grant.id,
        "name": grant.name,
        "url": grant.url,
        "source": grant.source,
        "row": _row(best),
        "amount": _money(best),
        "covers": grant.covers,
        "rest": _rest(best, trip),
        "by": best.by.isoformat() if best.by else None,
        "by_why": best.by_why,
        "until": best.until,
        "automatic": grant.automatic,
        "doubts": [*_together(best.doubts), *([f"only {_WITH_AID}"] if best.aid_open else [])],
        "conditions": first + grant.conditions + once,
        "asks": list(grant.asks),
        "also": also,
    }
