"""An invented page for the learned order (atelier.me.taste, atelier.me.learn): twelve labs of fit 5
and six of fit 4 in three fields, and marks on them. Every name is made up."""

from pathlib import Path
from typing import Any

HOME = "UChicago"
FIELDS = {"bird": "Birdsong", "tide": "Tides", "kite": "Kites"}
AT = "2026-12-23T03:{:02d}:00.000Z"


def lab(n: int, fit: int | None = 5, field: str = "bird", **more: Any) -> dict[str, Any]:
    """Lab n of the world: its leader is ``p{n}``; the higher the number, the lower its prestige."""
    return {
        "id": f"lab:{n:02d}",
        "former_ids": [],
        "name": f"Invented Lab {n:02d}",
        "short": f"Lab {n:02d}",
        "kind": None,
        "program": False,
        "org": HOME,
        "units": ["Ornithology"],
        "field_main": field,
        "leaders": [f"p{n}"],
        "line": f"Subject {n} in the field.",
        "works_on": None,
        "undergrads": {"code": "open"} if n % 2 else None,
        "_fit": fit,
        **more,
    }


def leader(raw: dict[str, Any], n: int) -> dict[str, Any]:
    fit = raw.pop("_fit")
    evidence = None if fit is None else {"fit": fit, "why": "invented"}
    return {
        "id": f"p{n}",
        "type": "lab",
        "title": f"Person {n:02d}",
        "evidence": evidence,
        "tiebreak": 100.0 - n,
    }


def page(count: int = 18, **labs: dict[str, Any]) -> dict[str, Any]:
    """``labs`` replaces labs by number: ``page(l3={"field_main": "tide"})``."""
    names = list(FIELDS)
    rows = []
    items = []
    for n in range(count):
        raw = lab(n, 5 if n < 12 else 4, names[n % 3], **labs.get(f"l{n}", {}))
        items.append(leader(raw, n))
        rows.append(raw)
    fields = [{"id": k, "name": v} for k, v in FIELDS.items()]
    return {"research_schema": 1, "home": HOME, "fields": fields, "items": items, "labs": rows}


def star(*labs: int, minute: int = 0) -> dict[str, Any]:
    return {
        f"lab:{n:02d}": {"star": True, "star_at": AT.format(minute + k)} for k, n in enumerate(labs)
    }


def put(minute: int, *after: str) -> dict[str, Any]:
    return {"after": list(after), "at": AT.format(minute)}


def folder(tmp_path: Path) -> Path:
    out = tmp_path / "local" / "me"
    out.mkdir(parents=True)
    return out
