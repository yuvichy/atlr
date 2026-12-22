"""``atlr reach import``: turn the evidence-read reachability rows into ``reach.jsonl``.

Run once per new reading. Each row keeps what the reading said (kind, subtype, format, duration,
who pays travel and housing, the page) and gains:

* ``item_id``: the catalogue item it belongs to (``catalogue.entry_id`` of its slug);
* ``sites``: each place it names, geocoded offline here so a site build never geocodes. The
  gazetteer is a JSON file built from GeoNames (``scripts/reach_gazetteer.py``); a namesake
  (Cambridge MA or UK, Rochester NY or MN) is picked by the row's region and country;
* ``sites_all``: the program moves between its sites ("Lexington and Washington, DC"), so the
  farthest one counts, not the nearest;
* the quotes split from the evidence, one for travel and one for housing. A funding claim whose
  evidence quotes nothing about it is downgraded to "unknown" (``travel_note = "unquoted"``);
* ``read = "blocked"`` when the evidence says the page was not read (403, blocked, search only;
  inferred from the wording, ``read_source = "inferred"``).

Hybrid stays hybrid and the format stays as read: ``atelier.reach`` decides what they mean.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atelier.catalogue import entry_id
from atelier.reach import MAX_TEXT, days_or_none

GAZETTEER = "gazetteer.json"  # in local/, built by scripts/reach_gazetteer.py
FUNDING = ("full", "partial", "no", "unknown")
FORMATS = ("in_person", "hybrid", "remote", "unknown")


@dataclass(frozen=True)
class Place:
    name: str
    cc: str
    admin1: str
    lat: float
    lon: float
    pop: int


class Gazetteer:
    """Offline place lookup: cities by name (and alternate names), countries and regions by
    name or code, and a few aliases ("bay area" → San Francisco)."""

    def __init__(
        self,
        cities: Iterable[Place],
        *,
        alternates: Mapping[str, Iterable[str]] | None = None,
        countries: Mapping[str, str] | None = None,
        regions: Mapping[str, tuple[str, str]] | None = None,
        aliases: Mapping[str, tuple[str, str, str]] | None = None,
    ) -> None:
        # a place's own name wins over another place's alternate (GeoNames lists "Corvallis"
        # among Norwalk's alternates)
        self._by_name: dict[str, list[Place]] = {}
        self._by_alt: dict[str, list[Place]] = {}
        alt = alternates or {}
        for p in cities:
            self._by_name.setdefault(_norm(p.name), []).append(p)
            for name in alt.get(f"{p.name}|{p.cc}|{p.admin1}", ()):
                self._by_alt.setdefault(_norm(name), []).append(p)
        self._countries = {_norm(k): v.upper() for k, v in (countries or {}).items()}
        self._regions = {_norm(k): (v[0].upper(), v[1].upper()) for k, v in (regions or {}).items()}
        self._aliases = {_norm(k): v for k, v in (aliases or {}).items()}

    @classmethod
    def from_json(cls, path: Path) -> "Gazetteer":
        """``{"cities": [[name, cc, admin1, lat, lon, pop, [alternate names]]], "countries":
        {name: cc}, "regions": {name: [cc, admin1]}, "aliases": {name: [city, cc, admin1]}}``."""
        raw = json.loads(path.read_text(encoding="utf-8"))
        cities: list[Place] = []
        alternates: dict[str, list[str]] = {}
        for row in raw.get("cities", []):
            name, cc, admin1, lat, lon, pop = row[:6]
            cities.append(Place(str(name), str(cc), str(admin1), float(lat), float(lon), int(pop)))
            if len(row) > 6 and row[6]:
                alternates[f"{name}|{cc}|{admin1}"] = [str(a) for a in row[6]]
        return cls(
            cities,
            alternates=alternates,
            countries=raw.get("countries", {}),
            regions={k: (v[0], v[1]) for k, v in raw.get("regions", {}).items()},
            aliases={k: (v[0], v[1], v[2]) for k, v in raw.get("aliases", {}).items()},
        )

    def country(self, text: str) -> str | None:
        return self._countries.get(_norm(text))

    def region(self, text: str) -> tuple[str, str] | None:
        return self._regions.get(_norm(text))

    def city(
        self,
        name: str,
        countries: Iterable[str] = (),
        region: tuple[str, str] | None = None,
    ) -> Place | None:
        """The place called ``name``: in one of ``countries`` when given, in ``region`` when
        that narrows it, else the most populous namesake."""
        key = _norm(name)
        if key in self._aliases:
            alias, cc, admin1 = self._aliases[key]
            key, countries, region = _norm(alias), (cc,), (cc, admin1)
        wanted = [c for c in countries if c]
        for index in (self._by_name, self._by_alt):
            found = index.get(key, [])
            if wanted:
                found = [p for p in found if p.cc in wanted]
            if region is not None:
                narrowed = [p for p in found if (p.cc, p.admin1) == region]
                found = narrowed or found
            if found:
                return max(found, key=lambda p: p.pop)
        return None


def _norm(text: str) -> str:
    """Lower case, no dots or accents ("Montréal" is "montreal", "D.C." is "dc")."""
    text = unicodedata.normalize("NFKD", text.replace(".", "").replace("’", "'"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip(" ,").casefold()


_PARENS = re.compile(r"\([^)]*\)")
_SPLIT = re.compile(r"\s*(?:/|;|&|\+|\band/or\b|\bor\b|,?\s*\bthen\b|\band\b)\s*", re.IGNORECASE)
_MOVES = re.compile(r"\band\b(?!/)(?!\s+(?:others|more|elsewhere))|\bthen\b", re.IGNORECASE)
_TRIM = re.compile(
    r"^(?:near|greater|metro|downtown)\s+|\s+(?:area|metro area|region)$", re.IGNORECASE
)


def _short(text: str) -> str:
    """A place text cut to ``MAX_TEXT`` with its whitespace collapsed: the split patterns
    backtrack on long runs of spaces (1,000 took over a second)."""
    return re.sub(r"\s+", " ", text[:MAX_TEXT])


def _countries(text: str | None, gaz: Gazetteer) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for part in re.split(r"\s*(?:/|;|,|\band\b)\s*", _short(text)):
        cc = gaz.country(part) if part.strip() else None
        if cc and cc not in out:
            out.append(cc)
    return out


def locate(
    city: str | None, region: str | None, country: str | None, gaz: Gazetteer
) -> tuple[list[dict[str, Any]], bool]:
    """(the sites a reading names, each ``{name, cc, lat, lon}``; does the program move between
    them). An unknown name is left out; a row that names only a country keeps the country."""
    codes = _countries(country, gaz)
    hint = gaz.region(region) if region else None
    sites: list[dict[str, Any]] = []
    if not city or not city.strip():
        if len(codes) == 1:
            sites.append({"name": None, "cc": codes[0], "lat": None, "lon": None})
        return sites, False
    text = _PARENS.sub(" ", _short(city))
    moves = bool(_MOVES.search(text))
    for raw in _SPLIT.split(text):
        whole = raw.strip(" .,")
        part = _TRIM.sub("", whole)
        if not part:
            continue
        place = gaz.city(whole, codes, hint) or gaz.city(part, codes, hint)
        if place is None and "," in part:
            head, rest = (s.strip() for s in part.split(",", 1))
            # a region code wins over a country code ("KY" is Kentucky, not the Caymans)
            own_region = gaz.region(rest)
            own_country = None if own_region else gaz.country(rest)
            if own_region or own_country:
                wanted = [own_region[0]] if own_region else [own_country or ""]
                place = gaz.city(head, wanted, own_region or hint)
            else:
                for piece in part.split(","):
                    _add(sites, gaz.city(piece.strip(), codes, hint))
                continue
        _add(sites, place)
    if not sites and len(codes) == 1:
        sites.append({"name": None, "cc": codes[0], "lat": None, "lon": None})
    return sites, moves and len(sites) > 1


def _add(sites: list[dict[str, Any]], place: Place | None) -> None:
    if place is None:
        return
    site = {"name": place.name, "cc": place.cc, "lat": place.lat, "lon": place.lon}
    if site not in sites:
        sites.append(site)


_QUOTE = re.compile(r"(?:^|(?<=[\s(\[:;,]))['\"“‘]([^'\"“”‘’]{4,}?)['\"”’](?=[\s.,;:)\]]|$)")
# whole words only: "ASTRIP" is no trip, "Leaderboard" no board, "MoonHouse" no housing (and
# a board of directors is no board)
_TRAVEL = re.compile(
    r"\b(?:travel\w*|flights?|air ?fares?|fares?|transport\w*|visas?|trips?|reimburs\w*)\b",
    re.IGNORECASE,
)
_HOUSING = re.compile(
    r"\b(?:housing|housed|accommodat\w*|lodg\w*|dorms?|dormitor(?:y|ies)|rooms?|hotels?"
    r"|board(?!\s+(?:of|members?|meetings?)\b)|residence halls?)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.;])\s+")
_BLOCKED = re.compile(
    r"\b403\b|\bblocked\b|search[- ]only|search results? only|could not (?:be )?(?:read|load|"
    r"fetch|open)|couldn'?t (?:read|load|open)|not readable|captcha|cloudflare",
    re.IGNORECASE,
)


def quotes_in(evidence: str) -> list[str]:
    """The page's own words quoted in a reading's evidence."""
    return [m.group(1).strip() for m in _QUOTE.finditer(evidence)]


def _funding(
    claim: object, evidence: str, quotes: list[str], words: re.Pattern[str]
) -> tuple[str, str | None, str | None, str | None]:
    """(the claim, the page's words about it, the reading's own sentence when the page's words
    were not quoted, a note). A funding claim the evidence says nothing about is downgraded to
    "unknown" with the note "unquoted"."""
    value = str(claim) if claim in FUNDING else "unknown"
    quote = next((q for q in quotes if words.search(q)), None)
    said = None
    if quote is None:
        said = next((s.strip(" ;") for s in _SENTENCE.split(evidence) if words.search(s)), None)
    if value in ("full", "partial") and quote is None and said is None:
        return "unknown", None, None, "unquoted"
    return value, quote, said, None


def import_row(raw: Mapping[str, Any], gaz: Gazetteer, read_on: str) -> dict[str, Any]:
    """One ``reach.jsonl`` row from one reading."""
    slug = str(raw["id"])
    evidence = str(raw.get("evidence") or "")
    quotes = quotes_in(evidence)
    travel, travel_quote, travel_said, travel_note = _funding(
        raw.get("travel_funded"), evidence, quotes, _TRAVEL
    )
    housing, housing_quote, housing_said, housing_note = _funding(
        raw.get("housing_funded"), evidence, quotes, _HOUSING
    )
    sites, moves = locate(raw.get("city"), raw.get("region"), raw.get("country"), gaz)
    codes = _countries(raw.get("country"), gaz)
    blocked = bool(_BLOCKED.search(evidence))
    days = raw.get("duration_days")
    fmt = raw.get("format")
    return {
        "id": slug,
        "item_id": entry_id(slug),
        "kind": raw.get("kind"),
        "subtype": raw.get("subtype"),
        "format": fmt if fmt in FORMATS else "unknown",
        "place_text": raw.get("city"),
        "sites": sites,
        "sites_all": moves,
        "cc": codes[0] if len(codes) == 1 else None,
        "duration": raw.get("duration"),
        "days": days_or_none(days),
        "travel": travel,
        "housing": housing,
        "travel_quote": travel_quote,
        "housing_quote": housing_quote,
        "travel_said": travel_said,
        "housing_said": housing_said,
        "travel_note": travel_note,
        "housing_note": housing_note,
        "quotes": quotes[:6],
        "read": "blocked" if blocked else "read",
        "read_source": "inferred" if blocked else None,
        "url": raw.get("url"),
        "read_on": read_on,
    }


def import_file(src: Path, gaz: Gazetteer, out: Path, read_on: str) -> dict[str, int]:
    """Read ``src`` (a JSON list of readings), write ``out`` (``reach.jsonl``) and return the
    counts: rows, rows with a located site, and places named but not found."""
    raw = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not all(isinstance(r, dict) and "id" in r for r in raw):
        raise ValueError(f"{src.name}: expected a list of readings with ids")
    rows = [import_row(r, gaz, read_on) for r in raw]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    located = sum(1 for r in rows if any(s.get("lat") is not None for s in r["sites"]))
    missed = sum(
        1 for r in rows if r["place_text"] and not any(s.get("lat") is not None for s in r["sites"])
    )
    return {"rows": len(rows), "located": located, "unlocated": missed}
