"""The curated opportunity catalogue (``opportunities.toml``): loading, validation, items."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.catalogue import (
    DEFAULT_OPP_TYPES,
    SOURCE_NAME,
    Catalogue,
    OppTypeDef,
    PageCheckConfig,
    Problem,
    catalogue_items,
    entry_id,
    infer_opp_type,
    load_catalogue,
    refresh_entry,
    typed,
)
from atelier.models import DeadlineKind, OppType, make_id, make_opportunity

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 19)

ENTRY = """
[[opportunity]]
id = "quill-summer-2027"
ref = "1.1"
name = "QUILL Summer 2027"
organisation = "QUILL"
category = "ai_safety"
kind = "position"
url = "https://quillprogram.example.org/apply"
description = "Mentored research"
eligibility = "18+"
first_year = "yes"
status = "open"
track = "stable"
verified = 2026-12-18
deadline = 2027-01-17
deadline_kind = "real"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "opportunities.toml"
    path.write_text(text, encoding="utf-8")
    return path


def load(tmp_path: Path, text: str) -> Catalogue:
    return load_catalogue(write(tmp_path, text))


def problem(tmp_path: Path, text: str) -> str:
    """The one thing wrong with ``text``, as the page says it."""
    (found,) = load(tmp_path, text).problems
    return found.line()


def edited(old: str, new: str) -> str:
    assert old in ENTRY
    return ENTRY.replace(old, new)


# ---- the demo file ------------------------------------------------------------------------


def test_nothing_in_the_demo_catalogue_is_left_out() -> None:
    demo = load_catalogue(ROOT / "demo" / "opportunities.toml")
    assert demo.problems == () and demo.entries


# ---- validation ---------------------------------------------------------------------------


def test_a_minimal_entry_loads(tmp_path: Path) -> None:
    (entry,) = load(tmp_path, ENTRY).entries
    assert entry.id == "quill-summer-2027" and entry.kind is OppType.POSITION
    assert entry.paid is None and entry.fields == () and entry.also_urls == ()
    assert entry.cadence is None and entry.open_status == "open"
    assert load(tmp_path, ENTRY).page_check == PageCheckConfig()


def test_an_empty_file_is_an_empty_catalogue(tmp_path: Path) -> None:
    assert load(tmp_path, "").entries == ()


def test_a_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        load_catalogue(tmp_path / "missing.toml")


def test_invalid_toml_is_a_value_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load(tmp_path, "[[opportunity]\n")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('id = "quill-summer-2027"', 'id = "QUILL 2027"', "id"),
        ('name = "QUILL Summer 2027"', 'name = ""', "name"),
        ('category = "ai_safety"', 'category = "safety"', "category"),
        ('kind = "position"', 'kind = "lab"', "kind"),
        ('first_year = "yes"', 'first_year = "maybe"', "first_year"),
        ('status = "open"', 'status = "active"', "status"),
        ('track = "stable"', 'track = "scrape"', "track"),
        (
            'url = "https://quillprogram.example.org/apply"',
            'url = "http://quillprogram.example.org/apply"',
            "url",
        ),
        (
            'url = "https://quillprogram.example.org/apply"',
            'url = "quillprogram.example.org"',
            "url",
        ),
        ("verified = 2026-12-18", 'verified = "yesterday"', "verified"),
        ("verified = 2026-12-18", "verified = 3", "verified"),
        ('deadline_kind = "real"', 'deadline_kind = "placeholder"', "deadline_kind"),
        ('deadline_kind = "real"', "", "deadline_kind"),
        ("deadline = 2027-01-17", 'deadline = "soon"', "deadline"),
        ("deadline = 2027-01-17", "", "deadline_kind"),
        ('deadline = 2027-01-17\ndeadline_kind = "real"', "", "cadence"),
        ("verified = 2026-12-18", 'verified = "unverified"', "real deadline"),
        ('eligibility = "18+"', 'eligibility = "18+"\npaid = "yes"', "paid"),
        ('eligibility = "18+"', 'eligibility = "18+"\nfields = "AI"', "fields"),
        ('eligibility = "18+"', 'eligibility = "18+"\nfields = [1]', "fields"),
        ('eligibility = "18+"', 'eligibility = "18+"\nalso_urls = ["ftp://x"]', "also_urls"),
        ('eligibility = "18+"', 'eligibility = "18+"\ncadence = 3', "cadence"),
        ('eligibility = "18+"', 'eligibility = "18+"\nallow_http = "yes"', "allow_http"),
    ],
)
def test_a_bad_entry_is_left_out_by_name(tmp_path: Path, old: str, new: str, message: str) -> None:
    good = ENTRY.replace("quill-summer-2027", "invented-club").replace("QUILL Summer", "Invented")
    cat = load(tmp_path, edited(old, new) + good)
    assert [e.id for e in cat.entries] == ["invented-club"]  # only the broken one is missing
    (found,) = cat.problems
    assert message in found.reason
    assert found.id == ("opportunity 1" if message == "id" else "quill-summer-2027")
    assert "opportunity 1" not in found.reason and not found.reason.startswith(":")


def test_a_date_with_a_time_is_no_deadline_day(tmp_path: Path) -> None:
    timed = edited("deadline = 2027-01-17", "deadline = 2027-01-17T17:00:00")
    assert problem(tmp_path, timed) == ("quill-summer-2027: deadline must be a date (YYYY-MM-DD)")
    read = edited("verified = 2026-12-18", "verified = 2026-12-18T09:00:00")
    assert "verified" in problem(tmp_path, read)
    assert "deadline_kind" in problem(
        tmp_path, edited('deadline_kind = "real"', "deadline_kind = [1]")
    )


def test_entries_must_be_tables(tmp_path: Path) -> None:
    said = problem(tmp_path, "opportunity = [1]\n")
    assert said == "opportunity 1: each opportunity must be a table"
    with pytest.raises(ValueError, match="opportunity"):
        load(tmp_path, 'opportunity = "x"\n')


def test_ids_must_be_unique(tmp_path: Path) -> None:
    cat = load(tmp_path, ENTRY + ENTRY)
    assert len(cat.entries) == 1  # the first one stands
    assert "duplicate id" in problem(tmp_path, ENTRY + ENTRY)


# ---- a file that is no TOML -----------------------------------------------------------------


def test_a_file_that_is_no_toml_keeps_the_last_good_catalogue(tmp_path: Path) -> None:
    good = tmp_path / "data" / "good.toml"
    path = write(tmp_path, ENTRY)
    assert load_catalogue(path, last_good=good).problems == ()
    assert good.read_text(encoding="utf-8") == ENTRY
    for broken in (b"[[opportunity]\n", b"\xff\xfe", b'opportunity = "x"\n'):
        path.write_bytes(broken)
        cat = load_catalogue(path, last_good=good)
        assert [e.id for e in cat.entries] == ["quill-summer-2027"]
        (found,) = cat.problems
        assert found.id == "opportunities.toml"
        assert found.reason.endswith("the last good catalogue is used")
        assert found.reason.startswith(("not TOML: ", "opportunity must be"))
    assert good.read_text(encoding="utf-8") == ENTRY  # never written over by a broken file


def test_the_last_good_catalogue_follows_the_file(tmp_path: Path) -> None:
    good = tmp_path / "good.toml"
    path = write(tmp_path, ENTRY)
    load_catalogue(path, last_good=good)
    before = good.stat().st_mtime_ns
    load_catalogue(path, last_good=good)
    assert good.stat().st_mtime_ns == before  # nothing new, nothing written
    write(tmp_path, ENTRY + "# later\n")
    load_catalogue(path, last_good=good)
    assert good.read_text(encoding="utf-8").endswith("# later\n")


def test_without_a_last_good_catalogue_a_broken_file_is_an_error(tmp_path: Path) -> None:
    path = write(tmp_path, "[[opportunity]\n")
    with pytest.raises(ValueError, match="opportunities.toml: not TOML"):
        load_catalogue(path, last_good=tmp_path / "none.toml")


def test_http_needs_allow_http(tmp_path: Path) -> None:
    text = edited('url = "https://quillprogram.example.org/apply"', 'url = "http://plain.example/"')
    (entry,) = load(tmp_path, text + "allow_http = true\n").entries
    assert entry.url == "http://plain.example/"


def test_an_undated_entry_needs_a_cadence(tmp_path: Path) -> None:
    text = edited('deadline = 2027-01-17\ndeadline_kind = "real"', 'cadence = "each spring"')
    (entry,) = load(tmp_path, text).entries
    assert entry.deadline is None and entry.deadline_kind is DeadlineKind.NONE
    assert entry.cadence == "each spring"


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("[page_check]\nenabled = 1\n", "enabled"),
        ("[page_check]\nbudget = -1\n", "budget"),
        ("[page_check]\nbudget = true\n", "budget"),
        ("[page_check]\ninterval_days = 0\n", "interval_days"),
        ('page_check = "on"\n', "page_check"),
    ],
)
def test_bad_page_check_settings(tmp_path: Path, table: str, message: str) -> None:
    cat = load(tmp_path, ENTRY + table if "\n[" in f"\n{table}" else table + ENTRY)
    assert len(cat.entries) == 1 and cat.page_check == PageCheckConfig()
    (found,) = cat.problems
    assert found.id.startswith("page_check") and message in found.line()


def test_a_bad_page_check_setting_leaves_the_others(tmp_path: Path) -> None:
    cat = load(tmp_path, "[page_check]\nenabled = false\nbudget = -1\ninterval_days = 2\n")
    assert cat.page_check == PageCheckConfig(enabled=False, interval_days=2)


def test_page_check_settings(tmp_path: Path) -> None:
    cat = load(tmp_path, "[page_check]\nenabled = false\nbudget = 3\ninterval_days = 2\n")
    assert cat.page_check == PageCheckConfig(enabled=False, budget=3, interval_days=2)


# ---- items --------------------------------------------------------------------------------


def test_entries_become_catalogue_items(tmp_path: Path) -> None:
    text = edited(
        'eligibility = "18+"',
        'eligibility = "18+"\npaid = true\nfields = ["AI safety"]\n'
        'also_urls = ["https://www.quillprogram.example.org/program/summer-2027"]\ncadence = "twice"',
    )
    (item,) = catalogue_items(load(tmp_path, text), TODAY)
    assert item.id == entry_id("quill-summer-2027") == make_id("catalogue quill-summer-2027")
    assert item.type is OppType.POSITION and item.title == "QUILL Summer 2027"
    assert item.source_urls == (
        "https://quillprogram.example.org/apply",
        "https://www.quillprogram.example.org/program/summer-2027",
    )
    assert item.deadline == date(2027, 1, 17) and item.deadline_kind is DeadlineKind.REAL
    assert item.paid is True and item.fields == ("AI safety",)
    assert item.sources == (SOURCE_NAME,) and item.origin == "catalogue"
    assert item.category == "ai_safety" and item.organisation == "QUILL"
    assert item.description == "Mentored research" and item.eligibility == "18+"
    assert item.first_year == "yes" and item.verified == "2026-12-18"
    assert item.open_status == "open" and item.cadence == "twice"
    assert item.first_seen == TODAY and item.page_changed is None


def test_a_changed_page_marks_its_items(tmp_path: Path) -> None:
    changed = {"https://quillprogram.example.org/apply": date(2026, 12, 19)}
    (item,) = catalogue_items(load(tmp_path, ENTRY), TODAY, changed=changed)
    assert item.page_changed == date(2026, 12, 19)


def test_a_change_before_the_last_verification_is_not_flagged(tmp_path: Path) -> None:
    changed = {"https://quillprogram.example.org/apply": date(2026, 12, 18)}  # verified that day
    (item,) = catalogue_items(load(tmp_path, ENTRY), TODAY, changed=changed)
    assert item.page_changed is None


def test_any_change_flags_an_unverified_entry(tmp_path: Path) -> None:
    text = edited('deadline_kind = "real"', 'deadline_kind = "unconfirmed"').replace(
        "verified = 2026-12-18", 'verified = "unverified"'
    )
    changed = {"https://quillprogram.example.org/apply": date(2026, 1, 1)}
    (item,) = catalogue_items(load(tmp_path, text), TODAY, changed=changed)
    assert item.page_changed == date(2026, 1, 1)


def test_refresh_entry_takes_the_fresh_catalogue_data(tmp_path: Path) -> None:
    (old,) = catalogue_items(load(tmp_path, ENTRY), TODAY)
    text = edited('status = "open"', 'status = "closed"').replace("QUILL Summer", "QUILL Summer!")
    (again,) = catalogue_items(load(tmp_path, text), TODAY)
    out = refresh_entry(old, again)
    assert out.open_status == "closed" and out.title == "QUILL Summer! 2027"


def test_refresh_entry_ignores_a_copy_without_catalogue_data(tmp_path: Path) -> None:
    (old,) = catalogue_items(load(tmp_path, ENTRY), TODAY)
    assert refresh_entry(old, replace(old, category=None, title="Other")) == old


# ---- opportunity types --------------------------------------------------------------------


TYPES = """
[opp_types.hackathon]
label = "Hackathon"
keywords = ["hackathon", "hacks"]

[opp_types.grant]
label = "Grant / funding"
keywords = ["grant"]

[opp_types.other]
label = "Other"
keywords = []
"""


def test_entries_carry_an_opp_type_from_the_configured_list(tmp_path: Path) -> None:
    text = TYPES + edited('kind = "position"', 'kind = "position"\nopp_type = "hackathon"')
    cat = load(tmp_path, text)
    assert [t.slug for t in cat.opp_types] == ["hackathon", "grant", "other"]
    assert cat.opp_types[0] == OppTypeDef("hackathon", "Hackathon", ("hackathon", "hacks"))
    (item,) = catalogue_items(cat, TODAY)
    assert item.opp_type == "hackathon"


def test_an_unknown_opp_type_is_refused(tmp_path: Path) -> None:
    text = TYPES + edited('kind = "position"', 'kind = "position"\nopp_type = "party"')
    assert problem(tmp_path, text).startswith("quill-summer-2027: opp_type must be one of")


def test_without_a_type_list_the_defaults_apply(tmp_path: Path) -> None:
    cat = load(tmp_path, ENTRY)
    assert cat.opp_types == DEFAULT_OPP_TYPES
    (item,) = catalogue_items(cat, TODAY)
    assert item.opp_type is None


@pytest.mark.parametrize(
    "text",
    [
        'opp_types = "x"\n',
        "[opp_types.hackathon]\nkeywords = []\n",
        '[opp_types.hackathon]\nlabel = "H"\nkeywords = "x"\n',
        '[opp_types."Bad Slug"]\nlabel = "H"\nkeywords = []\n',
        "[opp_types.hackathon]\nlabel = 3\n",
        '[opp_types]\nhackathon = "x"\n',
    ],
)
def test_bad_type_lists(tmp_path: Path, text: str) -> None:
    assert problem(tmp_path, text).startswith("opp_types")


def test_a_broken_type_costs_no_entry(tmp_path: Path) -> None:
    text = "[opp_types.hackathon]\nlabel = 3\n[opp_types.night_school]\nlabel = 3\n" + edited(
        'kind = "position"', 'kind = "position"\nopp_type = "hackathon"'
    )
    cat = load(tmp_path, text)
    assert [e.opp_type for e in cat.entries] == ["hackathon"]
    assert [t.label for t in cat.opp_types] == ["Hackathon", "Night school"]
    assert [p.id for p in cat.problems] == ["opp_types.hackathon", "opp_types.night_school"]


def test_apply_url_is_optional_and_checked(tmp_path: Path) -> None:
    text = edited('eligibility = "18+"', 'eligibility = "18+"\napply_url = "https://m.org/a"')
    (item,) = catalogue_items(load(tmp_path, text), TODAY)
    assert item.apply_url == "https://m.org/a"
    bad = edited('eligibility = "18+"', 'eligibility = "18+"\napply_url = "javascript:x"')
    assert "apply_url" in problem(tmp_path, bad)


def test_infer_opp_type_from_keywords_then_kind(tmp_path: Path) -> None:
    types = load(tmp_path, TYPES).opp_types
    base = make_opportunity(type=OppType.POSITION, title="Unusual Hacks", today=TODAY)
    assert infer_opp_type(base, types) == "hackathon"
    assert infer_opp_type(replace(base, title="Travel Grant"), types) == "grant"
    funding = replace(base, title="Summer money", type=OppType.FUNDING)
    assert infer_opp_type(funding, types) == "grant"  # funding without a keyword
    assert infer_opp_type(replace(base, title="Something"), types) == "other"
    assert infer_opp_type(replace(base, type=OppType.LAB), types) is None
    assert infer_opp_type(replace(base, opp_type="grant"), types) == "grant"  # kept


def test_typed_fills_only_missing_types(tmp_path: Path) -> None:
    types = load(tmp_path, TYPES).opp_types
    base = make_opportunity(type=OppType.EVENT, title="HackTarn hackathon", today=TODAY)
    (out,) = typed([base], types)
    assert out.opp_type == "hackathon"


# ---- where an apply link was found; duplicate entries -------------------------------------


def test_apply_source_defaults_to_page_and_marks_search_finds(tmp_path: Path) -> None:
    text = edited('eligibility = "18+"', 'eligibility = "18+"\napply_url = "https://m.org/a"')
    (item,) = catalogue_items(load(tmp_path, text), TODAY)
    assert item.apply_source == "page"
    found = text.replace(
        'apply_url = "https://m.org/a"', 'apply_url = "https://m.org/a"\napply_source = "search"'
    )
    (item,) = catalogue_items(load(tmp_path, found), TODAY)
    assert item.apply_source == "search"
    (plain,) = catalogue_items(load(tmp_path, ENTRY), TODAY)
    assert plain.apply_source is None


@pytest.mark.parametrize(
    "extra",
    [
        'apply_source = "search"',  # no apply_url
        'apply_url = "https://m.org/a"\napply_source = "guess"',
    ],
)
def test_bad_apply_source(tmp_path: Path, extra: str) -> None:
    text = edited('eligibility = "18+"', f'eligibility = "18+"\n{extra}')
    assert "apply_source" in problem(tmp_path, text)


def test_refresh_entry_carries_the_apply_source(tmp_path: Path) -> None:
    text = edited(
        'eligibility = "18+"',
        'eligibility = "18+"\napply_url = "https://m.org/a"\napply_source = "search"',
    )
    (fresh,) = catalogue_items(load(tmp_path, text), TODAY)
    (old,) = catalogue_items(load(tmp_path, ENTRY), TODAY)
    assert refresh_entry(old, fresh).apply_source == "search"


@pytest.mark.parametrize(
    "name", ["QUILL Summer 2027", "quill: summer 2027", "QUILL — Summer, 2027"]
)
def test_a_second_entry_with_the_same_name_is_a_duplicate(tmp_path: Path, name: str) -> None:
    second = ENTRY.replace('id = "quill-summer-2027"', 'id = "quill-again"').replace(
        'name = "QUILL Summer 2027"', f'name = "{name}"'
    )
    assert problem(tmp_path, ENTRY + second) == (
        "quill-again: duplicate program: same name as 'quill-summer-2027'"
    )


def test_other_years_or_names_are_not_duplicates(tmp_path: Path) -> None:
    second = ENTRY.replace('id = "quill-summer-2027"', 'id = "quill-2028"').replace(
        'name = "QUILL Summer 2027"', 'name = "QUILL Summer 2028"'
    )
    assert len(load(tmp_path, ENTRY + second).entries) == 2


def test_feeds_are_off_unless_switched_on(tmp_path: Path) -> None:
    assert load(tmp_path, ENTRY).aisafety_feed is False
    assert load(tmp_path, "[feeds]\naisafety = true\n").aisafety_feed is True
    # a wrong value: the feed is read, so that nothing it found before is dropped
    odd = load(tmp_path, "[feeds]\naisafety = 1\n")
    assert odd.aisafety_feed is True and odd.talks_feed is False
    assert odd.problems == (Problem("feeds.aisafety", "must be true or false"),)
    odd = load(tmp_path, 'feeds = "x"\n')
    assert (odd.aisafety_feed, odd.talks_feed, odd.campus_feed) == (True, True, True)
    assert odd.problems == (Problem("feeds", "must be a table"),)


def test_talks_feed_is_off_unless_switched_on(tmp_path: Path) -> None:
    assert load(tmp_path, ENTRY).talks_feed is False
    both = load(tmp_path, "[feeds]\naisafety = true\nuchicago_events = true\n")
    assert both.talks_feed is True and both.aisafety_feed is True
    assert load(tmp_path, "[feeds]\nuchicago_events = true\n").aisafety_feed is False
    assert "uchicago_events" in problem(tmp_path, '[feeds]\nuchicago_events = "yes"\n')
