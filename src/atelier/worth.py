"""Worth your time: which programs Opportunities shows by default, and the one reason why.

``verdict`` is a pure function of a program, its facts (``atelier.program_facts``), your rules
(``[worth]`` in ``local/fit.toml``) and the day; it reads the program's existing rating, kind and
getting-there facts (``atelier.reach``) where the record says nothing. In order:

1. what you turned round yourself wins, then anything you starred or started;
2. a program you named in ``wanted`` is shown;
3. a program that is not possible for you is hidden, with the reason and, where it is known, when
   it is open to you: another level or class year (yours on the day the program closes, not
   today's), a group or country you are not in, full-time work abroad (a full-time job anywhere,
   with ``hide_full_time_jobs``) unless the trip is paid or the work is one you named under
   ``full_time_for``, weekly meetings abroad during the school year, or an event far away whose
   page says that you pay the trip, unless it is about an interest and a grant of yours could pay
   for it in time (``atelier.trip_grants``);
4. a free tool or a discount is no opportunity (``Verdict.tool``), and contests, talks and the
   subjects you hide have rules of their own;
5. otherwise ONE strong reason is enough: about an interest of yours, a paid trip to a place you
   call cool, a well-known organizer or a hard place to get, real technical work, a rare chance.
   With ``hide_if_only_well_known`` a well-known (not famous) name alone is too little for a
   program that has nothing to do with your interests, unless your own school runs it.

An unknown fact never counts as a no: a program is hidden for want of a reason only when the facts
that could give one are known (``Verdict.unknown`` names the others). Two kinds need a reason that
is known: a hackathon or contest whose size nobody gives is hidden, and says so (with
``[worth.places] contests`` it is shown in the places you would travel to for one, while
``days_to_get_there`` are left before it starts), and a posting for
a job or an internship that names no paid trip is judged on the rest. Nothing is deleted, and with
``on = false``, the default, the page lists everything until you choose "show: worth it" on it.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import partial
from typing import Any

from atelier.kit_links import Kit, kits_of
from atelier.marks import is_sent, stage_of
from atelier.normalize import WATCH_STATUSES
from atelier.program_facts import FORMS, GROUPS, LEVELS, STANDINGS, SUBJECTS
from atelier.search_index import names_one, normalize
from atelier.trip_grants import (
    CONTESTS,
    NO_GRANTS,
    Offer,
    Trip,
    TripGrants,
    event_kind,
    for_page,
    has_a_part,
    offers,
    phrase,
)

TURNS = ("show", "hide")
FULL_TIME = ("anywhere", "abroad", "never")
#: "Europe" in ``[worth.places] contests``: the European Union, its neighbours in the west and north,
#: the Balkans, Moldova and Ukraine.
EUROPE = frozenset(
    [
        "AD",
        "AL",
        "AT",
        "BA",
        "BE",
        "BG",
        "CH",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "ES",
        "FI",
        "FO",
        "FR",
        "GB",
        "GG",
        "GI",
        "GR",
        "HR",
        "HU",
        "IE",
        "IM",
        "IS",
        "IT",
        "JE",
        "LI",
        "LT",
        "LU",
        "LV",
        "MC",
        "MD",
        "ME",
        "MK",
        "MT",
        "NL",
        "NO",
        "PL",
        "PT",
        "RO",
        "RS",
        "SE",
        "SI",
        "SK",
        "SM",
        "UA",
        "VA",
        "XK",
    ]
)
#: What says that you started on a program, in your saved marks (``local/tracking.json``).
STARTED = ("star", "app", "level", "note", "due", "dates")
RATED_HIGH = {"mine_fit": 4, "mine": 2}  # your own rating: 1 to 5, or 0 to 3 in older marks
MAX_LIST, MAX_NAME = 300, 120


@dataclass(frozen=True)
class WantedForm:
    """A kind of program that is always worth it: ``form``, on ``subject`` and ``abroad`` if set."""

    form: str
    why: str
    subject: str | None = None
    abroad: bool = False


@dataclass(frozen=True)
class WorthConfig:
    on: bool = False
    # [worth.me]
    level: str | None = None
    class_of: int | None = None
    countries: tuple[str, ...] = ()
    schools: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    not_in_groups: tuple[str, ...] = ()
    # [worth.places]
    home: tuple[str, ...] = ()
    cool: tuple[str, ...] = ()
    near: tuple[str, ...] = ()
    contest_places: tuple[str, ...] = ()
    # [worth.organizers]
    standings: tuple[str, ...] = ("famous", "well_known")
    known: tuple[str, ...] = ()
    not_known: tuple[str, ...] = ()
    # [worth.numbers]
    essay_prize: int = 0
    big_event: int = 0
    hard_to_get_in: int = 0
    days_to_get_there: int = 21
    # [worth.subjects]
    hidden_subjects: tuple[str, ...] = ()
    technical_subjects: tuple[str, ...] = ()
    counts_as_part: tuple[str, ...] = ()
    interest_subjects: tuple[str, ...] = ()
    rare_subjects: tuple[str, ...] = ()
    # [worth.forms]
    interest_only: tuple[str, ...] = ()
    hide_full_time: str = "never"
    hide_full_time_jobs: bool = False
    full_time_for: tuple[str, ...] = ()
    wanted_forms: tuple[WantedForm, ...] = ()
    # [worth]
    wanted: tuple[str, ...] = ()
    hide_if_only_well_known: bool = False


@dataclass(frozen=True)
class Verdict:
    show: bool
    why: str
    reasons: tuple[str, ...] = ()
    back: str | None = None  # when it is open to you, for "not possible this year"
    ask: tuple[str, ...] = ()  # groups to ask you about, once
    unknown: tuple[str, ...] = ()  # facts that could turn the verdict round
    by: str = "rules"  # or "you", "started"
    note: str | None = None  # what to know about a program that is shown
    tool: bool = False  # a free tool or discount: hidden, on a line of its own
    group: str | None = None  # a hidden one: what the page counts it under, in plain words
    grant: Mapping[str, Any] | None = None  # what could pay the trip (``trip_grants.for_page``)
    place: str | None = None  # where it is, when that is the reason it is shown


# -- your rules -----------------------------------------------------------------------------------


def _table(raw: object, what: str, keys: Iterable[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"fit: {what} must be a table")  # noqa: TRY004
    extra = sorted(set(raw) - set(keys))
    if extra:
        raise ValueError(f"fit: {what} has unknown names: {', '.join(extra)}")
    return raw


def _names(table: Mapping[str, Any], key: str, what: str) -> tuple[str, ...]:
    raw = table.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(v, str) for v in raw):
        raise ValueError(f"fit: {what}.{key} must be a list of text")
    out = tuple(v.strip() for v in raw if v.strip())
    if len(out) > MAX_LIST or any(len(v) > MAX_NAME for v in out):
        raise ValueError(f"fit: {what}.{key} is too long")
    return out


def _choices(
    table: Mapping[str, Any], key: str, what: str, allowed: Iterable[str]
) -> tuple[str, ...]:
    found = _names(table, key, what)
    wrong = [v for v in found if v not in set(allowed)]
    if wrong:
        raise ValueError(f"fit: {what}.{key} knows no {wrong[0]!r}; use {', '.join(allowed)}")
    return found


def _count(table: Mapping[str, Any], key: str, what: str, default: int = 0) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"fit: {what}.{key} must be a whole number of at least 0")
    return value


def _switch(table: Mapping[str, Any], key: str, what: str) -> bool:
    value = table.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"fit: {what}.{key} must be true or false")  # noqa: TRY004
    return value


def _contest_places(places: Mapping[str, Any]) -> tuple[str, ...]:
    found = _names(places, "contests", "worth.places")
    for name in found:
        if len(name) == 2 and not name.isupper():
            told = f"write the country {name!r} as {name.upper()!r}"
            raise ValueError(f"fit: worth.places.contests: {told}")
    return found


def _wanted_form(raw: object, n: int) -> WantedForm:
    what = f"worth.forms.wanted {n}"
    table = _table(raw, what, ("form", "subject", "abroad", "why"))
    form, subject, why = table.get("form"), table.get("subject"), table.get("why")
    abroad = table.get("abroad", False)
    if form not in FORMS or (subject is not None and subject not in SUBJECTS):
        raise ValueError(f"fit: {what} needs a form, and a subject only from the known ones")
    if not isinstance(why, str) or not why.strip() or not isinstance(abroad, bool):
        raise ValueError(f"fit: {what} needs a why in a few words, and abroad is true or false")
    return WantedForm(str(form), why.strip()[:MAX_NAME], subject, abroad)


def parse_worth(raw: object) -> WorthConfig:
    """Your rules from the ``[worth]`` table of ``fit.toml``; an empty one hides nothing. Raises
    ValueError naming what is wrong."""
    parts = ("me", "places", "organizers", "numbers", "subjects", "forms")
    top = _table(raw, "worth", ("on", "wanted", "hide_if_only_well_known", *parts))
    me = _table(
        top.get("me", {}),
        "worth.me",
        ("level", "class_of", "countries", "schools", "groups", "not_in_groups"),
    )
    places = _table(top.get("places", {}), "worth.places", ("home", "cool", "near", "contests"))
    organizers = _table(
        top.get("organizers", {}), "worth.organizers", ("standings", "known", "not_known")
    )
    numbers = _table(
        top.get("numbers", {}),
        "worth.numbers",
        ("essay_prize", "big_event", "hard_to_get_in", "days_to_get_there"),
    )
    subjects = _table(
        top.get("subjects", {}),
        "worth.subjects",
        ("hidden", "technical", "counts_as_part", "interests", "rare"),
    )
    forms = _table(
        top.get("forms", {}),
        "worth.forms",
        (
            "interest_only",
            "hide_full_time",
            "hide_full_time_jobs",
            "full_time_for",
            "wanted",
        ),
    )
    level = me.get("level", "")
    if level not in ("", *LEVELS):
        raise ValueError(f"fit: worth.me.level must be one of {', '.join(LEVELS)}")
    full_time = forms.get("hide_full_time", "never")
    if full_time not in FULL_TIME:
        raise ValueError(f"fit: worth.forms.hide_full_time must be one of {', '.join(FULL_TIME)}")
    wanted_forms = forms.get("wanted", [])
    if not isinstance(wanted_forms, list):
        raise ValueError("fit: worth.forms.wanted must be [[worth.forms.wanted]] tables")  # noqa: TRY004
    standings: tuple[str, ...] = WorthConfig.standings
    if "standings" in organizers:
        standings = _choices(organizers, "standings", "worth.organizers", STANDINGS)
    return WorthConfig(
        on=_switch(top, "on", "worth"),
        level=level or None,
        class_of=_count(me, "class_of", "worth.me") or None,
        countries=tuple(c.upper() for c in _names(me, "countries", "worth.me")),
        schools=_names(me, "schools", "worth.me"),
        groups=_choices(me, "groups", "worth.me", GROUPS),
        not_in_groups=_choices(me, "not_in_groups", "worth.me", GROUPS),
        home=tuple(c.upper() for c in _names(places, "home", "worth.places")),
        cool=_names(places, "cool", "worth.places"),
        near=_names(places, "near", "worth.places"),
        contest_places=_contest_places(places),
        standings=standings,
        known=_names(organizers, "known", "worth.organizers"),
        not_known=_names(organizers, "not_known", "worth.organizers"),
        essay_prize=_count(numbers, "essay_prize", "worth.numbers"),
        big_event=_count(numbers, "big_event", "worth.numbers"),
        hard_to_get_in=_count(numbers, "hard_to_get_in", "worth.numbers"),
        days_to_get_there=_count(
            numbers, "days_to_get_there", "worth.numbers", WorthConfig.days_to_get_there
        ),
        hidden_subjects=_choices(subjects, "hidden", "worth.subjects", SUBJECTS),
        technical_subjects=_choices(subjects, "technical", "worth.subjects", SUBJECTS),
        counts_as_part=_names(subjects, "counts_as_part", "worth.subjects"),
        interest_subjects=_choices(subjects, "interests", "worth.subjects", SUBJECTS),
        rare_subjects=_choices(subjects, "rare", "worth.subjects", SUBJECTS),
        interest_only=_choices(forms, "interest_only", "worth.forms", FORMS),
        hide_full_time=str(full_time),
        hide_full_time_jobs=_switch(forms, "hide_full_time_jobs", "worth.forms"),
        full_time_for=_names(forms, "full_time_for", "worth.forms"),
        wanted_forms=tuple(_wanted_form(r, n) for n, r in enumerate(wanted_forms, 1)),
        wanted=_names(top, "wanted", "worth"),
        hide_if_only_well_known=_switch(top, "hide_if_only_well_known", "worth"),
    )


# -- the program as the rules see it --------------------------------------------------------------


@dataclass(frozen=True)
class _Place:
    name: str | None = None
    online: bool | None = None
    abroad: bool | None = None
    cool: bool | None = None
    far: bool | None = None


_FAR = ("flight", "abroad")


def _place(fact: Mapping[str, Any] | None, reach: Mapping[str, Any], rules: WorthConfig) -> _Place:
    """Where it is, by the record, else by the getting-there facts. ``far`` is the distance atlr
    worked out from your bases; without one, abroad and your cool places are far, your near
    places are not, and any other is unknown."""
    mode = reach.get("mode")
    if mode == "–":
        mode = None
    if fact is None:
        if mode is None:
            return _Place()
        name, online = reach.get("place"), mode in ("remote", "no trip")
        abroad: bool | None = mode == "abroad"
        near = names_one(rules.near, name)
        other = None if mode == "flight" else abroad  # a flight may go to a place you call cool
        cool = not near and (names_one(rules.cool, name) or other)
        return _Place(name, online, abroad, cool, mode in _FAR and not near)
    if fact.get("online"):
        return _Place(None, True, False, False, False)
    parts = [fact.get(k) for k in ("city", "region", "country")]
    name = next((p for p in parts if p), None)
    if name is None:
        return _Place(online=fact.get("online"))
    abroad = parts[2] not in rules.home if parts[2] and rules.home else None
    if not parts[2] and names_one(("abroad",), parts[1]):
        abroad = True  # in more than one country
    if reach.get("campus") and not names_one((str(reach.get("place")),), *parts):
        mode = None  # only a guess, from whose site it is on: the record names another place
    near = names_one(rules.near, *parts, ", ".join(p for p in parts if p))
    cool = not near and (names_one(rules.cool, *parts) or abroad)
    far = not near and (mode in _FAR if mode is not None else cool or None)
    return _Place(name, fact.get("online"), abroad, cool, far)


@dataclass(frozen=True)
class _Seen:
    """One program: its record with the existing facts laid under it, and your rules."""

    item: Mapping[str, Any]
    facts: Mapping[str, Any]
    rules: WorthConfig
    interests: frozenset[str]
    today: date
    closes: date  # the day that decides your class year (``_closes``)
    place: _Place = field(default_factory=_Place)
    trip: Trip = field(default_factory=lambda: Trip(""))  # as a grant asks for it
    offers: tuple[Offer, ...] = ()  # the grants that could pay for it

    def get(self, name: str, part: str) -> Any:
        fact = self.facts.get(name)
        return fact.get(part) if fact is not None else None

    @property
    def form(self) -> str:
        found = self.get("form", "value")
        if found is not None:
            return str(found)
        kind = self.item.get("kind") or {}
        if kind.get("noun") == "hackathon":
            return "hackathon"
        return "contest" if kind.get("verb") == "compete" else "other"

    @property
    def attended(self) -> bool:
        forms = ("talk", "exhibition", "performance", "info_session", "conference")
        return self.form in forms or (self.item.get("kind") or {}).get("verb") == "attend"

    @property
    def subject(self) -> str | None:
        """What it is mainly about."""
        return next(iter(self.subjects), None)

    @property
    def own_school(self) -> bool:
        """Whether your own school runs or hosts it, or it is for its students."""
        names = (
            self.get("organizer", "name"),
            self.item.get("organisation"),
            self.item.get("title"),
        )
        return names_one(self.rules.schools, *names, *(self.get("who", "schools") or ()))

    @property
    def travel(self) -> str | None:
        found = self.get("trip", "travel")
        if found is not None:
            return str(found)
        reach = self.item.get("reach") or {}
        return {"full": "full", "partial": "part", "no": "no"}.get(str(reach.get("travel")))

    @property
    def housing(self) -> str | None:
        found = self.get("trip", "housing")
        if found is not None:
            return str(found)
        reach = self.item.get("reach") or {}
        return {"full": "full", "partial": "part", "no": "no"}.get(str(reach.get("housing")))

    @property
    def pay(self) -> str | None:
        found = self.get("pay", "value")
        if found is not None:
            return str(found)
        perks = (self.item.get("assessment") or {}).get("perks") or ()
        stipend = any(p.get("kind") == "stipend" for p in perks)
        return "paid" if stipend or self.item.get("paid") is True else None

    @property
    def subjects(self) -> list[str]:
        return self.get("topic", "subjects") or []

    @property
    def standing(self) -> str | None:
        """The organizer's standing, with the names you know or do not rate laid over it."""
        names = (self.get("organizer", "name"), self.item.get("organisation"))
        if names_one(self.rules.not_known, *names):
            return "little_known"
        if names_one(self.rules.known, *names):
            return "famous"
        found = self.get("organizer", "standing")
        return None if found is None else str(found)

    @property
    def known(self) -> bool | None:
        standing = self.standing
        return None if standing is None else standing in self.rules.standings

    @property
    def organizer(self) -> str:
        return self.get("organizer", "name") or self.item.get("organisation") or "the organizer"


# -- 3: not possible for you ----------------------------------------------------------------------

_LEVEL_WORDS = {
    "high_school": "high school only",
    "undergraduate": "undergraduates only",
    "graduated": "needs a finished degree",
    "masters": "master's level only",
    "phd": "PhD level only",
    "postdoc": "postdocs only",
    "professional": "working professionals only",
}
_YEAR_WORDS = {1: "first-years", 2: "sophomores", 3: "juniors", 4: "seniors"}
_GROUP_WORDS = {
    "women": "women",
    "black": "Black students",
    "hispanic_latino": "Hispanic or Latino students",
    "native_american": "Native American students",
    "asian": "Asian students",
    "underrepresented": "underrepresented groups",
    "lgbtq": "LGBTQ students",
    "first_generation": "first-generation students",
    "low_income": "low-income students",
    "disability": "people with a disability",
    "veteran": "veterans",
    "religious": "a religious community",
    "other": "a particular group",
}


#: What the hidden programs are counted under, in plain words; the row's own reason says more. A
#: hidden subject is its own group ("about politics and public policy").
_ENDED = "no longer running"
_LEVEL = "for another level of study or work"
_GROUP = "for a group you have not said you are in"
_ELSEWHERE = "only for other schools or countries"
_CLASS = "for another class year"
_FULL_TIME = "full-time work"
_WEEKLY = "every week abroad, beside your classes"
_YOU_PAY = "far away, and you would pay the trip"
_ESSAY = "essay contests with a small prize or none"
_CONTESTS = "hackathons and contests that are small or by an ordinary organizer"
_TOO_SOON = "hackathons and contests too soon to travel to"
_EVENTS = "talks and shows not on your interests"
_NAME_ONLY = "not about your interests, only a well-known name"
_NO_REASON = "not about your interests, ordinary organizer"


def _listed(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def class_year(class_of: int, today: date) -> int:
    """The class year (1: first-year) of somebody who graduates in ``class_of``; the academic
    year turns on July 1."""
    return 4 - (class_of - (today.year + (today.month >= 7)))


_CYCLE = re.compile(r"(?<!class of )\b20\d\d\b", re.IGNORECASE)


def _iso_day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _closes(item: Mapping[str, Any], today: date) -> date:
    """The day that decides which class year you are in: the program's own date, or, for a cycle
    that has none yet, the end of the year before the first one its title names (applications for
    summer 2033 close in the school year 2032-33). Never before today."""
    if item.get("deadline") and item.get("deadline_kind") == "real":
        return max(today, _iso_day(item["deadline"]) or today)
    cycle = _CYCLE.search(str(item.get("title") or ""))
    return max(today, date(int(cycle.group()) - 1, 12, 31)) if cycle else today


def _wait(see: _Seen, class_of: int) -> tuple[str, int | None] | None:
    """(who it is for, in how many years that is you, None: never again) when your class is not
    among those that may apply; None when it is, or nothing is said."""
    classes = see.get("who", "class_of")
    if classes:
        if class_of in classes:
            return None
        ahead = class_of - max(classes)
        words = _listed([str(c) for c in sorted(classes)])
        return f"Class of {words} only", ahead if ahead > 0 else None
    years = see.get("who", "years")
    now = class_year(class_of, see.closes)
    if not years or now in years:
        return None
    later = [y - now for y in years if y > now]
    words = _listed([_YEAR_WORDS[y] for y in sorted(years)])
    return f"{words} only", min(later) if later else None


def _school_year(day: date) -> int:
    """The year in which the school year of ``day`` began."""
    return day.year - (day.month < 7)


def _back(ahead: int | None, every_year: bool | None, see: _Seen) -> str | None:
    """When it is open to you, in words: a promise only for a program known to come each year."""
    if ahead is None or every_year is False:
        return None
    start = _school_year(see.closes) + ahead
    soon = start == _school_year(see.today) + 1
    when = "next year" if soon else f"in {start}–{(start + 1) % 100:02d}"
    return f"back {when}" if every_year else f"open to your class {when}, if it comes back"


def _full_time(see: _Seen, where: str) -> str | None:
    """Why full-time work is not possible for you; None when it is."""
    if see.get("time", "value") != "full_time":
        return None
    rules, job = see.rules, see.form == "job"
    named = {n.casefold() for n in rules.full_time_for}
    if see.known and named & {n.casefold() for n in _about(see)}:
        return None
    paid = see.travel == "full" and see.housing in ("full", "not_needed")
    away = rules.hide_full_time == "abroad" and see.place.abroad
    if (rules.hide_full_time == "anywhere" or away) and (job or not (paid and see.place.cool)):
        return f"full-time {where}".rstrip()
    return "a full-time job" if rules.hide_full_time_jobs and job else None


_FOCUSED = re.compile(r"\((women|lgbtq)[^()]{0,40}\bfocused\)", re.IGNORECASE)


def _focus(see: _Seen) -> list[str]:
    """The group a contest is focused on, as a list of hackathons says it after the place:
    "(women/non-binary focused)"."""
    found = _FOCUSED.search(str(see.item.get("description") or ""))
    return [found.group(1).lower()] if found and see.form in CONTESTS else []


def _impossible(see: _Seen) -> Verdict | None:
    rules = see.rules
    if see.get("time", "ended"):
        return Verdict(False, "no longer runs", group=_ENDED)
    levels = see.get("who", "levels")
    if rules.level and levels and rules.level not in levels:
        lowest = min(levels, key=LEVELS.index)
        return Verdict(False, _LEVEL_WORDS[lowest], group=_LEVEL)
    groups = see.get("who", "groups") or _focus(see)
    if groups and not set(groups) & set(rules.groups):
        said = see.get("who", "words") if groups == ["other"] else None
        ask = tuple(g for g in groups if g not in rules.not_in_groups)
        open_question = ("whether you are in this group",) if ask else ()
        words = f"for {said or _GROUP_WORDS[groups[0]]}"
        return Verdict(False, words, ask=ask, unknown=open_question, group=_GROUP)
    countries, schools = see.get("who", "countries"), see.get("who", "schools")
    elsewhere = rules.countries and countries and not set(countries) & set(rules.countries)
    other_school = rules.schools and schools and not names_one(rules.schools, *schools)
    if elsewhere or other_school:
        said = see.get("who", "words") or _listed([str(v) for v in schools or countries])
        return Verdict(False, f"only for {said}", group=_ELSEWHERE)
    if rules.class_of and (not levels or "undergraduate" in levels):
        wait = _wait(see, rules.class_of)
        if wait is not None:
            back = _back(wait[1], see.get("time", "every_year"), see)
            return Verdict(False, wait[0], back=back, group=_CLASS)
    where = f"in {see.place.name}" if see.place.name else ""
    if (busy := _full_time(see, where)) is not None:
        return Verdict(False, busy, group=_FULL_TIME)
    weekly = see.get("time", "value") == "part_time" and see.form in ("program", "course", "job")
    if weekly and see.place.abroad and see.travel not in ("full", "part"):
        why = f"every week {where}, beside your classes".replace("  ", " ")
        return Verdict(False, why, group=_WEEKLY)
    speaks = _yours(see) or _contest_place(see)
    if _you_pay(see) and not (speaks and any(o.brings_back for o in see.offers)):
        return Verdict(False, f"{where or 'far away'}, trip not paid", group=_YOU_PAY)
    return None


def _far_event(see: _Seen) -> bool:
    """Something far away that you go to and nobody pays you for."""
    return bool(see.place.far) and (see.attended or see.pay in ("unpaid", "fee"))


def _yours(see: _Seen) -> bool:
    """An event far away about an interest of yours, in a hidden subject by its own rule."""
    hidden = see.subject in see.rules.hidden_subjects and see.form not in see.rules.interest_only
    return _far_event(see) and _interest(see, only_parts=hidden) is not None


def _you_pay(see: _Seen) -> bool:
    """An event far away whose page says that nobody pays the trip."""
    return see.travel == "no" and _far_event(see)


def _payable(see: _Seen) -> bool:
    return bool(see.offers) and see.offers[0].counts


def _size(see: _Seen) -> int:
    """How many take part, 0 when nobody says."""
    return max((see.get("size", k) or 0 for k in ("attending", "admitted")), default=0)


def _contest_place(see: _Seen) -> bool:
    """A contest in person in a place you would travel to for one (``[worth.places] contests``): a
    country, "Europe" or a city by its own name, so no suburb. Elsewhere abroad only when a page says
    that students of any country may enter and something is paid."""
    if see.form not in CONTESTS or see.place.online is True or not see.rules.contest_places:
        return False
    city, country = see.get("place", "city"), see.get("place", "country")
    listed = see.rules.contest_places
    if country in listed or ("Europe" in listed and country in EUROPE):
        return True
    if city and normalize(str(city)) in {normalize(n) for n in listed}:
        return True
    read = str(see.get("who", "source") or "").startswith("http")
    anybody = read and see.get("who", "countries") == []
    return bool(see.place.abroad) and anybody and bool({see.travel, see.housing} & {"full", "part"})


def _contest_away(see: _Seen) -> bool:
    """A contest in person, abroad or in a cool place or one of yours: whatever it is shown for, a
    grant could help with the way there."""
    far = see.place.cool or _contest_place(see)
    in_person = see.form in CONTESTS and see.place.online is not True
    return bool(see.rules.contest_places) and in_person and bool(far)


def _too_soon(see: _Seen) -> bool:
    """Whether there is no time left to get there. Only the start counts: not known is no no, and a
    sign-up that closes tomorrow says nothing about the way there."""
    starts = _iso_day(see.item.get("starts"))
    edge = see.today + timedelta(days=see.rules.days_to_get_there)
    return starts is not None and starts < edge


def _with_grants(see: _Seen, grants: TripGrants) -> _Seen:
    """``see`` with the grants that could pay the trip, when its page says that nobody does or says
    nothing: for a program about an interest, and for a contest you would go to for its place, also
    when nobody has read who pays. Any other program may then well pay the trip itself. Not for one
    that is closed or for next year: there is no trip to pay now."""
    if see.item.get("open_status") in WATCH_STATUSES:
        return see
    if see.travel not in (*_UNSAID, "no"):
        return see
    if not (see.travel is not None and _yours(see)) and not _contest_away(see):
        return see
    title = str(see.item.get("title") or "")
    said = (title, see.item.get("organisation"), see.get("organizer", "name"))
    names = tuple(str(n) for n in said if n)
    abroad, class_of = see.place.abroad, see.rules.class_of
    own_day = see.item.get("date_role") == "closes" and see.item.get("deadline_kind") == "real"
    trip = Trip(
        kind=event_kind(see.form, title, names, grants),
        names=names,
        place=None if abroad is None else "abroad" if abroad else "home",
        subjects=tuple(see.subjects),
        own_school=see.own_school,
        charges=None if see.pay is None else see.pay == "fee",
        fee=see.get("pay", "words"),
        starts=_iso_day(see.item.get("starts")),
        closes=_iso_day(see.item.get("deadline")) if own_day else None,
        year=class_year(class_of, see.today) if class_of else None,
        class_of=class_of,
        unsaid=see.travel in _UNSAID,
        has_a_part=has_a_part(see.form, title),
    )
    return replace(see, trip=trip, offers=offers(grants, trip, see.today))


def _granted(see: _Seen, found: Verdict) -> Verdict:
    """``found`` with the grant that could pay the trip, in its reason and for the page."""
    if not found.show or not _payable(see):
        return found
    why = f"{found.why}; {phrase(see.offers[0], see.today)}"
    note = None if found.note == _WHO_PAYS else found.note  # the grant's own words say it
    return replace(found, why=why, note=note, grant=for_page(see.offers, see.trip, see.today))


# -- 5: the strong reasons ------------------------------------------------------------------------


def _touched(see: _Seen, *how: str) -> list[str]:
    """Your interests it touches in one of these ways."""
    found = see.get("topic", "interests") or ()
    names = [str(i["name"]) for i in found if i["how"] in how]
    return [n for n in names if n.casefold() in see.interests]  # the others you removed since


def _about(see: _Seen, *, only_parts: bool = False) -> list[str]:
    """The interests it is really about. ``counts_as_part`` names those that count as a part of
    another field, and in a hidden subject too (``only_parts``)."""
    parts = {n.casefold() for n in see.rules.counts_as_part}
    main = [] if only_parts else _touched(see, "main")
    return [n for n in _touched(see, "main", "part") if n in main or n.casefold() in parts]


def _interest(see: _Seen, *, only_parts: bool = False) -> str | None:
    if about := _about(see, only_parts=only_parts):
        return f"about {about[0]}"
    if see.subject in see.rules.interest_subjects and not only_parts:
        return f"about {SUBJECTS[see.subject]}"
    rating = see.item.get("rating") or {}
    if see.facts.get("topic") is None and not only_parts and rating.get("score") == 3:
        return "a strong fit by its rating"
    return None


_STAY = "paid stay in"
_UNSAID = (None, "not_stated")
_WHO_PAYS = "no page says who pays the trip"


def _trip(see: _Seen) -> str | None:
    """A paid trip to a cool place, on any topic; one paid in part only when it is a rare chance."""
    if not see.place.cool:
        return None
    where = see.place.name or "a place abroad"
    if see.travel == "full" and see.housing in ("full", "not_needed"):
        return f"paid trip to {where}"
    if see.travel in ("full", "part") and see.get("unusual", "value"):
        return f"a rare trip to {where}, partly paid"
    # a stipend and a place to sleep, and nobody says that you pay the way there
    kept = see.travel in _UNSAID and see.housing in ("full", "part")
    return f"{_STAY} {where}" if see.pay == "paid" and kept else None


def _name(see: _Seen) -> str | None:
    return f"well known: {see.organizer}" if see.known else None


def _hard(see: _Seen) -> str | None:
    percent = see.get("size", "percent")
    if percent is not None and percent <= see.rules.hard_to_get_in:
        return f"hard to get in: about {percent} in 100"
    return None


def _technical(see: _Seen) -> str | None:
    if see.get("technical", "value") != "strong":
        return None
    counts = see.rules.technical_subjects
    if counts and not set(counts) & set(see.subjects):
        return None
    what = see.get("technical", "what")
    return f"real technical work: {what}" if what else "real technical work"


def _rare(see: _Seen) -> str | None:
    if not see.get("unusual", "value"):
        subject = see.subject
        if subject not in see.rules.rare_subjects or see.pay != "paid":
            return None
        strong = see.get("technical", "value") == "strong"
        return f"a rare subject: paid research on {SUBJECTS[subject]}" if strong else None
    if see.pay in ("unpaid", "fee") and see.travel not in ("full", "part"):
        return None
    what = see.get("unusual", "what")
    return f"a rare chance: {what}" if what else "a rare chance"


def _wanted_kind(see: _Seen) -> str | None:
    for kind in see.rules.wanted_forms:
        subject = kind.subject is None or kind.subject in see.subjects
        if kind.form == see.form and subject and (see.place.abroad or not kind.abroad):
            return kind.why
    return None


#: What people are hired for: such a posting would say so if it paid the way there.
_POSTINGS = ("job", "internship", "ambassador", "organizer", "other")


def _missing(see: _Seen) -> tuple[str, ...]:
    """The unknown facts that could have given a strong reason on their own."""
    out = []
    if see.facts.get("topic") is None:
        out.append("what it is about")
    if see.known is None:
        out.append("who runs it")
    technical = see.rules.technical_subjects
    could = not see.subjects or not technical or set(technical) & set(see.subjects)
    if could and see.get("technical", "value") is None:
        out.append("the work")
    if see.form in _POSTINGS and see.travel is None:
        return tuple(out)
    cool = see.place.cool or (see.place.cool is None and see.place.online is not True)
    paid = see.travel in (None, "full") and see.housing in (None, "full", "not_needed")
    if cool and paid:  # with both known it would have been a reason
        out.append("where it is" if see.place.cool is None else "who pays the trip")
    return tuple(out)


def _only_a_name(see: _Seen, found: Verdict) -> Verdict | None:
    """With ``hide_if_only_well_known``: the verdict on a program off your interests that has a
    well-known organizer and nothing else; None when there is more to it, or there may be."""
    if not see.rules.hide_if_only_well_known or see.standing != "well_known" or see.own_school:
        return None
    if found.reasons != (_name(see),) or _touched(see, "main", "part"):
        return None
    if _missing(see) or _technical(see):  # a contest does not name the work among its reasons
        return None
    why = f"not about your interests, only a well-known organizer: {see.organizer}"
    return Verdict(False, why, group=_NAME_ONLY)


def _found(*reasons: str | None) -> Verdict | None:
    known = tuple(r for r in reasons if r)
    return Verdict(True, known[0], known) if known else None


def _open(why: str, *unknown: str) -> Verdict:
    return Verdict(True, why, unknown=unknown)


# -- 4: kinds with rules of their own -------------------------------------------------------------


def _essay(see: _Seen) -> Verdict:
    usd = see.get("prize", "usd")
    enough = f"${usd:,} prize" if usd and usd >= see.rules.essay_prize else None
    found = _found(enough, _trip(see), _name(see))
    if found:
        return found
    if usd is None or see.known is None:
        what = "the prize" if usd is None else "who runs it"
        return _open(f"essay contest, {what} is not known yet", what)
    why = f"essay contest, ${usd:,} prize" if usd else "essay contest, no prize"
    return Verdict(False, why, group=_ESSAY)


def _by_a_high_school(see: _Seen) -> bool:
    """Whether its organizer is a high school, for a reader who is at none; not when the record says
    who may enter and names their level."""
    level, allowed = see.rules.level, see.get("who", "levels") or ()
    if level in (None, "high_school", *allowed):
        return False
    said = (see.get("organizer", "name"), see.get("organizer", "why"), see.item.get("organisation"))
    return names_one(("high school",), *said)


def _contest(see: _Seen) -> Verdict:
    """A hackathon or contest: in person and known or big, online only by a known organizer that
    is no student club, or research-style by a real one."""
    name = "hackathon" if see.form == "hackathon" else "contest"
    if _by_a_high_school(see):
        return Verdict(False, f"{name} by a high school", group=_LEVEL)
    online = see.place.online
    club = see.get("organizer", "type") == "student_club"
    size = _size(see)
    big = online is not True and 0 < see.rules.big_event <= size
    known = see.known and not (online and club)
    research = see.form == "research_contest" and see.standing not in (None, "little_known")
    found = _found(
        _wanted_kind(see),
        _trip(see),
        _name(see) if known else None,
        "run at your own school" if see.own_school and online is not True else None,
        f"a big one: about {size:,} people" if big else None,
        "a research-style contest" if research else None,
    )
    if found:
        return (see.form == "contest" and _only_a_name(see, found)) or found
    if _contest_place(see) and not size:
        where = str(see.place.name)
        if _too_soon(see):
            return Verdict(False, f"{name} in {where}, too soon to get there", group=_TOO_SOON)
        why = f"{name} in {where}, size not said"
        note = _WHO_PAYS if see.travel in _UNSAID else None
        unknown = ("how many attend",)
        return Verdict(True, why, (why,), unknown=unknown, note=note, place=where)
    if see.known is None:
        return _open(f"{name}, who runs it is not known yet", "who runs it")
    small = see.standing == "little_known" or 0 < size < see.rules.big_event
    words = [w for w in ("small" if small else "", "online" if online else "", name) if w]
    why = " ".join(words) + ("" if small else " by an ordinary organizer")
    if size or online:
        return Verdict(False, why, group=_CONTESTS)
    unknown = ("how many attend",)
    return Verdict(False, f"{why}, size not known", unknown=unknown, group=_CONTESTS)


def _hidden_subject(see: _Seen) -> Verdict:
    found = _found(_interest(see, only_parts=True), _trip(see))
    if found:
        return found
    asked = ("who pays the trip",) if see.place.cool and see.travel is None else ()
    if asked and see.form not in _POSTINGS:
        return _open("not known yet: who pays the trip", *asked)
    why = f"about {SUBJECTS[str(see.subject)]}"
    return Verdict(False, why, unknown=asked, group=why)


def _by_kind(see: _Seen) -> Verdict | None:
    if see.form == "essay_contest":
        return _essay(see)
    if see.subject in see.rules.hidden_subjects and see.form not in see.rules.interest_only:
        return _hidden_subject(see)
    if see.form in CONTESTS:
        return _contest(see)
    if see.form in see.rules.interest_only:
        found = _found(_wanted_kind(see), _interest(see), _trip(see))
        if found or see.facts.get("topic") is None:
            return found or _open("what it is about is not known yet", "what it is about")
        words = see.get("topic", "words")
        why = f"{see.form}, not on your interests" + (f": {words}" if words else "")
        return Verdict(False, why, group=_EVENTS)
    return None


def _general(see: _Seen) -> Verdict:
    found = _found(
        _wanted_kind(see),
        _interest(see),
        _trip(see),
        _name(see),
        _hard(see),
        _technical(see),
        _rare(see),
    )
    if found:
        return _only_a_name(see, found) or found
    missing = _missing(see)
    if missing:
        return Verdict(True, f"not known yet: {missing[0]}", unknown=missing)
    named = next(
        (i["name"] for i in see.get("topic", "interests") or () if i["how"] != "main"), None
    )
    about = f"only touches {named}" if named else "not about your interests"
    little = see.standing == "little_known"
    why = f"{about}, {'little-known' if little else 'ordinary'} organizer"
    return Verdict(False, why, group=_NO_REASON)


def _noted(see: _Seen, found: Verdict) -> Verdict:
    """``found`` with what you should know about a program that is shown all the same."""
    if not found.show:
        return found
    stay = any(r.startswith(_STAY) for r in found.reasons)
    if (stay or (see.attended and see.place.far)) and see.travel in _UNSAID:
        asked = "who pays the trip"
        unknown = found.unknown if asked in found.unknown else (*found.unknown, asked)
        return replace(found, note=_WHO_PAYS, unknown=unknown)
    if see.get("time", "value") == "full_time":
        return replace(found, note="full-time during the school year")
    return found


def verdict(
    item: Mapping[str, Any],
    facts: Mapping[str, Any] | None,
    rules: WorthConfig,
    *,
    today: date,
    interests: Iterable[str] = (),
    turned: str | None = None,
    started: bool = False,
    grants: TripGrants = NO_GRANTS,
) -> Verdict:
    """Whether ``item`` (its site JSON) is worth your time, and why (see the module docstring).
    ``facts`` is its record, None when nobody has judged it yet; ``interests`` your interests by
    name; ``turned`` what you said yourself ("show" or "hide"); ``started`` whether you starred it,
    rated it high or started on it; ``grants`` what you could apply for to pay a trip."""
    if turned in TURNS:
        return Verdict(turned == "show", "you said so", by="you")
    if started:
        return Verdict(True, "you starred it, rated it high or started on it", by="started")
    if not rules.on:
        return Verdict(True, "")
    record = facts or {}
    place = _place(record.get("place"), item.get("reach") or {}, rules)
    mine = frozenset(n.casefold() for n in interests)
    see = _with_grants(_Seen(item, record, rules, mine, today, _closes(item, today), place), grants)
    impossible = _impossible(see)
    if names_one(rules.wanted, item.get("title"), item.get("organisation")):
        why = "you asked for this one"
        back = impossible and "; ".join(p for p in (impossible.why, impossible.back) if p)
        return _granted(see, Verdict(True, why, (why,), back=back or None))
    if impossible is not None:
        if impossible.ask:  # worth a question only when the answer could bring it back
            open_to_all = {**record, "who": {**(record.get("who") or {}), "groups": []}}
            unfocused = {**item, "description": None}  # nor by what its list says (``_focus``)
            again = verdict(
                unfocused, open_to_all, rules, today=today, interests=interests, grants=grants
            )
            if not again.show:
                return replace(impossible, ask=(), unknown=())
        return impossible
    if facts is None:
        return _open("not judged yet", "everything")
    if see.form == "free_tool":
        return Verdict(False, "a free tool or discount, not an opportunity", tool=True)
    return _granted(see, _noted(see, _by_kind(see) or _general(see)))


# -- the site -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class WorthInput:
    """What the site build needs: your rules, the interests' names, the saved entries by program id
    (``atelier.me.ratings.export_facts``), your marks by program id, your grants, and your
    applications' kits (``atelier.apply_kits``)."""

    rules: WorthConfig
    interests: tuple[str, ...] = ()
    facts: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    marks: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    grants: TripGrants = NO_GRANTS
    kits: tuple[Kit, ...] = ()


def _ids(item: Mapping[str, Any]) -> list[str]:
    ids = [item["id"], *(item.get("merged_ids") or ()), *(item.get("former_ids") or ())]
    return [i for i in ids if isinstance(i, str)]


def _turned(marks: list[Mapping[str, Any]]) -> str | None:
    """Your latest word among the marks of a program, its copies and the other dates of its event
    (its own first); None also when the latest took a verdict back."""
    said = [m for m in marks if m.get("worth") in TURNS or m.get("worth_at")]
    word = max(said, key=lambda m: str(m.get("worth_at") or "")).get("worth") if said else None
    return str(word) if word in TURNS else None


def has_started(marks: Iterable[Mapping[str, Any]]) -> bool:
    """Whether you starred the program, rated it high, or started on it in any other way."""
    for mark in marks:
        if any(mark.get(k) for k in STARTED) or mark.get("follow") not in (None, "", "off"):
            return True
        rated = next((k for k in RATED_HIGH if isinstance(mark.get(k), int)), None)
        if rated is not None and mark[rated] >= RATED_HIGH[rated]:
            return True
    return False


def _is_in(
    item: Mapping[str, Any],
    marks: list[Mapping[str, Any]],
    kits: Mapping[str, Kit],
    known: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Whether your application is in, by your stage, the data's, or its kit's tick on To do."""
    kit = kits.get(item["id"])
    ticked = known.get(f"kit:{kit['slug']}", {}) if kit else None
    app = next((m["app"] for m in marks if m.get("app")), "")
    return is_sent(stage_of(item, app, ticked))


def annotate(items: Iterable[dict[str, Any]], given: WorthInput, today: date) -> dict[str, Any]:
    """Give every program (site JSON, in place) its ``worth`` and ``worth_facts`` and return the
    page's summary. The verdicts are the same whether the rules are on or not: ``on`` says only
    which of the two lists the page opens with. The summary is ``{on, shown, hidden, tools, unjudged, ask: [{group, words, programs}],
    ask_about: [{id, words}]}``: the free tools, which are not among the hidden, the groups to ask you about once, and the programs for a group that has no
    name of its own. Only programs that would be shown if you are in the group are asked about.
    The dates of an event that repeats share its facts and your word, and count once."""
    rules = replace(given.rules, on=True)
    counts = {"shown": 0, "hidden": 0, "tools": 0, "unjudged": 0}
    asks: dict[str, int] = {}
    about: list[dict[str, str]] = []
    items = list(items)
    series = {i: item["series"] for item in items if item.get("series") for i in _ids(item)}
    of_event: dict[str, list[Mapping[str, Any]]] = {}
    for i, mark in given.marks.items():
        if event := series.get(i) or mark.get("series"):
            of_event.setdefault(event, []).append(mark)
    kits = kits_of(given.kits, [i for i in items if i.get("type") != "lab"])
    counted: set[str] = set()
    for item in items:
        if item.get("type") == "lab":
            continue
        ids = _ids(item)
        dates = [d["id"] for d in item.get("dates") or ()]
        entry = next((given.facts[i] for i in (*ids, *dates) if i in given.facts), None)
        facts = entry["facts"] if entry is not None else None
        marks = [given.marks[i] for i in ids if i in given.marks]
        started = bool(item.get("application")) or has_started(marks)
        judged = partial(
            verdict,
            facts=facts,
            rules=rules,
            today=today,
            interests=given.interests,
            grants=given.grants,
        )
        ruled = judged(item)
        if item.get("open_status") in WATCH_STATUSES and _is_in(item, marks, kits, given.marks):
            open_ = judged({**item, "open_status": None})  # its grant begins with the acceptance
            ruled = open_ if open_.grant and open_.grant["by"] else ruled
        final = ruled
        if (turned := _turned(marks + of_event.get(item.get("series") or "", []))) or started:
            final = verdict(item, facts, rules, today=today, turned=turned, started=started)
        item["worth"] = {
            "show": final.show,
            "why": final.why,
            "by": final.by,
            "rule": {
                "show": ruled.show,
                "why": ruled.why,
                "group": ruled.group,
                "tool": ruled.tool,
            },
            "reasons": list(ruled.reasons),
            "back": ruled.back,
            "unknown": list(ruled.unknown),
            "note": ruled.note,
            "grant": ruled.grant,
            "place": ruled.place,
            "tool": final.tool,
        }
        item["worth_facts"] = facts
        if item.get("status", "active") != "active" or item["id"] in counted:
            continue
        counted.update(dates)
        counts["tools" if final.tool else "shown" if final.show else "hidden"] += 1
        counts["unjudged"] += facts is None
        for group in ruled.ask:
            if group == "other":
                about.append({"id": item["id"], "words": ruled.why.removeprefix("for ")})
            else:
                asks[group] = asks.get(group, 0) + 1
    ask = [
        {"group": g, "words": _GROUP_WORDS[g], "programs": n}
        for g, n in sorted(asks.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return {"on": given.rules.on, **counts, "ask": ask, "ask_about": about}
