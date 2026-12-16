import itertools
from dataclasses import replace
from datetime import date, timedelta

import pytest

from atelier.models import (
    DeadlineClaim,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_id,
    make_opportunity,
)
from atelier.normalize import (
    apply_placeholders,
    apply_status,
    merge_duplicates,
    refresh_deadline,
)

TODAY = date(2026, 12, 16)


def opp(**kw: object) -> Opportunity:
    base = Opportunity(
        id=make_id("Lab A"),
        type=OppType.LAB,
        title="Lab A",
        source_urls=("https://a.example",),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
        fields=(),
        restrictions=(),
        paid=None,
        score=1.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=TODAY,
        last_checked=TODAY,
        needs_login=False,
        new=False,
        contact_name=None,
        contact_url=None,
        contact_email=None,
        recent_works=(),
        why_match="",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def test_deadline_today_is_active() -> None:
    o = opp(deadline=TODAY, deadline_kind=DeadlineKind.REAL)
    assert apply_status([o], TODAY)[0].status == Status.ACTIVE


def test_real_deadline_yesterday_is_past() -> None:
    o = opp(deadline=TODAY - timedelta(days=1), deadline_kind=DeadlineKind.REAL)
    assert apply_status([o], TODAY)[0].status == Status.PAST


def test_unconfirmed_before_today_is_past() -> None:
    o = opp(deadline=TODAY - timedelta(days=1), deadline_kind=DeadlineKind.UNCONFIRMED)
    assert apply_status([o], TODAY)[0].status == Status.PAST


def test_no_date_stays_active_and_past_item_reactivates_on_future_date() -> None:
    assert apply_status([opp()], TODAY)[0].status == Status.ACTIVE
    o = opp(
        deadline=TODAY + timedelta(days=3),
        deadline_kind=DeadlineKind.REAL,
        status=Status.PAST,
    )
    assert apply_status([o], TODAY)[0].status == Status.ACTIVE


def test_placeholder_never_past_even_if_date_passed() -> None:
    o = opp(deadline=TODAY - timedelta(days=30), deadline_kind=DeadlineKind.PLACEHOLDER)
    out = apply_status(apply_placeholders([o], TODAY), TODAY)[0]
    assert out.status == Status.ACTIVE
    assert out.deadline is None  # the made-up date is gone, not shown or sorted as one
    assert out.deadline_kind == DeadlineKind.NONE


def test_placeholder_status_active_even_without_rolling() -> None:
    o = opp(
        deadline=TODAY - timedelta(days=30),
        deadline_kind=DeadlineKind.PLACEHOLDER,
        status=Status.PAST,
    )
    assert apply_status([o], TODAY)[0].status == Status.ACTIVE


def test_dismissed_stays_dismissed() -> None:
    o = opp(
        deadline=TODAY - timedelta(days=5),
        deadline_kind=DeadlineKind.REAL,
        status=Status.DISMISSED,
    )
    assert apply_status([o], TODAY)[0].status == Status.DISMISSED


def test_undated_item_stays_undated_never_gets_a_made_up_date() -> None:
    o = opp()
    out = apply_placeholders([o], TODAY)
    assert out == [o]
    assert out[0].deadline is None
    assert out[0].deadline_kind == DeadlineKind.NONE


def test_an_old_placeholder_date_is_cleared() -> None:
    o = opp(deadline=date(2027, 1, 2), deadline_kind=DeadlineKind.PLACEHOLDER)
    (out,) = apply_placeholders([o], TODAY)
    assert out.deadline is None and out.deadline_kind == DeadlineKind.NONE


def test_real_deadline_untouched_by_placeholders() -> None:
    o = opp(deadline=TODAY + timedelta(days=2), deadline_kind=DeadlineKind.REAL)
    assert apply_placeholders([o], TODAY) == [o]


def test_merge_duplicates_merges_source_urls_and_keeps_earliest_first_seen() -> None:
    a = opp(first_seen=date(2026, 12, 10), last_checked=date(2026, 12, 11))
    b = opp(
        source_urls=("https://b.example", "https://a.example"),
        first_seen=date(2026, 12, 1),
        last_checked=date(2026, 12, 15),
        deadline=TODAY + timedelta(days=5),
        deadline_kind=DeadlineKind.REAL,
    )
    other = opp(id="zzz", title="Other", source_urls=("https://other.example",))
    out = merge_duplicates([a, other, b])
    assert len(out) == 2
    m = out[0]
    assert m.source_urls == ("https://a.example", "https://b.example")
    assert m.first_seen == date(2026, 12, 1)
    assert m.last_checked == date(2026, 12, 15)
    assert m.deadline == TODAY + timedelta(days=5)
    assert m.deadline_kind == DeadlineKind.REAL
    assert out[1] == other


def test_merge_keeps_base_deadline_and_dismissed() -> None:
    a = opp(
        deadline=TODAY,
        deadline_kind=DeadlineKind.REAL,
        status=Status.DISMISSED,
        score=0.5,
    )
    b = opp(
        deadline=TODAY + timedelta(days=9),
        deadline_kind=DeadlineKind.REAL,
        score=2.0,
    )
    m = merge_duplicates([a, b])[0]
    assert m.deadline == TODAY
    assert m.status == Status.DISMISSED
    assert m.score == 2.0


def _with_kind(kind: DeadlineKind, days: int, quote: str) -> Opportunity:
    if kind == DeadlineKind.NONE:
        return opp(evidence_quote=quote)
    return opp(
        deadline=TODAY + timedelta(days=days),
        deadline_kind=kind,
        evidence_quote=quote,
    )


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize(
    ("hi", "lo"),
    [
        (DeadlineKind.REAL, DeadlineKind.UNCONFIRMED),
        (DeadlineKind.REAL, DeadlineKind.PLACEHOLDER),
        (DeadlineKind.REAL, DeadlineKind.NONE),
        (DeadlineKind.UNCONFIRMED, DeadlineKind.PLACEHOLDER),
        (DeadlineKind.UNCONFIRMED, DeadlineKind.NONE),
        (DeadlineKind.PLACEHOLDER, DeadlineKind.NONE),
    ],
)
def test_merge_deadline_precedence(hi: DeadlineKind, lo: DeadlineKind, swap: bool) -> None:
    high = _with_kind(hi, 20, "high")
    low = _with_kind(lo, 1, "low")
    pair = [low, high] if swap else [high, low]
    m = merge_duplicates(pair)[0]
    assert (m.deadline, m.deadline_kind, m.evidence_quote) == (
        high.deadline,
        hi,
        "high",
    )


def test_merge_two_real_picks_earlier_with_its_quote() -> None:
    late = _with_kind(DeadlineKind.REAL, 9, "late")
    early = _with_kind(DeadlineKind.REAL, 2, "early")
    for pair in ([late, early], [early, late]):
        m = merge_duplicates(pair)[0]
        assert m.deadline == TODAY + timedelta(days=2)
        assert m.evidence_quote == "early"


def test_merge_equal_rank_none_keeps_base() -> None:
    a = _with_kind(DeadlineKind.NONE, 0, "a")
    b = _with_kind(DeadlineKind.NONE, 0, "b")
    assert merge_duplicates([a, b])[0].evidence_quote == "a"


def test_merged_real_then_archives_instead_of_rolling() -> None:
    ph = _with_kind(DeadlineKind.PLACEHOLDER, 5, "p")
    real = opp(deadline=TODAY - timedelta(days=1), deadline_kind=DeadlineKind.REAL)
    out = apply_status(apply_placeholders(merge_duplicates([ph, real]), TODAY), TODAY)
    assert out[0].status == Status.PAST


def test_empty_lists() -> None:
    assert merge_duplicates([]) == []
    assert apply_placeholders([], TODAY) == []
    assert apply_status([], TODAY) == []


# ---- merge contract (6b) -------------------------------------------------------------------


def mk(**kw: object) -> Opportunity:
    base = make_opportunity(type=OppType.FUNDING, title="Prog", today=TODAY)
    return replace(base, **kw)  # type: ignore[arg-type]


def test_merge_unions_fields_restrictions_works_and_sources() -> None:
    a = mk(
        fields=("ml",),
        restrictions=(),
        recent_works=("w1", "w2", "w3"),
        sources=("Neuro page",),
    )
    b = mk(
        fields=("ml", "neuroscience"),
        restrictions=("US citizens only",),
        recent_works=("w3", "w4", "w5", "w6"),
        sources=("ai-discovery",),
    )
    m = merge_duplicates([a, b])[0]
    assert m.fields == ("ml", "neuroscience")
    assert m.restrictions == ("US citizens only",)
    assert m.recent_works == ("w1", "w2", "w3", "w4", "w5")
    assert m.sources == ("Neuro page", "ai-discovery")


def test_merged_public_plus_ai_item_keeps_ai_restrictions() -> None:
    public = mk(sources=("Neuro page",), origin="parser")
    ai = mk(
        sources=("ai-discovery",),
        origin="ai",
        restrictions=("Rising juniors only", "Paid"),
        fields=("computational neuroscience",),
        paid=True,
        term="Summer 2027",
    )
    m = merge_duplicates([public, ai])[0]
    assert m.restrictions == ("Rising juniors only", "Paid")
    assert m.fields == ("computational neuroscience",)
    assert m.paid is True and m.term == "Summer 2027"
    assert m.origin == "parser"  # base keeps its origin


def test_merge_takes_paid_and_contact_from_whichever_is_set() -> None:
    a = mk(paid=False, contact_name=None, contact_url="https://a/x", contact_email=None)
    b = mk(paid=True, contact_name="Dr B", contact_url="https://b/y", contact_email="b@x.edu")
    m = merge_duplicates([a, b])[0]
    assert m.paid is False  # base wins when both are set
    assert (m.contact_name, m.contact_url, m.contact_email) == ("Dr B", "https://a/x", "b@x.edu")


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_merge_ands_needs_login_and_stale(first: bool, second: bool, expected: bool) -> None:
    m = merge_duplicates([mk(needs_login=first, stale=first), mk(needs_login=second, stale=second)])
    assert m[0].needs_login is expected and m[0].stale is expected


def test_merge_ors_in_directory_and_general() -> None:
    m = merge_duplicates([mk(), mk(in_directory=True, general=True)])[0]
    assert m.in_directory and m.general


def test_same_professor_from_openalex_and_ai_merges_into_one_card() -> None:
    page = "https://computerscience.uchicago.edu/people/azra-example/"
    openalex = make_opportunity(
        type=OppType.LAB,
        title="Azra Example",
        today=TODAY,
        source_urls=("https://openalex.org/A1",),
        contact_url=page,  # set by enrich_contacts, which also re-keys the id
        fields=("machine learning",),
        recent_works=("Graphs",),
        origin="openalex",
        sources=("OpenAlex: machine learning",),
    )
    ai = make_opportunity(
        type=OppType.LAB,
        title="Prof. Azra Example's Lab",
        today=TODAY,
        source_urls=("http://computerscience.uchicago.edu/people/azra-example",),
        contact_url="http://ComputerScience.uchicago.edu/people/azra-example",
        restrictions=("Takes undergrads in spring",),
        origin="ai",
        sources=("ai-discovery",),
    )
    out = merge_duplicates([openalex, ai])
    assert len(out) == 1
    assert out[0].title == "Azra Example" and out[0].restrictions == ("Takes undergrads in spring",)
    assert out[0].sources == ("OpenAlex: machine learning", "ai-discovery")


def test_labs_sharing_contact_url_merge_even_with_different_ids() -> None:
    a = mk(type=OppType.LAB, id="a", title="A", contact_url="https://x.edu/p/a/")
    b = mk(type=OppType.LAB, id="b", title="A lab", contact_url="https://x.edu/p/a")
    assert [o.id for o in merge_duplicates([a, b])] == ["a"]


def test_items_sharing_canonical_item_url_merge() -> None:
    a = mk(id="a", title="Fenwick Internship", source_urls=("https://x.edu/fenwick",))
    b = mk(
        id="b",
        title="Neuroscience Fenwick Internship",
        source_urls=("http://X.edu/fenwick/#apply",),
        deadline=TODAY + timedelta(days=9),
        deadline_kind=DeadlineKind.REAL,
    )
    out = merge_duplicates([a, b])
    assert len(out) == 1
    assert out[0].id == "a" and out[0].deadline_kind is DeadlineKind.REAL
    assert out[0].source_urls == ("https://x.edu/fenwick", "http://X.edu/fenwick/#apply")


def test_url_merge_is_transitive() -> None:
    a = mk(id="a", title="A", source_urls=("https://x.edu/1",))
    b = mk(id="b", title="B", source_urls=("https://x.edu/1", "https://x.edu/2"))
    c = mk(id="c", title="C", source_urls=("https://x.edu/2",))
    assert [o.id for o in merge_duplicates([a, c, b])] == ["a"]


def test_two_different_summer_research_program_pages_stay_separate() -> None:
    physics = make_opportunity(
        type=OppType.FUNDING,
        title="Summer Research Program",
        today=TODAY,
        source_urls=("https://physics.uchicago.edu/srp",),
        key_url="https://physics.uchicago.edu/srp",
    )
    neuro = make_opportunity(
        type=OppType.FUNDING,
        title="Summer Research Program",
        today=TODAY,
        source_urls=("https://neuroscience.uchicago.edu/srp",),
        key_url="https://neuroscience.uchicago.edu/srp",
    )
    assert len(merge_duplicates([physics, neuro])) == 2


def test_recurring_seminar_on_two_dates_gives_two_records() -> None:
    def seminar(day: int) -> Opportunity:
        return make_opportunity(
            type=OppType.EVENT,
            title="Quantum Seminar",
            today=TODAY,
            source_urls=("https://physics.uchicago.edu/events/quantum-seminar",),
            deadline=date(2027, 1, day),
            deadline_kind=DeadlineKind.REAL,
        )

    out = merge_duplicates([seminar(5), seminar(12), seminar(5)])
    assert [o.deadline for o in out] == [date(2027, 1, 5), date(2027, 1, 12)]


SEMINAR_URL = "https://physics.uchicago.edu/events/quantum-seminar"


def _seminar_copies() -> list[Opportunity]:
    """One URL, three collectors: an undated AI copy and two dated occurrences."""
    undated = make_opportunity(
        type=OppType.EVENT,
        title="Quantum Seminar series",
        today=TODAY,
        source_urls=(SEMINAR_URL,),
        key_url=SEMINAR_URL,
        sources=("ai-discovery",),
        origin="ai",
    )
    jan5, jan12 = (
        make_opportunity(
            type=OppType.EVENT,
            title=f"Quantum Seminar {day}",
            today=TODAY,
            source_urls=(SEMINAR_URL,),
            deadline=date(2027, 1, day),
            deadline_kind=DeadlineKind.REAL,
            sources=(name,),
        )
        for day, name in ((5, "Physics"), (12, "events"))
    )
    return [undated, jan5, jan12]


def test_undated_copy_first_does_not_swallow_a_second_occurrence() -> None:
    out = merge_duplicates(_seminar_copies())
    assert sorted(o.deadline for o in out if o.deadline) == [date(2027, 1, 5), date(2027, 1, 12)]
    assert len(out) == 2


def test_event_url_merge_is_order_independent() -> None:
    for perm in itertools.permutations(_seminar_copies()):
        out = merge_duplicates(list(perm))
        assert len(out) == 2, [o.title for o in perm]
        assert sorted(o.deadline for o in out if o.deadline) == [
            date(2027, 1, 5),
            date(2027, 1, 12),
        ]


def test_listing_page_urls_never_merge_items() -> None:
    listing = "https://physics.uchicago.edu/internships/"
    a = mk(id="a", title="REU", source_urls=(listing,), sources=("ai: physics",))
    b = mk(id="b", title="MRSEC", source_urls=(listing,), sources=("other",))
    assert (
        len(merge_duplicates([a, b], listing_urls={"https://physics.uchicago.edu/internships"}))
        == 2
    )


def test_url_shared_by_different_items_of_one_source_is_a_listing_page() -> None:
    listing = "https://physics.uchicago.edu/internships"
    a = mk(id="a", title="REU", source_urls=(listing,), sources=("Physics",))
    b = mk(id="b", title="MRSEC", source_urls=(listing,), sources=("Physics",))
    c = mk(id="c", title="Tarwyk", source_urls=(listing,), sources=("ai-discovery",))
    assert [o.id for o in merge_duplicates([a, b, c])] == ["a", "b", "c"]


def test_mixed_type_copies_on_one_url_merge_in_every_order() -> None:
    url = "https://neuroscience.uchicago.edu/fenwick"
    f1, f2 = (
        make_opportunity(
            type=OppType.FUNDING,
            title=f"Fenwick from {name}",
            id=name,  # distinct ids: only the URL pass can merge them
            today=TODAY,
            source_urls=(url,),
            deadline=date(2027, 3, day),
            deadline_kind=DeadlineKind.REAL,
            sources=(name,),
        )
        for day, name in ((1, "Neuro page"), (8, "Neuro news"))
    )
    e = make_opportunity(
        type=OppType.EVENT,
        title="Fenwick info",
        today=TODAY,
        source_urls=(url,),
        key_url=url,
        sources=("ai-discovery",),
        origin="ai",
    )
    for perm in itertools.permutations([f1, f2, e]):
        out = merge_duplicates(list(perm))
        assert len(out) == 1, [o.sources for o in perm]
        assert out[0].deadline == date(2027, 3, 1)
        assert out[0].sources == tuple(dict.fromkeys(s for o in perm for s in o.sources))


def test_transitive_event_groups_stay_apart_in_every_order() -> None:
    def ev(title: str, urls: tuple[str, ...], day: int | None) -> Opportunity:
        return make_opportunity(
            type=OppType.EVENT,
            title=title,
            today=TODAY,
            source_urls=urls,
            id=title,
            deadline=date(2027, 1, day) if day else None,
            deadline_kind=DeadlineKind.REAL if day else None,
        )

    u1, u2, u3 = (f"https://physics.uchicago.edu/s{n}" for n in (1, 2, 3))
    items = [
        ev("A", (u1, u3), None),
        ev("B", (u1,), 5),
        ev("C", (u2, u3), None),
        ev("D", (u2,), 12),
    ]
    for perm in itertools.permutations(items):
        out = merge_duplicates(list(perm))
        assert len(out) == 2, [o.title for o in perm]
        assert sorted(o.deadline for o in out if o.deadline) == [
            date(2027, 1, 5),
            date(2027, 1, 12),
        ]


# ---- departments and profiles (10a) ------------------------------------------------------


def _prof(checked: date, summary: str) -> LabProfile:
    return LabProfile(
        lab_url=None,
        summary=summary,
        own_words=None,
        own_words_url=None,
        tags=(),
        undergrad_quote=None,
        undergrad_quote_url=None,
        undergrad_policy="not_mentioned",
        strict_rule_quote=None,
        strict_rule_url=None,
        checked=checked,
    )


def test_merge_unions_departments_and_keeps_newest_profile() -> None:
    old, new = _prof(date(2026, 10, 1), "old"), _prof(date(2026, 12, 1), "new")
    a = opp(departments=("Physics",), profile=new)
    b = opp(departments=("Physics", "Chicago Quantum Exchange"), profile=old)
    (m,) = merge_duplicates([a, b])
    assert m.departments == ("Physics", "Chicago Quantum Exchange")
    assert m.profile == new
    (m,) = merge_duplicates([b, a])
    assert m.profile == new
    assert merge_duplicates([opp(), opp(profile=old)])[0].profile == old
    assert merge_duplicates([opp(profile=old), opp()])[0].profile == old
    assert merge_duplicates([opp(), opp()])[0].profile is None


# ---- merged identity does not depend on input order (final review I1 / 6b) -------------------


def test_ai_copies_in_any_order_give_the_same_id_type_and_title() -> None:
    url = "https://college.uchicago.edu/research/commons"
    a = make_opportunity(
        type=OppType.FUNDING,
        title="Commons Research Grant",
        id="b1",
        today=TODAY,
        source_urls=(url,),
        origin="ai",
        sources=("ai-discovery",),
    )
    b = make_opportunity(
        type=OppType.POSITION,
        title="Commons Inquiry Grants",
        id="a2",
        today=TODAY,
        source_urls=(url + "/",),
        origin="ai",
        sources=("listserv",),
    )
    first, second = merge_duplicates([a, b]), merge_duplicates([b, a])
    assert len(first) == len(second) == 1
    key = [(o.id, o.type, o.title) for o in first]
    assert key == [(o.id, o.type, o.title) for o in second] == [("a2", OppType.POSITION, b.title)]


def test_same_id_copies_with_different_types_merge_to_one_type_in_any_order() -> None:
    a = mk(id="same", type=OppType.FUNDING, title="Fenwick", origin="ai")
    b = mk(id="same", type=OppType.POSITION, title="Fenwick internship", origin="ai")
    out = {(o.id, o.type, o.title) for p in ([a, b], [b, a]) for o in merge_duplicates(p)}
    assert out == {("same", OppType.FUNDING, "Fenwick")}


def test_merged_identity_prefers_the_directory_copy_then_parser_then_openalex() -> None:
    page = "https://cs.uchicago.edu/people/azra"
    directory = replace(
        make_opportunity(
            type=OppType.LAB,
            title="Azra Example",
            id="zzz",
            today=TODAY,
            contact_url=page,
            origin="directory",
        ),
        in_directory=True,
    )
    ai = make_opportunity(
        type=OppType.LAB, title="Azra's lab", id="aaa", today=TODAY, contact_url=page, origin="ai"
    )
    for perm in ([directory, ai], [ai, directory]):
        (out,) = merge_duplicates(perm)
        assert (out.id, out.title) == ("zzz", "Azra Example")


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (date(2026, 11, 1), date(2026, 11, 20), date(2026, 11, 1)),  # the older copy rules
        (date(2026, 11, 1), None, None),  # a live copy confirms it
        (None, date(2026, 11, 1), None),
        (None, None, None),
    ],
)
def test_merge_keeps_a_snapshot_mark_only_when_every_copy_is_archived(
    first: date | None, second: date | None, expected: date | None
) -> None:
    m = merge_duplicates([mk(source_snapshot=first), mk(source_snapshot=second)])
    assert m[0].source_snapshot == expected


def test_merged_contact_page_comes_from_the_preferred_copy_in_any_order() -> None:
    """The contact page follows the identity copy (directory first), not the merge base, so a
    secondary copy's guessed page never wins because of input order."""
    own = "https://psych.uchicago.edu/directory/gaudry-j-reamegraim"
    guessed = "https://psych.uchicago.edu/directory/Gaudry-reamegraim"
    directory = replace(
        make_opportunity(
            type=OppType.LAB,
            title="Gaudry P. Reamegraim",
            today=TODAY,
            source_urls=(own, guessed),
            contact_url=own,
            origin="directory",
        ),
        in_directory=True,
    )
    ai = make_opportunity(
        type=OppType.LAB,
        title="Reamegraim lab",
        today=TODAY,
        source_urls=(guessed,),
        contact_url=guessed,
        origin="ai",
    )
    for perm in ([directory, ai], [ai, directory]):
        (out,) = merge_duplicates(perm)
        assert (out.id, out.contact_url) == (directory.id, own)


def test_preferred_copy_without_a_contact_page_keeps_the_merged_one() -> None:
    url = "https://x.uchicago.edu/p"
    directory = replace(
        make_opportunity(
            type=OppType.LAB, title="A", id="a", today=TODAY, source_urls=(url,), origin="directory"
        ),
        in_directory=True,
    )
    ai = make_opportunity(
        type=OppType.LAB,
        title="A",
        id="b",
        today=TODAY,
        source_urls=(url,),
        contact_url=url,
        origin="ai",
    )
    for perm in ([directory, ai], [ai, directory]):
        (out,) = merge_duplicates(perm)
        assert (out.id, out.contact_url) == ("a", url)


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_saved_copy_label_needs_every_copy_saved(first: bool, second: bool, expected: bool) -> None:
    day = date(2026, 12, 16)
    m = merge_duplicates(
        [
            mk(source_snapshot=day, saved_copy=first),
            mk(source_snapshot=day, saved_copy=second),
        ]
    )
    assert m[0].saved_copy is expected


# ---- official sources that disagree on a deadline ------------------------------------------

CCRF_COMMONS = (
    "https://ccrf.uchicago.edu/office-undergraduate-research/commons-summer-inquiry-grants"
)
KEY_DATES = "https://careers.example.edu/research/key-dates/"


def _commons(source: str, day: int, kind: DeadlineKind, quote: str) -> Opportunity:
    return opp(
        id=make_id("Commons", key_url=CCRF_COMMONS),
        type=OppType.FUNDING,
        title="Commons Summer",
        source_urls=(CCRF_COMMONS,),
        sources=(source,),
        deadline=date(2027, 1, day),
        deadline_kind=kind,
        evidence_quote=quote,
    )


def test_disagreeing_sources_keep_the_earlier_date_unconfirmed_and_both_claims() -> None:
    ccrf = _commons(
        "ai-discovery", 28, DeadlineKind.UNCONFIRMED, "Priority deadline: January 28, 2027"
    )
    table = _commons("Key dates", 26, DeadlineKind.REAL, "Priority Deadline: January 26, 2027")
    for pair in ([ccrf, table], [table, ccrf]):
        [m] = merge_duplicates(pair, today=TODAY)
        assert m.deadline == date(2027, 1, 26)
        assert m.deadline_kind is DeadlineKind.UNCONFIRMED
        assert m.evidence_quote == "Priority Deadline: January 26, 2027"
        assert m.deadline_claims == (
            DeadlineClaim(
                date(2027, 1, 26),
                DeadlineKind.REAL,
                table.evidence_quote,
                CCRF_COMMONS,
                "Key dates",
            ),
            DeadlineClaim(
                date(2027, 1, 28),
                DeadlineKind.UNCONFIRMED,
                ccrf.evidence_quote,
                CCRF_COMMONS,
                "ai-discovery",
            ),
        )


def test_agreeing_sources_store_no_claims() -> None:
    a = _commons("A", 26, DeadlineKind.REAL, "a")
    b = _commons("B", 26, DeadlineKind.UNCONFIRMED, "b")
    [m] = merge_duplicates([b, a], today=TODAY)
    assert m.deadline_kind is DeadlineKind.REAL and m.deadline_claims == ()


def test_a_passed_claim_loses_to_an_upcoming_one_but_is_shown() -> None:
    old = _commons("Old page", 5, DeadlineKind.REAL, "old")
    new = replace(_commons("New page", 9, DeadlineKind.REAL, "new"), deadline=date(2027, 2, 9))
    [m] = merge_duplicates([replace(old, deadline=date(2026, 1, 5)), new], today=TODAY)
    assert m.deadline == date(2027, 2, 9) and m.deadline_kind is DeadlineKind.UNCONFIRMED
    assert len(m.deadline_claims) == 2
    # without today the earliest claim is the safe one
    [n] = merge_duplicates([replace(old, deadline=date(2026, 1, 5)), new])
    assert n.deadline == date(2026, 1, 5)


def test_existing_claims_carry_into_a_further_merge() -> None:
    a = _commons("A", 26, DeadlineKind.REAL, "a")
    b = _commons("B", 28, DeadlineKind.REAL, "b")
    c = _commons("C", 27, DeadlineKind.REAL, "c")
    [m] = merge_duplicates([a, b, c], today=TODAY)
    assert [c.source for c in m.deadline_claims] == ["A", "C", "B"]
    assert m.deadline == date(2027, 1, 26)


def test_events_and_placeholders_never_make_claims() -> None:
    a = replace(_commons("A", 26, DeadlineKind.REAL, "a"), type=OppType.EVENT)
    b = replace(_commons("B", 26, DeadlineKind.PLACEHOLDER, "b"), deadline=date(2027, 1, 27))
    assert merge_duplicates([a, b], today=TODAY)[0].deadline_claims == ()


def test_refresh_deadline_updates_one_sources_claim() -> None:
    ccrf = _commons("ai-discovery", 28, DeadlineKind.UNCONFIRMED, "ccrf")
    table = _commons("Key dates", 26, DeadlineKind.REAL, "table")
    [merged] = merge_duplicates([table, ccrf], today=TODAY)
    # the table now agrees with CCRF: the conflict is gone
    again = _commons("Key dates", 28, DeadlineKind.REAL, "table again")
    agreed = refresh_deadline(merged, again, TODAY)
    assert agreed.deadline == date(2027, 1, 28) and agreed.deadline_claims == ()
    assert agreed.deadline_kind is DeadlineKind.REAL and agreed.evidence_quote == "table again"
    # the table moves earlier still: still a conflict, the earliest wins
    earlier = _commons("Key dates", 25, DeadlineKind.REAL, "earlier")
    still = refresh_deadline(merged, earlier, TODAY)
    assert still.deadline == date(2027, 1, 25) and still.deadline_kind is DeadlineKind.UNCONFIRMED
    assert {c.source for c in still.deadline_claims} == {"ai-discovery", "Key dates"}
    # an item without claims simply takes the fresh deadline
    plain = refresh_deadline(table, earlier, TODAY)
    assert (plain.deadline, plain.evidence_quote) == (date(2027, 1, 25), "earlier")


# ---- duplicates by normalized title -----------------------------------------------------------

NEURO = "https://neuroscience.uchicago.edu"
TRSH_PAGE = f"{NEURO}/training-ropes-and-sails-new-harbor-keepers"


def _program(title: str, url: str, origin: str, **kw: object) -> Opportunity:
    return replace(
        make_opportunity(
            type=OppType.FUNDING,
            title=title,
            today=TODAY,
            source_urls=(url,),
            key_url=url,
            origin=origin,
            sources=(origin,),
        ),
        **kw,  # type: ignore[arg-type]
    )


def test_same_program_under_two_titles_on_one_site_merges_and_keeps_the_other_id() -> None:
    parsed = _program(
        "TRAINING IN ROPES AND SAILS FOR NEW HARBOR KEEPERS",
        TRSH_PAGE,
        "parser",
        deadline=date(2027, 2, 23),
        deadline_kind=DeadlineKind.REAL,
    )
    ai = _program(
        "Undergraduate Training Program in Ropes and Sails for New Harbor Keepers (TRSH)",
        f"{NEURO}/training-program-ropes-and-sails-new-harbor-keepers",
        "ai",
        restrictions=("1st–3rd years",),
    )
    for pair in ([parsed, ai], [ai, parsed]):
        [m] = merge_duplicates(pair, today=TODAY)
        assert m.id == parsed.id and m.title == parsed.title  # the parsed copy names it
        assert m.former_ids == (ai.id,)
        assert m.deadline == date(2027, 2, 23) and m.restrictions == ("1st–3rd years",)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # one significant word is too little to call two programs the same
        (
            ("UChicago REU", "https://physics.uchicago.edu/x"),
            ("Math REU", "https://physics.uchicago.edu/y"),
        ),
        # equal titles on different sites are different programs
        (
            ("Summer Research Fellowship", "https://cs.uchicago.edu/f"),
            ("Summer Research Fellowship", "https://physics.uchicago.edu/f"),
        ),
    ],
)
def test_titles_alone_do_not_merge_across_sites_or_on_one_word(
    a: tuple[str, str], b: tuple[str, str]
) -> None:
    items = [_program(*a, "ai"), _program(*b, "ai")]
    assert len(merge_duplicates(items, today=TODAY)) == 2


def test_labs_and_events_never_merge_by_title() -> None:
    talk: dict[str, object] = {
        "type": OppType.EVENT,
        "deadline": date(2027, 1, 5),
        "deadline_kind": DeadlineKind.REAL,
    }
    one = _program("Quantum Colloquium Series", "https://pme.uchicago.edu/a", "ai", **talk)
    two = _program("Quantum Colloquium Series", "https://pme.uchicago.edu/b", "ai", **talk)
    assert len(merge_duplicates([one, two])) == 2
    lab1 = _program("Azra Example Lab Group", "https://cs.uchicago.edu/a", "ai", type=OppType.LAB)
    lab2 = _program("Azra Example Lab Group", "https://cs.uchicago.edu/b", "ai", type=OppType.LAB)
    assert len(merge_duplicates([lab1, lab2])) == 2


def test_merged_copies_keep_their_own_former_ids() -> None:
    a = _program(
        "Tarwyk Prize Summer Stipend", "https://physics.uchicago.edu/a", "ai", former_ids=("old1",)
    )
    b = _program(
        "Tarwyk Prize Summer Stipend",
        "https://physics.uchicago.edu/b",
        "parser",
        former_ids=("old2",),
    )
    [m] = merge_duplicates([a, b])
    assert m.id == b.id and set(m.former_ids) == {"old1", "old2", a.id}


def test_merged_copies_keep_their_merged_ids() -> None:
    a = _program("Azra Example", "https://cs.uchicago.edu/a", "ai", type=OppType.LAB)
    b = _program("Azra Example", "https://cs.uchicago.edu/a", "directory", type=OppType.LAB)
    a, b = replace(a, merged_ids=("dup1",)), replace(b, merged_ids=("dup2", b.id))
    [m] = merge_duplicates([a, b])
    assert m.id == b.id and m.merged_ids == ("dup1", "dup2")


def test_the_sites_own_name_in_a_title_is_ignored_on_that_site() -> None:
    table = _program(
        "CCRF Commons Summer Inquiry Grants",
        "https://ccrf.uchicago.edu/office-undergraduate-research/commons-summer",
        "parser",
    )
    ai = _program(
        "Commons Summer Inquiry Grants",
        "https://ccrf.uchicago.edu/undergraduate-research/commons-summer",
        "ai",
    )
    academic_year = _program("Commons Inquiry Grants", "https://ccrf.uchicago.edu/commons", "ai")
    out = merge_duplicates([table, ai, academic_year], today=TODAY)
    assert [m.title for m in out] == [table.title, academic_year.title]


def test_a_specific_title_matches_across_sites() -> None:
    title = "R.J. Vance Undergraduate Summer Research Fellowship"
    psd = _program(title, "https://physicalsciences.uchicago.edu/rj-vance", "ai")
    ca = _program(title, "https://careeradvancement.uchicago.edu/rj-vance", "parser")
    [m] = merge_duplicates([psd, ca], today=TODAY)
    assert m.id == ca.id and m.former_ids == (psd.id,)


def test_each_source_keeps_only_its_own_safe_date() -> None:
    priority = _commons("ai-discovery", 28, DeadlineKind.UNCONFIRMED, "priority")
    final = replace(
        _commons("ai-discovery", 1, DeadlineKind.UNCONFIRMED, "final"), deadline=date(2027, 4, 22)
    )
    table = _commons("Key dates", 26, DeadlineKind.REAL, "table")
    [m] = merge_duplicates([final, priority, table], today=TODAY)
    assert [(c.source, c.deadline) for c in m.deadline_claims] == [
        ("Key dates", date(2027, 1, 26)),
        ("ai-discovery", date(2027, 1, 28)),  # its final deadline is not a disagreement
    ]


# ---- review fixes: qualifiers, deadlines and former ids ---------------------------------------


def test_qualified_titles_of_distinct_programs_stay_apart() -> None:
    year = _program(
        "Commons Inquiry Grants (Academic Year)",
        "https://ccrf.uchicago.edu/a",
        "ai",
    )
    summer = _program("Commons Inquiry Grants (Summer)", "https://ccrf.uchicago.edu/s", "ai")
    assert len(merge_duplicates([year, summer], today=TODAY)) == 2
    # an acronym in parentheses is only a label: still the same program
    tksq = _program("Training in Knots and Signals (TKSQ)", f"{NEURO}/a", "ai")
    plain = _program("Training in Knots and Signals", f"{NEURO}/b", "parser")
    assert len(merge_duplicates([tksq, plain], today=TODAY)) == 1


def test_title_merges_need_compatible_deadlines() -> None:
    def grant(url: str, origin: str, when: date | None) -> Opportunity:
        kind = DeadlineKind.NONE if when is None else DeadlineKind.REAL
        return _program(
            "Tarwyk Prize Summer Stipend", url, origin, deadline=when, deadline_kind=kind
        )

    a = grant("https://physics.uchicago.edu/a", "ai", date(2027, 1, 10))
    far = grant("https://physics.uchicago.edu/b", "parser", date(2027, 4, 15))
    near = grant("https://physics.uchicago.edu/c", "parser", date(2027, 1, 20))
    undated = grant("https://physics.uchicago.edu/d", "parser", None)
    assert len(merge_duplicates([a, far], today=TODAY)) == 2  # different cycles or programs
    assert len(merge_duplicates([a, near], today=TODAY)) == 1  # within 14 days: a disagreement
    assert len(merge_duplicates([a, undated], today=TODAY)) == 1
    # the same page always merges, whatever the dates (that is one program's page)
    same_page = replace(far, source_urls=a.source_urls, id=a.id + "x")
    assert len(merge_duplicates([a, same_page], today=TODAY)) == 1


def test_the_newest_former_ids_are_kept_when_trimming() -> None:
    old = tuple(f"old{n:02d}" for n in range(20))
    a = _program(
        "Tarwyk Prize Summer Stipend", "https://physics.uchicago.edu/a", "ai", former_ids=old
    )
    b = _program("Tarwyk Prize Summer Stipend", "https://physics.uchicago.edu/b", "parser")
    [m] = merge_duplicates([a, b])
    assert m.former_ids[0] == a.id  # this run's copy first
    assert len(m.former_ids) == 16 and m.former_ids[1:] == old[:15]


def test_refresh_without_a_date_keeps_the_other_sources_date() -> None:
    ccrf = _commons("ai-discovery", 28, DeadlineKind.UNCONFIRMED, "ccrf")
    table = _commons("Key dates", 26, DeadlineKind.REAL, "table")
    later = _commons("Program page", 27, DeadlineKind.REAL, "page")
    [merged] = merge_duplicates([table, later, ccrf], today=TODAY)
    blank = replace(
        _commons("Key dates", 26, DeadlineKind.REAL, "x"),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
    )
    out = refresh_deadline(merged, blank, TODAY)
    assert (out.deadline, out.deadline_kind, out.evidence_quote) == (
        date(2027, 1, 27),
        DeadlineKind.REAL,
        "page",
    )
    assert out.deadline_claims == ()


def test_refresh_after_a_program_page_filled_the_deadline() -> None:
    listing = replace(
        _commons("Fellowships", 26, DeadlineKind.REAL, "x"),
        deadline=None,
        deadline_kind=DeadlineKind.NONE,
        evidence_quote=None,
    )
    page = DeadlineClaim(
        date(2027, 2, 2), DeadlineKind.REAL, "apply by", "https://p", "program pages"
    )
    filled = replace(
        listing,
        deadline=page.deadline,
        deadline_kind=page.kind,
        evidence_quote=page.quote,
        deadline_claims=(page,),
    )
    assert refresh_deadline(filled, listing, TODAY) == filled
    # the listing now states a different date: the two disagree, and the program page's date
    # is shown (a page read is trusted over a listing), unconfirmed, with both kept
    dated = _commons("Fellowships", 26, DeadlineKind.REAL, "listing")
    out = refresh_deadline(filled, dated, TODAY)
    assert out.deadline == date(2027, 2, 2) and out.deadline_kind is DeadlineKind.UNCONFIRMED
    assert [c.source for c in out.deadline_claims] == ["Fellowships", "program pages"]


def _reu(org: str | None, url: str, **kw: object) -> Opportunity:
    title = "REU Site: Example Applied Mathematics"
    return opp(
        id=make_id(title, key_url=url),
        type=OppType.POSITION,
        title=title,
        source_urls=(url,),
        organisation=org,
        **kw,
    )


def test_same_title_at_different_institutions_never_merges_by_title() -> None:
    north = _reu("Example State University-North", "https://nsf.example/show?AWD_ID=9000003")
    south = _reu("Example Polytechnic University-South", "https://reu.example.edu/")
    assert len(merge_duplicates([north, south], today=TODAY)) == 2


def test_same_title_with_different_nsf_award_ids_never_merges_by_title() -> None:
    a = _reu(None, "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000003")
    b = _reu(None, "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000008")
    assert len(merge_duplicates([a, b], today=TODAY)) == 2


def test_same_title_same_institution_still_merges_by_title() -> None:
    a = _reu("Example State University-North", "https://a.example/reu")
    b = _reu("Example State University, North", "https://b.example/reu")
    c = _reu(None, "https://c.example/reu")
    assert len(merge_duplicates([a, b, c], today=TODAY)) == 1


def test_same_title_same_institution_new_award_number_is_a_renewal_and_merges() -> None:
    org = "Regents of Example State University - Riverside"
    a = _reu(org, "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000005")
    b = _reu(org, "https://www.nsf.gov/awardsearch/show-award?AWD_ID=9000010")
    assert len(merge_duplicates([a, b], today=TODAY)) == 1
