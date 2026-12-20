"""``local/interest-areas.json``: the interest areas and weights the evidence rating uses.

Private (``local/`` is never committed) and editable from the Settings page (the site writes it
through ``POST /api/interest-weights``; this one module owns the file for both the rating step
and the page: both read it with ``load_areas``, so Settings shows exactly the areas the ratings
use; ``save_interest_weights`` is the one strict writer)::

    {"version": 1,
     "areas": [{"name": str, "description": str, "weight": 0..1}],
     "not_interested": [str]}

It is seeded once from ``local/fit-profile.md`` (its "Research areas" and "Not interested"
bullets); until then the page shows that same seed. A file that cannot be read whole is never
replaced by a stand-in: the page says what is wrong and offers no edit, a save is refused and
the rating step does not seed over it. Its text goes into the rubric, so any edit changes the rubric key and the people
rated under the old one are rated again on the next run.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from atelier.me.files import VERSION, write_json
from atelier.me.text import squash

SEED_WEIGHT = 1.0
FILE_NAME = "interest-areas.json"
MAX_AREAS = 40
MAX_NAME = 60
MAX_DESCRIPTION = 200
MAX_AVOID = 40
MAX_AVOID_TEXT = 200  # a topic to avoid may be a clause ("lab work that is only assays, ...")
DEFAULT_WEIGHT = 0.67
MAX_BODY = 32 * 1024
LIMITS = {
    "areas": MAX_AREAS,
    "name": MAX_NAME,
    "description": MAX_DESCRIPTION,
    "not_interested": MAX_AVOID,
    "not_interested_text": MAX_AVOID_TEXT,
}
_BULLET = re.compile(r"^\s*-\s+(?:\*\*(?P<name>[^*]+)\*\*[:.]?\s*(?P<rest>.*)|(?P<plain>.+))$")

# a line under "Not interested" that says how to use the list, or why it is there
_REMARK = re.compile(
    r"^(?:the\s+(?:point|idea|aim|goal|reason|rule)\b|note\b|why\b|this\s+means\b"
    r"|in\s+other\s+words\b)"
    r"|\b(?:don['\u2019]t|do\s+not|never)\s+(?:recommend|miss|hide|drop|skip)\b",
    re.IGNORECASE,
)


def is_exclusion(text: str) -> bool:
    """Whether a line under "Not interested" names something to leave out ("climate research"),
    not a remark on the list ("The point of this list: ...")."""
    return _REMARK.search(squash(text)) is None


def _lead(text: str) -> str:
    return squash(text).lstrip(",:;. ")


def _tidy(text: str, *, name: bool = False) -> str:
    """Whitespace squashed, stray leading punctuation dropped (a name loses a final dot) and
    cut to the loader's caps, so a seeded file always loads."""
    out = _lead(text)
    out, limit = (out.rstrip("."), MAX_NAME) if name else (out, MAX_DESCRIPTION)
    if len(out) <= limit:
        return out
    return (out[:limit].rsplit(" ", 1)[0] or out[:limit]).rstrip(",:; ")  # never cut in a word


def _clean(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name, desc, weight = raw.get("name"), raw.get("description", ""), raw.get("weight")
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(squash(name)) > MAX_NAME
        or not isinstance(desc, str)
        or len(squash(desc)) > MAX_DESCRIPTION
        or isinstance(weight, bool)
        or not isinstance(weight, int | float)
        or not 0 <= weight <= 1
    ):
        return None
    return {"name": squash(name), "description": squash(desc), "weight": float(weight)}


def load_areas(path: Path) -> dict[str, Any] | None:
    """The valid areas and not-interested list, or None when the file is missing or damaged.
    Entries with a bad shape are dropped one by one."""
    try:
        raw = _read(path)
    except (InterestWeightsError, OSError):
        return None
    if raw is None or not isinstance(raw["areas"], list):
        return None
    avoid = raw.get("not_interested")
    return {
        "version": VERSION,
        "areas": [a for a in (_clean(x) for x in raw["areas"]) if a],
        "not_interested": [
            squash(s)[:MAX_AVOID_TEXT] for s in avoid if isinstance(s, str) and s.strip()
        ]
        if isinstance(avoid, list)
        else [],
    }


def seed_from_profile(text: str) -> dict[str, Any]:
    """Areas and avoid-list from the bullets of a fit-profile.md under "Research areas" and
    "Not interested". A bullet indented under another is part of its description; a remark on the
    list (``is_exclusion``) is none of its topics."""
    areas: list[dict[str, Any]] = []
    avoid: list[str] = []
    section = ""
    for line in text.splitlines():
        if line.startswith("#"):
            section = line.lstrip("#").strip().casefold()
            continue
        m = _BULLET.match(line)
        if not m:
            continue
        indented = line.startswith((" ", "\t"))
        if section.startswith("research areas"):
            if indented and areas:
                areas[-1]["description"] = _tidy(f"{areas[-1]['description']} {line.strip(' -')}")
            elif m["name"]:
                areas.append(
                    {
                        "name": _tidy(m["name"], name=True),
                        "description": _tidy(m["rest"] or ""),
                        "weight": SEED_WEIGHT,
                    }
                )
            else:
                areas.append(
                    {"name": _tidy(m["plain"], name=True), "description": "", "weight": SEED_WEIGHT}
                )
        elif section.startswith("not interested") and not indented:
            said = squash(m["plain"] or f"{m['name']} {m['rest']}")
            if is_exclusion(said):
                avoid.append(said)
    return {"version": VERSION, "areas": areas, "not_interested": avoid}


def ensure_areas(path: Path, profile_file: Path) -> dict[str, Any] | None:
    """The areas config, seeded from ``profile_file`` when there is none yet (mode 600); None
    when there is neither (the rubric then falls back to the other private files). A file that
    is there but cannot be read raises :class:`InterestWeightsError`: seeding over it would
    lose your weights."""
    got = load_areas(path)
    if got is not None:
        return got
    if path.exists():
        raise InterestWeightsError(f"{path.name} cannot be read; repair it or move it away")
    try:
        seeded = seed_from_profile(profile_file.read_text(encoding="utf-8"))
    except OSError:
        return None
    if not seeded["areas"]:
        return None
    write_json(path, seeded)
    return load_areas(path)


def whole_names(config: dict[str, Any], profile_file: Path) -> dict[str, Any]:
    """``config`` for the page, each area with ``said`` and ``about``: its name and description,
    or your whole words in ``profile_file`` where the seed had cut them off at its caps ("...
    crossing into anot"), and only the topics that are exclusions (an earlier seed kept the
    remarks on them too). The stored text stays: a new one would have everybody rated again for
    no reason."""
    try:
        text = profile_file.read_text(encoding="utf-8")
    except OSError:
        text = ""
    names: list[str] = []
    abouts: list[str] = []
    for line in text.splitlines():
        if not (m := _BULLET.match(line)):
            continue
        if line.startswith((" ", "\t")) and abouts:  # part of the bullet above, as in the seed
            abouts[-1] = _lead(f"{abouts[-1]} {line.strip(' -')}")
            continue
        names.append(squash(m["plain"] or m["name"]))
        abouts.append(_lead(m["rest"] or ""))

    def said(name: str) -> str:
        whole = next((w for w in names if len(w) > len(name) and w.startswith(name)), "")
        return whole.rstrip(".") if len(name) == MAX_NAME and whole else name

    def about(kept: str) -> str:
        # only what the seed itself would have cut to this: a text you shortened stays yours
        cut = (w for w in abouts if len(w) > MAX_DESCRIPTION)
        return next((w for w in cut if kept in (_tidy(w), squash(w[:MAX_DESCRIPTION]))), kept)

    def area(a: dict[str, Any]) -> dict[str, Any]:
        return {**a, "said": said(a["name"]), "about": about(a["description"])}

    avoid = [t for t in config["not_interested"] if is_exclusion(t)]
    return {**config, "areas": [area(a) for a in config["areas"]], "not_interested": avoid}


def areas_text(config: dict[str, Any]) -> str:
    """The rubric section for ``config`` (weights say how much each area matters, 0 to 1)."""
    lines = ["Interest areas, with weights 0-1 (a higher weight means it matters more):"]
    lines += [
        f"- {a['name']} (weight {a['weight']:g}): {a['description']}".rstrip(": ")
        for a in config["areas"]
    ]
    if config["not_interested"]:
        lines.append("Not interested: " + "; ".join(config["not_interested"]))
    return "\n".join(lines)


# ---- the strict reader/writer behind Settings > "Interest areas & weights" ----------------------


class InterestWeightsError(ValueError):
    """The file or the request is not a valid interest-weights document."""


@dataclass(frozen=True)
class Area:
    name: str
    weight: float
    description: str = ""


@dataclass(frozen=True)
class Interests:
    areas: list[Area]
    not_interested: list[str]


def _text(value: object, what: str, limit: int, *, blank: bool = False) -> str:
    if not isinstance(value, str):
        raise InterestWeightsError(f"{what} must be text")
    text = " ".join(value.split())
    if (not text and not blank) or any(not ch.isprintable() for ch in text):
        raise InterestWeightsError(f"{what} must be printable text")
    if len(text) > limit:
        raise InterestWeightsError(f"{what} is at most {limit} characters")
    return text


def parse_areas(raw: object) -> list[Area]:
    """Validate a list of ``{"name", "weight", "description"?}``; raise :class:`InterestWeightsError`."""
    if not isinstance(raw, list):
        raise InterestWeightsError("areas must be a list")
    if len(raw) > MAX_AREAS:
        raise InterestWeightsError(f"at most {MAX_AREAS} areas")
    out: list[Area] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or not {"name", "weight"} <= set(item) <= {
            "name",
            "weight",
            "description",
        }:
            raise InterestWeightsError('each area is {"name", "weight", "description"}')
        name = _text(item["name"], "an area name", MAX_NAME)
        description = _text(
            item.get("description", ""), "a description", MAX_DESCRIPTION, blank=True
        )
        weight = item["weight"]
        if isinstance(weight, bool) or not isinstance(weight, int | float):
            raise InterestWeightsError("a weight must be a number")
        if not 0 <= weight <= 1:
            raise InterestWeightsError("a weight is 0 to 1")
        if name.casefold() in seen:
            raise InterestWeightsError(f"{name!r} is listed twice")
        seen.add(name.casefold())
        out.append(Area(name, round(float(weight), 2), description))
    return out


def parse_avoid(raw: object) -> list[str]:
    """Validate the ``not_interested`` list of topic names (unique ignoring case)."""
    if not isinstance(raw, list):
        raise InterestWeightsError("not_interested must be a list")
    if len(raw) > MAX_AVOID:
        raise InterestWeightsError(f"at most {MAX_AVOID} not-interested topics")
    out: list[str] = []
    for item in raw:
        name = _text(item, "a not-interested topic", MAX_AVOID_TEXT)
        if name.casefold() in {o.casefold() for o in out}:
            raise InterestWeightsError(f"{name!r} is listed twice")
        out.append(name)
    return out


def _read(path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise InterestWeightsError(f"{path.name} is not valid JSON") from exc
    if not isinstance(doc, dict) or "areas" not in doc:
        raise InterestWeightsError(f'{path.name} needs an "areas" list')
    if doc.get("version", VERSION) != VERSION:
        raise InterestWeightsError(f"{path.name} was written by another version of atlr")
    return doc


def _parse(doc: dict[str, Any]) -> Interests:
    return Interests(parse_areas(doc["areas"]), parse_avoid(doc.get("not_interested", [])))


def _dump(found: Interests) -> dict[str, Any]:
    return {
        "areas": [
            {"name": a.name, "description": a.description, "weight": a.weight} for a in found.areas
        ],
        "not_interested": found.not_interested,
    }


def load_interest_weights(path: Path) -> Interests:
    """The saved interests (areas in file order, plus not-interested topics); empty when you have
    not saved any yet. A file that exists but is not valid raises :class:`InterestWeightsError`
    (never guessed at). This is the one function the rating step needs."""
    doc = _read(path)
    return Interests([], []) if doc is None else _parse(doc)


def _problem(path: Path) -> str:
    """Why ``path`` cannot be read whole ("" when it can, or is not there)."""
    try:
        doc = _read(path)
        if doc is not None:
            _parse(doc)
    except InterestWeightsError as exc:
        return str(exc)
    return ""


def read_document(path: Path, profile_file: Path | None = None) -> dict[str, Any]:
    """What ``GET /api/interest-weights`` returns: the areas and topics the rating step uses
    (``load_areas``), when they were saved (None: not known), whether there is a file yet
    (``saved``; without one, the seed the next rating would write from ``profile_file``), what is
    wrong with the file (``error``, "" when nothing is) and the limits the editor enforces."""
    found = load_areas(path)
    saved = path.exists()
    if found is None and not saved and profile_file is not None and profile_file.is_file():
        found = seed_from_profile(profile_file.read_text(encoding="utf-8", errors="replace"))
    try:
        updated = (_read(path) or {}).get("updated")
    except InterestWeightsError:
        updated = None
    return {
        "areas": found["areas"] if found else [],
        "not_interested": found["not_interested"] if found else [],
        "updated": updated if isinstance(updated, str) else None,
        "saved": saved,
        "error": _problem(path),
        "limits": LIMITS,
    }


def save_interest_weights(
    path: Path, areas: object, not_interested: object, now: datetime | None = None
) -> Interests:
    """Validate and write atomically with the time. Returns the cleaned interests. Refused while
    the file on disk cannot be read whole: the save would drop what the page could not show."""
    wrong = _problem(path)
    if wrong:
        raise InterestWeightsError(f"not saved: {wrong}")
    found = Interests(parse_areas(areas), parse_avoid(not_interested))
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    write_json(path, {"version": VERSION, **_dump(found), "updated": stamp})
    return found
