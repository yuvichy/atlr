import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.models import (
    UNDERGRAD_POLICIES,
    Coverage,
    DatedWork,
    DeadlineKind,
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    SourceFailure,
    Status,
    canonical_url,
    make_id,
    make_opportunity,
    opportunity_id,
)
from atelier.state import (
    extras_from_json,
    extras_to_json,
    load_state,
    profile_from_json,
    profile_to_json,
    save_state,
)

TODAY = date(2026, 12, 16)


def test_opportunity_id_stable() -> None:
    a = make_id("Quantum Lab")
    assert a == make_id("Quantum Lab")
    assert a == make_id("  quantum LAB ")
    assert a != make_id("Quantum Lab 2")


def test_make_id_date_separates_occurrences() -> None:
    first = make_id("Weekly Seminar", date=date(2027, 1, 5))
    second = make_id("Weekly Seminar", date=date(2027, 1, 12))
    assert first != second
    assert first == make_id("weekly  seminar", date=date(2027, 1, 5))
    assert first != make_id("Weekly Seminar")


def test_make_id_key_url_ignores_title_and_canonicalizes() -> None:
    a = make_id("Jurek Doe", key_url="https://cs.uchicago.edu/people/jane/")
    assert a == make_id("Prof. Jurek Doe Lab", key_url="http://CS.uchicago.edu/people/jane#bio")
    assert a != make_id("Jurek Doe", key_url="https://cs.uchicago.edu/people/joran/")
    assert a != make_id("Jurek Doe")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://Example.EDU/a/b/", "https://example.edu/a/b"),
        ("http://example.edu/a/B?x=1#frag", "https://example.edu/a/B?x=1"),
        ("https://example.edu/", "https://example.edu"),
        ("https://example.edu", "https://example.edu"),
        ("  https://example.edu/a//  ", "https://example.edu/a"),
    ],
)
def test_canonical_url(raw: str, expected: str) -> None:
    assert canonical_url(raw) == expected


def test_opportunity_id_contract_per_type() -> None:
    seminar = opportunity_id(
        OppType.EVENT, "Seminar", date=date(2027, 1, 5), key_url="https://x.edu/s"
    )
    assert seminar == make_id("Seminar", date=date(2027, 1, 5))
    # an undated event falls back to its key URL (or title)
    assert opportunity_id(OppType.EVENT, "Seminar", key_url="https://x.edu/s") == make_id(
        "Seminar", key_url="https://x.edu/s"
    )
    # a deadline is an attribute, not identity: it never enters a non-event id
    funding = opportunity_id(
        OppType.FUNDING, "Grant", date=date(2027, 2, 1), key_url="https://x.edu/g"
    )
    assert funding == make_id("Grant", key_url="https://x.edu/g")
    assert opportunity_id(OppType.POSITION, "RA") == make_id("RA")
    # type is not part of the id
    assert opportunity_id(OppType.LAB, "RA") == opportunity_id(OppType.POSITION, "RA")


def test_enums_and_opportunity() -> None:
    assert DeadlineKind("placeholder") is DeadlineKind.PLACEHOLDER
    assert Status.DISMISSED.value == "dismissed"
    o = Opportunity(
        id="x",
        type=OppType.LAB,
        title="t",
        source_urls=("u",),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
        fields=(),
        restrictions=(),
        paid=None,
        score=0.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=TODAY,
        last_checked=TODAY,
        needs_login=False,
        new=True,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=(),
        why_match="",
    )
    assert o.new and o.type == "lab"
    # new fields have defaults so older constructors keep working
    assert o.sources == () and o.stale is False and o.term is None
    assert o.origin == "parser" and o.in_directory is False and o.general is False


def test_make_opportunity_defaults() -> None:
    o = make_opportunity(type=OppType.FUNDING, title="Grant", today=TODAY)
    assert o.id == make_id("Grant")
    assert o.source_urls == () and o.deadline is None
    assert o.deadline_kind is DeadlineKind.NONE and o.evidence_quote is None
    assert o.fields == () and o.restrictions == () and o.paid is None
    assert o.score == 0.0 and not o.maybe and o.status is Status.ACTIVE
    assert o.first_seen == o.last_checked == TODAY
    assert not o.needs_login and not o.new
    assert o.contact_name is None and o.contact_url is None and o.contact_email is None
    assert o.recent_works == () and o.why_match == ""
    assert o.sources == () and not o.stale and o.term is None
    assert o.origin == "parser" and not o.in_directory and not o.general


def test_make_opportunity_dated_without_kind_is_unconfirmed() -> None:
    o = make_opportunity(type=OppType.FUNDING, title="G", today=TODAY, deadline=date(2027, 1, 1))
    assert o.deadline_kind is DeadlineKind.UNCONFIRMED
    real = make_opportunity(
        type=OppType.FUNDING,
        title="G",
        today=TODAY,
        deadline=date(2027, 1, 1),
        deadline_kind=DeadlineKind.REAL,
    )
    assert real.deadline_kind is DeadlineKind.REAL


def test_make_opportunity_ids_follow_contract() -> None:
    lab = make_opportunity(
        type=OppType.LAB, title="Jurek Doe", today=TODAY, source_urls=("https://openalex.org/A1",)
    )
    assert lab.id == make_id("Jurek Doe", key_url="https://openalex.org/A1")
    contacted = make_opportunity(
        type=OppType.LAB,
        title="Doe Lab",
        today=TODAY,
        source_urls=("https://openalex.org/A1",),
        contact_url="https://cs.uchicago.edu/people/jane/",
    )
    assert contacted.id == make_id("x", key_url="https://cs.uchicago.edu/people/jane")
    event = make_opportunity(
        type=OppType.EVENT, title="Talk", today=TODAY, deadline=date(2027, 1, 5)
    )
    assert event.id == make_id("Talk", date=date(2027, 1, 5))
    keyed = make_opportunity(
        type=OppType.POSITION, title="RA", today=TODAY, key_url="https://x.edu/ra"
    )
    assert keyed.id == make_id("RA", key_url="https://x.edu/ra")
    assert (
        make_opportunity(type=OppType.POSITION, title="RA", today=TODAY, id="given").id == "given"
    )


def test_make_opportunity_passes_every_field() -> None:
    o = make_opportunity(
        type=OppType.POSITION,
        title="RA",
        today=TODAY,
        source_urls=("https://x.edu/ra",),
        evidence_quote="q",
        fields=("ml",),
        restrictions=("US only",),
        paid=True,
        sources=("ai-discovery",),
        term="Summer 2027",
        origin="ai",
        needs_login=True,
        contact_name="N",
        contact_email="n@x.edu",
        recent_works=("w",),
        general=True,
    )
    assert o.fields == ("ml",) and o.restrictions == ("US only",) and o.paid is True
    assert o.sources == ("ai-discovery",) and o.term == "Summer 2027" and o.origin == "ai"
    assert o.needs_login and o.contact_name == "N" and o.contact_email == "n@x.edu"
    assert o.recent_works == ("w",) and o.general and o.evidence_quote == "q"


def test_make_opportunity_rejects_unknown_origin() -> None:
    with pytest.raises(ValueError, match="origin"):
        make_opportunity(type=OppType.LAB, title="x", today=TODAY, origin="guess")


def test_source_failure_is_exception() -> None:
    assert issubclass(SourceFailure, Exception)


def test_make_id_scope_separates_title_keyed_ids() -> None:
    a = make_id("Summer Research Program", scope="https://physics.uchicago.edu/list")
    b = make_id("Summer Research Program", scope="https://neuroscience.uchicago.edu/list")
    assert a != b and a != make_id("Summer Research Program")
    # a key URL is the identity on its own; scope does not change it
    assert make_id("x", key_url="https://a.edu/p", scope="s") == make_id(
        "y", key_url="https://a.edu/p"
    )


def test_opportunity_id_scopes_only_page_less_items() -> None:
    d = date(2027, 1, 5)
    assert opportunity_id(OppType.EVENT, "T", date=d, scope="s") == make_id("T", date=d, scope="s")
    assert opportunity_id(
        OppType.EVENT, "T", date=d, key_url="https://a.edu/e", scope="s"
    ) == make_id("T", date=d)
    assert opportunity_id(OppType.FUNDING, "T", scope="s") == make_id("T", scope="s")


def test_directory_origin_and_new_lab_fields_default() -> None:
    o = make_opportunity(type=OppType.LAB, title="Azra Example", today=TODAY, origin="directory")
    assert o.origin == "directory"
    assert o.departments == () and o.profile is None


def test_coverage_row() -> None:
    row = Coverage(
        unit="Physics", url="https://physics.example.edu/", status="ok", people=3, note=""
    )
    assert (row.unit, row.status, row.people) == ("Physics", "ok", 3)


def test_from_snapshot_marks_saved_copies() -> None:
    from atelier.models import from_snapshot

    item = make_opportunity(
        type=OppType.FUNDING,
        title="Prog",
        today=date(2026, 12, 1),
        deadline=date(2027, 1, 5),
        deadline_kind=DeadlineKind.REAL,
    )
    archived = from_snapshot(item, date(2026, 12, 10), TODAY)
    saved = from_snapshot(item, date(2026, 12, 10), TODAY, saved=True)
    assert archived.saved_copy is False and saved.saved_copy is True
    assert saved.source_snapshot == date(2026, 12, 10)
    assert saved.deadline_kind is DeadlineKind.UNCONFIRMED
    assert (saved.first_seen, saved.last_checked) == (TODAY, TODAY)


# ---- people-audit data contract (P3): freshness, grants, stub profiles ---------------------


def _contract_extras() -> Enrichment:
    return Enrichment(
        grants=(
            Grant("NIH", "Rare events", 250_000, date(2028, 6, 30), "https://r.example/1", 2027),
        ),
        last_work_date=date(2026, 11, 3),
        last_work_year=2026,
        works_24mo=7,
        recent_works_dated=(DatedWork("A paper", date(2026, 11, 3), "https://doi.org/1"),),
        large_collab=True,
        works_checked=date(2026, 12, 1),
        grants_checked_on=date(2026, 12, 2),
        citations_checked=date(2026, 12, 3),
    )


def test_contract_extras_round_trip_through_state() -> None:
    extras = _contract_extras()
    raw = extras_to_json(extras)
    assert raw["recent_works_dated"] == [
        {"title": "A paper", "date": "2026-11-03", "url": "https://doi.org/1"}
    ]
    assert raw["works_checked"] == "2026-12-01"
    assert raw["grants"][0]["fiscal_year"] == 2027
    assert raw["last_work_date"] == "2026-11-03"
    assert extras_from_json(json.loads(json.dumps(raw))) == extras


def test_extras_written_before_the_contract_load_with_defaults() -> None:
    old = {"grants": [{"source": "NSF", "title": "W", "amount": None, "end": "2028-01-01",
                       "url": "https://nsf.example/1"}]}  # fmt: skip
    got = extras_from_json(old)
    assert got is not None
    assert got.grants[0].fiscal_year is None
    assert (got.last_work_date, got.last_work_year, got.works_24mo) == (None, None, None)
    assert got.recent_works_dated == ()
    assert got.large_collab is False
    assert (got.works_checked, got.grants_checked_on, got.citations_checked) == (None, None, None)
    dated = extras_from_json({"recent_works_dated": [{"title": "Old", "date": "2026-11-03"}]})
    assert dated is not None and dated.recent_works_dated[0].url is None


@pytest.mark.parametrize(
    "raw",
    [
        {"works_24mo": "7"},
        {"last_work_year": True},
        {"large_collab": "yes"},
        {"recent_works_dated": [{"title": 3, "date": "2026-01-01"}]},
        {"recent_works_dated": [{"title": "x", "date": "soon"}]},
        {
            "grants": [
                {
                    "source": "NIH",
                    "title": "t",
                    "amount": None,
                    "end": "2028-01-01",
                    "url": "https://r.example/1",
                    "fiscal_year": "2027",
                }
            ]
        },
    ],
)
def test_malformed_contract_extras_are_refused(raw: dict[str, object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        extras_from_json(raw)


def _stub_profile(**kw: object) -> LabProfile:
    values: dict[str, object] = {
        "lab_url": None,
        "summary": None,
        "own_words": None,
        "own_words_url": None,
        "tags": (),
        "undergrad_quote": None,
        "undergrad_quote_url": None,
        "undergrad_policy": "not_mentioned",
        "strict_rule_quote": None,
        "strict_rule_url": None,
        "checked": TODAY,
    }
    values.update(kw)
    return LabProfile(**values)  # type: ignore[arg-type]


def test_profile_contract_fields_round_trip() -> None:
    prof = _stub_profile(
        stub=True,
        quote_year=2023,
        undergrad_policy="past",
        departure_claim="Note: they joined Example University in 2025.",
    )
    assert profile_from_json(json.loads(json.dumps(profile_to_json(prof)))) == prof
    assert "has" in UNDERGRAD_POLICIES and "past" in UNDERGRAD_POLICIES


def test_profile_without_contract_keys_loads_with_defaults() -> None:
    raw = profile_to_json(_stub_profile(summary="Builds qubits."))
    for key in ("stub", "quote_year", "departure_claim"):
        del raw[key]
    got = profile_from_json(raw)
    assert got is not None
    assert (got.stub, got.quote_year, got.departure_claim) == (False, None, None)


def test_a_legacy_sentinel_dated_stub_loads_as_a_stub() -> None:
    raw = profile_to_json(_stub_profile(checked=date(2000, 1, 1)))
    del raw["stub"]
    got = profile_from_json(raw)
    assert got is not None and got.stub is True
    real = profile_to_json(_stub_profile(summary="Builds qubits.", checked=date(2000, 1, 1)))
    del real["stub"]
    kept = profile_from_json(real)
    assert kept is not None and kept.stub is False


@pytest.mark.parametrize("raw", [{"stub": "no"}, {"quote_year": "2020"}, {"departure_claim": 1}])
def test_malformed_profile_contract_fields_are_refused(raw: dict[str, object]) -> None:
    base = profile_to_json(_stub_profile())
    base.update(raw)
    with pytest.raises((TypeError, ValueError)):
        profile_from_json(base)


def test_status_note_round_trips_through_the_state(tmp_path: Path) -> None:
    person = replace(
        make_opportunity(type=OppType.LAB, title="Pat Example", today=TODAY),
        faculty_status="moved",
        status_note="profile page gone; lab now at another university",
        profile=_stub_profile(stub=True),
        extras=_contract_extras(),
    )
    path = tmp_path / "state.json"
    save_state(path, [person])
    warnings: list[str] = []
    assert load_state(path, today=TODAY, warnings=warnings) == [person]
    assert warnings == []
    raw = json.loads(path.read_text())
    raw["items"][0]["status_note"] = 5
    path.write_text(json.dumps(raw))
    assert load_state(path, today=TODAY, warnings=warnings) == []


def test_merge_extras_keeps_the_freshest_and_every_grant() -> None:
    from atelier.models import DatedWork, Enrichment, Grant, merge_extras

    nih = Grant("NIH", "Rare events", None, date(2028, 1, 1), "https://r.example/1", 2026)
    nih_later = replace(nih, fiscal_year=2027)
    nsf = Grant("NSF", "Rare events", 9, date(2027, 1, 1), "https://n.example/2")
    openalex = Enrichment(
        h_index=30,
        last_work_date=date(2026, 3, 1),
        last_work_year=2026,
        works_24mo=4,
        recent_works_dated=(DatedWork("B", date(2026, 3, 1)), DatedWork("A", date(2025, 1, 1))),
        grants=(nih,),
    )
    reporter = Enrichment(
        last_work_date=date(2025, 5, 1),
        works_24mo=7,
        recent_works_dated=(
            DatedWork("A", date(2025, 2, 1), "https://doi.org/a"),
            DatedWork("C", date(2025, 5, 1)),
        ),
        grants=(nih_later, nsf),
        grants_checked=True,
        large_collab=True,
        works_checked=date(2026, 12, 1),
    )
    got = merge_extras(openalex, reporter)
    assert got is not None
    assert got.h_index == 30  # other fields: the first copy's
    assert got.last_work_date == date(2026, 3, 1) and got.last_work_year == 2026
    assert got.works_24mo == 7
    assert [(w.title, w.date.isoformat()) for w in got.recent_works_dated] == [
        ("B", "2026-03-01"),
        ("C", "2025-05-01"),
        ("A", "2025-02-01"),
    ]
    assert got.recent_works_dated[2].url == "https://doi.org/a"  # a link is never lost
    assert got.works_checked == date(2026, 12, 1) and got.grants_checked_on is None
    assert got.grants == (nih_later, nsf)  # one per (source, title): the latest fiscal year
    assert got.grants_checked is True and got.large_collab is True
    assert merge_extras(None, reporter) is reporter
    assert merge_extras(openalex, None) is openalex
    assert merge_extras(None, None) is None
    lone = merge_extras(Enrichment(), Enrichment(last_work_year=2024))
    assert lone is not None and lone.last_work_year == 2024 and lone.last_work_date is None
    assert lone.works_24mo is None
