"""Strict dedupe of other copies against catalogue entries (host or organisation plus a fuzzy
name match)."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest

from atelier import dedupe
from atelier.catalogue import SOURCE_NAME
from atelier.dedupe import base_tokens, fold_cycles, fold_into_catalogue, name_tokens, same_program
from atelier.models import DeadlineKind, Opportunity, OppType, make_opportunity

TODAY = date(2026, 12, 19)


def cat(title: str, url: str, org: str = "Org", days: int | None = 20, **kw: object) -> Opportunity:
    item = make_opportunity(
        type=OppType.POSITION,
        title=title,
        today=TODAY,
        id=f"cat-{title}",
        source_urls=(url,),
        sources=(SOURCE_NAME,),
        origin="catalogue",
        deadline=None if days is None else TODAY + timedelta(days=days),
        deadline_kind=DeadlineKind.REAL if days is not None else None,
    )
    return replace(item, organisation=org, category="ai_safety", **kw)  # type: ignore[arg-type]


def other(
    title: str, url: str, days: int | None = 20, source: str = "AISafety.com training", **kw: object
) -> Opportunity:
    item = make_opportunity(
        type=OppType.POSITION,
        title=title,
        today=TODAY,
        id=f"other-{title}-{url}",
        source_urls=(url,),
        sources=(source,),
        deadline=None if days is None else TODAY + timedelta(days=days),
        deadline_kind=DeadlineKind.UNCONFIRMED if days is not None else None,
    )
    return replace(item, **kw)  # type: ignore[arg-type]


QUILL = cat("QUILL Summer 2027", "https://quillprogram.example.org/apply", "QUILL")
SPER = cat("SPER Spring 2027", "https://sper.example.org/projects/sp27/", "SPER (Estuary)")


def test_name_tokens_keep_acronyms_and_drop_stop_words() -> None:
    assert name_tokens("Shoreline Program for Estuary Research (SPER): Spring 2027") == {
        "shoreline",
        "estuary",
        "research",
        "sper",
        "spring",
        "2027",
    }


def test_same_site_and_contained_name_is_the_same_program() -> None:
    feed = other("QUILL: Summer 2027", "https://www.quillprogram.example.org/program/summer-2027")
    assert same_program(QUILL, feed)
    sper = other(
        "Shoreline Program for Estuary Research (SPER): Spring 2027", "https://sper.example.org/"
    )
    assert same_program(SPER, sper)


def test_a_different_cycle_or_program_is_not() -> None:
    assert not same_program(
        QUILL, other("QUILL: Winter 2027", "https://www.quillprogram.example.org/w")
    )
    assert not same_program(
        QUILL, other("QUILL Residency", "https://www.quillprogram.example.org/r")
    )
    far = other("QUILL Summer 2027", "https://quillprogram.example.org/x", days=200)
    assert not same_program(QUILL, far)  # dates months apart: another cycle


def test_shared_hosting_sites_never_count_as_the_same_site() -> None:
    a = cat("Fellows Program", "https://job-boards.greenhouse.io/exemplar/jobs/1", "Exemplar")
    b = other("Fellows Program", "https://job-boards.greenhouse.io/samplehouse/jobs/2")
    assert not same_program(a, b)


def test_the_organisation_named_elsewhere_counts_instead_of_the_site() -> None:
    qtp = cat("QTP NYC", "https://www.acmetrading.example.com/programs/qtp", "Acme Trading")
    listed = other("Acme Trading QTP NYC", "https://careeradvancement.uchicago.edu/x", source="CA")
    assert same_program(qtp, listed)
    unnamed = other("QTP NYC", "https://careeradvancement.uchicago.edu/x", source="CA")
    assert not same_program(qtp, unnamed)


def test_people_are_never_folded() -> None:
    lab = replace(
        other("QUILL Summer 2027", "https://quillprogram.example.org/apply"), type=OppType.LAB
    )
    assert not same_program(QUILL, lab)


def test_fold_merges_and_counts() -> None:
    feed = other(
        "QUILL: Summer 2027", "https://www.quillprogram.example.org/program/summer-2027", days=21
    )
    unrelated = other("Some Other Fellowship", "https://else.example/")
    items, merged = fold_into_catalogue([QUILL, SPER, feed, unrelated], today=TODAY)
    assert merged == 1
    by_id = {i.id: i for i in items}
    assert set(by_id) == {QUILL.id, SPER.id, unrelated.id}
    quill = by_id[QUILL.id]
    assert quill.title == "QUILL Summer 2027"
    assert feed.id in quill.former_ids  # tracking saved under the feed's id follows
    assert set(quill.sources) == {SOURCE_NAME, "AISafety.com training"}
    assert "https://www.quillprogram.example.org/program/summer-2027" in quill.source_urls


def test_an_ambiguous_copy_is_left_alone() -> None:
    a = cat("Slow Reading Course", "https://brightline.example.org/", "Brightline")
    b = cat("Slow Reading Course Intensive", "https://brightline.example.org/", "Brightline")
    feed = other("Slow Reading Course", "https://brightline.example.org/x")
    items, merged = fold_into_catalogue([a, b, feed], today=TODAY)
    assert merged == 0 and len(items) == 3


def test_an_exact_date_breaks_a_tie() -> None:
    a = cat("Slow Reading Course", "https://brightline.example.org/", "Brightline", days=4)
    b = cat(
        "Slow Reading Course Intensive", "https://brightline.example.org/", "Brightline", days=13
    )
    feed = other("Slow Reading Course", "https://brightline.example.org/x", days=13)
    items, merged = fold_into_catalogue([a, b, feed], today=TODAY)
    assert merged == 1 and feed.id in {i.id: i for i in items}[b.id].former_ids


def test_catalogue_entries_never_fold_into_each_other() -> None:
    a = cat("Harbor Forum Duluth 2027", "https://forum.example/")
    b = cat("Harbor Forum Duluth 2027 meetup", "https://forum.example/")
    assert fold_into_catalogue([a, b], today=TODAY) == ([a, b], 0)


def test_an_undated_copy_matches_on_name_and_site() -> None:
    assert same_program(
        QUILL, other("QUILL: Summer 2027", "https://quillprogram.example.org/x", days=None)
    )


def test_without_catalogue_entries_nothing_changes() -> None:
    items = [other("A Fellowship", "https://a.example/")]
    assert fold_into_catalogue(items, today=TODAY) == (items, 0)


def test_substack_blogs_are_shared_hosting() -> None:
    a = cat("Writing Fellowship 2027", "https://foo.substack.com/p/a")
    assert not same_program(a, other("Writing Fellowship 2027", "https://foo.substack.com/p/b"))


# ---- the same program named only by its organisation, or with the same name and year -------


def test_same_name_once_the_organisation_is_left_out() -> None:
    entry = cat("Exemplar Fellows Program", "https://job-boards.greenhouse.io/a/1", "Exemplar")
    feed = other("Exemplar Fellows Program", "https://research.exemplar.example/f/", days=None)
    assert same_program(entry, feed)
    pqrss = cat("PQRSS fellowship", "https://pqrss.example.org/", "PQRSS", days=None)
    assert same_program(
        pqrss, other("PQRSS Fellowship", "https://pqrss-host.example.org/f/", days=None)
    )
    # one remaining word must still be the same word
    assert not same_program(entry, other("Exemplar Residency", "https://a.example/", days=None))


def test_same_name_and_year_on_one_site_ignores_far_dates() -> None:
    # a catalogued event's date is the event; the feed's is the application close
    conf = cat(
        "Tidal Summit: Duluth 2027",
        "https://www.example.org/tidal-summit",
        "Example Org",
        days=133,
    )
    feed = other("Tidal Summit: Duluth 2027", "https://www.example.org/e/l", days=117)
    assert same_program(conf, feed)
    # without a year in the name the dates still decide
    plain = cat("Summer School", "https://s.example/", "S", days=160)
    assert not same_program(plain, other("Summer School", "https://s.example/x", days=100))


# ---- copies of one program inside the feeds ------------------------------------------------


def test_base_tokens_drop_months_years_and_brackets() -> None:
    assert base_tokens("Paper boats: January 2027 (Weekday)") == {"paper", "boats"}
    assert base_tokens("Barley Fellowship: 2028") == {"barley", "fellowship"}
    assert base_tokens("Lakeshore North Winter Fellowship: 2027, Field Track") == {
        "lakeshore",
        "north",
        "winter",
        "fellowship",
        "field",
        "track",
    }


def test_an_undated_program_folds_into_its_next_cycle() -> None:
    url = "https://barley.example.org/fellowship/"
    old = other("Barley Fellowship: 2027", url, days=-118)
    new = other("Barley Fellowship: 2028", url, days=247)
    generic = other("Barley Fellowship", url, days=None)
    out, n = fold_cycles([old, generic, new], today=TODAY)
    assert n == 1
    assert [i.title for i in out] == ["Barley Fellowship: 2027", "Barley Fellowship: 2028"]
    assert generic.id in out[1].former_ids


def test_an_undated_program_with_only_past_cycles_folds_into_the_latest() -> None:
    url = "https://heron.example/f"
    jan = other("Heron Fellowship: January 2027", url, days=-45)
    feb = other("Heron Fellowship: February 2027", url, days=-10)
    generic = other("Heron Fellowship", url, days=None, sources=("AISafety.com events",))
    out, n = fold_cycles([generic, feb, jan], today=TODAY)
    assert n == 1 and [i.title for i in out] == [feb.title, jan.title]
    assert out[0].sources == ("AISafety.com training", "AISafety.com events")


def test_cohorts_sharing_one_deadline_fold_into_the_first() -> None:
    url = "https://courses.example.org/paper-boats"
    a = other("Paper boats: January 2027 (Weekday)", url, days=26)
    b = other("Paper boats: February 2027 (Weekend)", url, days=26)
    c = other("Paper boats: March 2027", url, days=71)  # another deadline: its own item
    out, n = fold_cycles([a, b, c], today=TODAY)
    assert n == 1 and [i.title for i in out] == [a.title, c.title]
    assert b.id in out[0].former_ids


def test_cycles_never_fold_across_sites_tracks_shared_hosts_or_the_catalogue() -> None:
    gov = "https://www.lakeshore.example.org/opportunities"
    tracks = [
        other("Lakeshore North Winter Fellowship: 2027, Archive Track", gov, days=-121),
        other("Lakeshore North Winter Fellowship: 2027, Field Track", gov, days=-121),
    ]
    elsewhere = [
        other("Kestrel Fellowship: Spring 2027", "https://kestrel.example/", days=-20),
        other("Kestrel Fellowship", "https://other.example/", days=None),
    ]
    board = "https://job-boards.greenhouse.io/x/jobs/"
    # two postings on one shared job board (the same URL would be one site)
    jobs = [
        other("Research Intern", f"{board}1", days=None),
        other("Research Intern: 2027", f"{board}2"),
    ]
    catalogued = [
        cat("Neurocomp travel grant", "https://www.neurocomp.example.org/t", days=4),
        cat("Neurocomp travel grant 2027", "https://www.neurocomp.example.org/t", days=4),
    ]
    people = [
        replace(other("Azra Lab", "https://a.example/"), type=OppType.LAB),
        replace(other("Azra Lab: 2027", "https://a.example/"), type=OppType.LAB),
    ]
    items = tracks + elsewhere + jobs + catalogued + people
    assert fold_cycles(items, today=TODAY) == (items, 0)


def test_an_undated_program_takes_the_nearest_of_several_cycles() -> None:
    url = "https://x.example/p"
    out, n = fold_cycles(
        [
            other("Fellowship: 2027", url, days=5),
            other("Fellowship (Summer)", url, days=9),
            other("Fellowship", url, days=None),
        ],
        today=TODAY,
    )
    # both dated items share its base name: the next cycle (5 days) takes it
    assert n == 1 and len(out) == 2


def test_a_fold_target_that_folds_itself_passes_its_copies_on() -> None:
    a = other("Camp: 2027", "https://a.example/", days=9)
    b = replace(other("Camp: Spring 2027", "https://b.example/", days=9), title="Camp (Spring)")
    b = replace(b, source_urls=("https://a.example/s", "https://b.example/"))
    generic = other("Camp", "https://b.example/g", days=None)
    out, n = fold_cycles([a, b, generic], today=TODAY)
    # b folds into a (same site, same deadline); the undated copy on b's site follows it to a
    assert n == 2 and [i.title for i in out] == ["Camp: 2027"]
    assert {b.id, generic.id} <= set(out[0].former_ids)


# ---- leftovers measured on live data, 2026-12-19 ---------------------------------------------


def test_base_tokens_drop_a_season_before_a_year_and_the_word_cohort() -> None:
    assert base_tokens("Kestrel Fellowship: Spring 2027") == {"kestrel", "fellowship"}
    assert base_tokens("Thistle Guest Scholars: Spring 2027 Cohort") == {
        "thistle",
        "guest",
        "scholars",
    }
    assert base_tokens("Lantern Residency: Winter 2027") == {"lantern", "residency"}
    # a season that is part of the name stays
    assert base_tokens("TARN Summer Fellowship: 2027") == {"tarn", "summer", "fellowship"}


def test_a_season_cycle_takes_its_undated_listing() -> None:
    url = "https://www.kestrel.example.org/fellowship"
    dated = other("Kestrel Fellowship: Spring 2027", url, days=-20)
    generic = other("Kestrel Fellowship", url, days=None)
    out, n = fold_cycles([dated, generic], today=TODAY)
    assert n == 1 and [i.title for i in out] == [dated.title]


def test_on_a_shared_host_only_the_same_url_is_one_site() -> None:
    doc = "https://docs.google.com/document/d/abc/edit"
    dated = other("Tarnholm Reasoning Residency: Spring 2027", doc, days=-57)
    generic = other("Tarnholm Reasoning Residency", doc, days=None)
    out, n = fold_cycles([dated, generic], today=TODAY)
    assert n == 1 and [i.title for i in out] == [dated.title]
    # another document on the same shared host is another site
    elsewhere = other("Tarnholm Reasoning Residency", "https://docs.google.com/d/xyz", days=None)
    assert fold_cycles([dated, elsewhere], today=TODAY) == ([dated, elsewhere], 0)


def test_an_undated_listing_on_the_same_url_folds_despite_a_cycle_number_or_acronym() -> None:
    tidecamp = "https://tidecamp.example.org/camp/"
    dated = other("TIDECAMP5 (Tidewater Reasoning Camp)", tidecamp, days=-26)
    generic = other("TIDECAMP (Tidewater Reasoning Camp)", f"{tidecamp}#apply", days=None)
    out, n = fold_cycles([generic, dated], today=TODAY)
    assert n == 1 and [i.title for i in out] == [dated.title]
    cqmx = "https://www.policy.example.org/fellowship"
    long = other(
        "Centre for Quiet Machines (CQMX) Quiet Machines Fellowship: Spring 2027",
        cqmx,
        days=-68,
    )
    short = other("CQMX Quiet Machines Fellowship", f"{cqmx}/", days=None)
    out, n = fold_cycles([long, short], today=TODAY)
    assert n == 1 and [i.title for i in out] == [long.title]
    assert short.id in out[0].former_ids


def test_one_url_shared_by_unrelated_programs_folds_nothing() -> None:
    page = "https://outerlight.example.org/grant-programs/"
    items = [
        other("OLT Broadcast Accelerator: 2027", page, days=37),
        other("Ondine Marsh PhD Fellowship", page, days=None),
    ]
    assert fold_cycles(items, today=TODAY) == (items, 0)


def test_an_undated_program_folds_into_its_next_placed_cycle_on_its_site() -> None:
    santa_fe = other(
        "Lantern Field School (LFSX): Santa Fe 2027", "https://lfsx.example.org/sf/", days=-64
    )
    duluth = other(
        "Lantern Field School (LFSX): Duluth, March 2027", "https://lfsx.example.org/d/", days=-9
    )
    generic = other("Lantern Field School (LFSX)", "https://lfsx.example.org/", days=None)
    out, n = fold_cycles([santa_fe, generic, duluth], today=TODAY)
    # the cycles in two cities stay apart; the program listing joins the latest (none coming)
    assert n == 1 and [i.title for i in out] == [santa_fe.title, duluth.title]
    assert generic.id in out[1].former_ids


def test_a_wider_cycle_needs_a_year_two_base_words_and_the_same_site() -> None:
    site = "https://org.example"
    cases = [
        # a track without a year is not a cycle of the program
        [
            other("Research Fellowship", f"{site}/", days=None),
            other("Research Fellowship Applied Track", f"{site}/a", days=9),
        ],
        # one base word is too little to be a program name
        [
            other("Fellowship", f"{site}/", days=None),
            other("Kestrel Fellowship: 2027", f"{site}/t", days=9),
        ],
        # another site
        [
            other("Kestrel Fellowship", "https://elsewhere.example/", days=None),
            other("Kestrel Fellowship Duluth 2027", f"{site}/t", days=9),
        ],
    ]
    for items in cases:
        assert fold_cycles(items, today=TODAY) == (items, 0)


def test_a_copy_matching_two_entries_goes_to_the_one_with_its_exact_name() -> None:
    site = "https://www.example.org/tidal-summit"
    duluth = cat("Tidal Summit: Duluth 2027", site, "Example Org", days=133)
    santa_fe = cat("Tidal Summit: Santa Fe 2027", site, "Example Org", days=268)
    any_ = cat("Tidal Summit 2027", site, "Example Org", days=268)
    feed = other("Tidal Summit: Duluth 2027", "https://www.example.org/e/l", days=117)
    feed = replace(feed, type=OppType.EVENT)  # an event's date never rules a match out
    assert same_program(duluth, feed) and same_program(any_, feed)
    # each name has a word of its own (Duluth, Santa Fe): two programs on one site
    assert not same_program(santa_fe, feed)
    items, merged = fold_into_catalogue([duluth, any_, feed], today=TODAY)
    assert merged == 1 and [i.title for i in items] == [duluth.title, any_.title]
    assert feed.id in items[0].former_ids


def test_two_programs_on_one_site_whose_names_each_have_their_own_words_stay_apart() -> None:
    site = "https://research.example.edu/node/1"
    grant = cat("Lakeshore Kite Conference Grant", site, "Example Office", days=None)
    copy = other(
        "Lakeshore Undergraduate Research Scholars Program (Late Autumn cycle, research grant)",
        "https://research.example.edu/lakeshore-scholars",
        days=-3,
    )
    assert not same_program(grant, copy)
    xpar = cat("XPAR Spring 2027", "https://xpar.example.org/", "XPAR")
    named = other(
        "Extra Program for Alpine Research (XPAR): Spring 2027", "https://xpar.example.org/a"
    )
    assert same_program(xpar, named)  # a bracketed acronym names the program


def test_a_name_and_a_link_are_taken_apart_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every entry is compared with every program found: 1,600 by 1,500 took minutes of the daily
    refresh, most of it on taking the same names apart again for each pair."""
    taken: list[str] = []
    real = dedupe.unicodedata.normalize

    def count(form: Any, text: str) -> str:
        taken.append(text)
        return real(form, text)

    monkeypatch.setattr(dedupe.unicodedata, "normalize", count)
    dedupe._name_tokens.cache_clear()  # also when this test runs twice
    names = [f"Invented Once Program {n}" for n in range(30)]
    for a in names:
        for b in names:
            assert (dedupe.name_tokens(a) == dedupe.name_tokens(b)) == (a == b)
    assert len(taken) == len(names)
    mine = dedupe.name_tokens(names[0])
    mine.clear()  # a set of the caller's own
    assert dedupe.name_tokens(names[0])
