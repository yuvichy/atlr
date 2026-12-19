"""The faculty check for OpenAlex-only people (atelier.faculty_check)."""

import json
from collections.abc import Collection
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier import appointments
from atelier.collectors.openalex import author_urls
from atelier.faculty_check import (
    AFFILIATION,
    AI_FIELDS,
    HIDDEN_UNVERIFIED,
    KEPT,
    LISTED,
    LOW_H_INDEX,
    MOVED,
    NEEDS_REVIEW,
    NO_NAME,
    NOT_CHECKED,
    NOT_VERIFIED,
    REVIEW_CAP,
    TRACKED,
    UNVERIFIED_LABEL,
    Hidden,
    check_people,
    hide_unchecked,
    is_openalex_only,
    load_unmatched,
    needs_institutions,
    review_queue,
    save_unmatched,
    tracked_ids,
)
from atelier.models import Opportunity, OppType, make_opportunity
from atelier.profile import FacultyCheck

TODAY = date(2026, 12, 18)
UC = "I40347166"
CONFIG = FacultyCheck(min_h_index=0)


def oa(name: str, *aids: str, merged: tuple[str, ...] = ()) -> Opportunity:
    return replace(
        make_opportunity(
            type=OppType.LAB,
            title=name,
            today=TODAY,
            source_urls=tuple(f"https://openalex.org/{a}" for a in aids),
            fields=("robotics",),
            recent_works=(f"{name} paper",),
            sources=("OpenAlex: robotics",),
            origin="openalex",
        ),
        merged_ids=merged,
    )


def person(name: str, *, origin: str = "directory", listed: bool = True) -> Opportunity:
    slug = name.split()[-1].lower()
    made = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_url=f"https://dept.example.edu/{slug}",
        source_urls=(f"https://dept.example.edu/{slug}",),
        fields=("physics",),
        sources=("Physics",),
        origin=origin,
    )
    return replace(made, in_directory=listed)


def works(n: int, aid: str = "A1") -> dict[str, set[str]]:
    return {f"https://openalex.org/{aid}": {f"{aid}-W{k}" for k in range(n)}}


def run(
    items: list[Opportunity],
    *,
    author_works: dict[str, set[str]] | None = None,
    institutions: dict[str, frozenset[str]] | None = None,
    config: FacultyCheck = CONFIG,
    tracked: set[str] | None = None,
    previous: dict[str, str | None] | None = None,
    h_indexes: dict[str, int | None] | None = None,
    latest: dict[str, str] | None = None,
) -> tuple[list[Opportunity], list[str]]:
    kept, hidden = check_people(
        items,
        author_works=author_works or {},
        institutions=institutions or {},
        h_indexes=h_indexes or {},
        author_latest=latest,
        config=config,
        tracked=tracked or set(),
        previous=previous or {},
        today=TODAY,
    )
    return kept, [h.reason for h in hidden]


def test_rank_sorts_exactly_the_unverified_checks_last() -> None:
    assert frozenset({AFFILIATION, MOVED, TRACKED, KEPT}) == appointments.UNVERIFIED_CHECKS
    assert UNVERIFIED_LABEL == appointments.UNVERIFIED_NOTE


def test_national_lab_staff_are_never_faculty_checked() -> None:
    staff = replace(
        oa("Azra Example", "A1"), sources=("OpenAlex lab staff: Argonne National Laboratory",)
    )
    assert not is_openalex_only(staff)
    assert is_openalex_only(replace(staff, sources=(*staff.sources, "OpenAlex: robotics")))


def test_openalex_only_means_an_openalex_person_outside_any_directory() -> None:
    assert is_openalex_only(oa("Azra Example", "A1"))
    assert not is_openalex_only(replace(oa("Azra Example", "A1"), in_directory=True))
    assert not is_openalex_only(person("Azra Example"))
    event = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY, origin="openalex")
    assert not is_openalex_only(event)


def test_affiliation_test_needs_uchicago_last_known_and_enough_works() -> None:
    azra = oa("Azra Example", "A1")
    url = "https://openalex.org/A1"
    kept, reasons = run([azra], author_works=works(3), institutions={url: frozenset({UC, "I9"})})
    assert kept == [replace(azra, faculty_check=AFFILIATION)] and reasons == []
    kept, reasons = run([azra], author_works=works(2), institutions={url: frozenset({UC})})
    assert kept == [] and reasons == [NOT_VERIFIED]
    kept, reasons = run([azra], author_works=works(5), institutions={url: frozenset({"I9"})})
    assert kept == [] and reasons == [NOT_VERIFIED]
    kept, reasons = run([azra], author_works=works(5))  # OpenAlex not asked: never passes
    assert kept == [] and reasons == [NOT_VERIFIED]


def test_threshold_and_show_unverified_are_configurable() -> None:
    azra = oa("Azra Example", "A1")
    insts = {"https://openalex.org/A1": frozenset({UC})}
    loose = FacultyCheck(min_uchicago_works=1, min_h_index=0)
    kept, _ = run([azra], author_works=works(1), institutions=insts, config=loose)
    assert [k.faculty_check for k in kept] == [AFFILIATION]
    strict = FacultyCheck(show_unverified=False, min_h_index=0)
    kept, reasons = run([azra], author_works=works(9), institutions=insts, config=strict)
    assert kept == [] and reasons == [HIDDEN_UNVERIFIED]


def test_works_of_folded_variants_count_together() -> None:
    azra = oa("Azra Example", "A1", "A2")
    both = {**works(2, "A1"), **works(2, "A2")}
    insts = {"https://openalex.org/A2": frozenset({UC})}
    kept, _ = run([azra], author_works=both, institutions=insts)
    assert [k.faculty_check for k in kept] == [AFFILIATION]


def test_last_runs_verdict_stands_when_openalex_did_not_answer() -> None:
    azra = oa("Azra Example", "A1")
    kept, _ = run([azra], author_works=works(3), previous={azra.id: AFFILIATION})
    assert [k.faculty_check for k in kept] == [AFFILIATION]
    kept, _ = run([azra], author_works=works(3), previous={azra.id: TRACKED})
    assert kept == []


def test_name_on_one_people_page_record_merges_into_it() -> None:
    roster = person("Maple Lab – Jurek Maple (Neurobiology)", origin="ai", listed=False)
    author = oa("Jurek N. Maple", "A1", merged=("old",))
    kept, reasons = run([roster, author])
    assert reasons == [] and len(kept) == 1
    (merged,) = kept
    assert merged.id == roster.id
    assert merged.source_urls == (*roster.source_urls, "https://openalex.org/A1")
    assert merged.recent_works == ("Jurek N. Maple paper",)
    assert merged.fields == ("physics", "robotics")
    assert merged.sources == ("Physics", "OpenAlex: robotics")
    assert merged.merged_ids == (author.id, "old") and merged.faculty_check is None


def test_name_on_two_people_page_records_is_listed_but_not_merged() -> None:
    one, two = person("Azra Example"), person("Azra Example", origin="ai", listed=False)
    two = replace(two, id="other")
    author = oa("Azra Example", "A1")
    kept, _ = run([one, two, author])
    assert kept == [one, two, replace(author, faculty_check=LISTED)]


def test_unusable_names_are_hidden_and_never_match() -> None:
    anon = oa("Anonymous", "A1")
    empty = oa("Dr.", "A2")
    page = person("Anonymous")
    kept, reasons = run([page, anon, empty], author_works=works(9))
    assert kept == [page] and reasons == [NO_NAME, NO_NAME]


def test_tracked_people_are_never_hidden() -> None:
    azra = oa("Azra Example", "A1", merged=("starred-variant",))
    kept, _ = run([azra], tracked={"starred-variant"})
    assert [k.faculty_check for k in kept] == [TRACKED]
    former = replace(oa("Bea Example", "A3"), former_ids=("old-id",))
    kept, _ = run([former], tracked={"old-id"})
    assert [k.faculty_check for k in kept] == [TRACKED]


def test_other_items_pass_through_untouched() -> None:
    event = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY)
    lab = person("Azra Example")
    kept, reasons = run([event, lab])
    assert kept == [event, lab] and reasons == []


def test_hidden_records_keep_what_is_needed_to_recover_them() -> None:
    azra = oa("Azra Example", "A1", merged=("v",))
    _, hidden = check_people(
        [azra],
        author_works=works(2),
        institutions={"https://openalex.org/A1": frozenset({UC})},
        h_indexes={},
        config=CONFIG,
        tracked=set(),
        previous={},
        today=TODAY,
    )
    (h,) = hidden
    assert h.id == azra.id and h.title == "Azra Example" and h.reason == NOT_VERIFIED
    assert h.openalex_urls == ("https://openalex.org/A1",)
    assert h.uchicago_works == 2 and h.uchicago_last_known is True
    assert h.fields == ("robotics",) and h.recent_works == ("Azra Example paper",)
    assert h.merged_ids == ("v",) and h.hidden_on == "2026-12-18"


def test_needs_institutions_asks_only_for_authors_with_enough_works() -> None:
    many, few = oa("Azra Example", "A1", "A2"), oa("Bea Example", "A3")
    lab = person("Cy Example")
    counts = {**works(2, "A1"), **works(1, "A2"), **works(2, "A3")}
    assert needs_institutions([many, few, lab], counts, CONFIG) == [
        "https://openalex.org/A1",
        "https://openalex.org/A2",
    ]


def test_hide_unchecked_after_carry_over() -> None:
    legacy = oa("Old Example", "A1")
    tracked = oa("Kept Example", "A2")
    checked = replace(oa("Azra Example", "A3"), faculty_check=AFFILIATION)
    listed = replace(oa("Bea Example", "A4"), faculty_check=LISTED)
    lab = person("Cy Example")
    kept, hidden = hide_unchecked(
        [legacy, tracked, checked, listed, lab], config=CONFIG, tracked={tracked.id}, today=TODAY
    )
    assert kept == [replace(tracked, faculty_check=TRACKED), checked, listed, lab]
    assert [(h.id, h.reason) for h in hidden] == [(legacy.id, NOT_CHECKED)]
    strict = FacultyCheck(show_unverified=False, min_h_index=0)
    kept, hidden = hide_unchecked([checked, listed], config=strict, tracked=set(), today=TODAY)
    assert kept == [listed] and [h.reason for h in hidden] == [HIDDEN_UNVERIFIED]


# ---- tracking file ---------------------------------------------------------------------


def test_tracked_ids_reads_real_tracking_but_not_a_lone_not_for_me(tmp_path: Path) -> None:
    path = tmp_path / "tracking.json"
    assert tracked_ids(path, []) == set()
    records = {
        "star": {"star": True},
        "unstarred": {"star_at": "2026-12-18T00:00:00Z"},
        "level": {"level": "interested"},
        "note": {"note": "met at talk"},
        "dates": {"dates": {"interested": "2026-12-17"}},
        "app": {"app": "applied"},
        "follow": {"follow": "2027-01-01"},
        "nfm": {"nfm": True, "nfm_at": "2026-12-18T00:00:00Z"},
        "junk": "x",
    }
    path.write_text(json.dumps({"version": 2, "items": records}))
    assert tracked_ids(path, []) == {"star", "level", "note", "dates", "app", "follow"}


@pytest.mark.parametrize("body", ["not json", '{"items": []}', "{}"])
def test_unreadable_tracking_warns_and_gives_none(tmp_path: Path, body: str) -> None:
    path = tmp_path / "tracking.json"
    path.write_text(body)
    warnings: list[str] = []
    assert tracked_ids(path, warnings) is None
    assert len(warnings) == 1 and "nobody found only through OpenAlex is hidden" in warnings[0]


def test_unreadable_tracking_hides_nobody_this_run() -> None:
    """Without the tracking file a starred person could not be told apart: everyone who
    would be hidden is kept (labelled unverified) for this run."""
    azra, nameless = oa("Azra Example", "A1"), oa("Dr.", "A2")
    kept, hidden = check_people(
        [azra, nameless],
        author_works={},
        institutions={},
        h_indexes={},
        config=FacultyCheck(),
        tracked=None,
        previous={},
        today=TODAY,
    )
    assert hidden == [] and [k.faculty_check for k in kept] == [KEPT, KEPT]
    stale = oa("Bo Example", "A3")
    kept, hidden = hide_unchecked([stale], config=FacultyCheck(), tracked=None, today=TODAY)
    assert hidden == [] and [k.faculty_check for k in kept] == [KEPT]


# ---- hidden people record ----------------------------------------------------------------


def test_unmatched_record_keeps_older_entries_until_shown(tmp_path: Path) -> None:
    path = tmp_path / "data" / "openalex_unmatched.json"
    azra, bea, cy = oa("Azra Example", "A1"), oa("Bea Example", "A2"), oa("Cy Example", "A3")
    first = check_people(
        [azra, bea],
        author_works={},
        institutions={},
        h_indexes={},
        config=CONFIG,
        tracked=set(),
        previous={},
        today=date(2026, 12, 1),
    )[1]
    save_unmatched(path, first, [], today=TODAY, warnings=[])
    saved = load_unmatched(path, today=TODAY, warnings=[])
    assert [p["title"] for p in saved] == ["Azra Example", "Bea Example"]
    assert saved[0]["openalex_urls"] == ["https://openalex.org/A1"]
    # Next run: Bea is shown, Cy is hidden; Azra was not seen at all and stays recorded.
    later = check_people(
        [cy],
        author_works={},
        institutions={},
        h_indexes={},
        config=CONFIG,
        tracked=set(),
        previous={},
        today=TODAY,
    )[1]
    save_unmatched(path, later, [replace(bea, faculty_check=AFFILIATION)], today=TODAY, warnings=[])
    saved = load_unmatched(path, today=TODAY, warnings=[])
    assert [(p["title"], p["hidden_on"]) for p in saved] == [
        ("Azra Example", "2026-12-01"),
        ("Cy Example", "2026-12-18"),
    ]
    assert json.loads(path.read_text())["version"] == 1


def test_corrupt_unmatched_record_is_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "openalex_unmatched.json"
    path.write_text('{"version": 1, "people": [{"id": 3}, "x", {"id": "ok", "title": "T"}]}')
    assert load_unmatched(path, today=TODAY, warnings=[]) == [{"id": "ok", "title": "T"}]
    path.write_text("nope")
    warnings: list[str] = []
    assert load_unmatched(path, today=TODAY, warnings=warnings) == []
    assert warnings
    assert load_unmatched(tmp_path / "missing.json", today=TODAY, warnings=[]) == []


def test_h_index_floor_applies_to_the_affiliation_test_only() -> None:
    azra = oa("Azra Example", "A1", "A2")
    insts = {"https://openalex.org/A1": frozenset({UC})}
    floor = FacultyCheck(min_h_index=15)
    h: dict[str, int | None] = {"https://openalex.org/A1": 4, "https://openalex.org/A2": 15}
    kept, _ = run([azra], author_works=works(3), institutions=insts, config=floor, h_indexes=h)
    assert [k.faculty_check for k in kept] == [AFFILIATION]  # the best of its ids counts
    low = {"https://openalex.org/A1": 14, "https://openalex.org/A2": None}
    kept, reasons = run(
        [azra], author_works=works(3), institutions=insts, config=floor, h_indexes=low
    )
    assert kept == [] and reasons == [LOW_H_INDEX]
    kept, _ = run([azra], author_works=works(3), institutions=insts, config=floor)
    assert kept == []  # no h-index known: not shown
    lab = person("Azra Example")
    kept, _ = run([lab], config=floor)
    assert kept == [lab]  # directory people are never filtered
    kept, _ = run([azra], config=floor, tracked={azra.id})
    assert [k.faculty_check for k in kept] == [TRACKED]


def test_default_floor_shows_junior_faculty_as_unverified_and_hides_below_five() -> None:
    """h-index 5-14 (junior faculty, but also some trainees) goes to the unverified bottom
    group; below 5 is hidden (2026-12-18 review: losing a real chance is worse than noise)."""
    assert FacultyCheck().min_h_index == 5
    azra = oa("Azra Example", "A1")
    insts = {"https://openalex.org/A1": frozenset({UC})}
    for h, shown in ((5, True), (14, True), (4, False)):
        kept, _ = run(
            [azra],
            author_works=works(3),
            institutions=insts,
            config=FacultyCheck(),
            h_indexes={"https://openalex.org/A1": h},
        )
        assert [k.faculty_check for k in kept] == ([AFFILIATION] if shown else [])


def test_previous_verdict_stands_for_the_h_index_floor_too() -> None:
    azra = oa("Azra Example", "A1")
    floor = FacultyCheck(min_h_index=15)
    kept, _ = run([azra], author_works=works(3), config=floor, previous={azra.id: AFFILIATION})
    assert [k.faculty_check for k in kept] == [AFFILIATION]


def test_an_author_with_no_recent_uchicago_work_is_marked_moved() -> None:
    azra = oa("Azra Example", "A1")
    url = "https://openalex.org/A1"
    insts = {url: frozenset({UC, "I9"})}  # OpenAlex still lists UChicago, and Innsbruck
    old = run([azra], author_works=works(3), institutions=insts, latest={url: "2025-01-10"})
    assert [k.faculty_check for k in old[0]] == [MOVED]
    new = run([azra], author_works=works(3), institutions=insts, latest={url: "2026-09-01"})
    assert [k.faculty_check for k in new[0]] == [AFFILIATION]
    unknown = run([azra], author_works=works(3), institutions=insts)
    assert [k.faculty_check for k in unknown[0]] == [AFFILIATION]
    junk = run([azra], author_works=works(3), institutions=insts, latest={url: "n/a"})
    assert [k.faculty_check for k in junk[0]] == [AFFILIATION]
    off = FacultyCheck(min_h_index=0, moved_after_months=0)
    kept, _ = run(
        [azra], author_works=works(3), institutions=insts, latest={url: "2020-01-01"}, config=off
    )
    assert [k.faculty_check for k in kept] == [AFFILIATION]
    hide = FacultyCheck(min_h_index=0, show_unverified=False)
    kept, reasons = run(
        [azra], author_works=works(3), institutions=insts, latest={url: "2020-01-01"}, config=hide
    )
    assert kept == [] and reasons == [HIDDEN_UNVERIFIED]


def test_moved_verdict_is_reused_when_openalex_did_not_answer() -> None:
    azra = oa("Azra Example", "A1")
    kept, _ = run([azra], author_works=works(3), previous={azra.id: MOVED})
    assert [k.faculty_check for k in kept] == [AFFILIATION]  # no date this run: plain


def test_moved_people_are_hidden_with_the_other_stale_unverified_when_not_shown() -> None:
    azra = replace(oa("Azra Example", "A1"), faculty_check=MOVED)
    kept, hidden = hide_unchecked(
        [azra], config=FacultyCheck(show_unverified=False), tracked=set(), today=TODAY
    )
    assert kept == [] and [h.reason for h in hidden] == [HIDDEN_UNVERIFIED]


# ---- review queue: AI/ML authors with recent UChicago work are surfaced, not silently hidden ----


def ai(name: str, aid: str, field: str = "machine learning") -> Opportunity:
    return replace(oa(name, aid), fields=(field,))


def review_run(
    items: list[Opportunity],
    latest: str | None = "2026-06-01",
    h: int = 2,
    fields: Collection[str] = AI_FIELDS,
) -> list[Hidden]:
    urls = [u for i in items for u in author_urls(i)]
    _, hidden = check_people(
        items,
        author_works={u: {f"{u}-W{k}" for k in range(4)} for u in urls},
        institutions={u: frozenset({UC}) for u in urls},
        h_indexes=dict.fromkeys(urls, h),
        author_latest={u: latest for u in urls} if latest else {},
        config=FacultyCheck(min_h_index=5),
        tracked=set(),
        previous={},
        today=TODAY,
        review_fields=fields,
    )
    return hidden


def test_review_fields_come_from_the_caller_case_blind() -> None:
    safety = ai("Azra Example", "A1", "AI Safety")
    assert [h.reason for h in review_run([safety])] == [LOW_H_INDEX]  # not a default field
    assert [h.reason for h in review_run([safety], fields={"ai safety"})] == [NEEDS_REVIEW]
    assert [h.reason for h in review_run([ai("Bo Example", "A2")], fields=())] == [LOW_H_INDEX]


def test_an_ai_author_with_recent_uchicago_work_goes_to_review() -> None:
    hidden = review_run([ai("Azra Example", "A1"), ai("Bea Example", "A2", "deep learning")])
    assert [h.reason for h in hidden] == [NEEDS_REVIEW, NEEDS_REVIEW]
    assert review_queue(hidden) == [
        ("Azra Example: AI/ML author with recent UChicago work", "https://openalex.org/A1"),
        ("Bea Example: AI/ML author with recent UChicago work", "https://openalex.org/A2"),
    ]


def test_review_needs_an_ai_field_and_a_recent_dated_work() -> None:
    assert [h.reason for h in review_run([oa("Azra Example", "A1")])] == [LOW_H_INDEX]
    assert [h.reason for h in review_run([ai("Azra Example", "A1")], "2023-01-01")] == [LOW_H_INDEX]
    assert [h.reason for h in review_run([ai("Azra Example", "A1")], None)] == [LOW_H_INDEX]
    assert [h.reason for h in review_run([ai("Azra Example", "A1")], "bad")] == [LOW_H_INDEX]


def test_review_never_overrides_a_shown_or_unaffiliated_verdict() -> None:
    assert review_run([ai("Azra Example", "A1")], h=9) == []  # passes: shown as affiliation
    _, reasons = run([ai("Azra Example", "A1")], author_works=works(5))  # OpenAlex not asked
    assert reasons == [NOT_VERIFIED]


def test_review_queue_is_capped_and_ranked_by_uchicago_works() -> None:
    def hid(name: str, n: int, reason: str = NEEDS_REVIEW) -> Hidden:
        return Hidden(
            name, name, reason, (f"https://openalex.org/{name}",), n, True, (), (), (), ""
        )

    hidden = [hid("Cy", 3), hid("Ab", 7), hid("Bo", 3), hid("Xo", 9, LOW_H_INDEX), hid("Dd", 1)]
    hidden.append(Hidden("No", "No", NEEDS_REVIEW, (), 5, True, (), (), (), ""))
    assert [n.split(":")[0] for n, _ in review_queue(hidden, cap=3)] == ["Ab", "Bo", "Cy"]
    assert len(review_queue(hidden)) == 4 and REVIEW_CAP >= 4
