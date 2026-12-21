"""Duplicates the per-run dedupe missed (audit of site/data.json, 2026-12-21): URL variants,
carried-over copies, one program's copies with conflicting deadlines."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from atelier import normalize_repeats, pipeline
from atelier.catalogue import SOURCE_NAME
from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.normalize import PROGRAM_PAGES, match_url, merge_duplicates, with_claims
from atelier.normalize_repeats import fold_repeats
from atelier.program_dedupe import fold_programs

TODAY = date(2026, 12, 21)


def mk(title: str, url: str, days: int | None = None, **kw: object) -> Opportunity:
    item = make_opportunity(
        type=kw.pop("type", OppType.POSITION),  # type: ignore[arg-type]
        title=title,
        today=TODAY,
        id=str(kw.pop("id", f"{title}@{url}")),
        source_urls=(url,),
        sources=(str(kw.pop("source", "feed")),),
        deadline=None if days is None else TODAY + timedelta(days=days),
        deadline_kind=kw.pop(  # type: ignore[arg-type]
            "kind", DeadlineKind.UNCONFIRMED if days is not None else DeadlineKind.NONE
        ),
    )
    return replace(item, **kw)  # type: ignore[arg-type]


# ---- match_url ------------------------------------------------------------------------------


def test_match_url_ignores_scheme_www_slash_fragment_and_tracking() -> None:
    assert match_url("https://www.BramHack.example.org/") == match_url(
        "http://bramhack.example.org"
    )
    assert (
        match_url("https://www.haldenawards.example.org?mc_cid=0000ex0001")
        == "haldenawards.example.org"
    )
    assert match_url("https://x.org/a/?utm_source=x&id=3&ref=feed#apply") == "x.org/a?id=3"
    # the path keeps its case and a meaningful query stays
    assert match_url("https://x.org/Jobs?ashby_jid=9") == "x.org/Jobs?ashby_jid=9"
    assert match_url("https://nsf.gov/show?AWD_ID=1") != match_url("https://nsf.gov/show?AWD_ID=2")


def test_www_and_tracking_variants_of_one_page_merge() -> None:
    mlh = mk(
        "BramHack",
        "https://bramhack.example.org",
        95,
        type=OppType.EVENT,
        organisation="Major League Hacking",
    )
    cat = mk(
        "BramHack 2027",
        "https://www.bramhack.example.org/",
        95,
        type=OppType.EVENT,
        organisation="Harlow (student organisers)",
        source=SOURCE_NAME,
    )
    assert len(merge_duplicates([mlh, cat], today=TODAY)) == 1
    halden = mk(
        "Halden Scholarships (HSPA)",
        "https://www.haldenawards.example.org/",
        37,
        source=SOURCE_NAME,
    )
    feed = mk(
        "Halden Scholarships and Fellowships", "https://www.haldenawards.example.org?mc_cid=00", 37
    )
    assert len(merge_duplicates([halden, feed], today=TODAY)) == 1


def test_a_url_variant_needs_a_compatible_organisation_or_a_shared_name() -> None:
    a = mk("Spring Gala", "https://www.host.org/", organisation="Alpha Society")
    b = mk("Quantum Lecture", "https://host.org", organisation="Beta Institute", source="y")
    assert len(merge_duplicates([a, b], today=TODAY)) == 2
    # the exact same URL stays proof enough, as before
    c = mk("Quantum Lecture", "https://www.host.org/", organisation="Beta Institute", source="x")
    assert len(merge_duplicates([a, c], today=TODAY)) == 1


def test_a_variant_shared_by_one_source_for_two_items_is_a_listing() -> None:
    a = mk("REU", "https://www.u.edu/list", source="Physics")
    b = mk("MRSEC", "https://u.edu/list/", source="Physics")
    assert len(merge_duplicates([a, b], today=TODAY)) == 2
    c = mk("Tarwyk", "https://u.edu/list", source="other")
    assert len(merge_duplicates([a, c], listing_urls={"https://www.u.edu/list"}, today=TODAY)) == 2


# ---- the deadline shown when copies disagree -------------------------------------------------


def _claim(days: int, source: str, kind: DeadlineKind = DeadlineKind.REAL) -> DeadlineClaim:
    return DeadlineClaim(TODAY + timedelta(days=days), kind, f"q {source}", f"u {source}", source)


def test_a_catalogue_or_page_read_date_is_shown_over_a_feed_or_ai_date() -> None:
    item = mk("Commons", "https://x.edu/q", 41)
    claims = (
        _claim(39, "Career Advancement"),
        _claim(41, SOURCE_NAME),
        _claim(100, "ai-discovery"),
    )
    out = with_claims(item, claims, TODAY)
    assert out.deadline == TODAY + timedelta(days=41)
    assert out.deadline_kind is DeadlineKind.UNCONFIRMED  # the sources still disagree
    assert {c.deadline for c in out.deadline_claims} == {
        TODAY + timedelta(days=d) for d in (39, 41, 100)
    }
    page = with_claims(item, (_claim(9, "feed"), _claim(12, PROGRAM_PAGES)), TODAY)
    assert page.deadline == TODAY + timedelta(days=12)


def test_a_feed_date_is_shown_over_an_ai_date_and_the_earliest_wins_within_a_tier() -> None:
    item = mk("X", "https://x.edu/x", 5)
    out = with_claims(
        item, (_claim(5, "ai-discovery"), _claim(20, "feed"), _claim(30, "other")), TODAY
    )
    assert out.deadline == TODAY + timedelta(days=20)


def test_a_passed_trusted_date_gives_way_to_an_upcoming_one() -> None:
    item = mk("X", "https://x.edu/x", 5)
    out = with_claims(item, (_claim(-3, SOURCE_NAME), _claim(20, "feed")), TODAY)
    assert out.deadline == TODAY + timedelta(days=20)
    gone = with_claims(item, (_claim(-3, "feed"), _claim(-9, SOURCE_NAME)), TODAY)
    assert gone.deadline == TODAY - timedelta(days=9)  # all passed: the earliest


# ---- program dedupe: copies the earlier rules missed ------------------------------------------


def test_one_title_on_one_site_folds_with_deadlines_weeks_apart() -> None:
    feed = mk("Example Commons", "https://www.commons.example.com/", 17, type=OppType.FUNDING)
    board = mk(
        "Example Commons",
        "https://www.commons.example.com/apply",
        33,
        type=OppType.FUNDING,
        kind=DeadlineKind.REAL,
        organisation="Example Infrastructure",
    )
    (item,), _ = fold_programs([feed, board], today=TODAY)
    assert {c.deadline for c in item.deadline_claims} == {feed.deadline, board.deadline}


def test_one_title_on_one_site_more_than_six_months_apart_is_another_edition() -> None:
    a = mk("Example Commons", "https://examplecommons.example.com/", 17)
    b = mk("Example Commons", "https://examplecommons.example.com/apply", 17 + 200)
    assert len(fold_programs([a, b], today=TODAY)[0]) == 2


def test_two_cohorts_sharing_a_core_name_stay_apart_weeks_apart() -> None:
    summer = mk(
        "QUILL Summer 2027", "https://www.quillprogram.example.org/apply", 20, source=SOURCE_NAME
    )
    winter = mk(
        "QUILL: Winter 2027", "https://www.quillprogram.example.org/program/winter-2027", -100
    )
    assert len(fold_programs([summer, winter], today=TODAY)[0]) == 2


def test_a_title_match_never_folds_different_institutions_or_nsf_awards() -> None:
    title = "REU Site: Example Applied Mathematics"
    north = mk(
        title,
        "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000003",
        organisation="Example State North",
    )
    south = mk(
        title,
        "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000008",
        organisation="Example Poly South",
    )
    assert len(fold_programs([north, south], today=TODAY)[0]) == 2
    anon = [replace(i, organisation=None) for i in (north, south)]
    assert len(fold_programs(anon, today=TODAY)[0]) == 2  # different awards


STEM = "https://careeradvancement.uchicago.edu/internships/stem-specialized-internship-programs/"


def test_stale_ai_wordings_on_a_listing_fold_into_the_program_with_their_exact_date() -> None:
    cat = mk(
        "Specialized internship on kites in Norway (Summer 2027)",
        STEM,
        39,
        kind=DeadlineKind.REAL,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    ai1 = mk(
        "Kites - Norway Fellows (10-week kite internship)",
        STEM,
        39,
        source="ai-discovery",
        origin="ai",
    )
    ai2 = mk(
        "Career Advancement STEM Internship: Kites (Norway; two boats)",
        STEM,
        39,
        source="ai-discovery",
        origin="ai",
    )
    other = mk(
        "Specialized internship on soup at Puget Sound (Summer 2027)",
        STEM,
        39,
        kind=DeadlineKind.REAL,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    out, _ = fold_programs([cat, ai1, ai2, other], today=TODAY)
    assert sorted(i.title for i in out) == sorted([cat.title, other.title])


def test_ai_wordings_on_a_listing_with_another_date_or_other_words_stay_apart() -> None:
    bio = mk("Summer Research Fellowship in Biology", STEM, 39, source="ai-discovery", origin="ai")
    chem = mk(
        "Summer Research Fellowship in Chemistry", STEM, 39, source="ai-discovery", origin="ai"
    )
    assert len(fold_programs([bio, chem], today=TODAY)[0]) == 2
    a = mk("Kites - Norway Fellows", STEM, 39, source="ai-discovery", origin="ai")
    b = mk(
        "Specialized internship on kites in Norway",
        STEM,
        60,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    assert len(fold_programs([a, b], today=TODAY)[0]) == 2
    c = mk("Kites - Norway Fellows", STEM, 39, source="parser")  # no AI wording
    d = mk("Specialized internship on kites in Norway", STEM, 39, source="other")
    assert len(fold_programs([c, d], today=TODAY)[0]) == 2


def test_one_long_name_on_two_sites_of_one_university_folds_when_one_is_undated() -> None:
    cat = mk(
        "Data Science Institute Summer Studio 2027",
        "https://datascience.uchicago.edu/education/summer-studio/",
        21,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    ai = mk(
        "Data Science Institute Summer Studio",
        "https://computerscience.uchicago.edu/academics/undergraduate/summer-research/",
        source="ai-discovery",
        origin="ai",
    )
    assert len(fold_programs([cat, ai], today=TODAY)[0]) == 1
    # a short shared name across one university's departments is not enough
    a = mk("Undergraduate Summer Research", "https://physics.uchicago.edu/s", 21)
    b = mk("Undergraduate Summer Research", "https://chemistry.uchicago.edu/s")
    assert len(fold_programs([a, b], today=TODAY)[0]) == 2


# ---- fold_repeats: the whole list after carry-over --------------------------------------------

COMMONS = "https://ccrf.uchicago.edu/undergraduate-research/commons-summer-inquiry-grants"


def test_carried_ai_copies_fold_into_the_current_program() -> None:
    cat = mk(
        "Commons Summer Inquiry Grants Program (Summer 2027)",
        COMMONS,
        41,
        kind=DeadlineKind.REAL,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    old: dict[str, object] = {"source": "ai-discovery", "origin": "ai", "stale": True}
    priority = mk("Commons Summer Inquiry Grants", COMMONS, 41, **old)
    final = mk("Commons Summer Inquiry Grants (final deadline)", COMMONS, 100, **old)
    (item,) = fold_repeats([cat, priority, final], today=TODAY)
    assert item.id == cat.id and item.deadline == cat.deadline
    assert {priority.id, final.id} <= {*item.former_ids, *item.merged_ids}
    assert final.deadline in {c.deadline for c in item.deadline_claims}


def test_fold_repeats_leaves_labs_and_dismissed_items_alone() -> None:
    lab = mk("Lab A", "https://x.edu/a", type=OppType.LAB)
    lab2 = mk("Lab A", "https://x.edu/a", type=OppType.LAB, id="other-lab")
    live = mk("Example Commons", "https://examplecommons.example.com/")
    gone = mk(
        "Example Commons", "https://examplecommons.example.com/apply", status=Status.DISMISSED
    )
    out = fold_repeats([lab, lab2, live, gone], today=TODAY)
    assert out == [lab, lab2, live, gone]


def test_fold_repeats_returns_the_list_unchanged_when_nothing_repeats() -> None:
    items = [mk("A program", "https://a.org/"), mk("Other thing", "https://b.org/")]
    assert fold_repeats(items, today=TODAY) == items


def test_one_hackathon_on_two_listers_folds_when_its_dates_are_days_apart() -> None:
    mlh = mk(
        "TiDe'27",
        "https://tide.harborguild.example.org",
        19,
        type=OppType.EVENT,
        organisation="Major League Hacking",
        opp_type="hackathon",
        source="MLH hackathons",
    )
    devpost = mk(
        "TiDe'27",
        "https://tide-27.devpost.com",
        20,
        type=OppType.EVENT,
        organisation="Harlow Institute",
        opp_type="hackathon",
        source="Devpost hackathons",
    )
    (item,) = fold_repeats([mlh, devpost], today=TODAY)
    assert set(item.sources) == {"MLH hackathons", "Devpost hackathons"}
    far = replace(devpost, deadline=TODAY + timedelta(days=60))
    assert len(fold_repeats([mlh, far], today=TODAY)) == 2
    other = replace(devpost, organisation="Someone Else", title="TiDe 2027")
    assert len(fold_repeats([mlh, other], today=TODAY)) == 2
    talk = replace(devpost, opp_type=None)
    assert len(fold_repeats([mlh, talk], today=TODAY)) == 2


def test_one_hackathon_at_two_real_organisers_stays_apart() -> None:
    a = mk(
        "HackNight",
        "https://a.devpost.com",
        19,
        type=OppType.EVENT,
        organisation="Alpha",
        opp_type="hackathon",
    )
    b = mk(
        "HackNight",
        "https://b.devpost.com",
        19,
        type=OppType.EVENT,
        organisation="Beta",
        opp_type="hackathon",
    )
    assert len(fold_repeats([a, b], today=TODAY)) == 2


def test_a_catalogue_copy_on_a_sister_domain_folds() -> None:
    cat = mk(
        "Collaborative AI Summer School",
        "https://www.example.org/summer-school/session-2026",
        type=OppType.EVENT,
        organisation="Collaborative AI Foundation",
        source=SOURCE_NAME,
        origin="catalogue",
    )
    feed = mk(
        "Collaborative AI Summer School",
        "https://www.example.com/summer-school/session-2026",
    )
    (item,) = fold_repeats([cat, feed], today=TODAY)
    assert item.id == cat.id


def test_copies_whose_ids_were_trimmed_from_the_capped_lists_are_not_lost_or_repeated() -> None:
    page = "https://x.org/program"
    copies = [mk(f"Program copy {n}", page, source=f"s{n}", id=f"c{n:02d}") for n in range(20)]
    other = mk("Other thing", "https://y.org/")
    lab = mk("Lab A", "https://x.edu/a", type=OppType.LAB)
    out = fold_repeats([lab, *copies, other], today=TODAY)
    assert [i.id for i in out] == [lab.id, "c00", other.id]


def test_a_stale_former_or_merged_id_naming_a_live_item_never_drops_it() -> None:
    # an earlier merge, later split, left each live item's id on the other one
    fermi = mk("Alpha Lab Summer Program", "https://x.edu/alpha", id="alpha")
    argonne = mk("Beta Lab Summer Program", "https://x.edu/beta", id="beta")
    fermi = replace(fermi, former_ids=("old",))
    argonne = replace(argonne, former_ids=("old", "alpha"), merged_ids=("alpha",))
    dup = mk("Gamma Fellowship", "https://z.org/g", id="g1")
    copy = mk("Gamma Fellowship", "https://z.org/g", id="g2", source="other")
    items = [fermi, argonne, dup, copy]
    out = fold_repeats(items, today=TODAY)
    assert [i.id for i in out] == ["alpha", "beta", "g1"]
    # and the stale ids are gone, so neither shows the other's rating or evidence
    assert out[0] == fermi and out[1] == replace(argonne, former_ids=("old",), merged_ids=())


def test_a_folded_item_no_input_owns_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    a = mk("Gamma Fellowship", "https://z.org/g", id="g1")
    b = mk("Gamma Fellowship", "https://z.org/g", id="g2", source="other")
    fresh = mk("Unrelated", "https://u.org/", id="fresh")
    monkeypatch.setattr(normalize_repeats, "fold_hackathons", lambda _items, **_kw: [fresh])
    assert fold_repeats([a, b], today=TODAY) == [fresh]


def test_postings_on_one_ats_host_are_separate_unless_one_page() -> None:
    ats = "https://acme.rippling-ats.com/job"
    org = {"organisation": "Acme Society"}
    a = mk("Field Investigator", f"{ats}/900025/field-investigator", **org)
    b = mk("Field Investigator UK", f"{ats}/900026/field-investigator-uk", source="x", **org)
    assert len(fold_programs([a, b], today=TODAY)[0]) == 2
    wd = "https://acme.wd5.myworkdayjobs.com/Acme/job"
    c = mk("Research Intern, Security", f"{wd}/1", **org)
    d = mk("Research Intern, Security Team", f"{wd}/2", source="x", **org)
    assert len(fold_programs([c, d], today=TODAY)[0]) == 2
    e = mk("Field Investigator UK", f"{ats}/900026/field-investigator-uk", source="y", id="e")
    assert len(fold_programs([b, e], today=TODAY)[0]) == 1


def test_the_pipeline_keeps_the_list_when_tidying_crashes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_: object, **__: object) -> list[Opportunity]:
        raise RuntimeError("bad")

    monkeypatch.setattr(pipeline, "tidy", boom)
    items = [mk("A program", "https://a.org/")]
    failed: list[str] = []
    warnings: list[str] = []
    assert pipeline._tidy(items, TODAY, (), failed, warnings) == items
    assert failed == ["Tidy"] and "RuntimeError" in warnings[0]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            "https://acme.rippling-ats.com/job/123",
            "https://acme.rippling-ats.com/job/123/apply?src=li",
        ),
        (
            "https://jobs.lever.co/acme/abc-1",
            "https://jobs.lever.co/acme/abc-1/apply?lever-source=x",
        ),
        ("https://jobs.ashbyhq.com/acme/u-9/application", "https://jobs.ashbyhq.com/acme/u-9"),
        (
            "https://boards.greenhouse.io/acme/jobs/77?gh_src=a1",
            "https://www.boards.greenhouse.io/acme/jobs/77/",
        ),
        (
            "https://job-boards.greenhouse.io/acme/jobs/77",
            "https://job-boards.greenhouse.io/acme/jobs/77?gh_jid=77",
        ),
        (
            "https://boards.greenhouse.io/acme/jobs/77",
            "https://job-boards.greenhouse.io/acme/jobs/77",
        ),
        (
            "https://acme.wd5.myworkdayjobs.com/Acme/job/Town/Intern_R1",
            "https://acme.wd5.myworkdayjobs.com/Acme/job/Town/Intern_R1?shared_id=abc",
        ),
    ],
)
def test_url_variants_of_one_ats_posting_fold(first: str, second: str) -> None:
    org = {"organisation": "Acme Society"}
    a = mk("Field Investigator", first, **org)
    b = mk("Field Investigator", second, source="x", id="b", **org)
    assert len(fold_programs([a, b], today=TODAY)[0]) == 1


def test_ats_postings_differing_in_id_or_a_meaningful_query_stay_apart() -> None:
    org = {"organisation": "Acme Society"}
    gh = "https://boards.greenhouse.io/embed/job_app?for=acme&token="
    a = mk("Research Intern", f"{gh}1", **org)
    b = mk("Research Intern", f"{gh}2", source="x", id="b", **org)
    assert len(fold_programs([a, b], today=TODAY)[0]) == 2
    c = mk("Research Intern", "https://jobs.lever.co/acme/1/apply", **org)
    d = mk("Research Intern", "https://jobs.lever.co/acme/2/apply", source="x", id="d", **org)
    assert len(fold_programs([c, d], today=TODAY)[0]) == 2
    # gh_jid names the posting on a board's front page; another id is another posting
    e = mk("Research Intern", "https://boards.greenhouse.io/acme?gh_jid=1", **org)
    f = mk(
        "Research Intern", "https://boards.greenhouse.io/acme?gh_jid=2", source="x", id="f", **org
    )
    assert len(fold_programs([e, f], today=TODAY)[0]) == 2
    g = mk("Research Intern", "https://job-boards.greenhouse.io/acme/jobs/1?gh_jid=2", **org)
    h = mk(
        "Research Intern", "https://job-boards.greenhouse.io/acme/jobs/1", source="x", id="h", **org
    )
    assert len(fold_programs([g, h], today=TODAY)[0]) == 2


def test_ids_of_other_live_items_leave_the_alias_lists() -> None:
    a = mk("Alpha Fellowship", "https://a.org/f", id="a", merged_ids=("b", "old"))
    b = mk("Beta Internship", "https://b.org/i", id="b", former_ids=("a", "older"))
    out = fold_repeats([a, b], today=TODAY)
    assert [(i.id, i.merged_ids, i.former_ids) for i in out] == [
        ("a", ("old",), ()),
        ("b", (), ("older",)),
    ]
    # nothing stale: the very same objects come back
    c = mk("Gamma Grant", "https://c.org/g", id="c", merged_ids=("gone",))
    assert fold_repeats([c], today=TODAY)[0] is c


def test_a_passed_copy_never_closes_an_open_or_undated_program() -> None:
    url = "https://example.org/fellowship"
    rolling = mk("Example Fellowship", url, id="open", organisation="Example")
    past = mk(
        "Example Fellowship: February 2027", url, -5, id="old", source="x", organisation="Example"
    )
    stale = mk(
        "Example Fellowship",
        url,
        id="stale",
        source="y",
        organisation="Example",
        status=Status.PAST,
    )
    out = fold_repeats([rolling, past, stale], today=TODAY)
    assert out[0] == rolling and out[0].deadline is None
    # passed copies still fold among themselves
    assert [i.id for i in out] == ["open", "old"]
    assert "stale" in {*out[1].former_ids, *out[1].merged_ids}


def test_a_placeholder_date_past_or_not_keeps_an_item_in_the_live_fold() -> None:
    url = "https://example.org/fellowship"
    a = mk(
        "Example Fellowship", url, -5, id="a", kind=DeadlineKind.PLACEHOLDER, organisation="Example"
    )
    b = mk("Example Fellowship", url, id="b", source="x", organisation="Example")
    assert len(fold_repeats([a, b], today=TODAY)) == 1
