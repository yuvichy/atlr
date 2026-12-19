"""Fold the same program listed by several sources (catalogue, CCRF, feeds) into one row."""

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from atelier.catalogue import SOURCE_NAME
from atelier.models import DeadlineKind, Opportunity, OppType, make_opportunity
from atelier.program_dedupe import core_tokens, fold_programs, save_report

TODAY = date(2026, 12, 19)


def opp(
    title: str,
    url: str,
    days: int | None = 40,
    kind: DeadlineKind = DeadlineKind.UNCONFIRMED,
    source: str = "feed",
    **kw: object,
) -> Opportunity:
    item = make_opportunity(
        type=kw.pop("type", OppType.POSITION),  # type: ignore[arg-type]
        title=title,
        today=TODAY,
        id=f"id-{title}-{url}",
        source_urls=(url,),
        sources=(source,),
        deadline=None if days is None else TODAY + timedelta(days=days),
        deadline_kind=kind if days is not None else None,
    )
    return replace(item, **kw)  # type: ignore[arg-type]


def fold(*items: Opportunity) -> tuple[list[Opportunity], list]:  # type: ignore[type-arg]
    out, merges = fold_programs(list(items), today=TODAY)
    return out, merges


HARBOR = "https://ccrf.example.edu/undergraduate-research/harbor-summer"


def test_core_tokens_drop_brackets_years_and_noise_and_stem() -> None:
    assert core_tokens("BQBD Summer Fellowships ($5,000 stipend)") == {
        "bqbd",
        "summer",
        "fellowship",
    }
    assert core_tokens("Harbor Summer Kite Makers Program (Summer 2027)") == {
        "harbor",
        "summer",
        "kite",
        "maker",
    }


def test_acronym_expansion_collapses_to_the_acronym() -> None:
    assert core_tokens("Old Estuary Island (OEI) Undergraduate Fellowship 2027") == {
        "oei",
        "undergraduate",
        "fellowship",
    }


def test_same_program_on_one_site_and_across_sites_folds_into_the_catalogue_entry() -> None:
    cat = opp(
        "Harbor Summer Kite Makers Program (Summer 2027)",
        "https://ccrf.example.edu/office/harbor",
        days=41,
        kind=DeadlineKind.REAL,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    feed = opp("Harbor Summer Kite Makers", HARBOR, days=43)
    final = opp("Harbor Summer Kite Makers (final deadline)", HARBOR, days=102)
    out, merges = fold(feed, final, cat)
    assert len(out) == 1
    (item,) = out
    assert item.id == cat.id
    assert set(item.merged_ids) == {feed.id, final.id}
    assert not set(item.former_ids) & {feed.id, final.id}
    assert HARBOR in item.source_urls
    (m,) = merges
    assert m.survivor == cat.id and set(m.ids) == {cat.id, feed.id, final.id}
    assert len(m.titles) == 3


def test_primary_is_the_real_date_when_nothing_is_catalogued() -> None:
    a = opp("BQBD Summer Fellowships", "https://ccrf.uchicago.edu/s", days=41)
    b = opp(
        "BQBD Summer Fellowship (all of July)",
        "https://careeradvancement.uchicago.edu/bqbd",
        days=41,
        kind=DeadlineKind.REAL,
        eligibility="Open to first-years",
    )
    out, _ = fold(a, b)
    assert [i.id for i in out] == [b.id]
    assert out[0].deadline == b.deadline and out[0].eligibility == "Open to first-years"


def test_eligibility_and_links_of_the_copy_fill_the_primary() -> None:
    cat = opp(
        "R.J. Vance Summer Fellowship", "https://a.edu/x", 40, DeadlineKind.REAL, source=SOURCE_NAME
    )
    feed = opp(
        "R.J. Vance Summer Fellowship (Physical Sciences, $5,000)",
        "https://b.edu/y",
        40,
        eligibility="Physical sciences majors",
        description="Ten weeks.",
    )
    (item,), _ = fold(cat, feed)
    assert item.eligibility == "Physical sciences majors"
    assert item.description == "Ten weeks."
    assert set(item.source_urls) == {"https://a.edu/x", "https://b.edu/y"}


def test_different_labs_hosting_one_scheme_stay_apart() -> None:
    a = opp(
        "Tidal Upper Lagoon Internship (TULI) at Argonne National Laboratory",
        "https://anl.gov/tuli",
    )
    b = opp(
        "Fermilab Tidal Upper Lagoon Internship (TULI) Summer 2027",
        "https://fnal.gov/tuli",
    )
    out, merges = fold(a, b)
    assert len(out) == 2 and merges == []


def test_subset_name_on_the_same_host_folds() -> None:
    a = opp(
        "TULI - Tidal Upper Lagoon Internship (Fermilab)",
        "https://internships.fnal.gov/a",
        None,
        DeadlineKind.NONE,
    )
    b = opp(
        "Fermilab Tidal Upper Lagoon Internship (TULI) - Summer 2027",
        "https://internships.fnal.gov/b",
        18,
    )
    out, _ = fold(a, b)
    assert len(out) == 1


def test_different_years_are_different_cycles() -> None:
    a = opp("QUILL Summer 2026 Fellowship Program", "https://m.org/a", None, DeadlineKind.NONE)
    b = opp("QUILL Summer 2027 Fellowship Program", "https://m.org/b", None, DeadlineKind.NONE)
    out, _ = fold(a, b)
    assert len(out) == 2


def test_far_apart_deadlines_on_different_pages_stay_apart_but_same_page_folds() -> None:
    a = opp("Research Scholars Summer Fellowship", "https://m.org/a", 10)
    b = opp("Research Scholars Summer Fellowship", "https://m.org/b", 200)
    assert len(fold(a, b)[0]) == 2
    c = opp("Research Scholars Summer Fellowship", "https://m.org/a/", 200)
    assert len(fold(a, c)[0]) == 1


def test_two_catalogue_entries_never_fold_and_labs_events_are_skipped() -> None:
    a = opp("Summer Research Fellowship", "https://a.edu/x", source=SOURCE_NAME, origin="catalogue")
    b = opp("Summer Research Fellowship", "https://a.edu/y", source=SOURCE_NAME, origin="catalogue")
    lab = opp("Summer Research Fellowship", "https://a.edu/z", type=OppType.LAB)
    ev = opp("Summer Research Fellowship", "https://a.edu/w", type=OppType.EVENT)
    out, merges = fold(a, b, lab, ev)
    assert len(out) == 4 and merges == []


def test_short_names_need_a_shared_host_or_three_words() -> None:
    a = opp("Research Fellowship", "https://a.edu/x")
    b = opp("Research Fellowship", "https://b.edu/y")
    assert len(fold(a, b)[0]) == 2
    c = opp("Research Fellowship", "https://a.edu/z")
    assert len(fold(a, c)[0]) == 1


def test_nothing_to_fold_returns_the_same_list() -> None:
    a = opp("Alpha Program Thing", "https://a.edu/x")
    items = [a]
    out, merges = fold_programs(items, today=TODAY)
    assert out is items and merges == []


def test_save_report(tmp_path: Path) -> None:
    a = opp("BQBD Summer Fellowships", "https://ccrf.uchicago.edu/s")
    b = opp("BQBD Summer Fellowship (July)", "https://careeradvancement.uchicago.edu/b")
    _, merges = fold(a, b)
    path = tmp_path / "program_dedupe.json"
    save_report(path, merges, TODAY)
    data = json.loads(path.read_text())
    assert data["date"] == "2026-12-19"
    (group,) = data["merged"]
    assert group["survivor"] in group["ids"] and len(group["titles"]) == 2


def test_a_season_the_longer_name_adds_keeps_programs_apart() -> None:
    summer = opp("Harbor Summer Kite Makers", HARBOR, 40)
    year = opp("Harbor Kite Makers Program (grant for the school year)", HARBOR, 40)
    assert len(fold(summer, year)[0]) == 2


def test_a_bare_acronym_and_a_cohort_number_do_not_fold() -> None:
    a = opp("TENOR (Tidewater Engineer Network of Research)", "https://tenor.example.org/a")
    b = opp("TENOR 10.0", "https://tenor.example.org/b")
    assert len(fold(a, b)[0]) == 2


def test_distinct_tracks_and_regions_stay_apart() -> None:
    a = opp("Lakeshore North Boat Season: 2027", "https://lakeshore.example/a")
    b = opp("Lakeshore South Boat Season: 2027, Rope Group", "https://lakeshore.example/b")
    c = opp("Lakeshore South Boat Season: 2027, Sail Group", "https://lakeshore.example/c")
    assert len(fold(a, b, c)[0]) == 3


def test_a_copy_listed_under_an_earlier_fold_keeps_its_merged_ids() -> None:
    a = opp("BQBD Summer Fellowships", "https://ccrf.uchicago.edu/s", merged_ids=("old",))
    b = opp("BQBD Summer Fellowship (July)", "https://ccrf.uchicago.edu/b", former_ids=("older",))
    (item,), _ = fold(a, b)
    assert "old" in item.merged_ids and "older" in item.former_ids


def test_a_contained_name_of_three_words_folds_across_sites() -> None:
    a = opp("Brightline Paper Kite course", "https://brightline.example.org/a")
    b = opp("Paper Kite Course", "https://feed.example.org/b")
    assert len(fold(a, b)[0]) == 1


def test_every_distinct_deadline_of_the_copies_is_kept_with_a_label() -> None:
    cat = opp(
        "Harbor Summer Kite Makers Program (Summer 2027)",
        "https://ccrf.example.edu/office/harbor",
        days=41,
        kind=DeadlineKind.REAL,
        source=SOURCE_NAME,
        origin="catalogue",
    )
    priority = opp("Harbor Summer Kite Makers", HARBOR, days=43, source="ai")
    final = opp(
        "Harbor Summer Kite Makers (final deadline)",
        HARBOR,
        days=102,
        source="ai",
    )
    (item,), _ = fold(final, priority, cat)
    assert item.deadline == cat.deadline and item.deadline_kind is DeadlineKind.UNCONFIRMED
    days = [c.deadline for c in item.deadline_claims]
    assert days == sorted(days) and set(days) == {
        cat.deadline,
        priority.deadline,
        final.deadline,
    }
    labels = {c.deadline: c.quote for c in item.deadline_claims}
    assert labels[final.deadline] == "Harbor Summer Kite Makers (final deadline)"


def test_one_agreed_deadline_leaves_no_claims() -> None:
    a = opp("BQBD Summer Fellowships", "https://ccrf.uchicago.edu/s", 40)
    b = opp("BQBD Summer Fellowship (July)", "https://careeradvancement.uchicago.edu/b", 40)
    (item,), _ = fold(a, b)
    assert item.deadline_claims == ()


def test_the_shown_date_is_the_earliest_upcoming_one() -> None:
    gone = opp("BQBD Summer Fellowships", "https://ccrf.uchicago.edu/s", -5)
    soon = opp("BQBD Summer Fellowship (July)", "https://careeradvancement.uchicago.edu/b", 8)
    (item,), _ = fold(gone, soon)
    assert item.deadline == soon.deadline


def test_a_chain_of_matches_never_glues_programs_that_do_not_match_each_other() -> None:
    physics = opp("REU Physics", "https://u.edu/a")
    chem = opp("REU Chemistry", "https://u.edu/b")
    both = opp("REU Physics Chemistry", "https://u.edu/c")
    out, merges = fold(physics, chem, both)
    assert len(out) == 2
    assert all(not {physics.id, chem.id} <= set(m.ids) for m in merges)


def test_the_same_name_at_two_hosts_without_dates_or_organisation_stays_apart() -> None:
    a = opp("SURF Summer Research Fellowship", "https://one.edu/surf", None, DeadlineKind.NONE)
    b = opp("SURF Summer Research Fellowship", "https://two.edu/surf", None, DeadlineKind.NONE)
    assert len(fold(a, b)[0]) == 2
    c = opp("SURF Summer Research Fellowship", "https://two.edu/surf", 40)
    assert len(fold(a, c)[0]) == 2  # a missing date is not a match across hosts


def test_the_same_organisation_joins_programs_across_hosts_without_dates() -> None:
    a = opp(
        "SURF Summer Research Fellowship",
        "https://one.edu/a",
        None,
        DeadlineKind.NONE,
        organisation="Caltech",
    )
    b = opp(
        "SURF Summer Research Fellowship",
        "https://two.edu/b",
        None,
        DeadlineKind.NONE,
        organisation="Caltech",
    )
    assert len(fold(a, b)[0]) == 1


def test_dates_far_apart_across_hosts_stay_apart() -> None:
    a = opp("SURF Summer Research Fellowship", "https://one.edu/a", 10)
    b = opp("SURF Summer Research Fellowship", "https://two.edu/b", 120)
    assert len(fold(a, b)[0]) == 2
