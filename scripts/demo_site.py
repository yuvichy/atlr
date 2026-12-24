"""Build the public demo page: the real page over invented data, in one folder that needs no server.

    uv run python scripts/demo_site.py [OUT] [--day 2026-12-23]     (OUT: dist/demo)

The page is the files of ``site/``, never a copy kept beside them. Two things differ: their comments,
which are notes for whoever works on them, stay out (``strip_comments``), and the few lists written into the
code are this page's own (``CODE``). Its data are the labs,
people and programs of ``demo/page/*.toml``, all invented, put through the same code as the real ones
(``atelier.site.build_payload``, the "worth it" rules, getting there). Added to them are the files that
only this page has: ``demo.js`` (the clock and the first marks), ``back.js`` (the browser's back button) and
``phone.css`` and ``phone.js`` (the layout for narrow screens). The site the local server serves holds none
of them.

Dates are written as days from the build. ``demo.js`` moves them on by the days that have passed since,
so nothing on the page is ever out of date. See ``docs/demo.md``.
"""

import argparse
import hashlib
import json
import tempfile
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import strip_comments

from atelier.apply_details import load_details
from atelier.apply_kits import list_kits
from atelier.directory import Directory
from atelier.kits import load_kit
from atelier.models import (
    Assessment,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Perk,
    make_opportunity,
)
from atelier.program_facts import clean_record
from atelier.reach import Base, ReachConfig
from atelier.research_contract import Lab, Member, PersonFacts, PersonLab, Role, lab_id
from atelier.search_index import build_blob
from atelier.server import validate_state
from atelier.site import STATIC_DIR, STATIC_FILES, build_payload, data_js
from atelier.worth import WorthInput, parse_worth

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "demo" / "page"
OUT = ROOT / "dist" / "demo"
ADDED = ("back.js", "demo.js", "phone.css", "phone.js")
FILES = frozenset({*STATIC_FILES, "data.js", *ADDED})
CHECKOUT = frozenset({".git", ".gitleaks.toml"})
Row = Mapping[str, Any]

# What atlr is, as the README says it, and that nothing here is real: in the sidebar, and where that is
# folded or there is none, over the first list.
NOTE = (
    "atlr is a Mac app that finds research at a university and ranks it by your interests. "
    "Everything here is invented. What you mark stays in this browser."
)
ABOUT = "atlr maps the labs, people and programs of one university for a student. Everything here is invented."
SOURCE_LINK = (
    '<a href="https://github.com/yuvichy/atlr" target="_blank" rel="noopener">Source on GitHub</a>'
)
HEAD = f"""width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="description" content="{ABOUT}">
<meta property="og:title" content="atlr">
<meta property="og:description" content="{ABOUT}">
<link rel="icon" href="data:,">"""  # no icon is drawn, so none is asked for
FOUND_BY_RESEARCH = """<div><dt>AI research email</dt><dd class="k">†</dd>\
<dd>found by AI research, not an official address</dd></div>"""
# What the page's own index.html says -> what the demo's says. Each must be there exactly once, so a
# change of the page that would lose one of them stops the build.
CHANGES = (
    ('width=device-width, initial-scale=1">', HEAD),
    ("<title>atlr</title>", "<title>atlr, a demo with invented data</title>"),
    (
        '<link rel="stylesheet" href="style.css">',
        '<link rel="stylesheet" href="style.css">\n<link rel="stylesheet" href="phone.css">',
    ),
    (
        '<div class="side-foot">',
        f'<p class="demo-note">{NOTE} {SOURCE_LINK}</p>\n  <div class="side-foot">',
    ),
    (
        '<div id="views" class="views">',
        f'<div id="views" class="views"><p class="demo-about">{ABOUT} {SOURCE_LINK}</p>',
    ),
    ("Claude suggests related terms", "add related terms"),
    ("your fit overrides the AI’s", "your fit stands instead of the page’s"),
    (FOUND_BY_RESEARCH, ""),
    ("<dt>Stays on this Mac</dt>", "<dt>Stays with you</dt>"),
    ('<dd class="k">5 · ,</dd>', '<dd class="k">,</dd>'),
    ('<dd class="k">4</dd><dd>Status says', '<dd class="k">daily</dd><dd>Status says'),
    ("1–5 ,</dd>", "1–3 ,</dd>"),
    ("3 Opportunities, 4 Status, 5 You · ,", "3 Opportunities · ,"),
    (
        '<script src="data.js"></script>',
        '<script src="data.js"></script>\n<script src="demo.js"></script>\n<script src="back.js"></script>',
    ),
    (
        '<script src="app.js"></script>',
        '<script src="app.js"></script>\n<script src="phone.js"></script>',
    ),
)


# Lists that the page's code holds about the real university and its reader: where each begins and ends.
# In their place stand the ones of ``home.toml`` (``code``).
FILTERS = ("const DEFAULT_LENSES = [", "\n  ];")
DEPARTMENTS = ("const DEPT_SHORT = {", "\n  };")


@dataclass(frozen=True)
class World:
    """What the TOML files hold: ``home`` (the invented university, its town and the student), its
    ``departments``, the shorter addresses of some of them (``pages``) and ``filters``, ``labs``,
    ``people`` who lead no lab, ``programs``, the ``worth`` rules and the first ``marks``."""

    home: Row
    departments: Row
    pages: Row
    filters: tuple[Row, ...]
    labs: tuple[Row, ...]
    people: tuple[Row, ...]
    programs: tuple[Row, ...]
    worth: Row
    marks: tuple[Row, ...]


def load_world(source: Path = SOURCE) -> World:
    read = {
        name: tomllib.loads((source / f"{name}.toml").read_text(encoding="utf-8"))
        for name in ("home", "labs", "programs")
    }
    home, labs, programs = read["home"], read["labs"], read["programs"]
    return World(
        home=home["home"],
        departments=home["departments"],
        pages=home["pages"],
        filters=tuple(home["filter"]),
        labs=tuple(labs["lab"]),
        people=tuple(labs["person"]),
        programs=tuple(programs["program"]),
        worth=home["worth"],
        marks=tuple(home["mark"]),
    )


# ---- small words ----------------------------------------------------------------------------------


def slug(text: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in text.casefold()).split())


def page(text: str, top: str = "edu") -> str:
    """An address of nobody: example.edu and example.org are kept free for such use (RFC 2606)."""
    return f"https://{slug(text)}.example.{top}/"


def lab_pages(world: World) -> dict[str, str]:
    """Each lab's address, short as real ones are, so that the details say it on one line: the first word
    of its name, or its first two where another lab or a department has that word already."""
    used = Counter(slug(row["name"]).split("-")[0] for row in world.labs)
    used.update(slug(short) for short in world.departments.values())
    used.update(slug(p.dept) for p in people_of(world).values() if p.dept)
    out = {}
    for row in world.labs:
        words = row["name"].split()
        short = words[0] if used[slug(row["name"]).split("-")[0]] == 1 else " ".join(words[:2])
        out[row["name"]] = page(row.get("page", short))
    return out


def key(name: str) -> str:
    """A record's id, made from its name alone: a mark finds its row again after the next build."""
    return hashlib.sha256(f"demo:{name}".encode()).hexdigest()[:16]


def before(day: date, days: int) -> str:
    return (day - timedelta(days=days)).isoformat()


def looked(day: date) -> dict[str, str]:
    """The day somebody looked for each of these: what is not listed then is not there."""
    return dict.fromkeys(("recent", "awards", "grants", "citations"), before(day, 3))


# ---- labs and people ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Person:
    """One person, from a lab's row or a row of their own."""

    name: str
    field: str
    others: tuple[str, ...] = ()
    dept: str | None = None
    org: str | None = None
    fit: int | None = None
    why: str | None = None
    line: str | None = None
    about: str | None = None  # what the lab they lead says of itself


def people_of(world: World) -> dict[str, Person]:
    """Everybody by name. Somebody named twice (a member of one lab who leads another) is the first."""
    out: dict[str, Person] = {}
    for lab in world.labs:
        for n, row in enumerate((*lab["leads"], *lab.get("people", ()))):
            person = Person(
                name=row["name"],
                field=lab["field"],
                others=tuple(lab.get("also", ())),
                dept=row.get("dept", lab.get("dept")),
                org=lab.get("org"),
                fit=row.get("fit"),
                why=row.get("why"),
                line=row.get("line"),
                about=lab["about"] if n < len(lab["leads"]) else None,
            )
            out.setdefault(person.name, person)
    for row in world.people:
        person = Person(
            others=tuple(row.get("also", ())), **{k: v for k, v in row.items() if k != "also"}
        )
        out.setdefault(person.name, person)
    return out


def person_item(person: Person, day: date, departments: Row) -> Opportunity:
    host = page(departments.get(person.dept or "", person.dept) or person.name)
    first = slug(person.name).split("-")[0]
    item = make_opportunity(
        type=OppType.LAB,
        id=key(person.name),
        title=person.name,
        today=day,
        contact_name=person.name,
        contact_url=f"{host}people/{slug(person.name)}",
        contact_email=f"{first}@example.edu",
        source_urls=(f"{host}people/{slug(person.name)}",),
        origin="directory",
    )
    return replace(
        item,
        score=(person.fit or 0) / 5,
        departments=(person.dept,) if person.dept else (),
        in_directory=True,
        faculty_status="core",
        research_active=True,
    )


def search_text(person: Person, item: Opportunity, fields: Mapping[str, str]) -> dict[str, str]:
    """The words a smart filter looks through for somebody, made by the pipeline's own function from what
    it has of a real person: the fields, the line and the summary of their work. Their row on the page gets
    no such profile, for the page would call the summary written by AI."""
    profile = LabProfile(
        lab_url=None,
        summary=person.about,
        own_words=None,
        own_words_url=None,
        tags=tuple(fields[f] for f in (person.field, *person.others)),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=item.last_checked,
        one_liner=person.line,
    )
    return build_blob(replace(item, profile=profile))


def rating(person: Person) -> dict[str, Any]:
    """The evidence record of somebody's fit, with what their work has to do with AI."""
    if person.field == "ai":
        role = "builds_ai"
    elif "ai" in person.others:
        role = "studies_ai" if person.field in ("law", "phil", "soc") else "uses_ai"
    else:
        role = "none"
    return {"fit": person.fit, "why": person.why, "signals": {}, "ai_role": role, "fields": []}


def person_facts(
    person: Person, home: str, labs: Iterable[Lab], days: dict[str, str]
) -> PersonFacts:
    me = key(person.name)
    ties = [PersonLab(id=lab["id"], role="leader") for lab in labs if me in lab["leaders"]]
    ties += [
        PersonLab(id=lab["id"], role=m["role"])
        for lab in labs
        for m in lab["members"]
        if m["id"] == me
    ]
    return {
        "field_main": person.field,
        "field_others": list(person.others),
        "field_source": "directory",
        "org": person.org or home,
        "joint": [],
        "post_confirmed": True,
        "post_page": None,
        "labs": ties,
        "works_on": person.line,
        "recent": [],
        "checked_facts": days,
        "art_software": None,
        "ai_use": None,
        "leave": None,
    }


def lab_record(row: Row, home: str, day: date, url: str) -> Lab:
    leads = [key(p["name"]) for p in row["leads"]]
    org, read = row.get("org", home), before(day, 3)
    code = row.get("undergrads")
    said, join = row.get("quote"), row.get("join")
    return {
        "id": lab_id(org, row["name"], leads[0]),
        "former_ids": [],
        "name": row.get("full", row["name"]),
        "short": row["name"],
        "other_names": [],
        "kind": None,
        "program": False,
        "url": url,
        "org": org,
        "joint": [],
        "units": [row["dept"]] if "dept" in row else [],
        "field_main": row["field"],
        "field_others": list(row.get("also", ())),
        "field_source": "directory",
        "works_on": row["about"],
        "line": row["line"],
        "leaders": leads,
        "members": [_member(m) for m in row.get("people", ())],
        "recent": [
            {"date": before(day, r["ago"]), "what": r["what"], "url": f"{url}news"}
            for r in row.get("recent", ())
        ],
        "checked_facts": looked(day),
        "undergrads": (
            {"code": code, "quote": said, "url": f"{url}join", "checked": read, "own": True}
            if code and said
            else {"code": "–", "quote": None, "url": None, "checked": read}
        ),
        "how_to_join": (
            {"quote": join, "url": f"{url}join", "checked": read, "own": True}
            if join
            else {"quote": None, "url": None, "checked": read}
        ),
        "art_software": None,
        "sources": [url],
        "checked": read,
    }


def _member(row: Row) -> Member:
    role: Role = row.get("role", "member")
    return {"id": key(row["name"]), "name": row["name"], "role": role}


# ---- programs -------------------------------------------------------------------------------------

# type -> (the item's type, the form the rules know it by)
TYPES = {
    "research_program": (OppType.POSITION, "program"),
    "internship": (OppType.POSITION, "internship"),
    "bootcamp": (OppType.POSITION, "course"),
    "course": (OppType.POSITION, "course"),
    "fellowship": (OppType.FUNDING, "program"),
    "scholarship": (OppType.FUNDING, "scholarship"),
    "grant": (OppType.FUNDING, "grant"),
    "conference_travel": (OppType.FUNDING, "grant"),
    "credits_tools": (OppType.FUNDING, "free_tool"),
    "hackathon": (OppType.EVENT, "hackathon"),
    "competition": (OppType.EVENT, "contest"),
    "conference": (OppType.EVENT, "conference"),
}
OPEN = {
    5: ("open to first-years", "the page names first-years, or every class year"),
    4: ("likely open", "the page asks for undergraduates and names no class year"),
    3: ("unclear", "the page does not say whether first-years can apply"),
    2: ("stretch", "the page prefers students with a year of coursework"),
    1: ("not open", "the page names other class years only"),
}
# How ``atelier.reach`` writes who pays, where the rules' word is another.
PAID = {"part": "partial", "not_stated": "unknown"}
# Money with no place to go to: getting there says "no trip", not "remote".
NO_TRIP = {
    "grant": "grant",
    "scholarship": "scholarship",
    "credits_tools": "credits",
    "competition": "prize",
}


def program_item(row: Row, day: date) -> Opportunity:
    kind, _ = TYPES[row["type"]]
    closes = day + timedelta(days=row["days"]) if "days" in row else None
    url = page(row["name"], "org")
    label, reason = OPEN[row["open"]]
    perks = _perks(row)
    item = make_opportunity(
        type=kind,
        id=key(row["name"]),
        title=row["name"],
        today=day,
        deadline=closes,
        deadline_kind=DeadlineKind.REAL if closes else DeadlineKind.NONE,
        source_urls=(url,),
        paid=True if row.get("pay") else None,
        term=row.get("term"),
        origin="catalogue",
    )
    return replace(
        item,
        application="kit" in row,
        stage="planning" if "kit" in row else None,
        kit=row.get("kit"),
        opp_type=row["type"],
        organisation=row["by"],
        description=row["line"],
        rec_why=row["line"],
        verified=day.isoformat(),
        assessment=Assessment(
            open_score=row["open"],
            open_label=label,
            open_reason=reason,
            open_quote=row.get("quote"),
            open_by="code",
            provenance="page",
            confidence="high",
            funded=any(p.funds for p in perks),
            perks=perks,
            deadline_at=f"{closes}T{row['time']}" if closes and "time" in row else None,
            source_url=url,
        ),
    )


def _perks(row: Row) -> tuple[Perk, ...]:
    out = []
    if row.get("travel") in ("full", "part"):
        words = (
            "The program pays for travel."
            if row["travel"] == "full"
            else "Part of the travel is paid."
        )
        out.append(Perk("travel", words, "code", value=PAID.get(row["travel"], "full")))
    if row.get("pay"):
        out.append(
            Perk("stipend", f"Each student receives {row['pay']}.", "code", amount=row["pay"])
        )
    if row.get("housing") == "full":
        out.append(Perk("housing", "A room is included.", "code"))
    if row.get("prize"):
        out.append(
            Perk("prize", f"First prize: ${row['prize']:,}.", "code", amount=f"${row['prize']:,}")
        )
    return tuple(out)


def program_facts(row: Row) -> dict[str, Any]:
    """What the "worth it" rules read (``atelier.program_facts``)."""
    town: Row = row.get("place", {})
    about = [{"name": n, "how": how} for how in ("main", "mention") for n in row.get(how, ())]
    raw: dict[str, Any] = {
        "organizer": {"name": row["by"], "standing": row.get("standing", "established")},
        "who": {
            "levels": row.get("levels", ["undergraduate"]),
            "years": row.get("years"),
            "groups": [],
            "countries": [],
            "schools": [],
        },
        "size": {"attending": row.get("attending"), "percent": row.get("percent")},
        "prize": {"usd": row.get("prize", 0)},
        "place": {
            "online": not town,
            "city": town.get("city"),
            "region": town.get("region"),
            "country": town.get("country"),
        },
        "trip": {
            "travel": row.get("travel", "not_stated"),
            "housing": row.get("housing", "not_stated"),
        },
        "pay": {"value": "paid" if row.get("pay") else "unpaid"},
        "time": {"value": row.get("when", "short"), "every_year": True},
        "form": {"value": row.get("form", TYPES[row["type"]][1])},
        "topic": {"words": None, "subjects": row["subjects"], "interests": about},
        "technical": {"value": "strong" if row.get("work") else "none", "what": row.get("work")},
        "unusual": {"value": bool(row.get("rare")), "what": row.get("rare")},
    }
    facts: dict[str, Any] = clean_record({k: {**v, "source": "record"} for k, v in raw.items()})
    return facts


def reach_row(row: Row) -> dict[str, Any]:
    town: Row = row.get("place", {})
    site = {
        "name": town.get("city"),
        "cc": town.get("country"),
        "lat": town.get("lat"),
        "lon": town.get("lon"),
    }
    travel, housing = row.get("travel", "not_stated"), row.get("housing", "not_stated")
    nowhere = NO_TRIP.get(row["type"])
    return {
        "item_id": key(row["name"]),
        "format": "in person" if town else "unknown" if nowhere else "remote",
        "subtype": nowhere,
        "sites": [site] if town else [],
        "travel": PAID.get(travel, travel),
        "housing": PAID.get(housing, housing),
        "days": row.get("length"),
    }


def applications(world: World, source: Path, day: date) -> dict[str, Any]:
    """What the local server would answer about the applications (``site/app.js``, ``getJson``): the kits in
    ``kits/`` and what each form asks, read by the code that reads the student's own."""
    asked = [
        {
            "id": key(row["name"]),
            "first_year_ok": "yes" if row["open"] >= 4 else "unclear",
            "materials": row.get("materials", []),
            "prompts": row["asks"],
        }
        for row in world.programs
        if "asks" in row
    ]
    out: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "application-requirements-all.json").write_text(
            json.dumps(asked), encoding="utf-8"
        )
        out["/api/apply"] = {"apply": load_details(folder, {})}
        kits = folder / "kits"
        kits.mkdir()
        (kits / "README.md").write_text((source / "kits" / "README.md").read_text("utf-8"), "utf-8")
        for row in world.programs:
            if "kit" in row:
                text = (source / "kits" / row["kit"]).read_text("utf-8")
                due = f"{day + timedelta(days=row['days'])}T{row['time']}"
                (kits / row["kit"]).write_text(text.replace("{due}", due), "utf-8")
                out[f"/api/kit?name={row['kit']}"] = load_kit(kits, row["kit"])
        out["/api/kits"] = {"kits": list_kits(kits)}
    return out


# ---- the first marks ------------------------------------------------------------------------------


def first_marks(world: World, labs: Iterable[Lab], day: date) -> dict[str, Any]:
    """The marks a visitor finds on the first visit, in the shape the page saves its own and checked as
    the server checks them (``atelier.server.validate_state``)."""
    ids = {lab["short"]: lab["id"] for lab in labs}
    items: dict[str, dict[str, Any]] = {}
    manual = []
    for n, mark in enumerate(world.marks):
        at = f"{before(day, mark['ago'])}T15:00:00.000Z"
        if "todo" in mark:
            own = f"manual:demo{n}"
            manual.append({"id": own, "title": mark["todo"], "kind": "other", "added": at})
            items[own] = {"star": True, "star_at": at, "due": before(day, -mark["due"])}
            if "done" in mark:
                finished = f"{before(day, mark['done'])}T18:00:00.000Z"
                items[own] |= {"done": True, "done_at": finished}
            continue
        record = items.setdefault(ids.get(mark["on"], key(mark["on"])), {})
        if mark.get("star"):
            record |= {"star": True, "star_at": at}
        for kind in ("level", "app"):
            if kind in mark:
                record[kind] = mark[kind]
                record["dates"] = {mark[kind]: at}
    return validate_state({"version": 2, "items": items, "manual": manual})


# ---- the page -------------------------------------------------------------------------------------


def payload(world: World, day: date, source: Path = SOURCE) -> dict[str, Any]:
    home = world.home
    everybody = people_of(world)
    pages = lab_pages(world)
    labs = [lab_record(row, home["name"], day, pages[row["name"]]) for row in world.labs]
    directory = Directory(
        labs=tuple(labs),
        people={
            key(p.name): person_facts(p, home["name"], labs, looked(day))
            for p in everybody.values()
        },
        coverage={"read": home["lists"], "unread": [], "checked": before(day, 3)},
    )
    rated = {key(p.name): rating(p) for p in everybody.values() if p.fit}
    rules = parse_worth({**world.worth, "on": True})
    base = Base(home["town"], home["lat"], home["lon"], cities=(home["town"],))
    items = {
        key(p.name): person_item(p, day, {**world.departments, **world.pages})
        for p in everybody.values()
    }
    out: dict[str, Any] = build_payload(
        [
            *items.values(),
            *(program_item(row, day) for row in world.programs),
        ],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime.combine(day, time(6), tzinfo=UTC),
        evidence=rated,
        reach=([reach_row(row) for row in world.programs], ReachConfig(bases=(base,))),
        directory=directory,
        worth=WorthInput(
            rules=replace(rules, class_of=day.year + (day.month >= 7) + 3),
            interests=tuple(home["interests"]),
            facts={key(row["name"]): {"facts": program_facts(row)} for row in world.programs},
        ),
    )
    fields = {f["id"]: f["name"] for f in out["fields"]}
    texts = {key(p.name): search_text(p, items[key(p.name)], fields) for p in everybody.values()}
    for row in out["items"]:
        row["search_blob"] = texts.get(row["id"], row["search_blob"])
    out["home"], out["partners"] = home["name"], list(home["partners"])
    out["field_aliases"] = {}  # what the fields were called once: nobody has saved a filter here
    out["demo"] = {
        "built": day.isoformat(),
        "interests": list(home["interests"]),
        "marks": first_marks(world, labs, day),
        "answers": applications(world, source, day),
    }
    return out


def index_html(html: str) -> str:
    """The page's ``index.html`` with the demo's files and its one line in it. Raises ValueError when
    the page changed so that a place for them is gone."""
    for old, new in CHANGES:
        if html.count(old) != 1:
            raise ValueError(f"site/index.html holds {html.count(old)} times: {old}")
        html = html.replace(old, new)
    return html


def code(name: str, text: str, world: World) -> str:
    """A script or a style sheet as it is published. Raises ValueError when a list that has to be this
    page's own is not where it was."""
    if name.endswith(".css"):
        return strip_comments.strip_css(text)
    js = strip_comments.strip_js(text)
    if name == "app.js":
        filters = [
            {"id": slug(f["name"]), "name": f["name"], "topics": f["topics"]} for f in world.filters
        ]
        for (start, end), own in ((FILTERS, filters), (DEPARTMENTS, dict(world.departments))):
            if js.count(start) != 1:
                raise ValueError(f"site/{name} holds {js.count(start)} times: {start}")
            before, rest = js.split(start)
            js = f"{before}{start[:-1]}{json.dumps(own)}{rest[rest.index(end) + len(end) - 1 :]}"
    partner = json.dumps(world.home["partners"][1])
    return js.replace('"TTIC"', partner).replace("UChicago", world.home["name"])


def build(out: Path, day: date, source: Path = SOURCE) -> Path:
    """Write the demo into ``out`` and return its ``index.html``. A folder that holds anything else
    is refused, so it never lands in ``site/`` and nothing old is published with it; what a
    checkout to publish from has of its own may be there (``CHECKOUT``)."""
    if out.exists() and (strays := sorted({p.name for p in out.iterdir()} - FILES - CHECKOUT)):
        raise ValueError(f"{out} holds files that are not the demo's: {', '.join(strays[:5])}")
    if out.resolve() == STATIC_DIR.resolve():
        raise ValueError("the demo is never written into site/")
    world = load_world(source)
    data = payload(world, day, source)
    files = {n: (STATIC_DIR / n).read_text(encoding="utf-8") for n in STATIC_FILES}
    files |= {n: (source / n).read_text(encoding="utf-8") for n in ADDED}
    page_html = index_html(files.pop("index.html"))
    done = {name: code(name, text, world) for name, text in files.items()}
    out.mkdir(parents=True, exist_ok=True)
    for name, text in done.items():
        (out / name).write_text(text, encoding="utf-8")
    index = out / "index.html"
    index.write_text(page_html, encoding="utf-8")
    (out / "data.js").write_text(data_js(data), encoding="utf-8")
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the public demo page from invented data.")
    ap.add_argument("out", nargs="?", type=Path, default=OUT)
    ap.add_argument("--day", type=date.fromisoformat, default=date.today(), help="the build's day")
    ns = ap.parse_args(argv)
    index = build(ns.out, ns.day)
    size = sum(p.stat().st_size for p in ns.out.iterdir())
    print(f"{index}: {len(FILES)} files, {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
