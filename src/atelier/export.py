"""``atlr export``: the facts for another project (DESIGN 53, 59; the README it writes says what
each column means).

Only the columns named here leave. A new key in the page's data stays out until somebody adds it
to a list below, so a rating, a reason, a star, a note or an interest cannot slip in. The order is
A to Z and never by fit, because an order is a rating too. Email addresses and your own marks go
to files of their own, and only when asked for.
"""

import csv
import io
import json
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from atelier.fit import load_fit, tier_of_blob
from atelier.marks import current_marks
from atelier.research_contract import SCHEMA
from atelier.state import atomic_write_bytes
from atelier.views import BUILT_IN, View, select, undergrads_of

EXPORT_FOLDER = "data/export"
FORMS = ("csv", "json")
EXPORT_SCHEMA = 1
TITLE = "# atlr export"
Row = dict[str, Any]

# Column -> what it means (the README prints this).
PEOPLE = {
    "id": "atlr's id for the person; it follows them when their page moves",
    "name": "as their page writes it",
    "title": "their job title, as a page prints it",
    "org": "the university, or the partner they work for",
    "joint": "other organizations where they also hold a post",
    "units": "departments, institutes and centers that list them",
    "field_main": "one field id (the list is in directory.json)",
    "field_others": "up to two more fields",
    "works_on": "one plain sentence",
    "art_software_kind": "how their work joins art and software, if it does",
    "art_software_evidence": "the words that show it",
    "ai_use": "a model's judgment: whether they build, use or study AI",
    "ai_use_evidence": "the phrase it rests on",
    "ai_use_judged_by": "the model that judged",
    "undergrads_code": "open, has, had, no, or – (read, and silent); empty: nobody has looked",
    "undergrads_quote": "the page's own sentence",
    "undergrads_url": "where it stands",
    "undergrads_source": "lab site, profile page, or AI research (reported by an AI search, "
    "not checked)",
    "latest_date": "day of their newest dated work in the last 24 months",
    "latest_what": "its title",
    "latest_url": "its page",
    "recent_checked": "day their recent work was looked up; empty: nobody has looked",
    "grants": "active NSF and NIH awards at the university or TTIC, with the person as PI",
    "grant_urls": "the awards' pages, in the same order",
    "grants_checked": "day both lists were read; empty: nobody has looked",
    "citations": "OpenAlex citations; not comparable between fields",
    "citations_checked": "day they were read",
    "profile_url": "their page at the university or partner",
    "homepage": "their lab's or own site",
    "status": "core, emeritus, visiting, trainee, unverified and so on",
    "sources": "pages the record was read from",
    "checked": "day the record was last refreshed",
}
LABS = {
    "id": "atlr's id for the lab",
    "name": "as the lab writes it",
    "short": "a short name that says it is a lab",
    "url": "the lab's site",
    "org": "the organization, from the lab's own page",
    "joint": PEOPLE["joint"],
    "units": "departments it belongs to",
    "field_main": PEOPLE["field_main"],
    "field_others": PEOPLE["field_others"],
    "works_on": PEOPLE["works_on"],
    "leader_ids": "ids of the people who lead it",
    "leader_names": "their names, in the same order",
    "art_software_kind": PEOPLE["art_software_kind"],
    "art_software_evidence": PEOPLE["art_software_evidence"],
    "undergrads_code": PEOPLE["undergrads_code"],
    "undergrads_quote": PEOPLE["undergrads_quote"],
    "undergrads_url": PEOPLE["undergrads_url"],
    "how_to_join": "what the lab says about joining, word for word",
    "how_to_join_url": "where it stands",
    "latest_date": "day of the newest dated item of the lab or its leaders in the last 24 months",
    "latest_what": PEOPLE["latest_what"],
    "latest_url": PEOPLE["latest_url"],
    "recent_checked": PEOPLE["recent_checked"],
    "sources": PEOPLE["sources"],
    "checked": "day the lab's page was read",
}
MEMBERSHIPS = {
    "lab_id": "id in labs",
    "person_id": "id in people; empty: atlr has no record of the person",
    "person_name": "as the lab's page writes it",
    "role": "leader, staff, member, affiliate or alumni",
}
INTERESTS = {
    "interest_match": "core, maybe or off-topic for the interests file you gave, by word rules",
    "interest_reason": "the words that decided it",
}
CONTACTS = {
    "person_id": "id in people",
    "person_name": "their name",
    "email": "their public address",
    "email_url": "the page it stands on, when known",
}
MINE = {
    "id": "id in people or labs",
    "name": "the name",
    "starred_on": "day you starred it",
    "not_doing_on": "day you put it aside",
    "email_status": "how far your email has got",
    "note": "your note",
    "your_fit": "your own rating, 1 to 5",
    "your_reason": "and why",
    "ai_fit": "the AI's rating against your interests, 1 to 5",
    "ai_reason": "and why",
}


# ---- one record, one row ------------------------------------------------------------------


def _shared(rec: Mapping[str, Any]) -> Row:
    """The columns a person and a lab have in common."""
    art = rec["art_software"] or {}
    newest = rec["recent"][0] if rec["recent"] else {}
    return {
        "id": rec["id"],
        "org": rec["org"],
        "joint": list(rec["joint"]),
        "field_main": rec["field_main"],
        "field_others": list(rec["field_others"]),
        "works_on": rec["works_on"],
        "art_software_kind": art.get("kind"),
        "art_software_evidence": art.get("evidence"),
        "latest_date": newest.get("date"),
        "latest_what": newest.get("what"),
        "latest_url": newest.get("url"),
        "recent_checked": rec["checked_facts"].get("recent"),
    }


def _person(item: Mapping[str, Any]) -> Row:
    extras = item.get("extras") or {}
    contacts = item.get("contacts") or {}
    ai = item["ai_use"] or {}
    under = undergrads_of(item)
    days = item["checked_facts"]
    row = {
        **_shared(item),
        "name": item["title"],
        "title": extras.get("title") or contacts.get("title"),
        "units": list(item.get("departments") or ()),
        "ai_use": ai.get("role"),
        "ai_use_evidence": ai.get("evidence"),
        "ai_use_judged_by": ai.get("judged_by"),
        "undergrads_code": under and under.code,
        "undergrads_quote": under and under.quote,
        "undergrads_url": under and under.url,
        "undergrads_source": under and under.source,
        "grants": [f"{g['source']}: {g['title']}" for g in extras.get("grants") or ()],
        "grant_urls": [g["url"] for g in extras.get("grants") or ()],
        "grants_checked": days.get("grants"),
        "citations": extras.get("citations") if days.get("citations") else None,
        "citations_checked": days.get("citations"),
        "profile_url": item.get("contact_url"),
        "homepage": item.get("lab_url"),
        "status": item.get("faculty_status"),
        "sources": list(item.get("source_urls") or ()),
        "checked": item.get("last_checked"),
    }
    return {column: row[column] for column in PEOPLE}


def _lab(lab: Mapping[str, Any], names: Mapping[str, str]) -> Row:
    under, join = lab["undergrads"] or {}, lab["how_to_join"] or {}
    row = {
        **_shared(lab),
        "name": lab["name"],
        "short": lab["short"],
        "url": lab["url"],
        "units": list(lab["units"]),
        "leader_ids": list(lab["leaders"]),
        "leader_names": [names.get(p, "") for p in lab["leaders"]]
        + [m["name"] for m in lab["members"] if m["role"] == "leader"],
        "undergrads_code": under.get("code"),
        "undergrads_quote": under.get("quote"),
        "undergrads_url": under.get("url"),
        "how_to_join": join.get("quote"),
        "how_to_join_url": join.get("url"),
        "sources": list(lab["sources"]),
        "checked": lab["checked"],
    }
    return {column: row[column] for column in LABS}


def _ties(lab: Mapping[str, Any], names: Mapping[str, str]) -> list[Row]:
    led = [(p, names.get(p, ""), "leader") for p in lab["leaders"]]
    rest = [(m["id"], m["name"], m["role"]) for m in lab["members"]]
    return [
        {"lab_id": lab["id"], "person_id": who, "person_name": name, "role": role}
        for who, name, role in (*led, *rest)
    ]


def _contact(item: Mapping[str, Any]) -> Row | None:
    found = item.get("contacts") or {}
    profile = item.get("profile") or {}
    email = item.get("contact_email") or found.get("email") or profile.get("email")
    if not email:
        return None
    page = found.get("email_url") if found.get("email") == email else None
    return {
        "person_id": item["id"],
        "person_name": item["title"],
        "email": email,
        "email_url": page,
    }


def _mine(rec: Mapping[str, Any], mark: Mapping[str, Any]) -> Row | None:
    rating = rec.get("evidence") or {}
    row = {
        "id": rec["id"],
        "name": rec.get("title") or rec.get("name"),
        "starred_on": mark.get("star_at") if mark.get("star") else None,
        "not_doing_on": mark.get("nfm_at") if mark.get("nfm") else None,
        "email_status": mark.get("level"),
        "note": mark.get("note"),
        "your_fit": mark.get("mine_fit"),
        "your_reason": mark.get("mine_why"),
        "ai_fit": rating.get("fit"),
        "ai_reason": rating.get("why"),
    }
    return row if any(v is not None for k, v in row.items() if k not in ("id", "name")) else None


# ---- files --------------------------------------------------------------------------------


def _cell(value: object) -> str:
    """A list is joined with "; ". A cell a spreadsheet would run as a formula gets an apostrophe
    in front, which spreadsheets take as "this is text"."""
    if value is None:
        return ""
    text = "; ".join(str(v) for v in value) if isinstance(value, list) else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv(columns: Iterable[str], rows: Iterable[Row]) -> bytes:
    names = list(columns)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(names)
    writer.writerows([_cell(row[c]) for c in names] for row in rows)
    return out.getvalue().encode("utf-8")


def _json(data: object) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _readme(
    day: str, view: View | None, tables: Mapping[str, tuple[Mapping[str, str], list[Row]]]
) -> bytes:
    lines = [
        f"{TITLE}, {day}",
        "",
        "**Private.** It holds facts about real people, collected from public pages. Do not put it",
        "in a public repository.",
        "",
        "Facts only: no rating, no star, no note"
        + (", except in `mine.csv`, which you asked for." if "mine" in tables else ".")
        + (
            f" The view is “{view.name}”; the people who lead its labs are included."
            if view
            else ""
        ),
        "Rows are in alphabetical order. In CSV, lists are joined with `; `.",
        "",
        "An empty cell means that nobody has looked or that nothing was found. The `_checked`",
        "columns tell the two apart: with a day somebody looked, without one nobody has.",
    ]
    for name, (columns, rows) in tables.items():
        lines += [
            "",
            f"## {name} ({len(rows)})",
            "",
            "| column | what it is | filled |",
            "| --- | --- | --- |",
        ]
        for column, meaning in columns.items():
            filled = sum(row[column] not in (None, "", []) for row in rows)
            lines.append(f"| `{column}` | {meaning} | {filled} |")
    return ("\n".join(lines) + "\n").encode("utf-8")


# ---- where it may go ----------------------------------------------------------------------

_GITHUB = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def anyone_can_see(remote: str) -> bool:
    """Whether a repository's address is public: asked of GitHub without signing in. Anything
    that cannot be told counts as public."""
    found = _GITHUB.search(remote)
    if found is None:
        return True
    try:
        page = httpx.head(f"https://github.com/{found[1]}/{found[2]}", timeout=10.0)
    except httpx.HTTPError:
        return True
    return page.status_code != 404


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(folder), *args], capture_output=True, text=True, check=False
    )


def refuse_public(out: Path, *, public: Callable[[str], bool]) -> None:
    """Raise ValueError when ``out`` would be committed to a repository anybody can see: it is
    inside one, not ignored there, and a remote of it is public."""
    out = out.absolute()
    folder = next(p for p in (out, *out.parents) if p.is_dir())
    if _git(folder, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return
    if _git(folder, "check-ignore", "-q", str(out / "people.csv")).returncode == 0:
        return
    remotes = {line.split()[1] for line in _git(folder, "remote", "-v").stdout.splitlines()}
    seen = sorted(r for r in remotes if public(r))
    if seen:
        raise ValueError(
            f"{out} belongs to a repository that is public, or may be ({seen[0]}). "
            "The export is private: choose a folder that git ignores"
        )


def saved_marks(path: Path) -> dict[str, Any]:
    """Your stars, notes and statuses by id (``local/tracking.json``); no file: none."""
    if not path.exists():
        return {}
    items = json.loads(path.read_text(encoding="utf-8")).get("items")
    return items if isinstance(items, dict) else {}


# ---- the command --------------------------------------------------------------------------


def _by_name(rows: Iterable[Row]) -> list[Row]:
    return sorted(rows, key=lambda r: (str(r["name"]).casefold(), r["id"]))


def _pick_view(payload: Mapping[str, Any], name: str) -> View:
    views: Sequence[View] = payload.get("views") or BUILT_IN
    for view in views:
        if view.name.casefold() == name.casefold():
            return view
    raise ValueError(f"no view named {name!r}; there are: {', '.join(v.name for v in views)}")


def export(
    payload: Mapping[str, Any],
    out: Path,
    *,
    form: str = "csv",
    view: str | None = None,
    interests: Path | None = None,
    with_contacts: bool = False,
    with_mine: bool = False,
) -> list[Path]:
    """Write people, labs and memberships into ``out`` and return the files. Only named columns
    leave; contacts and your own marks go to files of their own, and only when asked for.

    ``payload`` is the page's data. Two keys may be added to it: ``views`` (``load_views``; else the
    built-in ones) and ``marks`` (``saved_marks``, for ``with_mine``). A view lists its labs and
    people, and the leaders of those labs, so that every leader id can be looked up. Files of an
    earlier export that this one was not asked for are removed.
    """
    if form not in FORMS:
        raise ValueError(f"the format is one of {', '.join(FORMS)}, not {form!r}")
    if payload.get("research_schema") != SCHEMA:
        raise ValueError("this data was written before labs had records of their own; refresh atlr")
    chosen = _pick_view(payload, view) if view is not None else None
    refuse_public(out, public=anyone_can_see)

    items = {i["id"]: i for i in payload["items"] if i["type"] == "lab"}
    labs = {lab["id"]: lab for lab in payload["labs"]}
    if chosen is not None:
        ids = set(select(payload, chosen))
        labs = {i: lab for i, lab in labs.items() if i in ids}
        ids |= {p for lab in labs.values() for p in lab["leaders"]}
        items = {i: item for i, item in items.items() if i in ids}
    names = {i["id"]: i["title"] for i in payload["items"] if i["type"] == "lab"}

    people = _by_name(_person(i) for i in items.values())
    columns = dict(PEOPLE)
    if interests is not None:
        config = load_fit(interests)
        columns |= INTERESTS
        for row in people:
            item = items[row["id"]]
            found = tier_of_blob(
                item.get("search_blob") or {}, item["sources"], item.get("description"), config
            )
            row["interest_match"], row["interest_reason"] = found or (None, None)
    lab_rows = _by_name(_lab(lab, names) for lab in labs.values())
    ties = [tie for row in lab_rows for tie in _ties(labs[row["id"]], names)]
    tables: dict[str, tuple[Mapping[str, str], list[Row]]] = {
        "people": (columns, people),
        "labs": (LABS, lab_rows),
        "memberships": (MEMBERSHIPS, ties),
    }
    extra: dict[str, tuple[Mapping[str, str], list[Row]]] = {}
    if with_contacts:
        rows = [c for p in people if (c := _contact(items[p["id"]])) is not None]
        extra["contacts"] = (CONTACTS, rows)
    if with_mine:
        known = [*payload["items"], *payload["labs"]]
        marks = current_marks(known, {"items": payload.get("marks")})
        every = [*(items[p["id"]] for p in people), *(labs[r["id"]] for r in lab_rows)]
        rows = [m for r in every if (m := _mine(r, marks.get(r["id"]) or {})) is not None]
        extra["mine"] = (MINE, rows)

    day = str(payload["generated_at"])[:10]
    files = {f"{name}.csv": _csv(cols, rows) for name, (cols, rows) in extra.items()}
    if form == "csv":
        files |= {f"{name}.csv": _csv(cols, rows) for name, (cols, rows) in tables.items()}
    else:
        files["directory.json"] = _json(
            {
                "schema": EXPORT_SCHEMA,
                "date": day,
                "home": payload["home"],
                "partners": list(payload["partners"]),
                "fields": [{"id": f["id"], "name": f["name"]} for f in payload["fields"]],
                **{name: rows for name, (_, rows) in tables.items()},
            }
        )
    files["README.md"] = _readme(day, chosen, {**tables, **extra})
    _clear_old(out, set(files))
    for name, body in files.items():
        atomic_write_bytes(out / name, body)
    return [out / name for name in files]


_OURS = (
    "people.csv",
    "labs.csv",
    "memberships.csv",
    "directory.json",
    "contacts.csv",
    "mine.csv",
)


def _clear_old(out: Path, keep: set[str]) -> None:
    """Remove what an earlier export left in ``out``, so a folder exported without contacts holds
    none. A folder with somebody else's README is refused: ours would replace it."""
    readme = out / "README.md"
    if not readme.exists():
        return
    if not readme.read_text(encoding="utf-8", errors="replace").startswith(TITLE):
        raise ValueError(f"{out} has a README.md of its own; choose an empty folder")
    for name in _OURS:
        if name not in keep:
            (out / name).unlink(missing_ok=True)
