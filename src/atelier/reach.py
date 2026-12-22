"""Getting there (P16): where a program is, who pays the trip, and how long it runs.

Two cells and a panel block on Opportunities and Funded, from facts only:

* ``getting there``: a decision word first (``remote``, ``no trip``, a base's own city,
  ``near <base>``, ``no flight``, ``flight``, ``abroad`` or ``–``), then who pays when a trip
  costs something (``paid``, ``part-paid``, ``you pay``, ``not stated``). "paid" means travel
  is paid in full; an unknown fare is never "paid".
* ``length``: ``4 h``, ``3 d``, ``10 wk``, ``5 mo``, ``1 yr`` or ``–``. A duration text under
  a day wins over a ``duration_days`` of a day or less (the hours guard); hours a week are a
  load, not a length.

The facts come from the private ``reach.jsonl`` (``atelier.reach_import``: evidence-read rows
with their sites geocoded at import time, so a build never geocodes). The bases and the
distances live in ``local/reach.toml`` (``reach.example.toml``), the user's to change; nothing
here hides a row. The order (``order = "sink"``) is not built yet: until then the site keeps
date order and writes no score.
"""

import json
import math
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from atelier.kind import date_role, is_calendar, kind_of
from atelier.program_dates import program_span

WHEN = ("always", "breaks")
ORDERS = ("off", "sink")
FUNDING = ("full", "partial", "no", "unknown")
PAY_WORDS = {"full": "paid", "partial": "part-paid", "no": "you pay", "unknown": "not stated"}
TRIP_MODES = ("no flight", "flight", "abroad")
NO_PLACE = "–"


@dataclass(frozen=True)
class Base:
    label: str
    lat: float
    lon: float
    cities: tuple[str, ...] = ()
    when: str = "always"


@dataclass(frozen=True)
class Distance:
    near_km: float = 100.0
    ground_km: float = 500.0
    domestic: tuple[str, ...] = ("US", "CA")


@dataclass(frozen=True)
class Effort:
    hassle: Mapping[str, float] = field(
        default_factory=lambda: {"ground": 0.5, "flight": 0.5, "abroad": 1.0}
    )
    fare: Mapping[str, float] = field(
        default_factory=lambda: {"ground": 0.5, "flight": 3.0, "abroad": 5.0}
    )
    housing: float = 1.5
    hybrid_factor: float = 1.0


@dataclass(frozen=True)
class Share:
    travel: Mapping[str, float] = field(
        default_factory=lambda: {"full": 0.0, "partial": 0.5, "no": 1.0, "unknown": 1.0}
    )
    housing: Mapping[str, float] = field(
        default_factory=lambda: {"full": 0.0, "partial": 0.5, "no": 1.0, "unknown": 0.5}
    )


@dataclass(frozen=True)
class Payoff:
    cap_days: float = 28.0
    unknown_days: Mapping[str, float] = field(
        default_factory=lambda: {"attend": 2.0, "compete": 2.0, "apply": 28.0}
    )
    no_trip: tuple[str, ...] = (
        "grant",
        "scholarship",
        "financial assistance",
        "award",
        "prize",
        "loan",
        "credits",
    )
    funded_bonus: float = 0.0


@dataclass(frozen=True)
class ReachConfig:
    order: str = "off"
    sink_below: float = 0.0
    core_protects: bool = True
    bases: tuple[Base, ...] = ()
    breaks: tuple[tuple[str, str], ...] = (
        ("06-01", "08-31"),
        ("12-19", "01-03"),
        ("03-08", "03-16"),
    )
    distance: Distance = Distance()
    effort: Effort = Effort()
    share: Share = Share()
    payoff: Payoff = Payoff()


# ---- config ------------------------------------------------------------------------------


def _table(raw: object, what: str, keys: Iterable[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"reach: {what} must be a table")  # noqa: TRY004
    extra = sorted(set(raw) - set(keys))
    if extra:
        raise ValueError(f"reach: {what} has unknown keys: {', '.join(extra)}")
    return raw


def _number(value: object, what: str, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"reach: {what} must be a number")  # noqa: TRY004
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        raise ValueError(f"reach: {what} must be from {lo} to {hi}")
    return float(value)


def _words(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"reach: {what} must be a list of text")
    return tuple(v.strip() for v in value if v.strip())


def _numbers(
    raw: object, what: str, keys: tuple[str, ...], lo: float, hi: float | None
) -> dict[str, float]:
    table = _table(raw, what, keys)
    missing = [k for k in keys if k not in table]
    if missing:
        raise ValueError(f"reach: {what} needs {', '.join(missing)}")
    return {k: _number(table[k], f"{what}.{k}", lo, hi) for k in keys}


def _base(raw: object, n: int) -> Base:
    what = f"base {n}"
    table = _table(raw, what, ("label", "lat", "lon", "cities", "when"))
    label = table.get("label")
    if not isinstance(label, str) or not label.strip() or len(label) > 20:
        raise ValueError(f"reach: {what} needs a label of at most 20 characters")
    when = table.get("when", "always")
    if when not in WHEN:
        raise ValueError(f"reach: {what} when must be one of {', '.join(WHEN)}")
    return Base(
        label=label.strip(),
        lat=_number(table.get("lat"), f"{what} lat", -90, 90),
        lon=_number(table.get("lon"), f"{what} lon", -180, 180),
        cities=_words(table.get("cities", []), f"{what} cities"),
        when=str(when),
    )


_MMDD = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")


def _breaks(raw: object) -> tuple[tuple[str, str], ...]:
    table = _table(raw, "breaks", ("ranges",))
    ranges = table.get("ranges", [])
    out: list[tuple[str, str]] = []
    if not isinstance(ranges, list):
        raise ValueError("reach: breaks.ranges must be a list of [start, end] pairs")  # noqa: TRY004
    for pair in ranges:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(p, str) and _MMDD.match(p) for p in pair)
        ):
            raise ValueError('reach: each break is a pair like ["06-01", "08-31"]')
        out.append((pair[0], pair[1]))
    return tuple(out)


def parse_config(raw: Mapping[str, Any]) -> ReachConfig:
    """A validated config from the parsed TOML. Raises ValueError naming the problem."""
    top = _table(dict(raw), "the file", ("reach",))
    reach = _table(
        top.get("reach", {}),
        "[reach]",
        (
            "order",
            "sink_below",
            "core_protects",
            "base",
            "breaks",
            "distance",
            "effort",
            "share",
            "payoff",
        ),
    )
    default = ReachConfig()
    order = reach.get("order", "off")
    if order not in ORDERS:
        raise ValueError(f"reach: order must be one of {', '.join(ORDERS)}")
    protects = reach.get("core_protects", True)
    if not isinstance(protects, bool):
        raise ValueError("reach: core_protects must be true or false")  # noqa: TRY004
    bases_raw = reach.get("base", [])
    if not isinstance(bases_raw, list):
        raise ValueError("reach: base must be [[reach.base]] tables")  # noqa: TRY004
    bases = tuple(_base(b, n) for n, b in enumerate(bases_raw, 1))
    dist_raw = _table(reach.get("distance", {}), "distance", ("near_km", "ground_km", "domestic"))
    distance = Distance(
        near_km=_number(dist_raw.get("near_km", default.distance.near_km), "near_km", 0),
        ground_km=_number(dist_raw.get("ground_km", default.distance.ground_km), "ground_km", 0),
        domestic=tuple(
            c.upper() for c in _words(dist_raw.get("domestic", ["US", "CA"]), "domestic")
        ),
    )
    if distance.near_km >= distance.ground_km:
        raise ValueError("reach: near_km must be less than ground_km")
    effort_raw = _table(
        reach.get("effort", {}), "effort", ("hassle", "fare", "housing", "hybrid_factor")
    )
    modes = ("ground", "flight", "abroad")
    effort = Effort(
        hassle=_numbers(
            effort_raw.get("hassle", dict(default.effort.hassle)), "hassle", modes, 0, None
        ),
        fare=_numbers(effort_raw.get("fare", dict(default.effort.fare)), "fare", modes, 0, None),
        housing=_number(effort_raw.get("housing", default.effort.housing), "housing", 0),
        hybrid_factor=_number(effort_raw.get("hybrid_factor", 1.0), "hybrid_factor", 0, 1),
    )
    share_raw = _table(reach.get("share", {}), "share", ("travel", "housing"))
    share = Share(
        travel=_numbers(
            share_raw.get("travel", dict(default.share.travel)), "share.travel", FUNDING, 0, 1
        ),
        housing=_numbers(
            share_raw.get("housing", dict(default.share.housing)), "share.housing", FUNDING, 0, 1
        ),
    )
    pay_raw = _table(
        reach.get("payoff", {}),
        "payoff",
        ("cap_days", "unknown_days", "no_trip", "funded_bonus"),
    )
    payoff = Payoff(
        cap_days=_number(pay_raw.get("cap_days", default.payoff.cap_days), "cap_days", 1),
        unknown_days=_numbers(
            pay_raw.get("unknown_days", dict(default.payoff.unknown_days)),
            "unknown_days",
            ("attend", "compete", "apply"),
            0,
            None,
        ),
        no_trip=tuple(
            w.lower()
            for w in _words(pay_raw.get("no_trip", list(default.payoff.no_trip)), "no_trip")
        ),
        funded_bonus=_number(pay_raw.get("funded_bonus", 0.0), "funded_bonus"),
    )
    return ReachConfig(
        order=str(order),
        sink_below=_number(reach.get("sink_below", 0.0), "sink_below"),
        core_protects=protects,
        bases=bases,
        breaks=_breaks(reach["breaks"]) if "breaks" in reach else default.breaks,
        distance=distance,
        effort=effort,
        share=share,
        payoff=payoff,
    )


def load_config(path: Path) -> ReachConfig:
    """``local/reach.toml``; a missing file is the example's values with no bases. Raises
    ValueError for a broken one (the site shows the failed step "Getting there")."""
    if not path.exists():
        return ReachConfig()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    return parse_config(raw)


# ---- the imported rows -------------------------------------------------------------------


MAX_DAYS = 36_500  # a hundred years: anything longer is a misread


def days_or_none(value: object) -> float | None:
    """A reading's ``days`` when it is a real length: a finite number from 0 up to a hundred
    years. JSON's ``NaN``, ``Infinity`` and ``1e999`` (Python reads all three) are None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) and 0 <= value < MAX_DAYS else None


def load_rows(path: Path) -> list[dict[str, Any]]:
    """The imported rows (``reach.jsonl``, one JSON object a line); none when it is missing.
    A ``days`` that is not a real length (``days_or_none``) is None."""
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or not isinstance(row.get("item_id"), str):
            raise ValueError(f"{path.name} line {n}: not a reach row")  # noqa: TRY004
        row["days"] = days_or_none(row.get("days"))
        rows.append(row)
    return rows


# ---- distance and the cell ---------------------------------------------------------------


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(min(1.0, a)))


def in_break(day: date, ranges: Iterable[tuple[str, str]]) -> bool:
    """Is ``day`` inside one of the MM-DD ranges (a range may wrap the new year)?"""
    md = day.strftime("%m-%d")
    for start, end in ranges:
        if (start <= end and start <= md <= end) or (start > end and (md >= start or md <= end)):
            return True
    return False


_SEASONS = {"summer": "07-15", "winter": "12-26"}
# a duration or a place is a phrase; past this its text is not read (it bounds every match on it)
MAX_TEXT = 200
_OTHER_TERMS = re.compile(r"summer|winter|spring|fall|autumn|semester|quarter|academic year")


def _iso(value: object) -> date | None:
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _season_day(text: str, fallback_year: int | None) -> date | None:
    low = text.lower()
    year_match = re.search(r"\b(20\d\d)\b", low)
    for season, md in _SEASONS.items():
        if season in low:
            year = int(year_match.group(1)) if year_match else fallback_year
            if year is not None:
                return date.fromisoformat(f"{year}-{md}")
    return None


def program_day(item: Mapping[str, Any], row: Mapping[str, Any] | None = None) -> date | None:
    """The day that decides which bases count, judged by the program's own dates: the first day
    its reading's duration names ("2 weeks (May 3-14, 2027)": you travel then), else a season
    there ("summer, full-time"), else the item's ``term`` ("summer 2027"), else its date (the
    deadline, the last resort: a December deadline says nothing about a May program)."""
    deadline = _iso(item.get("deadline"))
    duration = str((row or {}).get("duration") or "")[:MAX_TEXT]
    near = deadline or _iso((row or {}).get("read_on"))
    span = program_span(duration, near)
    if span is not None:
        return span.first
    fallback_year = deadline.year if deadline else None
    # a season in the duration counts only when it is the one season it names ("summer or
    # one quarter" names none for sure)
    seasons = set(_OTHER_TERMS.findall(duration.lower()))
    texts = ([duration] if len(seasons) == 1 else []) + [str(item.get("term") or "")]
    for text in texts:
        day = _season_day(text, fallback_year)
        if day is not None:
            return day
    return deadline


def active_bases(config: ReachConfig, day: date | None) -> tuple[Base, ...]:
    """The bases that count for a program on ``day``: every "always" base, and the "breaks"
    bases when ``day`` falls in a break (all of them when none would count)."""
    found = tuple(
        b
        for b in config.bases
        if b.when == "always" or (day is not None and in_break(day, config.breaks))
    )
    return found or config.bases


def _nearest(site: Mapping[str, Any], bases: tuple[Base, ...]) -> tuple[float, Base] | None:
    lat, lon = site.get("lat"), site.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or not bases:
        return None
    return min(((km_between(lat, lon, b.lat, b.lon), b) for b in bases), key=lambda t: t[0])


def mode_for(
    sites: list[Mapping[str, Any]],
    *,
    sites_all: bool,
    country: str | None,
    config: ReachConfig,
    bases: tuple[Base, ...],
) -> dict[str, Any]:
    """``{mode, place, km, base}`` for an in-person program at ``sites``: the nearest site
    (the farthest when the program moves between them, ``sites_all``)."""
    domestic = config.distance.domestic
    scored = [(_nearest(s, bases), s) for s in sites]
    located = [(n, s) for n, s in scored if n is not None]
    if not located:
        # no base, or no coordinates: the country alone still tells a flight from abroad
        codes = [str(s.get("cc") or "") for s in sites if s.get("cc")] or (
            [country] if country else []
        )
        if not codes:
            return {"mode": NO_PLACE, "place": None, "km": None, "base": None}
        far = [c for c in codes if c not in domestic]
        pick_abroad = far and (sites_all or len(far) == len(codes))
        name = next((str(s.get("name")) for s in sites if s.get("name")), None)
        if pick_abroad:
            return {"mode": "abroad", "place": name, "km": None, "base": None}
        if not bases:
            return {"mode": "flight", "place": name, "km": None, "base": None}
        return {"mode": NO_PLACE, "place": name, "km": None, "base": None}
    pick = max if sites_all else min
    (km, base), site = pick(located, key=lambda t: t[0][0])
    name = str(site.get("name") or "")
    cc = str(site.get("cc") or "")
    in_city = name.casefold() in {c.casefold() for c in base.cities} or (
        name.casefold() == base.label.casefold()
    )
    if in_city:
        mode = base.label
    elif km <= config.distance.near_km:
        mode = f"near {base.label}"
    elif km <= config.distance.ground_km:
        mode = "no flight"
    elif cc in domestic:
        mode = "flight"
    else:
        mode = "abroad"
    return {"mode": mode, "place": name, "km": round(km), "base": base.label}


# bounded numbers that never split a run of digits: an unbounded ``\d+`` pair backtracked
# cubically on a long run of digits (800 took 6 s)
_NUM = r"(?<![\d.])(\d{1,4}(?:\.\d{1,4})?)(?![\d.])"
_HOURS = re.compile(_NUM + r"\s*(?:-|–|to)?\s*(?:" + _NUM + r"\s*)?-?\s*(?:hours?|hrs?|h)\b")
_CLOCK = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*[–-]\s*(\d{1,2})[:.](\d{2})\b")
# "2-4 hours/week", "10 hrs per week", "3-4 hours/month", "8 hours a day": a load, not a length
_RATE = re.compile(r"\s*(?:/|\bper\b|\ba\b|\ban\b|\beach\b|\bevery\b)\s*(?:week|wk|month|mo|day)\b")


def hours_in(text: str) -> float | None:
    """The hours a duration text states when it is under a day ("4 hours", "13:00–17:00").
    Hours a week are a load, not a length, and are left out."""
    low = text[:MAX_TEXT].lower()
    clock = _CLOCK.search(low)
    if clock:
        h1, m1, h2, m2 = (int(g) for g in clock.groups())
        span = (h2 * 60 + m2 - h1 * 60 - m1) / 60
        if 0 < span < 24:
            return span
    for match in _HOURS.finditer(low):
        if _RATE.match(low, match.end()):
            continue
        hours = float(match.group(2) or match.group(1))
        if 0 < hours < 24:
            return hours
    return None


def length_word(days: float | None, text: str | None = None) -> tuple[str, str]:
    """(``4 h`` / ``3 d`` / ``10 wk`` / ``5 mo`` / ``1 yr`` / ``–``, where it came from:
    "hours", "page" or "unstated"). Up to 13 days in days, up to 16 weeks in weeks. Hours in
    the text win only over a ``days`` of a day or less (or none)."""
    hours = hours_in(text or "") if days is None or days <= 1 else None
    if hours is not None:
        return f"{max(1, round(hours))} h", "hours"
    if days is None or days <= 0:
        return NO_PLACE, "unstated"
    if days < 1:
        return f"{max(1, round(days * 24))} h", "page"
    if days < 14:
        return f"{round(days)} d", "page"
    if days <= 112:
        return f"{round(days / 7)} wk", "page"
    if days < 365:
        return f"{round(days / 30.4)} mo", "page"
    return f"{round(days / 365)} yr", "page"


def _no_trip(row: Mapping[str, Any], config: ReachConfig) -> bool:
    sub = str(row.get("subtype") or "").lower()
    return any(w in sub for w in config.payoff.no_trip)


_CAMPUS = re.compile(r"uchicago|university of chicago", re.IGNORECASE)


def is_campus(item: Mapping[str, Any]) -> bool:
    """A UChicago organisation's row, or one off the campus feeds: no place means Chicago."""
    if is_calendar(dict(item)):
        return True
    if _CAMPUS.search(str(item.get("organisation") or "")):
        return True
    return any(
        re.match(r"https?://([^/]+\.)?uchicago\.edu(/|$)", str(u))
        for u in item.get("source_urls") or ()
    )


def _home(config: ReachConfig, bases: tuple[Base, ...]) -> Base | None:
    for b in bases:
        if any(c.casefold() == "chicago" for c in b.cities) or b.label.casefold() == "chicago":
            return b
    return config.bases[0] if config.bases else None


def cell(
    item: Mapping[str, Any], row: Mapping[str, Any] | None, config: ReachConfig
) -> dict[str, Any] | None:
    """The ``reach`` object for one item, or None when there is nothing to say (no row and
    not a campus row)."""
    bases = active_bases(config, program_day(item, row))
    if row is None:
        if not is_campus(item):
            return None
        home = _home(config, bases)
        if home is None:
            return None
        return {
            "mode": home.label,
            "pay": None,
            "word": home.label,
            "place": home.label,
            "base": home.label,
            "campus": True,
        }
    fmt = str(row.get("format") or "unknown")
    sites: list[Mapping[str, Any]] = [s for s in row.get("sites") or [] if isinstance(s, dict)]
    travel = str(row.get("travel") or "unknown")
    housing = str(row.get("housing") or "unknown")
    out: dict[str, Any] = {
        "format": fmt,
        "travel": travel,
        "housing": housing,
        "travel_quote": row.get("travel_quote"),
        "housing_quote": row.get("housing_quote"),
        "travel_said": row.get("travel_said"),
        "housing_said": row.get("housing_said"),
        "travel_note": row.get("travel_note"),
        "housing_note": row.get("housing_note"),
        "sites": [str(s.get("name")) for s in sites if s.get("name")],
        "sites_all": bool(row.get("sites_all")),
        "read": row.get("read") or "read",
        "url": row.get("url"),
        "read_on": row.get("read_on"),
        "duration": row.get("duration"),
    }
    days = days_or_none(row.get("days"))
    word, source = length_word(days, row.get("duration"))
    kind = str(row.get("kind") or "apply")
    out.update(
        days=days,
        length_word=word,
        days_source=source,
        counted_days=config.payoff.unknown_days.get(kind) if source == "unstated" else None,
    )
    if fmt == "remote" or (fmt == "hybrid" and not sites):
        place: dict[str, Any] = {"mode": "remote", "place": None, "km": None, "base": None}
    elif not sites and _no_trip(row, config):
        place = {"mode": "no trip", "place": None, "km": None, "base": None}
    elif not sites and is_campus(item) and _home(config, bases) is not None:
        home = _home(config, bases)
        assert home is not None
        place = {"mode": home.label, "place": home.label, "km": 0, "base": home.label}
        out["campus"] = True
    else:
        place = mode_for(
            sites,
            sites_all=bool(row.get("sites_all")),
            country=row.get("cc"),
            config=config,
            bases=bases,
        )
    out.update(place)
    pay = PAY_WORDS.get(travel, PAY_WORDS["unknown"]) if place["mode"] in TRIP_MODES else None
    out["pay"] = pay
    out["word"] = f"{place['mode']} · {pay}" if pay else place["mode"]
    return out


def _row_index(rows: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(r["item_id"]): r for r in rows}


def annotate(
    items: list[dict[str, Any]],
    rows: list[dict[str, Any]] | None,
    config: ReachConfig | None,
    warnings: list[str],
) -> None:
    """Give every item (JSON form, in place) its ``kind`` and ``date_role``, and, when reach
    rows are given, its ``reach`` (only where there is something to say). Rows that join no
    item go to ``warnings``."""
    index = _row_index(rows or [])
    used: set[str] = set()
    for item in items:
        ids = [item.get("id"), *(item.get("merged_ids") or ()), *(item.get("former_ids") or ())]
        key = next((i for i in ids if isinstance(i, str) and i in index), None)
        row = index[key] if key is not None else None
        if key is not None:
            used.add(key)
        item["kind"] = kind_of(
            item,
            str(row.get("kind")) if row and row.get("kind") else None,
            str(row.get("subtype")) if row and row.get("subtype") else None,
        )
        item["date_role"] = date_role(item, row)
        if rows is None or config is None or item.get("type") == "lab":
            continue
        got = cell(item, row, config)
        if got is not None:
            item["reach"] = got
    orphans = sorted(str(index[k].get("id") or k) for k in set(index) - used)
    if orphans:
        warnings.append(
            f"Getting there: {len(orphans)} reading rows match no program "
            f"({', '.join(orphans[:10])})"
        )
