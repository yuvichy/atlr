"""``atlr reach import``: readings become reach.jsonl rows (invented readings only)."""

import json
from pathlib import Path

import pytest

from atelier.catalogue import entry_id
from atelier.reach_import import Gazetteer, Place, import_file, import_row, locate, quotes_in

CITIES = [
    Place("Chicago", "US", "IL", 41.85, -87.65, 2_664_452),
    Place("Cambridge", "US", "MA", 42.3751, -71.1056, 110_402),
    Place("Cambridge", "GB", "ENG", 52.2, 0.1167, 145_674),
    Place("Rochester", "US", "NY", 43.1548, -77.6156, 209_802),
    Place("Rochester", "US", "MN", 44.0216, -92.4699, 112_225),
    Place("Athens", "GR", "ESYE31", 37.9838, 23.7278, 664_046),
    Place("Athens", "US", "GA", 33.9609, -83.3779, 127_315),
    Place("Washington", "US", "DC", 38.8951, -77.0364, 689_545),
    Place("Washington", "US", "UT", 37.1305, -113.5083, 24_299),
    Place("Seattle", "US", "WA", 47.6062, -122.3321, 737_015),
    Place("Lexington", "US", "KY", 37.9887, -84.4777, 320_347),
    Place("Lexington", "US", "MA", 42.4473, -71.2245, 31_394),
    Place("Montréal", "CA", "10", 45.5088, -73.5878, 1_600_000),
    Place("San Francisco", "US", "CA", 37.7749, -122.4194, 864_816),
    Place("London", "GB", "ENG", 51.5085, -0.1257, 8_961_989),
    Place("Berkeley", "US", "CA", 37.8716, -122.2728, 120_972),
    Place("Hong Kong", "HK", "00", 22.2783, 114.1747, 7_012_738),
]
GAZ = Gazetteer(
    CITIES,
    alternates={"London|GB|ENG": ["Londres"]},
    countries={
        "United States": "US",
        "USA": "US",
        "UK": "GB",
        "United Kingdom": "GB",
        "Greece": "GR",
        "Canada": "CA",
        "Japan": "JP",
        "KY": "KY",
    },
    regions={
        "Massachusetts": ("US", "MA"),
        "MA": ("US", "MA"),
        "New York": ("US", "NY"),
        "Minnesota": ("US", "MN"),
        "Georgia": ("US", "GA"),
        "DC": ("US", "DC"),
        "Washington": ("US", "WA"),
        "KY": ("US", "KY"),
    },
    aliases={"bay area": ("San Francisco", "US", "CA")},
)


def names(city: str | None, region: str | None = None, country: str | None = None) -> list[str]:
    sites, _ = locate(city, region, country, GAZ)
    return [f"{s['name']}/{s['cc']}" for s in sites]


@pytest.mark.parametrize(
    ("city", "region", "country", "want"),
    [
        ("Cambridge", "Massachusetts", "USA", "Cambridge/US"),
        ("Cambridge", None, "UK", "Cambridge/GB"),
        ("Rochester", "New York", "United States", "Rochester/US"),
        ("Athens", "Georgia", "USA", "Athens/US"),
        ("Athens", None, "Greece", "Athens/GR"),
        ("Washington, DC", None, "USA", "Washington/US"),
        ("Seattle", "Washington", "USA", "Seattle/US"),
        ("Montreal", None, "Canada", "Montréal/CA"),
        ("Londres", None, None, "London/GB"),
        ("Bay Area", None, None, "San Francisco/US"),
        ("Greater Chicago area", None, None, "Chicago/US"),
    ],
)
def test_namesakes_resolve_by_region_and_country(
    city: str, region: str | None, country: str | None, want: str
) -> None:
    assert names(city, region, country) == [want]


def test_rochester_mn_and_ny_differ() -> None:
    mn, _ = locate("Rochester", "Minnesota", "USA", GAZ)
    ny, _ = locate("Rochester", "New York", "USA", GAZ)
    assert (mn[0]["lat"], ny[0]["lat"]) == (44.0216, 43.1548)


def test_a_region_code_wins_over_a_country_code() -> None:
    assert names("Lexington, KY", None, "United States") == ["Lexington/US"]
    sites, _ = locate("Lexington, KY", None, None, GAZ)
    assert sites[0]["lat"] == 37.9887


def test_a_comma_list_of_cities() -> None:
    assert names("Chicago, Seattle", None, "USA") == ["Chicago/US", "Seattle/US"]


def test_sites_and_whether_the_program_moves() -> None:
    sites, moves = locate("Rochester, NY and Washington, DC", None, "United States", GAZ)
    assert [s["name"] for s in sites] == ["Rochester", "Washington"]
    assert moves is True
    sites, moves = locate("Berkeley; London (small office elsewhere)", None, "USA; UK", GAZ)
    assert [s["name"] for s in sites] == ["Berkeley", "London"]
    assert moves is False
    assert locate("Seattle, then San Francisco", None, None, GAZ)[1] is True
    # one site found of two: nothing to move between
    assert locate("Chicago and Nowhere", None, None, GAZ)[1] is False


def test_only_a_country_keeps_the_country() -> None:
    sites, _ = locate(None, None, "Japan", GAZ)
    assert sites == [{"name": None, "cc": "JP", "lat": None, "lon": None}]
    sites, _ = locate("somewhere unnamed", None, "Japan", GAZ)
    assert sites == [{"name": None, "cc": "JP", "lat": None, "lon": None}]
    assert locate(None, None, None, GAZ) == ([], False)
    assert locate("  ", None, "USA / UK", GAZ) == ([], False)


def test_an_unknown_place_in_the_named_country_is_not_guessed_elsewhere() -> None:
    assert names("Cambridge", None, "Japan") == ["None/JP"]


def test_empty_parts_are_skipped() -> None:
    assert names("Chicago / ", None, None) == ["Chicago/US"]


def test_duplicate_sites_are_named_once() -> None:
    assert names("Chicago / Chicago", None, None) == ["Chicago/US"]


def test_quotes_are_split_from_evidence() -> None:
    ev = "Page: 'Travel covered for all fellows'; also \"free housing on site\". Other text."
    assert quotes_in(ev) == ["Travel covered for all fellows", "free housing on site"]


def reading(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "demo-fellowship",
        "kind": "apply",
        "subtype": "fellowship",
        "format": "in_person",
        "city": "Berkeley",
        "region": "California",
        "country": "USA",
        "duration": "10 weeks",
        "duration_days": 70,
        "travel_funded": "full",
        "housing_funded": "full",
        "evidence": "'Travel is covered for every fellow'; 'Free housing near the office'.",
        "url": "https://demo.example/apply",
    }
    base.update(kw)
    return base


def test_import_row_keeps_the_reading_and_quotes() -> None:
    row = import_row(reading(), GAZ, "2026-12-21")
    assert row["item_id"] == entry_id("demo-fellowship")
    assert row["travel"] == "full" and row["travel_quote"] == "Travel is covered for every fellow"
    assert row["housing"] == "full" and row["housing_quote"] == "Free housing near the office"
    assert row["sites"][0]["name"] == "Berkeley"
    assert row["read"] == "read" and row["read_source"] is None
    assert row["days"] == 70 and row["format"] == "in_person"
    assert row["read_on"] == "2026-12-21"


def test_a_claim_with_no_quote_is_downgraded() -> None:
    row = import_row(reading(evidence="'An intensive, fully-funded program'."), GAZ, "d")
    assert (row["travel"], row["travel_note"]) == ("unknown", "unquoted")
    assert (row["housing"], row["housing_note"]) == ("unknown", "unquoted")
    # a "no" stands without a quote
    row = import_row(reading(travel_funded="no", evidence=""), GAZ, "d")
    assert (row["travel"], row["travel_note"]) == ("no", None)


def test_blocked_evidence_is_marked_inferred() -> None:
    row = import_row(reading(evidence="HTTP 403 on the page; search only."), GAZ, "d")
    assert (row["read"], row["read_source"]) == ("blocked", "inferred")


def test_odd_values_are_cleaned() -> None:
    row = import_row(
        reading(format="sometimes", duration_days=True, travel_funded="maybe", country="UK"),
        GAZ,
        "d",
    )
    assert row["format"] == "unknown" and row["days"] is None and row["travel"] == "unknown"
    assert row["cc"] == "GB"
    assert import_row(reading(format="hybrid"), GAZ, "d")["format"] == "hybrid"


def test_import_file_writes_jsonl_and_counts(tmp_path: Path) -> None:
    src = tmp_path / "readings.json"
    src.write_text(
        json.dumps([reading(), reading(id="b", city="Nowhere"), reading(id="c", city=None)])
    )
    out = tmp_path / "private" / "reach.jsonl"
    counts = import_file(src, GAZ, out, "2026-12-21")
    assert counts == {"rows": 3, "located": 1, "unlocated": 1}
    lines = out.read_text().splitlines()
    assert [json.loads(line)["id"] for line in lines] == ["demo-fellowship", "b", "c"]


def test_import_file_refuses_a_non_list(tmp_path: Path) -> None:
    src = tmp_path / "bad.json"
    src.write_text(json.dumps({"id": "x"}))
    with pytest.raises(ValueError, match="list of readings"):
        import_file(src, GAZ, tmp_path / "out.jsonl", "d")


def test_gazetteer_from_json(tmp_path: Path) -> None:
    path = tmp_path / "g.json"
    path.write_text(
        json.dumps(
            {
                "cities": [
                    ["Chicago", "US", "IL", 41.85, -87.65, 2664452, ["Chi-town"]],
                    ["Evanston", "US", "IL", 42.04, -87.69, 75527, []],
                    ["Oak Park", "US", "IL", 41.88, -87.78, 52000],
                ],
                "countries": {"usa": "us"},
                "regions": {"illinois": ["us", "il"]},
                "aliases": {"the loop": ["Chicago", "US", "IL"]},
            }
        )
    )
    gaz = Gazetteer.from_json(path)
    assert gaz.country("USA") == "US" and gaz.region("Illinois") == ("US", "IL")
    chi = gaz.city("Chi-town")
    assert chi is not None and chi.name == "Chicago"
    loop = gaz.city("The Loop")
    assert loop is not None and loop.name == "Chicago"
    assert gaz.city("Oak Park") is not None


def test_a_places_own_name_beats_another_places_alternate() -> None:
    gaz = Gazetteer(
        [
            Place("Smallton", "US", "OR", 44.0, -123.0, 50_000),
            Place("Bigton", "US", "CA", 34.0, -118.0, 900_000),
        ],
        alternates={"Bigton|US|CA": ["Smallton", "Big Town"]},
    )
    small = gaz.city("Smallton")
    big = gaz.city("Big Town")
    assert small is not None and small.name == "Smallton"
    assert big is not None and big.name == "Bigton"


def test_a_claim_the_reading_states_in_its_own_words_stands() -> None:
    row = import_row(
        reading(evidence="'Stipend of $1,000'; a return flight is included; housing not covered."),
        GAZ,
        "d",
    )
    assert (row["travel"], row["travel_quote"]) == ("full", None)
    assert row["travel_said"] == "a return flight is included" and row["travel_note"] is None
    assert row["housing_said"] == "housing not covered."


@pytest.mark.parametrize(
    "evidence",
    [
        "'Students commit to the full ASTRIP program'.",
        "'Scores appear on the Leaderboard'.",
        "'Your status is shown on your dashboard'.",
        "'Closing party in the Ballroom'.",
        "'Fellows are paid by the MoonHouse Institute'.",
        "'A prize of one thousand dollars'.",
        "'All research is done in-house'.",
        "'Approved by the board of directors'.",
        "'Meet the board members'.",
        "'A classroom with a view'.",
    ],
)
def test_funding_words_match_whole_words_only(evidence: str) -> None:
    row = import_row(reading(evidence=evidence), GAZ, "d")
    assert (row["travel"], row["travel_quote"], row["travel_note"]) == ("unknown", None, "unquoted")
    assert (row["housing"], row["housing_quote"], row["housing_note"]) == (
        "unknown",
        None,
        "unquoted",
    )


@pytest.mark.parametrize(
    ("evidence", "field"),
    [
        ("'Round-trip airfare is reimbursed'.", "travel_quote"),
        ("'Travelling costs are covered'.", "travel_quote"),
        ("'Visas are arranged for you'.", "travel_quote"),
        ("'Transportation provided'.", "travel_quote"),
        ("'Flights booked by the team'.", "travel_quote"),
        ("'Fellows are housed on campus'.", "housing_quote"),
        ("'Room and board included'.", "housing_quote"),
        ("'Hotel rooms for every team'.", "housing_quote"),
        ("'Accommodation is arranged'.", "housing_quote"),
        ("'Dormitory rooms on site'.", "housing_quote"),
        ("'Full board at the venue'.", "housing_quote"),
        ("'Tuition and board are paid'.", "housing_quote"),
        ("'Lodging is free'.", "housing_quote"),
        ("'Rooms in a residence hall'.", "housing_quote"),
    ],
)
def test_funding_words_still_match(evidence: str, field: str) -> None:
    assert import_row(reading(evidence=evidence), GAZ, "d")[field] is not None


def test_long_texts_take_linear_time() -> None:
    # a run of digits or spaces once backtracked cubically (800 digits took 6 s)
    from time import perf_counter

    from atelier.reach import hours_in

    start = perf_counter()
    assert hours_in("1" * 20_000 + "x") is None
    assert hours_in(" " * 20_000 + "4 hours") is None  # past the length read
    sites, _ = locate("Berkeley" + " " * 20_000 + "x", None, "USA", GAZ)
    assert [s["name"] for s in sites] == ["Berkeley"]  # the "x" is past the length read
    locate("(" * 20_000, None, " " * 20_000 + "x", GAZ)
    assert perf_counter() - start < 0.5
    # digits are never split between the two numbers: 12345 hours is no length
    assert hours_in("12345 hours") is None and hours_in("about 2-4 hours") == 4
    assert hours_in("1.5 h") == 1.5
