"""One facts record per program: what the "worth your time" verdict (``atelier.worth``) rests on.

A record says who organizes the program and how well known they are, who can apply, how many get
in, the prize, the place, who pays the trip, what it is about and whether there is real technical
work in it. Every fact is an object with a ``source`` (the page it was read on, ``record`` for the
text atlr already holds, or ``knowledge`` where general knowledge may answer), or null: unknown.
A fact without a source is unknown, and unknown never counts as a no.

``facts_schema`` is the one definition: the rating step puts it in its prompt (``atelier.me.rate``),
people who judge by hand or with the web get it as a file, and ``clean_record`` checks every answer
against it, wherever it came from. Records are saved beside the ratings (``atelier.me.ratings``).
"""

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from atelier.me.text import redact, squash
from atelier.netguard import public_url

VERSION = 1  # bump when a fact changes its meaning: every program is asked about again
MAX_AGE = 300  # days a record holds; a program's next cycle is then judged anew
RECORD, KNOWLEDGE = "record", "knowledge"
MAX_URL = 2000

LEVELS = ("high_school", "undergraduate", "graduated", "masters", "phd", "postdoc", "professional")
STANDINGS = ("famous", "well_known", "established", "little_known")
FORMS = (
    "hackathon",
    "essay_contest",
    "research_contest",
    "contest",
    "talk",
    "exhibition",
    "performance",
    "info_session",
    "conference",
    "course",
    "program",
    "internship",
    "job",
    "ambassador",
    "organizer",
    "grant",
    "scholarship",
    "free_tool",
    "other",
)
SUBJECTS = {
    "ai_safety": "AI safety",
    "ai": "AI and machine learning",
    "computing": "computing",
    "math": "math and statistics",
    "physics": "physics",
    "quantum": "quantum",
    "engineering": "engineering and robotics",
    "neuroscience": "neuroscience",
    "space": "space and astronomy",
    "chemistry": "chemistry and materials",
    "biology": "biology",
    "health": "medicine and health",
    "environment": "earth, climate and environment",
    "economics": "economics and finance",
    "business": "business and startups",
    "politics": "politics and public policy",
    "law": "law",
    "philosophy": "philosophy",
    "humanities": "humanities and languages",
    "social_science": "social science",
    "art": "art and design",
    "animal_welfare": "animal welfare",
    "development": "aid and global development",
    "careers": "careers and applications",
    "other": "another subject",
}
GROUPS = (
    "women",
    "black",
    "hispanic_latino",
    "native_american",
    "asian",
    "underrepresented",
    "lgbtq",
    "first_generation",
    "low_income",
    "disability",
    "veteran",
    "religious",
    "other",
)

_Spec = dict[str, Any]


def _text(limit: int, about: str) -> _Spec:
    return {"type": ["string", "null"], "maxLength": limit, "description": about}


def _one(values: Iterable[str], about: str) -> _Spec:
    return {"enum": [*values, None], "description": about}


def _many(values: Iterable[str], about: str, most: int = 13) -> _Spec:
    items = {"enum": list(values)}
    return {"type": ["array", "null"], "items": items, "maxItems": most, "description": about}


def _whole(low: int, high: int, about: str) -> _Spec:
    return {"type": ["integer", "null"], "minimum": low, "maximum": high, "description": about}


def _yes(about: str) -> _Spec:
    return {"type": ["boolean", "null"], "description": about}


def _fact(about: str, *, knowledge: bool = False, **parts: _Spec) -> _Spec:
    where = "the https URL of the page that says it, or 'record' when the entry itself says it"
    if knowledge:
        where += ", or 'knowledge' when it is general knowledge"
    return {
        "type": ["object", "null"],
        "description": f"{about} null when it could not be found out.",
        "properties": {
            **parts,
            "source": {"type": "string", "maxLength": MAX_URL, "description": where},
            "quote": _text(300, "the words that say it, copied exactly, when there are any"),
        },
        "required": [*parts, "source"],
        "additionalProperties": False,
    }


def _interests(interests: Mapping[str, Iterable[str]]) -> _Spec:
    name: _Spec = {"enum": list(interests)} if interests else {"type": "string", "maxLength": 40}
    meant = "; ".join(f"{k}: {', '.join(v)}" for k, v in interests.items() if v)
    how = {
        "enum": ["main", "part", "mention"],
        "description": "main: the program is really about it. part: a real part of the work or "
        "teaching. mention: only named, or any subject would do.",
    }
    return {
        "type": ["array", "null"],
        "maxItems": 6,
        "items": {
            "type": "object",
            "properties": {"name": name, "how": how},
            "required": ["name", "how"],
            "additionalProperties": False,
        },
        "description": "which of these interests it touches, and how; [] when none"
        + (f". What each name means: {meant}" if meant else ""),
    }


def _facts(interests: Mapping[str, Iterable[str]]) -> dict[str, _Spec]:
    subjects = ", ".join(f"{k} ({v})" for k, v in SUBJECTS.items())
    return {
        "organizer": _fact(
            "Who runs it and how well known they are. Judge the organizer, never the title: a "
            "contest named like a famous one is not that contest, and a listing site is not the "
            "organizer.",
            knowledge=True,
            name=_text(120, "who runs it"),
            type=_one(
                (
                    "company",
                    "lab",
                    "university",
                    "government",
                    "nonprofit",
                    "student_club",
                    "person",
                    "other",
                ),
                "lab: a research lab or institute",
            ),
            standing=_one(
                STANDINGS,
                "famous: people outside the field know the name. well_known: people who work in the "
                "field know and respect it, for example a national laboratory, a leading university "
                "or a leading company. established: real and steady but ordinary, for example an "
                "ordinary university or a regional campus. little_known: a new or small group, an "
                "unknown student club, a single person, or a name with no record to be found",
            ),
            why=_text(140, "what the standing rests on, in a few plain words"),
        ),
        "who": _fact(
            "Who can apply or attend, this cycle. For an information session: who can apply to what "
            "it is about.",
            levels=_many(
                LEVELS,
                "every level that may apply. graduated: has finished a degree and is not a "
                "student. A job that needs a degree is graduated, not undergraduate. All seven "
                "when anybody may",
            ),
            years=_many_years(),
            class_of=_class_of(),
            countries={
                "type": ["array", "null"],
                "maxItems": 40,
                "items": {"type": "string", "pattern": "^[A-Z]{2}$"},
                "description": "two-letter codes of the only countries whose citizens, residents or "
                "students may apply; [] when it is open to all",
            },
            schools={
                "type": ["array", "null"],
                "maxItems": 20,
                "items": {"type": "string", "maxLength": 120},
                "description": "the only schools whose students may apply; [] when any school",
            },
            groups=_many(
                GROUPS,
                "the groups it is made for or limited to; [] when it is for everybody. A sentence "
                "that only encourages a group to apply does not count",
            ),
            words=_text(90, "who it is for in a few plain words, for example 'students in Peru'"),
        ),
        "size": _fact(
            "How many get in or attend.",
            admitted=_whole(0, 1_000_000, "how many are accepted"),
            attending=_whole(0, 1_000_000, "how many attend or compete"),
            percent=_whole(1, 100, "about how many of 100 applicants get in"),
            since=_whole(1000, 2100, "the year it first ran"),
        ),
        "prize": _fact(
            "The cash prize.",
            usd=_whole(0, 100_000_000, "the top cash prize for one entry, in US dollars; 0: none"),
            words=_text(90, "the prize as written, for example '$4,000 first prize'"),
        ),
        "place": _fact(
            "Where it takes place.",
            online=_yes(
                "true when nobody has to travel: online, or money or a prize with no place to go to"
            ),
            city=_text(80, "the city"),
            region=_text(
                80,
                "the state or region in full, for example 'Oregon'; when it is in more than one "
                "country, 'abroad' in words, for example 'embassies abroad'",
            ),
            country={
                "type": ["string", "null"],
                "pattern": "^[A-Z]{2}$",
                "description": "the country's two-letter code",
            },
        ),
        "trip": _fact(
            "Who pays the trip there. Quote the sentence for full and part.",
            travel=_one(
                ("full", "part", "no", "not_stated"),
                "getting there. full: paid or reimbursed in full. part: some of it, or only some "
                "people. no: the page says you pay, or sells tickets. not_stated: the page was read "
                "and says nothing. Being able to travel is not being paid for it",
            ),
            housing=_one(
                ("full", "part", "no", "not_stated", "not_needed"), "a place to stay, the same way"
            ),
        ),
        "pay": _fact(
            "Whether it pays you, or you pay for it.",
            value=_one(
                ("paid", "unpaid", "fee"), "paid: a stipend or salary. fee: you pay to join"
            ),
            words=_text(90, "the amount as written"),
        ),
        "time": _fact(
            "When it takes your time.",
            value=_one(
                ("short", "summer", "part_time", "full_time"),
                "short: up to three weeks. summer: within a summer or winter break. part_time: "
                "beside classes. full_time: full-time work or study during the school year, or a "
                "permanent full-time job",
            ),
            every_year=_yes("whether it comes back each year"),
            ended=_yes("true only when the page says that it no longer runs at all"),
        ),
        "form": _fact(
            "What it is.",
            value=_one(
                FORMS,
                "research_contest: a contest on real data, models, code or modeling. ambassador: a "
                "campus ambassador. organizer: helping to run a conference or event. info_session: "
                "about applying to something. free_tool: a free tool, account, data feed or "
                "student discount that you simply use, with nothing to join or to win",
            ),
        ),
        "topic": _fact(
            "What it is about.",
            words=_text(80, "the subject in a few plain words"),
            subjects=_many(SUBJECTS, f"one to three, the main one first: {subjects}", 3),
            interests=_interests(interests),
        ),
        "technical": _fact(
            "Whether the people who get in do real technical work.",
            value=_one(
                ("strong", "some", "none"),
                "strong: hands-on research, engineering or math with a real lab, team, company or "
                "mentor. some: exercises or a short project. none: listening, reading, writing or "
                "office work",
            ),
            what=_text(90, "the work in a few plain words"),
        ),
        "unusual": _fact(
            "Whether the subject or the chance is rare: something most students could do nowhere "
            "else, such as work at a lighthouse.",
            knowledge=True,
            value=_yes("true only when it is rare"),
            what=_text(90, "what is rare about it, in a few plain words"),
        ),
    }


def _many_years() -> _Spec:
    return {
        "type": ["array", "null"],
        "maxItems": 4,
        "items": {"type": "integer", "minimum": 1, "maximum": 4},
        "description": "the class years that may apply, by the year a student is in when applying "
        "(1: first-year; a rising junior is 2); null when no class year is named",
    }


def _class_of() -> _Spec:
    return {
        "type": ["array", "null"],
        "maxItems": 8,
        "items": {"type": "integer", "minimum": 2000, "maximum": 2100},
        "description": "the graduation years that may apply, when the page names them, else null",
    }


NAMES = tuple(_facts({}))
#: At least one of a fact's own parts must be known, or the fact is unknown.
_ASIDE = ("source", "quote", "why", "words", "what")


def facts_schema(interests: Mapping[str, Iterable[str]] | None = None) -> dict[str, Any]:
    """The JSON Schema of one program's record, with the user's ``interests``: each name with the
    words that say what it means (none: the reader knows already)."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "The facts about one program",
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "the entry's id, unchanged"},
            **_facts(interests or {}),
        },
        "required": ["id", *NAMES],
        "additionalProperties": False,
    }


# -- checking an answer ---------------------------------------------------------------------------


def _is(kind: str, raw: object) -> bool:
    if kind == "string":
        return isinstance(raw, str)
    if kind == "boolean":
        return isinstance(raw, bool)
    if kind == "array":
        return isinstance(raw, list)
    if kind == "object":
        return isinstance(raw, dict)
    return isinstance(raw, int) and not isinstance(raw, bool)  # "integer"


def _part(spec: Mapping[str, Any], raw: object) -> Any:
    """``raw`` as ``spec`` allows it, else None: a wrong value is an unknown one. Text loses its
    addresses and is cut to its limit; a list keeps its valid entries, and a list that was not
    empty but holds none is unknown (``_WHOLE`` names the lists that hold only as a whole)."""
    if raw is None:
        return None
    if "enum" in spec:
        return raw if isinstance(raw, str) and raw in spec["enum"] else None
    kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
    kind = str(kinds[0])
    if not _is(kind, raw):
        return None
    if isinstance(raw, str):
        if "pattern" in spec:
            code = raw.strip().upper()
            return code if len(code) == 2 and code.isascii() and code.isalpha() else None
        return squash(redact(raw, ""))[: spec["maxLength"]].rstrip() or None
    if isinstance(raw, list):
        good = [v for v in (_part(spec["items"], r) for r in raw) if v is not None]
        unique = [v for n, v in enumerate(good) if v not in good[:n]]
        return unique[: spec["maxItems"]] if good or not raw else None
    if isinstance(raw, dict):
        found = {k: _part(s, raw.get(k)) for k, s in spec["properties"].items()}
        return found if all(v is not None for v in found.values()) else None
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if spec["minimum"] <= raw <= spec["maximum"] else None
    return raw  # true or false


#: Who may apply: without the one entry that cannot be read, the list would shut out others.
_WHOLE = ("levels", "years", "class_of", "countries", "schools", "groups")


def _narrowed(spec: Mapping[str, Any], raw: object) -> bool:
    """Whether ``_part`` would leave out an entry of the list ``raw``."""
    if not isinstance(raw, list):
        return False
    read = [_part(spec["items"], r) for r in raw]
    return None in read or len({str(v) for v in read}) > int(spec["maxItems"])


def _source(raw: object, *, knowledge: bool) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text == RECORD or (knowledge and text == KNOWLEDGE):
        return text
    web = text.startswith(("https://", "http://")) and len(text) <= MAX_URL
    return text if web and public_url(text) else None


_SPECS = _facts({})


def clean_record(raw: object, problems: list[str] | None = None) -> dict[str, Any]:
    """The facts of ``raw`` (one program's answer) that hold: every name is there, a fact with no
    source, or none of whose parts is valid, is None. ``problems`` gets a line for each fact that
    was given and dropped."""
    given: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for name, spec in _SPECS.items():
        fact = given.get(name)
        out[name] = None
        if fact is None:
            continue
        parts = spec["properties"]
        body: dict[str, Any] = fact if isinstance(fact, dict) else {}
        source = _source(body.get("source"), knowledge=name in ("organizer", "unusual"))
        found = {k: _part(s, body.get(k)) for k, s in parts.items() if k != "source"}
        for part in _WHOLE:
            if part in parts and _narrowed(parts[part], body.get(part)):
                found[part] = None
                if problems is not None:
                    problems.append(
                        f"{name}: {part} holds an entry that cannot be used, "
                        "so it counts as unknown"
                    )
        if source is None:
            reason = "no source"
        elif all(v is None for k, v in found.items() if k not in _ASIDE):
            reason = "nothing usable"
        else:
            out[name] = {**found, "source": source}
            continue
        if problems is not None:
            problems.append(f"{name}: {reason}")
    return out


# -- the saved entry ------------------------------------------------------------------------------


def text_key(data: Mapping[str, Any]) -> str:
    """A hash of the text a program's facts were judged from: they are asked for again when it
    changes."""
    body = json.dumps([data, VERSION], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def interests_key(names: Iterable[str]) -> str:
    """A hash of the interests' names: what a program is about is judged against them."""
    body = json.dumps(sorted(n.casefold() for n in names), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def make_entry(
    record: dict[str, Any], *, key: str, interests: str, on: date, by: str, model: str | None = None
) -> dict[str, Any]:
    """``record`` as it is saved. ``by``: "pages" (a file of judged facts, read on the pages) or
    "rating" (the rating step, which reads only the text atlr holds)."""
    return {
        "facts": record,
        "key": key,
        "interests": interests,
        "on": on.isoformat(),
        "by": by,
        "model": model,
    }


def valid_entry(entry: object) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("facts"), dict):
        return False
    if not all(fact is None or isinstance(fact, dict) for fact in entry["facts"].values()):
        return False
    if not all(isinstance(entry.get(k), str) for k in ("key", "interests", "on", "by")):
        return False
    try:
        date.fromisoformat(entry["on"])
    except ValueError:
        return False
    return True


def due(entry: Mapping[str, Any] | None, *, key: str, interests: str, today: date) -> bool:
    """Whether a program's facts must be asked for: none yet, its text or your interests changed,
    or the record is over ``MAX_AGE`` days old."""
    if entry is None or entry["key"] != key or entry["interests"] != interests:
        return True
    return date.fromisoformat(entry["on"]) < today - timedelta(days=MAX_AGE)


def merge(old: Mapping[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """The entry to save when the rating step answers ``new`` for a program that has ``old``.

    What was read on the pages is better than what the rating step gathers from atlr's own text,
    so it stays while it is young: a new unknown never replaces a known fact, and a new known one
    does only when the program's text changed since, or, for the topic, your interests."""
    if old is None or old["by"] != "pages":
        return new
    if date.fromisoformat(old["on"]) < date.fromisoformat(new["on"]) - timedelta(days=MAX_AGE):
        return new
    text_changed = old["key"] != new["key"]
    facts = {}
    for name in NAMES:
        before, after = old["facts"].get(name), new["facts"][name]
        newer = text_changed or (name == "topic" and old["interests"] != new["interests"])
        facts[name] = after if before is None or (newer and after is not None) else before
    return {**new, "facts": facts, "on": old["on"], "by": "pages"}
