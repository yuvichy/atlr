"""P16 getting there: the mode word, who pays, the length, and the config (invented rows)."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from atelier.reach import (
    PAY_WORDS,
    Base,
    ReachConfig,
    active_bases,
    annotate,
    cell,
    hours_in,
    in_break,
    is_campus,
    km_between,
    length_word,
    load_config,
    load_rows,
    parse_config,
    program_day,
)

ROOT = Path(__file__).resolve().parent.parent
CHI = Base("Chicago", 41.85, -87.65, ("Chicago", "Evanston"), "always")
SECOND = Base("Second", 39.7392, -104.9903, (), "breaks")
CONFIG = ReachConfig(bases=(CHI, SECOND))


def site(name: str, lat: float, lon: float, cc: str = "US") -> dict[str, Any]:
    return {"name": name, "cc": cc, "lat": lat, "lon": lon}


BERKELEY = site("Berkeley", 37.8716, -122.2728)
LONDON = site("London", 51.5085, -0.1257, "GB")
TORONTO = site("Toronto", 43.7, -79.42, "CA")
EVANSTON = site("Evanston", 42.0411, -87.6901)
JOLIET = site("Joliet", 41.525, -88.0817)
DETROIT = site("Detroit", 42.3314, -83.0458)
BOULDER = site("Boulder", 40.015, -105.2705)
DC = site("Washington", 38.8951, -77.0364)


def item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "i1",
        "type": "position",
        "opp_type": "fellowship",
        "deadline": "2027-02-01",
        "sources": [],
        "source_urls": ["https://demo.example/"],
    }
    base.update(kw)
    return base


def row(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "demo",
        "item_id": "i1",
        "kind": "apply",
        "subtype": "fellowship",
        "format": "in_person",
        "sites": [BERKELEY],
        "sites_all": False,
        "travel": "full",
        "housing": "full",
        "days": 70,
        "duration": "10 weeks",
        "url": "https://demo.example/apply",
        "read": "read",
        "read_on": "2026-12-21",
    }
    base.update(kw)
    return base


def word(r: dict[str, Any], it: dict[str, Any] | None = None, cfg: ReachConfig = CONFIG) -> str:
    got = cell(it or item(), r, cfg)
    assert got is not None
    return str(got["word"])


class TestModeWords:
    def test_remote(self) -> None:
        assert word(row(format="remote")) == "remote"

    def test_hybrid_with_no_city_is_remote(self) -> None:
        assert word(row(format="hybrid", sites=[])) == "remote"

    def test_hybrid_with_a_city_is_in_person(self) -> None:
        assert (
            word(row(format="hybrid", sites=[BOULDER], travel="unknown")) == "flight · not stated"
        )

    def test_format_unknown_with_a_place_is_in_person(self) -> None:
        assert word(row(format="unknown")) == "flight · paid"

    def test_no_trip_subtypes(self) -> None:
        assert word(row(subtype="merit scholarship", sites=[])) == "no trip"

    def test_a_base_city_prints_the_base(self) -> None:
        assert word(row(sites=[EVANSTON])) == "Chicago"
        named = cell(item(), row(sites=[site("chicago", 41.85, -87.65)]), CONFIG)
        assert named is not None and named["mode"] == "Chicago"

    def test_near_a_base(self) -> None:
        assert word(row(sites=[JOLIET], travel="no")) == "near Chicago"

    def test_ground_trip(self) -> None:
        assert word(row(sites=[DETROIT], travel="no")) == "no flight · you pay"

    def test_canada_is_a_flight_and_elsewhere_abroad(self) -> None:
        assert word(row(sites=[TORONTO], travel="partial")) == "flight · part-paid"
        assert word(row(sites=[LONDON])) == "abroad · paid"

    def test_in_person_with_no_place_is_a_dash(self) -> None:
        assert word(row(sites=[])) == "–"

    def test_a_country_alone(self) -> None:
        japan = {"name": None, "cc": "JP", "lat": None, "lon": None}
        assert word(row(sites=[japan], travel="unknown")) == "abroad · not stated"
        us = {"name": None, "cc": "US", "lat": None, "lon": None}
        assert word(row(sites=[us])) == "–"
        assert word(row(sites=[], cc="JP")) == "abroad · paid"


class TestEdges:
    def test_near_and_ground_edges(self) -> None:
        # a site due north of the Chicago base, at the two thresholds ± 0.1 km
        def north(km: float) -> dict[str, Any]:
            return site("Somewhere", CHI.lat + km / 111.195, CHI.lon)

        cfg = ReachConfig(bases=(CHI,))
        assert km_between(CHI.lat, CHI.lon, north(100)["lat"], CHI.lon) == pytest.approx(
            100, abs=0.01
        )
        assert word(row(sites=[north(99.9)]), cfg=cfg) == "near Chicago"
        assert word(row(sites=[north(100.1)]), cfg=cfg) == "no flight · paid"
        assert word(row(sites=[north(499.9)]), cfg=cfg) == "no flight · paid"
        assert word(row(sites=[north(500.1)]), cfg=cfg) == "flight · paid"

    def test_the_nearest_base_wins(self) -> None:
        cfg = ReachConfig(bases=(CHI, Base("Second", SECOND.lat, SECOND.lon)))
        got = cell(item(), row(sites=[BOULDER]), cfg)
        assert got is not None and got["mode"] == "near Second" and got["base"] == "Second"


class TestSitesAndBreaks:
    def test_multi_site_uses_the_nearest(self) -> None:
        got = cell(item(), row(sites=[LONDON, BERKELEY]), CONFIG)
        assert got is not None and got["place"] == "Berkeley" and got["mode"] == "flight"
        assert got["sites"] == ["London", "Berkeley"]

    def test_sites_all_uses_the_farthest(self) -> None:
        got = cell(item(), row(sites=[DETROIT, DC], sites_all=True), ReachConfig(bases=(CHI,)))
        assert got is not None and got["place"] == "Washington" and got["mode"] == "flight"

    def test_breaks_use_the_programs_own_dates(self) -> None:
        # in term (a February date): only Chicago counts, so Boulder is a flight
        fall = cell(item(deadline="2027-02-01"), row(sites=[BOULDER]), CONFIG)
        assert fall is not None and fall["word"] == "flight · paid"
        # a summer program: the second base counts, so Boulder is near it
        summer = cell(item(term="summer 2027"), row(sites=[BOULDER]), CONFIG)
        assert summer is not None and summer["mode"] == "near Second"
        # more than one season named: none decides, so the deadline does
        mixed = cell(
            item(deadline="2027-02-01"),
            row(sites=[BOULDER], duration="summer or one quarter"),
            CONFIG,
        )
        assert mixed is not None and mixed["mode"] == "flight"

    def test_the_programs_own_dates_beat_the_deadline(self) -> None:
        # a May program with a December deadline: winter break does not make the second base count
        may = cell(
            item(deadline="2026-12-23"),
            row(sites=[DETROIT, DC], sites_all=True, duration="2 weeks (May 3-14, 2027)"),
            CONFIG,
        )
        assert may is not None and may["base"] == "Chicago" and may["word"] == "flight · paid"
        # a summer program with a March deadline: the second base counts
        july = cell(
            item(deadline="2027-03-01"),
            row(sites=[BOULDER], duration="7 days (July 12-18)"),
            CONFIG,
        )
        assert july is not None and july["mode"] == "near Second"
        # a season in the duration text counts too
        summer = cell(
            item(deadline="2027-02-01"), row(sites=[BOULDER], duration="summer, full-time"), CONFIG
        )
        assert summer is not None and summer["mode"] == "near Second"
        # more than one season named: none decides, so the deadline does
        mixed = cell(
            item(deadline="2027-02-01"),
            row(sites=[BOULDER], duration="summer or one quarter"),
            CONFIG,
        )
        assert mixed is not None and mixed["mode"] == "flight"

    def test_program_day_reads_the_duration_first(self) -> None:
        jan = item(deadline="2026-12-20", term="summer 2027")
        assert program_day(jan, row(duration="10 weeks (4 Jan - 12 Mar 2027)")) == date(2027, 1, 4)
        # no dates in the duration: the term, then the deadline
        assert program_day(jan, row(duration="10 weeks")) == date(2027, 7, 15)
        assert program_day(item(deadline="2026-12-20"), row(duration=None)) == date(2026, 12, 20)
        # no deadline: the reading's own date places a duration with no year
        got = program_day(item(deadline=None), row(duration="Jul 19-28", read_on="2026-12-21"))
        assert got == date(2027, 7, 19)

    def test_program_day(self) -> None:
        assert program_day(item(term="Summer 2027")) == date(2027, 7, 15)
        assert program_day(item(term="winter", deadline="2027-01-05")) == date(2027, 12, 26)
        assert program_day(item(term="fall 2027", deadline="2027-03-01")) == date(2027, 3, 1)
        assert program_day(item(term="summer", deadline=None)) is None
        assert program_day(item(deadline="2027-99-99")) is None

    def test_in_break_wraps_the_new_year(self) -> None:
        ranges = (("12-19", "01-03"), ("06-01", "08-31"))
        assert in_break(date(2027, 1, 2), ranges) and in_break(date(2026, 12, 20), ranges)
        assert in_break(date(2027, 7, 1), ranges) and not in_break(date(2027, 3, 1), ranges)

    def test_with_only_break_bases_and_no_break_all_count(self) -> None:
        cfg = ReachConfig(bases=(SECOND,))
        assert active_bases(cfg, date(2027, 3, 1)) == (SECOND,)
        assert active_bases(CONFIG, None) == (CHI,)


class TestPayWords:
    @pytest.mark.parametrize(
        ("travel", "pay"),
        [("full", "paid"), ("partial", "part-paid"), ("no", "you pay"), ("unknown", "not stated")],
    )
    def test_each(self, travel: str, pay: str) -> None:
        assert word(row(travel=travel)) == f"flight · {pay}"

    def test_paid_never_for_unknown_and_no_question_marks(self) -> None:
        for travel in ["full", "partial", "no", "unknown", "odd"]:
            for sites in ([BERKELEY], [LONDON], [DETROIT], [EVANSTON], []):
                for fmt in ["in_person", "hybrid", "remote", "unknown"]:
                    w = word(row(travel=travel, sites=sites, format=fmt))
                    assert "?" not in w and len(w) <= 22
                    if travel != "full":
                        assert "· paid" not in w
        assert max(len(f"no flight · {p}") for p in PAY_WORDS.values()) == 22

    def test_no_pay_word_without_a_trip(self) -> None:
        got = cell(item(), row(sites=[EVANSTON], travel="no"), CONFIG)
        assert got is not None and got["pay"] is None


class TestLength:
    @pytest.mark.parametrize(
        ("days", "text", "want"),
        [
            (0.17, None, "4 h"),
            (1, None, "1 d"),
            (3, None, "3 d"),
            (70, None, "10 wk"),
            (150, None, "5 mo"),
            (365, None, "1 yr"),
            (None, None, "–"),
            (0, None, "–"),
            (1, "4 hours", "4 h"),
            (1, "13:00–17:00", "4 h"),
            (1, "a 2-hour event", "2 h"),
            (1, "2-3 hours", "3 h"),
            (11, "11 days", "11 d"),
            (112, "16 weeks", "16 wk"),
            (3, "36 hours", "3 d"),
            (1, "09:00-09:00", "1 d"),
            # hours a week are a load, not a length: the days win
            (31, "about 1 month (October 2027), 6-7 hours/week", "4 wk"),
            (210, "30 weeks, 8 hrs/week", "7 mo"),
            (56, "8 weeks (~9 hours per week)", "8 wk"),
            (28, "4 weeks, 3 hours a week", "4 wk"),
            (None, "6 hours a week", "–"),
            (None, "rolling; ~2–5 hours/month", "–"),
            (None, "8 hours per day", "–"),
            (None, "2 hours per week, then a 3-hour final", "3 h"),
            # a duration over a day wins over hours in its text
            (3, "3 days, 8 hours each", "3 d"),
            (None, "a 2-hour event", "2 h"),
        ],
    )
    def test_words(self, days: float | None, text: str | None, want: str) -> None:
        assert length_word(days, text)[0] == want

    def test_sources(self) -> None:
        assert length_word(1, "4 hours")[1] == "hours"
        assert length_word(3)[1] == "page"
        assert length_word(None)[1] == "unstated"
        assert hours_in("all day") is None

    def test_unstated_length_is_counted_by_kind(self) -> None:
        got = cell(item(), row(days=None, duration=None, kind="attend"), CONFIG)
        assert got is not None and got["length_word"] == "–" and got["counted_days"] == 2
        got = cell(item(), row(days=None, duration=None, kind=None), CONFIG)
        assert got is not None and got["counted_days"] == 28
        got = cell(item(), row(), CONFIG)
        assert got is not None and got["counted_days"] is None


class TestCampus:
    def test_a_campus_row_with_no_place_is_chicago(self) -> None:
        it = item(organisation="UChicago Career Advancement")
        got = cell(it, row(sites=[]), CONFIG)
        assert got is not None and got["word"] == "Chicago" and got["campus"] is True

    def test_a_campus_row_without_a_reading(self) -> None:
        it = item(type="event", category="campus_event")
        got = cell(it, None, CONFIG)
        assert got is not None and got["word"] == "Chicago"
        assert cell(it, None, ReachConfig()) is None
        assert cell(item(), None, CONFIG) is None

    def test_is_campus(self) -> None:
        assert is_campus(item(source_urls=["https://careers.uchicago.edu/x"]))
        assert not is_campus(item(source_urls=["https://uchicago.edu.example.com/"]))
        assert not is_campus(item(organisation=None))

    def test_home_falls_back_to_the_first_base(self) -> None:
        cfg = ReachConfig(bases=(Base("Home", 40.0, -75.0),))
        got = cell(item(category="campus_event", type="event"), None, cfg)
        assert got is not None and got["word"] == "Home"


class TestNoBases:
    def test_without_bases_only_far_words(self) -> None:
        cfg = ReachConfig()
        assert word(row(sites=[BERKELEY]), cfg=cfg) == "flight · paid"
        assert word(row(sites=[LONDON], travel="no"), cfg=cfg) == "abroad · you pay"
        assert word(row(sites=[BERKELEY, LONDON]), cfg=cfg) == "flight · paid"
        assert word(row(sites=[BERKELEY, LONDON], sites_all=True), cfg=cfg) == "abroad · paid"
        assert word(row(sites=[]), cfg=cfg) == "–"


class TestConfig:
    def test_missing_file_is_the_defaults_with_no_bases(self, tmp_path: Path) -> None:
        assert load_config(tmp_path / "reach.toml") == ReachConfig()
        assert ReachConfig().bases == ()

    def test_the_example_file_loads(self) -> None:
        cfg = load_config(ROOT / "reach.example.toml")
        assert cfg.order == "off" and cfg.bases == ()
        # a missing file is the example's values: summer, winter and spring break
        assert cfg == ReachConfig()
        assert ("03-08", "03-16") in cfg.breaks

    def test_a_full_file(self, tmp_path: Path) -> None:
        path = tmp_path / "reach.toml"
        path.write_text(
            """
[reach]
order = "off"
sink_below = 0.0
core_protects = true

[[reach.base]]
label = "Chicago"
lat = 41.85
lon = -87.65
cities = ["Chicago", "Evanston"]
when = "always"

[[reach.base]]
label = "Second"
lat = 39.7392
lon = -104.9903
when = "breaks"

[reach.breaks]
ranges = [["06-01", "08-31"], ["12-19", "01-03"], ["03-08", "03-16"]]

[reach.distance]
near_km = 100
ground_km = 500
domestic = ["us", "CA"]

[reach.effort]
hassle = { ground = 0.5, flight = 0.5, abroad = 1.0 }
fare = { ground = 0.5, flight = 3.0, abroad = 5.0 }
housing = 1.5
hybrid_factor = 1.0

[reach.share]
travel = { full = 0.0, partial = 0.5, no = 1.0, unknown = 1.0 }
housing = { full = 0.0, partial = 0.5, no = 1.0, unknown = 0.5 }

[reach.payoff]
cap_days = 28
unknown_days = { attend = 2, compete = 2, apply = 28 }
no_trip = ["Grant", "scholarship"]
funded_bonus = 0.0
"""
        )
        cfg = load_config(path)
        assert [b.label for b in cfg.bases] == ["Chicago", "Second"]
        assert cfg.bases[1].when == "breaks" and cfg.distance.domestic == ("US", "CA")
        assert len(cfg.breaks) == 3 and cfg.payoff.no_trip == ("grant", "scholarship")

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("[reach]\ncolour = 1", "unknown keys"),
            ("[other]\nx = 1", "unknown keys"),
            ("reach = 3", "must be a table"),
            ('[reach]\norder = "random"', "order"),
            ("[reach]\ncore_protects = 1", "core_protects"),
            ("[reach]\nbase = 1", "base must be"),
            ("[[reach.base]]\nlat = 1\nlon = 1", "label"),
            ('[[reach.base]]\nlabel = "A"\nlat = 91\nlon = 0', "lat"),
            ('[[reach.base]]\nlabel = "A"\nlat = 0\nlon = -181', "lon"),
            ('[[reach.base]]\nlabel = "A"\nlat = "x"\nlon = 0', "number"),
            ('[[reach.base]]\nlabel = "A"\nlat = 0\nlon = 0\nwhen = "sometimes"', "when"),
            ('[[reach.base]]\nlabel = "A"\nlat = 0\nlon = 0\ncities = "x"', "list of text"),
            ("[reach.distance]\nnear_km = 600", "near_km must be less"),
            ("[reach.distance]\nnear_km = true", "number"),
            ("[reach.share]\ntravel = { full = 0, partial = 0.5, no = 1.5, unknown = 1 }", "0"),
            ("[reach.share]\ntravel = { full = 0 }", "needs"),
            ("[reach.effort]\nhybrid_factor = 2", "hybrid_factor"),
            ("[reach.breaks]\nranges = 3", "pairs"),
            ('[reach.breaks]\nranges = [["13-01", "01-02"]]', "pair like"),
            ("[reach.payoff]\ncap_days = 0", "cap_days"),
            ("[reach", "reach.toml"),
        ],
    )
    def test_validation_rejects(self, tmp_path: Path, text: str, message: str) -> None:
        path = tmp_path / "reach.toml"
        path.write_text(text)
        with pytest.raises(ValueError, match=message):
            load_config(path)

    def test_parse_config_defaults(self) -> None:
        assert parse_config({}) == ReachConfig()


class TestRowsAndAnnotate:
    def test_load_rows(self, tmp_path: Path) -> None:
        path = tmp_path / "reach.jsonl"
        assert load_rows(path) == []
        path.write_text(json.dumps(row()) + "\n\n")
        assert load_rows(path)[0]["item_id"] == "i1"
        path.write_text("[1]\n")
        with pytest.raises(ValueError, match="not a reach row"):
            load_rows(path)

    def test_annotate_joins_kinds_dates_and_reach(self) -> None:
        items = [
            item(id="i1"),
            item(id="i2", former_ids=["old"], opp_type="hackathon", type="event"),
            item(id="p", type="lab"),
            item(id="i3", merged_ids=["m"]),
        ]
        rows = [
            row(),
            row(id="b", item_id="old", kind="compete", subtype=None),
            row(id="c", item_id="m"),
            row(id="orphan-one", item_id="zz"),
            row(id="orphan-two", item_id="yy"),
        ]
        warnings: list[str] = []
        annotate(items, rows, CONFIG, warnings)
        assert items[0]["kind"] == {"verb": "apply", "noun": "fellowship"}
        assert items[0]["date_role"] == "closes" and items[0]["reach"]["word"] == "flight · paid"
        assert items[1]["kind"] == {"verb": "compete", "noun": "hackathon"}
        assert "reach" in items[1] and "reach" in items[3]
        assert items[2]["kind"] is None and "reach" not in items[2]
        assert warnings == [
            "Getting there: 2 reading rows match no program (orphan-one, orphan-two)"
        ]

    def test_annotate_without_rows_writes_no_reach(self) -> None:
        items = [item(category="campus_event", type="event", opp_type=None)]
        warnings: list[str] = []
        annotate(items, None, None, warnings)
        assert "reach" not in items[0] and items[0]["kind"]["verb"] == "attend"
        assert warnings == []

    def test_annotate_leaves_out_rows_with_nothing_to_say(self) -> None:
        items = [item(id="lonely")]
        annotate(items, [], CONFIG, [])
        assert "reach" not in items[0]


def test_public_files_name_only_invented_bases() -> None:
    # a real base would say where the user lives (the private local/reach.toml stays private):
    # the committed example has no active base, and the design log gives no coordinates
    example = ROOT / "reach.example.toml"
    assert load_config(example).bases == ()
    text = example.read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:lat|lon)\s*=", text, re.MULTILINE)
    pair = re.compile(r"-?\d{1,3}\.\d{2,}\s*,\s*-?\d{1,3}\.\d{2,}")
    assert not pair.search((ROOT / "docs" / "DESIGN.md").read_text(encoding="utf-8"))
