"""Saved views of Research, read by the page and the export alike (``local/views.toml``, neutral
examples in ``views.example.toml``; DESIGN 53, 59).

A view is a name for what to see, how to group and sort it, and filters. ``select`` answers with
ids only, so the page can draw them and the export can write their facts.
"""

import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, get_args

from atelier.fields import FieldList
from atelier.research_contract import ART_KINDS, UNDERGRAD_CODES

FILE_NAME = "views.toml"
See = Literal["labs", "people", "everything", "starred"]
Group = Literal["field", "org", "dept", "none"]
Sort = Literal["fit", "name", "undergrads", "recent", "best"]
_WHERE = ("field", "org", "ai", "undergrads", "art_software")


@dataclass(frozen=True)
class View:
    """One ``[[view]]`` table. ``rows`` None: the page's own number. ``where`` holds
    ``field`` (ids), ``org`` (names), ``ai`` (a role), ``undergrads`` (codes) and
    ``art_software`` (true or a kind); all of them must hold."""

    name: str
    see: See = "labs"
    group: Group = "field"
    sort: Sort = "fit"
    rows: int | None = None
    where: Mapping[str, Any] = field(default_factory=dict)


BUILT_IN = (
    View("Labs by field"),
    View("Everything by field", see="everything"),
    View("Everyone A–Z", see="people", group="none", sort="name"),
)


# ---- the file -----------------------------------------------------------------------------


def _choice(raw: Mapping[str, Any], key: str, kind: Any, default: str) -> Any:
    value = raw.get(key, default)
    if value not in get_args(kind):
        raise ValueError(f"{key} is one of {', '.join(get_args(kind))}, not {value!r}")
    return value


def _several(where: Mapping[str, Any], key: str, known: Sequence[str]) -> list[str]:
    """One value or a list of them, each a known one."""
    value = where[key]
    values = [value] if isinstance(value, str) else value
    if not isinstance(values, list) or not values:
        raise ValueError(f"where.{key} is a value or a list of values")
    unknown = [str(v) for v in values if v not in known]
    if unknown:
        raise ValueError(f"where.{key} has {', '.join(unknown)}; known: {', '.join(known)}")
    return values


def _where(raw: object, fields: FieldList) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("where is a table")  # noqa: TRY004
    unknown = sorted(set(raw) - set(_WHERE))
    if unknown:
        raise ValueError(f"where has {', '.join(unknown)}; known: {', '.join(_WHERE)}")
    out: dict[str, Any] = {}
    if "field" in raw:
        out["field"] = _several(raw, "field", fields.ids)
    if "org" in raw:
        out["org"] = _several(raw, "org", (fields.home, *fields.partners))
    if "undergrads" in raw:
        out["undergrads"] = _several(raw, "undergrads", UNDERGRAD_CODES)
    if "ai" in raw:
        if not isinstance(raw["ai"], str) or not raw["ai"]:
            raise ValueError("where.ai is a role")
        out["ai"] = raw["ai"]
    if "art_software" in raw:
        if raw["art_software"] is not True and raw["art_software"] not in ART_KINDS:
            raise ValueError(f"where.art_software is true or one of: {', '.join(ART_KINDS)}")
        out["art_software"] = raw["art_software"]
    return out


def _view(raw: object, fields: FieldList) -> View:
    if not isinstance(raw, dict) or not isinstance(name := raw.get("name"), str) or not name:
        raise ValueError("a [[view]] needs a name")
    rows = raw.get("rows")
    if rows is not None and (isinstance(rows, bool) or not isinstance(rows, int) or rows < 1):
        raise ValueError("rows is a whole number above 0")
    unknown = sorted(set(raw) - {"name", "see", "group", "sort", "rows", "where"})
    if unknown:
        raise ValueError(f"unknown: {', '.join(unknown)}")
    return View(
        name,
        _choice(raw, "see", See, "labs"),
        _choice(raw, "group", Group, "field"),
        _choice(raw, "sort", Sort, "fit"),
        rows,
        _where(raw.get("where", {}), fields),
    )


def load_views(path: Path, fields: FieldList, *, warnings: list[str]) -> list[View]:
    """The built-in views, then the file's; a bad table is left out with a warning, and so is a
    name that is taken. A view that sorts by "best in field" opens sorted by fit while that is
    hidden (``atelier.best``), and says so."""
    out = list(BUILT_IN)
    try:
        tables = tomllib.loads(path.read_text(encoding="utf-8")).get("view", [])
    except FileNotFoundError:
        return out
    except (OSError, ValueError) as exc:  # TOML and UTF-8 errors are ValueErrors
        warnings.append(f"{path.name}: not used until it is mended: {exc}")
        return out
    if not isinstance(tables, list):
        warnings.append(f"{path.name}: not used until it is mended: it needs [[view]] tables")
        return out
    for at, raw in enumerate(tables, 1):
        try:
            view = _view(raw, fields)
            if view.name in {v.name for v in out}:
                raise ValueError(f"the name {view.name!r} is taken")
        except ValueError as exc:
            warnings.append(f"{path.name}: view {at} left out: {exc}")
            continue
        if view.sort == "best":
            warnings.append(
                f"{path.name}: {view.name!r} is sorted by fit; best in field is not offered yet"
            )
        out.append(view)
    return out


# ---- what a view lists --------------------------------------------------------------------

_CRAWL = {
    "welcomes": "open",
    "has undergrads": "has",
    "past undergrads": "had",
    "not taking": "no",
}
_POLICY = {"welcomes": "open", "has": "has", "past": "had", "no": "no"}


def _same_link(a: object, b: object) -> bool:
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return False
    return a.strip().casefold().rstrip("/") == b.strip().casefold().rstrip("/")


@dataclass(frozen=True)
class Undergrads:
    """A person's undergraduate mark: ``quote`` only when it is somebody's own words, ``source``
    "lab site", "profile page" or "AI research" (words an AI search reported, not checked)."""

    code: str
    quote: str | None
    url: str | None
    source: str


def undergrads_of(person: Mapping[str, Any]) -> Undergrads | None:
    """The mark the page shows for a person (``ugShown`` in ``site/app.js``, checked against it in
    ``tests/test_export_browser.py``); None: nobody has looked, or nothing is known."""
    crawl = person.get("lab_crawl") or {}
    profile = person.get("profile") or {}
    contacts = person.get("contacts") or {}
    site: Undergrads | None = None
    if crawl.get("signal") in _CRAWL:
        # "Listed under ...: name" is put together by the crawler, so it is no quote
        own = crawl.get("evidence_kind") != "summary" and not str(
            crawl.get("evidence") or ""
        ).startswith("Listed under ")
        quote = crawl.get("evidence") if own else None
        site = Undergrads(
            _CRAWL[crawl["signal"]], quote or None, crawl.get("source_url"), "lab site"
        )
    if site is not None and site.code in ("open", "no"):
        return site
    code = _POLICY.get(profile.get("undergrad_policy") or "")
    page = code and Undergrads(
        code,
        profile.get("undergrad_quote") or None,
        profile.get("undergrad_quote_url"),
        "profile page",
    )
    if page and code in ("open", "no"):
        return page
    told: Undergrads | None = None
    link = contacts.get("research_lab_url")
    read_since = _same_link(crawl.get("lab_url"), link) and crawl.get("signal") != "unread"
    if contacts.get("undergrads") in _CRAWL and not read_since:
        told = Undergrads(
            _CRAWL[contacts["undergrads"]],
            contacts.get("undergrad_quote") or None,
            link if _same_link(person.get("lab_url"), link) else None,
            "AI research",
        )
        if told.code in ("open", "no"):
            return told
    if page and (site is None or (code == "has" and site.code == "had")):
        return page
    if site or told:
        return site or told
    if crawl.get("signal") == "none found":
        return Undergrads("–", None, None, "lab site")
    return None


_UNDERGRAD_ORDER = {"open": 0, "has": 1, "had": 2, "–": 3, "no": 4}


class _Rows:
    """The payload's labs and people behind one set of questions a view asks of either."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.labs = {lab["id"]: lab for lab in payload["labs"]}
        self.people = {i["id"]: i for i in payload["items"] if i["type"] == "lab"}
        self.orgs = [payload["home"], *payload["partners"]]
        self.fields = [f["id"] for f in payload["fields"]]

    def leaders(self, rec: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """A lab's leaders; a person stands for themselves."""
        if rec["id"] not in self.labs:
            return [rec]
        return [self.people[p] for p in rec["leaders"] if p in self.people]

    def undergrads(self, rec: Mapping[str, Any]) -> str | None:
        if rec["id"] in self.labs:
            return rec["undergrads"]["code"] if rec["undergrads"] else None
        found = undergrads_of(rec)
        return found.code if found else None

    def holds(self, rec: Mapping[str, Any], where: Mapping[str, Any]) -> bool:
        """Every filter holds. A field filter also lists what is at home elsewhere and works on
        the field, as the page does when it shows one field."""
        art = rec["art_software"]
        wanted = where.get("art_software")
        roles = {(p.get("ai_use") or {}).get("role") for p in self.leaders(rec)}
        return (
            (
                "field" not in where
                or bool({rec["field_main"], *rec["field_others"]} & {*where["field"]})
            )
            and ("org" not in where or rec["org"] in where["org"])
            and ("ai" not in where or where["ai"] in roles)
            and ("undergrads" not in where or self.undergrads(rec) in where["undergrads"])
            and (wanted is None or (art is not None and wanted in (True, art["kind"])))
        )

    def name(self, rec: Mapping[str, Any]) -> tuple[str, str]:
        return str(rec.get("short") or rec["title"]).casefold(), rec["id"]

    def key(self, rec: Mapping[str, Any], sort: str) -> tuple[Any, ...]:
        """Best first. Fit is the leaders' highest, then their prestige; "best" stands for fit
        until it is offered."""
        if sort == "name":
            return self.name(rec)
        if sort == "undergrads":
            return _UNDERGRAD_ORDER.get(self.undergrads(rec) or "", 5), *self.name(rec)
        if sort == "recent":
            day = rec["recent"][0]["date"] if rec["recent"] else ""
            return not day, _descending(day), *self.name(rec)
        fits = [(p.get("evidence") or {}).get("fit") or 0 for p in self.leaders(rec)]
        known = [(p.get("extras") or {}).get("prestige") or 0.0 for p in self.leaders(rec)]
        return -max(fits, default=0), -max(known, default=0.0), *self.name(rec)

    def group(self, rec: Mapping[str, Any], group: str) -> tuple[int, Any]:
        """(place among the organizations, the group's name): home first, whatever the grouping."""
        org = self.orgs.index(rec["org"]) if rec["org"] in self.orgs else len(self.orgs)
        if group == "field":
            at = self.fields.index(rec["field_main"]) if rec["field_main"] else len(self.fields)
            return org, at
        if group == "dept":
            units = rec["units"] if rec["id"] in self.labs else rec.get("departments") or []
            return org, units[0] if units else ""
        return org, ""


def _descending(day: str) -> tuple[int, ...]:
    return tuple(-int(part) for part in day.split("-") if part)


def _set_aside(person: Mapping[str, Any]) -> bool:
    """In a fold at the foot of the page: no post confirmed, or not current faculty."""
    return not person["post_confirmed"] or person.get("faculty_status") in ("emeritus", "moved")


def _in_groups(
    rows: _Rows, listed: Iterable[Mapping[str, Any]], view: View
) -> list[Mapping[str, Any]]:
    ordered = sorted(listed, key=lambda r: rows.key(r, view.sort))
    groups: dict[tuple[int, Any], list[Mapping[str, Any]]] = {}
    for rec in ordered:
        groups.setdefault(rows.group(rec, view.group), []).append(rec)
    # fields keep their order; a department stands where its best row does
    at = list(groups) if view.group == "dept" else sorted(groups)
    out: list[Mapping[str, Any]] = []
    for group in sorted(at, key=lambda g: g[0]):
        found = groups[group]
        if view.group == "none":
            out += found[: view.rows]
            continue
        labs = [r for r in found if r["id"] in rows.labs]
        people = [r for r in found if r["id"] not in rows.labs]
        out += [*labs[: view.rows], *people[: view.rows]]
    return out


def select(payload: Mapping[str, Any], view: View) -> list[str]:
    """The ids of the labs and people the view lists, in its order: the university before its
    partners, in each group the labs before the people. Under "everything" a leader is inside
    their lab. ``rows`` None lists what the page folds too, people who are set aside last; a number
    is that many labs and people in each group, and nobody set aside."""
    if view.see == "starred":
        raise ValueError(f"{view.name!r} lists your stars, which are not in the facts")
    rows = _Rows(payload)
    labs = [r for r in rows.labs.values() if rows.holds(r, view.where)]
    if view.see == "people":
        labs = []
    led = {p for lab in labs for p in lab["leaders"]} if view.see == "everything" else set()
    people = [r for r in rows.people.values() if r["id"] not in led and rows.holds(r, view.where)]
    if view.see == "labs":
        people = []
    aside = [p for p in people if _set_aside(p)] if view.rows is None else []
    shown = [*labs, *(p for p in people if not _set_aside(p))]
    last = sorted(aside, key=lambda r: rows.key(r, view.sort))
    return [r["id"] for r in (*_in_groups(rows, shown, view), *last)]
