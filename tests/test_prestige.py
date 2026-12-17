"""Prestige index: a transparent weighted sum of percentile components, never touching fit."""

import math
from dataclasses import replace
from datetime import date

import pytest

from atelier.enrich.prestige import (
    PROFESSOR_WEIGHTS,
    PROGRAM_WEIGHTS,
    apply_prestige,
    ordinal,
    percentile,
    program_amount,
    program_scope,
    selectivity_quote,
    title_rank,
)
from atelier.models import (
    Enrichment,
    Grant,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    make_opportunity,
)

TODAY = date(2026, 12, 17)


def prof(
    name: str,
    *,
    h: int | None = None,
    cites: int | None = None,
    grants: tuple[int | None, ...] | None = None,
    awards: int | None = None,
    title: str | None = None,
    score: float = 0.5,
) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_url=f"https://cs.example.edu/{name.lower().replace(' ', '-')}",
    )
    extras = None
    if h is not None or cites is not None or grants is not None:
        extras = Enrichment(
            h_index=h,
            citations=cites,
            grants=tuple(
                Grant("NSF", f"g{n}", a, date(2028, 1, 1), f"https://nsf.example/{n}")
                for n, a in enumerate(grants or ())
            ),
            grants_checked=grants is not None,
        )
    profile = None
    if awards is not None or title is not None:
        profile = LabProfile(
            lab_url=None,
            summary=None,
            own_words=None,
            own_words_url=None,
            tags=(),
            undergrad_quote=None,
            undergrad_quote_url=None,
            undergrad_policy="not_mentioned",
            strict_rule_quote=None,
            strict_rule_url=None,
            checked=TODAY,
            title=Quote(title, "https://cs.example.edu/t") if title else None,
            awards=tuple(
                Quote(f"Prize {n}", "https://cs.example.edu/a") for n in range(awards or 0)
            ),
        )
    return replace(item, extras=extras, profile=profile, score=score)


def parts(item: Opportunity) -> dict[str, tuple[float, str]]:
    assert item.extras is not None
    return {name: (value, text) for name, value, text in item.extras.prestige_parts}


def test_weights_match_the_ruling() -> None:
    assert dict(PROFESSOR_WEIGHTS) == {
        "citations": 0.30,
        "h-index": 0.25,
        "grants": 0.20,
        "awards": 0.15,
        "title": 0.10,
    }
    assert dict(PROGRAM_WEIGHTS) == {"amount": 0.5, "scope": 0.3, "selectivity": 0.2}
    assert math.isclose(sum(w for _, w in PROFESSOR_WEIGHTS), 1.0)
    assert math.isclose(sum(w for _, w in PROGRAM_WEIGHTS), 1.0)


def test_percentile_and_ordinal() -> None:
    pop = [0, 10, 20, 20, 40]
    assert percentile(40, pop) == 1.0
    assert percentile(20, pop) == 0.8
    assert percentile(10, pop) == 0.4
    assert percentile(0, pop) == 0.0  # a zero earns nothing
    assert percentile(5, []) == 0.0
    assert [ordinal(n) for n in (0, 1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 91, 100, 101, 111)] == [
        "0th", "1st", "2nd", "3rd", "4th", "11th", "12th", "13th",
        "21st", "22nd", "23rd", "91st", "100th", "101st", "111th",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("title", "value", "label"),
    [
        ("Professor of Computer Science", 1.0, "full"),
        ("Ezra Example Distinguished Service Professor", 1.0, "full"),
        ("Associate Professor, Physics", 0.6, "associate"),
        ("Assistant Professor of Statistics", 0.3, "assistant"),
        ("Research Assistant Professor", 0.3, "assistant"),
        ("Professor Emeritus", 0.0, "other"),
        ("Visiting Professor", 0.0, "other"),
        ("Instructional Professor", 0.0, "other"),
        ("Senior Lecturer", 0.0, "other"),
        (None, 0.0, None),
    ],
)
def test_title_rank(title: str | None, value: float, label: str | None) -> None:
    assert title_rank(title) == (value, label)


def test_professor_prestige_sums_parts_and_shows_values() -> None:
    star = prof(
        "Azra Star", h=40, cites=10000, grants=(300000, 200000), awards=2, title="Professor"
    )
    mid = prof("Zach Mid", h=20, cites=5000, grants=(None,), awards=0, title="Associate Professor")
    low = prof("Cy Lewis", h=10, cites=100, grants=(), awards=1, title="Assistant Professor")
    bare = prof("Dee Bare")
    event = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY)
    out = apply_prestige([star, mid, low, bare, event])
    s, m, lo, b = (o.extras for o in out[:4])
    assert s is not None and m is not None and lo is not None and b is not None
    assert out[4] == event

    assert s.prestige == 1.0
    assert parts(out[0]) == {
        "citations": (0.3, "10,000 citations (100th pct)"),
        "h-index": (0.25, "h-index 40 (100th pct)"),
        "grants": (0.2, "2 active grants, $500,000 (100th pct)"),
        "awards": (0.15, "2 verified awards (100th pct)"),
        "title": (0.1, "Professor (full)"),
    }
    assert parts(out[1])["grants"] == (0.0, "1 active grants, amount unknown (0th pct)")
    assert parts(out[1])["awards"] == (0.0, "0 verified awards (0th pct)")
    assert parts(out[1])["title"] == (0.06, "Associate Professor (associate)")
    assert parts(out[2])["citations"] == (0.1, "100 citations (33rd pct)")
    assert parts(out[2])["grants"] == (0.0, "no active grants (0th pct)")
    for item in out[:4]:
        assert item.extras is not None and item.extras.prestige is not None
        total = sum(v for _, v, _ in item.extras.prestige_parts)
        assert math.isclose(total, item.extras.prestige, abs_tol=1e-9)
        assert [p[0] for p in item.extras.prestige_parts] == [n for n, _ in PROFESSOR_WEIGHTS]

    assert b.prestige == 0.0
    assert all(text == "no data" and value == 0.0 for _, value, text in b.prestige_parts)
    # the verified title and awards are copied into extras
    assert s.title == "Professor" and len(s.awards) == 2
    assert b.title is None and b.awards == ()


def test_prestige_never_changes_fit_or_order() -> None:
    people = [
        prof("Azra Star", h=40, cites=9, score=0.1),
        prof("Zach Mid", h=1, cites=1, score=0.9),
    ]
    out = apply_prestige(people)
    assert [o.score for o in out] == [0.1, 0.9]
    assert [o.id for o in out] == [p.id for p in people]
    assert [o.why_match for o in out] == [p.why_match for p in people]


def test_unchecked_grants_are_no_data_even_with_other_stats() -> None:
    only_stats = replace(prof("Azra Star"), extras=Enrichment(h_index=3, citations=None))
    (out,) = apply_prestige([only_stats])
    got = parts(out)
    assert got["grants"] == (0.0, "no data")
    assert got["citations"] == (0.0, "no data")
    assert got["h-index"] == (0.25, "h-index 3 (100th pct)")


def program(
    title: str, quote: str | None, url: str = "https://college.uchicago.edu/p"
) -> Opportunity:
    return make_opportunity(
        type=OppType.FUNDING,
        title=title,
        today=TODAY,
        source_urls=(url,),
        evidence_quote=quote,
    )


OFF = "https://x.example.org/"


@pytest.mark.parametrize(
    "quote",
    [
        "Interns work at Argonne National Laboratory for ten weeks.",
        "Hosted at Fermi National Accelerator Laboratory.",
        "Funded by the National Science Foundation.",
        "Supported by the National Institutes of Health.",
        "A national laboratory internship.",
        "A national fellowship.",
    ],
)
def test_named_national_entities_are_not_national_scope(quote: str) -> None:
    assert program_scope(program("Internship", quote, OFF)) is None


@pytest.mark.parametrize(
    "quote",
    [
        "Open to students nationwide.",
        "Students from any U.S. institution may apply.",
        "Undergraduates at any accredited college or university are eligible.",
        "This is a national competition.",
        "A nationally competitive fellowship at Argonne National Laboratory.",
    ],
)
def test_positive_national_cues(quote: str) -> None:
    assert program_scope(program("Internship", quote, OFF)) == "national"


@pytest.mark.parametrize(
    "quote",
    [
        "Funded by the National Science Foundation, open to UChicago College students.",
        (
            "Open only to University of Chicago undergraduates; supported by the NIH and "
            "the National Institutes of Health nationwide network."
        ),
        "For current UChicago students working at Argonne National Laboratory.",
    ],
)
def test_explicit_campus_signal_wins(quote: str) -> None:
    assert program_scope(program("Internship", quote, OFF)) == "campus"


@pytest.mark.parametrize(
    "quote",
    [
        "Open to college students nationwide.",
        "Open to college students from any U.S. institution.",
        "College students from any U.S. institution may apply.",
        "Open to College students nationwide.",  # a College cue without UChicago loses
        "The College's students and students from any U.S. institution are eligible.",
    ],
)
def test_national_cue_beats_a_campus_cue_without_uchicago(quote: str) -> None:
    assert program_scope(program("Summer program", quote, OFF)) == "national"


@pytest.mark.parametrize(
    "quote",
    [
        "Open to college students.",  # generic, lower case: no campus signal
        "Many college students apply.",
    ],
)
def test_generic_college_students_is_not_a_campus_cue(quote: str) -> None:
    assert program_scope(program("Summer program", quote, OFF)) is None


@pytest.mark.parametrize(
    "quote",
    [
        "Open to students in the College.",
        "For College students at UChicago.",
        "Only UChicago College students may apply; recruited nationwide.",
        "For University of Chicago undergraduates from any U.S. institution background.",
    ],
)
def test_campus_cues_naming_uchicago_or_the_college(quote: str) -> None:
    assert program_scope(program("Summer program", quote, OFF)) == "campus"


@pytest.mark.parametrize("quote", ["12 awards are made each year.", "There are 4 fellowships."])
def test_bare_award_counts_are_not_selective(quote: str) -> None:
    assert selectivity_quote(program("Fellowship", quote)) is None


def test_national_cue_beats_an_incidental_campus_mention() -> None:
    quote = "Students from any U.S. institution spend the summer at the University of Chicago."
    assert program_scope(program("REU", quote)) == "national"


@pytest.mark.parametrize(
    "quote",
    [
        "We offer a competitive salary.",
        "A highly competitive stipend is provided.",
        "Competitive pay and benefits.",
        "Very competitive compensation and wages.",
        "We offer highly competitive hourly pay.",
        "A very competitive annual stipend.",
    ],
)
def test_pay_phrasing_is_not_selectivity(quote: str) -> None:
    assert selectivity_quote(program("RA job", quote)) is None


@pytest.mark.parametrize(
    "quote",
    [
        "The acceptance rate is about 8%.",
        "Selection is highly competitive selection among applicants.",
        "Admission is through a competitive selection process.",
        "12 awards are awarded each year.",
        "Fellows are selected for one of 12 awards.",
        "Only 3 awards out of 200 applications.",
        "12 awards are made through a competitive process.",
        "The program is selective.",
        "The program is highly competitive.",
    ],
)
def test_selection_cues_count(quote: str) -> None:
    assert selectivity_quote(program("Fellowship", quote)) is not None


@pytest.mark.parametrize(
    ("quote", "amount"),
    [
        ("A $1.5 million center grant.", 1_500_000),
        ("Total funding of $1.5M over five years.", 1_500_000),
        ("Up to $2 thousand for travel.", 2000),
        ("A $7.5K stipend.", 7500),
        ("Awards of $12,500.50 each.", 12500),
        ("$5 more for printing.", 5),
        ("A $3m budget.", 3_000_000),
    ],
)
def test_amount_suffixes(quote: str, amount: int) -> None:
    assert program_amount(program("Fund", quote)) == amount


def test_program_facts_from_verified_quote_and_data() -> None:
    assert (
        program_amount(program("A", "Fellows receive a $5,000 stipend and $1.5k for travel"))
        == 5000
    )
    assert program_amount(program("A", "Award of $6k.")) == 6000
    assert program_amount(program("A", "No money mentioned")) is None
    assert program_amount(program("A", None)) is None
    assert program_scope(program("A", "Open to students nationwide")) == "national"
    assert (
        program_scope(program("A national competition for undergraduates", None, OFF)) == "national"
    )
    assert program_scope(program("A", "For College students", "https://x.example.org/")) == "campus"
    assert program_scope(program("A", None)) == "campus"  # listed only on uchicago.edu
    assert program_scope(program("A", None, "https://x.example.org/")) is None
    assert selectivity_quote(program("A", "Only 10 fellows are selected each year.")) is not None
    assert selectivity_quote(program("A", "The program is highly competitive.")) is not None
    assert selectivity_quote(program("A", "About 5% of applicants are admitted.")) is not None
    assert selectivity_quote(program("A", "Apply by March 1.")) is None
    assert selectivity_quote(program("A", None)) is None


def test_program_prestige() -> None:
    big = program("Big", "A $10,000 award open to students nationwide; highly competitive.")
    small = program("Small", "A $2,000 award for College students.")
    nothing = program("None", None, "https://x.example.org/")
    position = replace(program("RA", "Pays $500.", "https://x.example.org/"), type=OppType.POSITION)
    lab = prof("Azra Star")
    out = apply_prestige([big, small, nothing, position, lab])
    assert parts(out[0]) == {
        "amount": (0.5, "$10,000 (100th pct)"),
        "scope": (0.3, "national"),
        "selectivity": (0.2, '"highly competitive"'),
    }
    assert out[0].extras is not None and out[0].extras.prestige == 1.0
    assert parts(out[1]) == {
        "amount": (0.3333, "$2,000 (67th pct)"),
        "scope": (0.12, "campus"),
        "selectivity": (0.0, "no data"),
    }
    assert parts(out[2]) == {
        "amount": (0.0, "no data"),
        "scope": (0.0, "no data"),
        "selectivity": (0.0, "no data"),
    }
    assert parts(out[3])["amount"] == (0.1667, "$500 (33rd pct)")
    for item in out[:4]:
        assert item.extras is not None and item.extras.prestige is not None
        total = sum(v for _, v, _ in item.extras.prestige_parts)
        assert math.isclose(total, item.extras.prestige, abs_tol=1e-9)
    assert parts(out[4])["title"] == (0.0, "no data")


def test_deterministic() -> None:
    people = [prof(f"P{n}", h=n, cites=n * 3, grants=(n * 1000,), awards=n % 3) for n in range(8)]
    assert apply_prestige(people) == apply_prestige(list(people))


def test_a_large_collaboration_profile_does_not_lead_on_citations() -> None:
    big = prof("Dee Collab", h=200, cites=185_000)
    assert big.extras is not None
    big = replace(big, extras=replace(big.extras, large_collab=True))
    solo = prof("Eve Solo", h=60, cites=9_000)
    small = prof("Fay Small", h=20, cites=1_000)
    out = {i.title: i.extras for i in apply_prestige([big, solo, small])}
    collab, top = out["Dee Collab"], out["Eve Solo"]
    assert collab is not None and top is not None
    parts = {name: (value, text) for name, value, text in collab.prestige_parts}
    assert parts["h-index"] == (0.0, "h-index 200 (large-collaboration author lists; not counted)")
    assert parts["citations"] == (
        0.0,
        "185,000 citations (large-collaboration author lists; not counted)",
    )
    # left out of the populations too: the solo author is now the top of both
    solo_parts = {name: text for name, _, text in top.prestige_parts}
    assert solo_parts["h-index"] == "h-index 60 (100th pct)"
    assert solo_parts["citations"] == "9,000 citations (100th pct)"
    assert collab.prestige is not None and top.prestige is not None
    assert collab.prestige < top.prestige
