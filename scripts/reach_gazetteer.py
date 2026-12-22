"""Build the offline gazetteer that ``atlr reach import`` geocodes with.

Run it once, with the GeoNames data from the ``geonamescache`` package (MIT licence; its data is
GeoNames', CC BY 4.0, https://www.geonames.org/). It is a dev-only tool, so the package is
pulled in for this run and is not a dependency of atlr:

    uv run --with geonamescache python scripts/reach_gazetteer.py local/gazetteer.json

The output holds cities of 15,000 people or more, country names and codes, US states and a few
aliases. It is public geography, but it is written under ``local/`` with the other inputs.
"""

import json
import sys
from pathlib import Path

import geonamescache  # type: ignore[import-not-found]

COUNTRY_ALIASES = {
    "usa": "US",
    "us": "US",
    "u.s.": "US",
    "united states": "US",
    "united states of america": "US",
    "uk": "GB",
    "u.k.": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "great britain": "GB",
    "south korea": "KR",
    "korea": "KR",
    "czech republic": "CZ",
    "czechia": "CZ",
    "russia": "RU",
    "vietnam": "VN",
    "taiwan": "TW",
    "hong kong": "HK",
    "uae": "AE",
    "the netherlands": "NL",
    "holland": "NL",
    "turkey": "TR",
    "türkiye": "TR",
}
# places spelled differently in the readings than in GeoNames: [city, country, region]
ALIASES = {
    "bay area": ["San Francisco", "US", "CA"],
    "san francisco bay area": ["San Francisco", "US", "CA"],
    "sf": ["San Francisco", "US", "CA"],
    "silicon valley": ["San Jose", "US", "CA"],
    "nyc": ["New York City", "US", "NY"],
    "new york": ["New York City", "US", "NY"],
    "manhattan": ["New York City", "US", "NY"],
    "brooklyn": ["New York City", "US", "NY"],
    "washington dc": ["Washington", "US", "DC"],
    "washington, dc": ["Washington", "US", "DC"],
    "dc": ["Washington", "US", "DC"],
    "district of columbia": ["Washington", "US", "DC"],
    # research towns under 15,000 people: the nearest city GeoNames lists (same distance class)
    "stanford": ["Palo Alto", "US", "CA"],
    "urbana-champaign": ["Champaign", "US", "IL"],
    "urbana": ["Champaign", "US", "IL"],
    "los alamos": ["Santa Fe", "US", "NM"],
    "woods hole": ["Falmouth", "US", "MA"],
    "cold spring harbor": ["Huntington Station", "US", "NY"],
    "stony brook": ["Huntington Station", "US", "NY"],
    "emeryville": ["Oakland", "US", "CA"],
    "cocoa beach": ["Palm Bay", "US", "FL"],
    "kennedy space center": ["Palm Bay", "US", "FL"],
    "bar harbor": ["Bangor", "US", "ME"],
    "north adams": ["Pittsfield", "US", "MA"],
    "nantucket": ["Barnstable", "US", "MA"],
    "telluride": ["Montrose", "US", "CO"],
    "friday harbor": ["Bellingham", "US", "WA"],
}
MAX_ALTERNATES = 8


def build() -> dict[str, object]:
    gc = geonamescache.GeonamesCache()
    cities = []
    for c in gc.get_cities().values():
        alts = [
            a
            for a in c.get("alternatenames", [])
            if a.isascii() and a != c["name"] and 2 < len(a) <= 40
        ][:MAX_ALTERNATES]
        cities.append(
            [
                c["name"],
                c["countrycode"],
                c["admin1code"],
                round(c["latitude"], 4),
                round(c["longitude"], 4),
                c["population"],
                alts,
            ]
        )
    countries = {c["name"].lower(): code for code, c in gc.get_countries().items()}
    countries.update({code.lower(): code for code in gc.get_countries()})
    countries.update(COUNTRY_ALIASES)
    regions = {}
    for code, s in gc.get_us_states().items():
        regions[s["name"].lower()] = ["US", code]
        regions[code.lower()] = ["US", code]
    regions["district of columbia"] = ["US", "DC"]
    regions["dc"] = ["US", "DC"]
    return {
        "source": "GeoNames via geonamescache (CC BY 4.0)",
        "cities": sorted(cities),
        "countries": countries,
        "regions": regions,
        "aliases": ALIASES,
    }


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: reach_gazetteer.py OUT.json", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(), ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
