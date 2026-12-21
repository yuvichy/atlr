"""The "open to a first-year" score and the perks, from the program's own words (atelier.assess)."""

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from atelier import assess
from atelier.models import (
    DeadlineKind,
    Fact,
    OppType,
    PageReading,
    Perk,
    Standing,
    make_opportunity,
)

TODAY = date(2026, 12, 21)


def standing(text: str, first: str = "unclear", quote: str | None = None) -> Standing | None:
    return assess.code_standing([s for s in text.split("|")], first, quote)


# ---- standing -----------------------------------------------------------------------------


def test_class_years_decide_first() -> None:
    got = standing("Seniors only.", "yes", "Open to first- and second-year students.")
    assert got is not None and got.score == 5 and got.quote.startswith("Open to first")
    got = standing("Open to all undergraduates.", "no", "Open to juniors and seniors.")
    assert got is not None and got.score == 1


@pytest.mark.parametrize(
    "sentence",
    [
        "This track is for senior harbor professionals.",
        "PhD students only.",
        "The program is open only to doctoral candidates.",
        "Applicants must have completed a bachelor's degree.",
        "Applicants must have graduated by June.",
        "We welcome mid-career engineers.",
        "Rising seniors only.",
        "This fellowship is for postdoctoral researchers.",
        "Applicants need at least 4 years of work experience in the field.",
        "This track is for PhD students, postdocs, and staff researchers with similar experience.",
    ],
)
def test_exclusions_score_one(sentence: str) -> None:
    got = standing(sentence)
    assert got is not None and got.score == 1, sentence
    assert got.quote and got.quote in sentence


@pytest.mark.parametrize(
    "sentence",
    [
        "Juniors and seniors are strongly preferred.",
        "Preference is given to rising seniors.",
        "Designed for advanced undergraduates.",
        "Open to PhD students and exceptional undergraduates.",
        "Prior research experience is required.",
        "Applicants should have 2 years of coding experience.",
        "For early-career researchers.",
        "Graduate students are welcome.",
        "For PhD students, postdocs, and staff researchers with similar experience.",
    ],
)
def test_long_shots_score_two(sentence: str) -> None:
    got = standing(sentence)
    assert got is not None and got.score == 2, sentence


def test_open_to_first_years_and_undergraduates() -> None:
    got = standing("First-year students are encouraged to apply.")
    assert got is not None and got.score == 5
    got = standing("Open to students of all years.")
    assert got is not None and got.score == 5
    got = standing("The program is open to undergraduate students.")
    assert got is not None and got.score == 4
    assert standing("We study ecology.") is None


def test_negated_requirements_are_not_long_shots() -> None:
    got = standing("No prior experience is required.|Open to undergraduates.")
    assert got is not None and got.score == 4


def test_the_most_restrictive_sentence_wins() -> None:
    got = standing("Open to undergraduates.|PhD students only.")
    assert got is not None and got.score == 1


def test_first_year_from_standing() -> None:
    assert assess.first_year_from(Standing(5, "r", "q", "code")) == "yes"
    assert assess.first_year_from(Standing(4, "r", "q", "code")) == "yes"
    assert assess.first_year_from(Standing(3, "r", "q", "code")) == "unclear"
    assert assess.first_year_from(Standing(2, "r", "q", "code")) == "unclear"
    assert assess.first_year_from(Standing(1, "r", "q", "code")) == "no"


PAGE = (
    "This program is for senior harbor professionals. Undergraduates of all years may "
    "attend the public talks. Travel and lodging are covered for all fellows. "
    "Fellows receive a $5,000 stipend. Each team gets $1,000 in AWS credits."
)


def test_validate_standing_keeps_a_quoted_score_in_its_direction() -> None:
    quote = "This program is for senior harbor professionals."
    raw = {"score": 1, "reason": "For senior pros, see https://x.y", "quote": quote}
    got = assess.validate_standing(raw, PAGE)
    assert got == Standing(1, "For senior pros, see", quote, "ai")


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"score": 6, "reason": "r", "quote": "Fellows receive a $5,000 stipend."},
        {"score": True, "reason": "r", "quote": "Fellows receive a $5,000 stipend."},
        {"score": 5, "reason": "r", "quote": "not on the page"},
        {"score": 5, "reason": "r", "quote": "Fellows receive a $5,000 stipend."},  # no year
        {"score": 4, "reason": "   ", "quote": "Fellows receive a $5,000 stipend."},
        {"score": 4, "reason": 3, "quote": "Fellows receive a $5,000 stipend."},
    ],
)
def test_validate_standing_drops_bad_answers(raw: Any) -> None:
    assert assess.validate_standing(raw, PAGE) is None


def test_clean_reason_is_cut_to_one_short_line() -> None:
    long = "word " * 60
    got = assess.clean_reason(long)
    assert got is not None and len(got) == assess.MAX_REASON and got.endswith("\u2026")
    assert assess.clean_reason("mail me@x.org") == "mail"


# ---- perks --------------------------------------------------------------------------------


def kinds(text: str) -> dict[str, Perk]:
    return {p.kind: p for p in assess.code_perks(text.split("|"))}


def test_code_perks_reads_each_kind_with_amounts() -> None:
    found = kinds(
        "Travel and lodging are covered for all fellows.|Fellows receive a $5,000 stipend."
        "|Each team gets $1,000 in AWS credits.|Winners receive $10,000 in prizes."
        "|Registration fees are waived for students.|A laptop is provided."
        "|Housing is provided on campus."
    )
    assert found["travel"].value == "full"
    assert found["stipend"].amount == "$5,000"
    assert found["credits"].provider == "AWS" and found["credits"].amount == "$1,000"
    assert found["prize"].amount == "$10,000"
    assert "fee_waiver" in found and "equipment" in found and "housing" in found
    assert all(p.by == "code" for p in found.values())


@pytest.mark.parametrize(
    ("sentence", "value"),
    [
        ("Travel grants of up to $500 are available.", "partial"),
        ("We offer travel support to accepted students.", "partial"),
        ("Partial travel reimbursement may be available.", "partial"),
        ("All travel costs are fully covered.", "full"),
        ("The program covers airfare.", "partial"),
        ("This is an all-expenses-paid trip.", "full"),
        ("Travel is not covered.", "none"),
        ("Participants are responsible for their own travel.", "none"),
    ],
)
def test_travel_values(sentence: str, value: str) -> None:
    assert kinds(sentence)["travel"].value == value


def test_negations_and_course_credit_are_not_perks() -> None:
    found = kinds(
        "This is an unpaid stipend-free volunteer role.|Students earn course credit for compute."
        "|Housing is not provided.|No travel subsidy is included."
    )
    assert "stipend" not in found
    assert "credits" not in found
    assert "housing" not in found
    assert found.get("travel") is None or found["travel"].value == "none"


def test_hourly_pay_and_currency() -> None:
    assert kinds("Interns are paid $20/hour.")["stipend"].amount == "$20/hour"
    assert kinds("A stipend of \u00a33,000 is paid.")["stipend"].amount == "\u00a33,000"
    assert kinds("A stipend of 3000 USD.")["stipend"].amount == "3000 USD"


def test_long_sentences_are_clipped_to_a_substring() -> None:
    sentence = "word " * 120 + "Fellows receive a stipend of $4,000. " + "word " * 120
    perk = kinds(sentence)["stipend"]
    assert perk.quote in sentence and len(perk.quote) <= assess.QUOTE_LIMIT + 10


def test_clip_short_and_edges() -> None:
    assert assess.clip(" short ", 1, 3) == "short"
    text = "a" * 400
    assert assess.clip(text, 0, 5) == text[:152].strip() or len(assess.clip(text, 0, 5)) <= 300


def test_validate_perks() -> None:
    raw = [
        {
            "kind": "travel",
            "value": "full",
            "quote": "Travel and lodging are covered for all fellows.",
        },
        {
            "kind": "travel",
            "value": "partial",
            "quote": "Travel and lodging are covered for all fellows.",
        },
        {"kind": "stipend", "amount": "$5,000", "quote": "Fellows receive a $5,000 stipend."},
        {
            "kind": "credits",
            "amount": "$9",
            "provider": "AWS",
            "quote": "Each team gets $1,000 in AWS credits.",
        },
        {"kind": "housing", "quote": "Fellows receive a $5,000 stipend."},  # wrong kind
        {"kind": "prize", "quote": "not on the page $1"},
        {"kind": "rocket", "quote": "Fellows receive a $5,000 stipend."},
        {
            "kind": "travel",
            "value": "lots",
            "quote": "Travel and lodging are covered for all fellows.",
        },
        "junk",
    ]
    got = {p.kind: p for p in assess.validate_perks(raw, PAGE)}
    assert set(got) == {"travel", "stipend", "credits"}
    assert got["travel"].value == "full" and got["travel"].by == "ai"
    assert got["stipend"].amount == "$5,000"
    assert got["credits"].amount is None and got["credits"].provider == "AWS"
    assert assess.validate_perks("nope", PAGE) == []
    assert assess.validate_perks([{"kind": "travel", "value": "bad", "quote": PAGE}], PAGE) == []
    course = "Students earn course credit."
    assert assess.validate_perks([{"kind": "credits", "quote": course}], course) == []


def test_merge_perks_prefers_code_and_funded() -> None:
    code = [Perk("stipend", "q", "code")]
    ai = [Perk("stipend", "q2", "ai"), Perk("credits", "q3", "ai")]
    merged = assess.merge_perks(code, ai)
    assert [(p.kind, p.by) for p in merged] == [("stipend", "code"), ("credits", "ai")]
    assert assess.funded(merged)
    assert not assess.funded(
        [Perk("travel", "q", "code", value="none"), Perk("prize", "q", "code")]
    )


# ---- the assessment -----------------------------------------------------------------------


def opp(**kw: Any) -> Any:
    base = make_opportunity(
        type=OppType.POSITION,
        title="Fellowship",
        today=TODAY,
        source_urls=("https://example.org/f",),
        origin="catalogue",
        deadline=date(2027, 1, 10),
        deadline_kind=DeadlineKind.REAL,
    )
    return replace(base, **kw)


def test_assess_from_a_page_reading() -> None:
    reading = PageReading(
        TODAY,
        "https://example.org/f",
        date(2027, 1, 10),
        "Due January 10, 11:59 PM AoE.",
        "code",
        facts=(Fact("citizenship", "US citizens", "Applicants must be US citizens.", "code"),),
        deadline_at="2027-01-10T23:59:00-12:00",
        deadline_text="Due January 10, 11:59 PM AoE.",
        deadline_note="11:59 PM AoE (UTC-12), as stated",
        standing=Standing(4, "open to undergraduates", "Open to undergraduates.", "code"),
        perks=(Perk("travel", "Travel is covered.", "code", value="full"),),
    )
    got = assess.assess(opp(), reading)
    assert got.open_score == 4 and got.open_label == "likely open"
    assert got.deadline_at == "2027-01-10T23:59:00-12:00"
    assert got.deadline_note and got.deadline_text
    assert got.citizenship == "US citizens"
    assert got.funded and got.provenance == "page" and got.confidence == "high"
    assert got.source_url == "https://example.org/f"


def test_assess_drops_an_instant_for_another_date_and_rates_ai_medium() -> None:
    reading = PageReading(
        TODAY,
        "https://example.org/f",
        date(2027, 2, 1),
        "Due Feb 1 at 5 pm ET.",
        "ai",
        deadline_at="2027-02-01T17:00:00-05:00",
        deadline_note="5:00 PM ET, as stated",
    )
    got = assess.assess(opp(), reading)
    assert got.deadline_at is None and got.deadline_note is None
    assert got.confidence == "medium"
    assert got.open_score == 3 and got.open_by == "catalogue"
    ai_standing = replace(reading, deadline_by="code", standing=Standing(2, "r", "q", "ai"))
    assert assess.assess(opp(), ai_standing).confidence == "medium"


def test_assess_page_read_with_no_evidence_is_low_confidence() -> None:
    bare = PageReading(TODAY, "https://example.org/f")
    assert assess.assess(opp(), bare).confidence == "low"
    unquoted = replace(bare, standing=Standing(3, "not stated", None, "code"))
    assert assess.assess(opp(), unquoted).confidence == "low"
    dated = replace(
        bare, deadline=date(2027, 2, 1), deadline_quote="Due Feb 1.", deadline_by="code"
    )
    assert assess.assess(opp(), dated).confidence == "high"
    quoted = replace(bare, standing=Standing(4, "r", "Open to undergraduates.", "code"))
    assert assess.assess(opp(), quoted).confidence == "high"


def test_assess_web_reading_is_low_confidence_and_names_its_source() -> None:
    reading = PageReading(
        TODAY,
        "https://example.org/f",
        provenance="web-fetch (Claude)",
        source_url="https://moved.example.org/f",
    )
    got = assess.assess(opp(), reading)
    assert got.confidence == "low" and got.provenance == "web-fetch (Claude)"
    assert got.source_url == "https://moved.example.org/f"


@pytest.mark.parametrize(
    ("official", "shown"),
    [
        ("https://www.example.org/apply", "https://www.example.org/apply"),
        ("https://evil.example.net/f", "https://example.org/f"),
        ("https://example.org.evil.net/f", "https://example.org/f"),
        ("https://[::1/broken", "https://example.org/f"),
    ],
)
def test_assess_shows_the_official_url_only_on_the_items_host(official: str, shown: str) -> None:
    reading = PageReading(
        TODAY, "https://example.org/f", provenance="web-fetch (Claude)", source_url=official
    )
    assert assess.assess(opp(), reading).source_url == shown


def test_assess_unreadable_and_catalogue_only() -> None:
    reading = PageReading(TODAY, "https://example.org/f", unreadable="HTTP 403")
    got = assess.assess(opp(first_year="no"), reading)
    assert got.unreadable == "HTTP 403" and got.provenance == "catalogue"
    assert got.open_score == 1 and got.confidence == "low" and got.source_url is None
    got = assess.assess(opp(first_year="yes"), None)
    assert got.open_score == 4 and got.open_by == "catalogue"
    got = assess.assess(opp(first_year="yes", eligibility="Open to students of all years."), None)
    assert got.open_score == 5
    got = assess.assess(opp(first_year="unclear", eligibility="PhD students only."), None)
    assert got.open_score == 1 and got.open_quote == "PhD students only."
    got = assess.assess(opp(first_year=None), None)
    assert got.open_score == 3 and got.open_reason == assess.NOT_STATED
    assert not got.funded and got.perks == ()


def test_no_standing_overrides_a_curated_yes_or_no() -> None:
    page = PageReading(TODAY, "https://example.org/f", standing=Standing(2, "r", "q", "ai"))
    got = assess.assess(opp(first_year="yes"), page)
    assert got.open_score == 4 and got.open_by == "catalogue"
    agree = PageReading(TODAY, "https://example.org/f", standing=Standing(5, "r", "q", "ai"))
    assert assess.assess(opp(first_year="yes"), agree).open_score == 5
    code = PageReading(TODAY, "https://example.org/f", standing=Standing(1, "r", "q", "code"))
    got = assess.assess(opp(first_year="yes"), code)
    assert got.open_score == 4 and got.open_by == "catalogue"
    yes = PageReading(TODAY, "https://example.org/f", standing=Standing(5, "r", "q", "code"))
    assert assess.assess(opp(first_year="no"), yes).open_score == 1


@pytest.mark.parametrize(
    "sentence",
    [
        "Graduate students and undergraduates are welcome to apply.",
        "Undergraduate and graduate students may apply.",
        (
            "Applicants must hold a bachelor's degree or be currently enrolled in an "
            "undergraduate program."
        ),
        "Our mentors include senior researchers at leading labs.",
        "Past fellows have gone on to mid-career roles in policy.",
    ],
)
def test_sentences_that_do_not_shut_out_first_years(sentence: str) -> None:
    got = assess.code_standing([sentence], "unclear", None)
    assert got is None or got.score >= 3


@pytest.mark.parametrize(
    "sentence",
    [
        "The fellowship is open to senior researchers in industry.",
        "Applicants should be mid-career professionals.",
        "Eligible applicants are senior engineers.",
    ],
)
def test_senior_and_mid_career_still_exclude_when_about_applicants(sentence: str) -> None:
    got = assess.code_standing([sentence], "unclear", None)
    assert got is not None and got.score == 1


# ---- perks from the item's own text -------------------------------------------------------


def values(perks: Any) -> dict[str, str | None]:
    return {p.kind: p.value for p in perks}


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (
            "Fellowship · Twelve months, full time. - $5,150/month stipend - Free housing, travel\u2026",
            {"stipend": None, "housing": None, "travel": "full"},
        ),
        (
            "A nine-week optics fellowship, paid; $5,300 stipend, housing, travel.",
            {"stipend": None, "housing": None, "travel": "partial"},
        ),
        (
            "Meals and housing are free, with a $5,650 stipend plus travel support.",
            {"stipend": None, "housing": None, "travel": "partial"},
        ),
        ("Weekly pay of $615, with housing and travel reimbursement too.", None),
        (
            "Housing and meals provided to the whole crew; travel reimbursed up to USD 640.",
            {"housing": None, "travel": "partial"},
        ),
        ("A seven-week paid research program on soil microbes.", {"stipend": None}),
        (
            "A night of kites; travel stipends for some of the builders.",
            {"travel": "partial"},
        ),
        ("Pays $4,100 plus city housing.", {"stipend": None, "housing": None}),
        (
            "Travel reimbursement is offered, though the budget is limited.",
            {"travel": "partial"},
        ),
        ("Housing and travel covered for the tide track.", {"housing": None, "travel": "full"}),
        ("The organizer pays hotel and airfare for every accepted volunteer (no per diem).", None),
        ("A monthly allowance of EUR 1,950 for housing and travel.", None),
        ("Stipend for an unpaid season at the mill.", {"stipend": None}),
        ("A funded four-week research program.", {"stipend": None}),
        ("Fully funded example-science research fellowship.", {"travel": "full", "stipend": None}),
    ],
)
def test_text_perks_reads_funding_in_the_items_text(
    text: str, want: dict[str, str | None] | None
) -> None:
    got = assess.text_perks(opp(description=text))
    assert assess.funded(got), text
    if want is not None:
        assert values(got) == want, text
    for perk in got:
        assert perk.by == "catalogue" and perk.quote and perk.quote in text


@pytest.mark.parametrize(
    "text",
    [
        "Fee of EUR 1,730; travel and a room not included; no scholarships.",
        "The course is free; rooms and travel are not covered.",
        "Participants pay their own travel.",
        "Remote · Unpaid · Over this course, you will read.",
        "No stipend; help with costs might be arranged on request.",
        "Stipend not listed. Stipend amount not stated.",
        "Residency with salary $90K-$140K plus benefits.",
        "Example Org · Lisbon · \u20ac4,800 per month · As staff, you will support fellows.",
        "Sadly we cannot provide housing or transportation.",
        "This time: travel grants only for islanders who live and work here.",
        "Travel grants are linked but not described here.",
        "Money for the kites of a club; stipends for graduate sailors only.",
        "Undergraduate sailors are not eligible for a stipend.",
        "Airfare is not listed; budget for it.",
        "Cost: $1,315 tuition + $45 boat fee + $380 sail fee; aid for those who need it.",
        "A paying job at $54,500 - $60,000. Coordinate scheduling, travel, expenses.",
        "College students aged 18+; no travel reimbursement.",
        "Free entry and one lunch; no travel or housing.",
        "Self-funded research program with mentors.",
        "Paid internships at the pier in Duluth, all in person.",
        "Example training, then a 9-month paid full-time trainee program.",
        "Office role: bookkeeping, invoices, travel bookings and event logistics.",
        "Stipend and length are not on the official page (a listing site says: none).",
        "Nothing here about travel grants or volunteer passes.",
        "Sailors might be invited to talk about a paid post.",
        "Mentors nominate a student without much paid research experience.",
    ],
)
def test_text_perks_negatives_and_salaries_are_not_funded(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert not assess.funded(got), (text, got)


def test_text_perks_marks_travel_none_and_a_stated_grant_beats_it() -> None:
    got = assess.text_perks(opp(eligibility="Participants pay their own travel."))
    assert values(got) == {"travel": "none"}
    both = "Helpers attend at no charge but get no travel funding; a separate travel grant."
    got = assess.text_perks(opp(description=both))
    assert values(got)["travel"] == "partial" and assess.funded(got)


def test_text_perks_housing_must_be_given_not_just_available() -> None:
    got = assess.text_perks(opp(description="A $4,880 stipend is paid, with housing available."))
    assert values(got) == {"stipend": None}
    assert got[0].amount == "$4,880"


def test_text_perks_reads_every_field_and_other_kinds() -> None:
    got = assess.text_perks(
        opp(
            description="Lead a campus club; $3,250 stipend plus compute credits for members.",
            cadence="Notes: airfare, lodging and daily meals covered.",
            evidence_quote=None,
            eligibility=None,
        )
    )
    assert set(values(got)) == {"stipend", "credits", "travel", "housing"}
    assert assess.text_perks(opp(description=None, eligibility=None)) == ()


def test_assess_fills_perks_from_text_when_the_reading_does_not_decide() -> None:
    item = opp(description="$5,425 stipend plus housing and travel.")
    got = assess.assess(item, None)
    assert got.funded and {p.kind for p in got.perks} == {"stipend", "housing", "travel"}
    assert all(p.by == "catalogue" for p in got.perks)
    empty = PageReading(TODAY, "https://example.org/f")
    assert assess.assess(item, empty).funded
    # the page reading's own perk wins for its kind; the text fills the kinds it lacks
    denies = replace(empty, perks=(Perk("travel", "Travel is not covered.", "code", value="none"),))
    got = assess.assess(item, denies)
    assert values(got.perks) == {"travel": "none", "stipend": None, "housing": None}
    assert got.perks[0].by == "code" and got.funded
    unreadable = replace(empty, unreadable="HTTP 403")
    assert assess.assess(item, unreadable).funded


# ---- standing from the item's own text ----------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "score"),
    [
        (
            {
                "eligibility": (
                    "Only for Example College sailors beyond their first year; "
                    "prerequisite: one knot course. Cost: $1,315 tuition."
                )
            },
            1,
        ),
        (
            {
                "eligibility": (
                    "Must be 'a student of the second or a later year outside Example Land' "
                    "(page, via summary); any nationality."
                )
            },
            1,
        ),
        (
            {
                "eligibility": (
                    "Second- or third-years on the day they sign up (unclear for a "
                    "late-year first-year); must be a US citizen or PR, 18+."
                )
            },
            2,  # the entry doubts its own limit: a stretch, not a no
        ),
        (
            {
                "description": (
                    "One-on-one mentored projects in example topology. For PhD "
                    "students, postdocs, and staff researchers with similar experience."
                ),
                "eligibility": "Entry bar: High; In person; Full-time; Example City, USA & Example Town, UK",
            },
            2,  # no applicant cue: a long shot
        ),
        ({"restrictions": ("1st\u20133rd years", "1st, 2nd, and 3rd years")}, 5),
        ({"restrictions": ("not open to: 1st years",)}, 2),  # a tag alone is never a no
        ({"description": "Open to all undergraduates of any class year."}, 5),
    ],
)
def test_standing_from_the_items_text_when_it_would_be_unclear(
    fields: dict[str, Any], score: int
) -> None:
    got = assess.assess(opp(first_year="unclear", **fields), None)
    assert got.open_score == score, fields
    assert got.open_by == "catalogue" and got.open_quote


def test_the_items_own_words_beat_a_misread_class_year_tag() -> None:
    item = opp(
        first_year=None,
        eligibility="Only for Example College sailors beyond their first year.",
        restrictions=("1st years",),
    )
    got = assess.assess(item, None)
    assert got.open_score == 1 and "beyond their first year" in (got.open_quote or "")


def test_a_curated_first_year_still_wins_over_the_text() -> None:
    text = "Only for Example College sailors beyond their first year."
    assert assess.assess(opp(first_year="yes", eligibility=text), None).open_score == 4
    tags = ("1st\u20133rd years",)
    assert assess.assess(opp(first_year="no", restrictions=tags), None).open_score == 1


@pytest.mark.parametrize(
    "description",
    [
        "Graduate students and undergraduates are welcome to apply.",
        "Applicants must hold a bachelor's degree or be currently enrolled in a program.",
        "Our mentors include senior researchers at leading labs.",
        "Past fellows have gone on to mid-career roles in policy.",
        "In this fellowship you join a small team that a senior researcher leads.",
        "Grants of $380 for faculty-led kite building in autumn and winter.",
        "Modest grants each term for projects a professor supervises.",
        "Pays undergraduate students $17 an hour / graduate students $19 an hour.",
    ],
)
def test_description_text_does_not_shut_out_first_years(description: str) -> None:
    got = assess.assess(opp(first_year=None, description=description), None)
    assert got.open_score >= 3


def test_text_standing_fills_an_unclear_reading_but_not_a_decided_one() -> None:
    tags = ("1st\u20133rd years",)
    unclear = PageReading(TODAY, "https://example.org/f", standing=Standing(3, "r", "q", "ai"))
    assert assess.assess(opp(restrictions=tags), unclear).open_score == 5
    decided = replace(unclear, standing=Standing(2, "r", "q", "code"))
    assert assess.assess(opp(restrictions=tags), decided).open_score == 2
    assert assess.assess(opp(restrictions=("US citizens",)), None).open_score == 3


@pytest.mark.parametrize(
    "eligibility",
    [
        "Any enrolled undergraduate who has taken an optics course; first-years not addressed.",
        "Students in any degree programme, bachelor's to doctoral; page does not mention first-years.",
        "Generally not first-years; see the host list.",
        "The official page gives no year of study; a blog suggests 2nd/3rd-years.",
        "Usually second-years and above (recalled).",
        "First- and second-years; the 2028 page wants the Class of 2030 (excludes the Class of 2031).",
    ],
)
def test_notes_about_what_a_page_does_not_say_decide_nothing(eligibility: str) -> None:
    assert assess.assess(opp(first_year=None, eligibility=eligibility), None).open_score == 3


def test_first_years_only_in_exceptional_cases_is_a_long_shot() -> None:
    text = (
        "Second- and third-years by rule; first-years taken only in "
        "exceptional cases (with a research record)."
    )
    got = assess.assess(opp(first_year=None, eligibility=text), None)
    assert got.open_score == 2 and "exceptional" in (got.open_quote or "")


def test_assess_times_the_deadline_from_the_items_own_evidence() -> None:
    cadence = (
        "Deadline evidence (read 2026-12-20): Online forms close on January 10, 2027 at 4:00pm ET."
    )
    got = assess.assess(opp(cadence=cadence), None)
    assert got.deadline_at == "2027-01-10T16:00:00-05:00"
    assert got.deadline_text == "Online forms close on January 10, 2027 at 4:00pm ET."
    assert got.deadline_note == "4:00 PM ET, as stated"
    # a page reading that read no time leaves the item's own words to time it
    untimed = PageReading(
        TODAY,
        "https://example.org/f",
        date(2027, 1, 10),
        "Due January 10.",
        "code",
        deadline_note="no time of day stated; date only",
    )
    assert assess.assess(opp(cadence=cadence), untimed).deadline_at == got.deadline_at
    # a time the reading read wins
    timed = replace(
        untimed,
        deadline_at="2027-01-10T23:59:00-12:00",
        deadline_text="Due January 10, 11:59 PM AoE.",
        deadline_note="11:59 PM AoE (UTC-12), as stated",
    )
    assert assess.assess(opp(cadence=cadence), timed).deadline_at == "2027-01-10T23:59:00-12:00"
    # a date-only note from the text shows only when the reading has none
    zoneless = opp(evidence_quote="Due 11:59 PM January 10, 2027.")
    assert "no time zone" in (assess.assess(zoneless, None).deadline_note or "")
    assert assess.assess(zoneless, untimed).deadline_note == "no time of day stated; date only"
    assert assess.assess(opp(cadence=cadence, deadline=None), None).deadline_at is None


def test_text_perks_paid_dues_do_not_make_travel_full() -> None:
    text = (
        "'Only crews and judges are eligible for travel funding, once they "
        "have paid the dues of the boat club'."
    )
    assert values(assess.text_perks(opp(eligibility=text))) == {"travel": "partial"}


def test_the_readings_own_quote_is_never_timed_from_the_items_text() -> None:
    quote = "Alpha Fellowship applications are due January 10, 2027, 9:00 AM ET."
    hub = PageReading(TODAY, "https://example.org/hub", date(2027, 1, 10), quote, "code")
    assert assess.assess(opp(evidence_quote=quote), hub).deadline_at is None
    assert assess.assess(opp(evidence_quote=quote), None).deadline_at is not None
    unread = replace(hub, unreadable="HTTP 403")
    assert assess.assess(opp(evidence_quote=quote), unread).deadline_at is None


# ---- review fixes: only curated words decide -------------------------------------------------


def test_a_class_year_tag_a_page_reading_added_is_not_the_catalogues() -> None:
    # apply_reading merged the reader's own class-year fact into restrictions; the reader left
    # the standing undecided, so the tag must not turn into a catalogue "no"
    fact = Fact("years", "4th years", "Seniors may apply.", "ai")
    reading = PageReading(TODAY, "https://example.org/f", facts=(fact,))
    item = opp(first_year=None, restrictions=("4th years",))
    assert assess.assess(item, reading).open_score == 3


def test_class_year_tags_on_a_non_catalogue_item_decide_nothing() -> None:
    item = opp(first_year=None, restrictions=("2nd\u20134th years",), origin="ai")
    assert assess.assess(item, None).open_score == 3
    assert assess.assess(replace(item, origin="parser"), None).open_score == 3


def test_a_tag_alone_never_makes_a_no() -> None:
    got = assess.assess(opp(first_year=None, restrictions=("2nd\u20134th years",)), None)
    assert got.open_score == 2 and got.open_quote == "2nd\u20134th years"
    # a sentence that says so still does
    text = "Open to juniors and seniors."
    got = assess.assess(
        opp(first_year=None, eligibility=text, restrictions=("3rd–4th years",)), None
    )
    assert got.open_score == 1


def test_an_ai_items_own_words_never_make_a_no() -> None:
    item = opp(first_year=None, eligibility="Open to juniors and seniors.", origin="ai")
    assert assess.assess(item, None).open_score == 2


def test_every_class_word_in_a_list_counts() -> None:
    text = "Open to a Freshman OR Sophomore OR Junior OR Senior at any college."
    assert assess.assess(opp(first_year=None, eligibility=text), None).open_score == 5


@pytest.mark.parametrize(
    "eligibility",
    [
        "Sophomores and juniors only (unclear whether a rising sophomore counts).",
        ("Second- or third-years when they apply (unclear for a late-year first-year)."),
        "Juniors and seniors; unsure whether first-years may count.",
    ],
)
def test_a_class_year_limit_the_entry_doubts_is_a_stretch_not_a_no(eligibility: str) -> None:
    got = assess.assess(opp(first_year=None, eligibility=eligibility), None)
    assert got.open_score == 2 and got.open_by == "catalogue"


@pytest.mark.parametrize(
    ("description", "score"),
    [
        ("Meant for graduate students, junior staff and working professionals.", 2),
        ("For master's students and postdocs.", 2),
        # no applicant cue: a long shot, not a no
        ("For PhD students, postdocs, and staff researchers with similar experience.", 2),
        ("This program is for PhD students and postdocs.", 1),
        ("This program is for PhD students and postdocs. Undergraduates are eligible too.", 2),
    ],
)
def test_a_phd_and_postdoc_list_is_a_no_only_when_it_says_who_applies(
    description: str, score: int
) -> None:
    assert assess.assess(opp(first_year=None, description=description), None).open_score == score


@pytest.mark.parametrize(
    "text",
    [
        "Tuition is $4,000, which includes housing.",
        "Program fee of $3,500 covers housing.",
        "Participants handle their own travel and housing, with a $450 program fee.",
        "Students cover their own travel costs.",
        "Students pay for housing and travel.",
        "Fellows travel to Berkeley to work with mentors.",
        "Travel is at the student's own expense.",
        "Paid research internship at a national lab.",
        "Paid data/ML/firmware internships in Toronto.",
        "A paid summer internship at a DOE lab for undergraduates.",
    ],
)
def test_text_perks_more_negatives_and_wages_are_not_funded(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert not assess.funded(got), (text, got)


def test_text_perks_a_denied_travel_beside_given_housing() -> None:
    text = "Transportation to Chicago is the student's responsibility, with housing provided."
    got = values(assess.text_perks(opp(description=text)))
    assert got.get("travel") in (None, "none") and "housing" in got
    for text in ("Travel expenses are covered.", "The program pays for housing and travel."):
        assert assess.funded(assess.text_perks(opp(description=text))), text
    assert assess.funded(assess.text_perks(opp(description="No fee; housing is covered.")))


def test_text_perks_and_timing_read_a_long_text_quickly() -> None:
    import time

    start = time.monotonic()
    assess.text_perks(opp(description="travel " * 5000, eligibility="stipend $1 " * 5000))
    assert time.monotonic() - start < 2


def test_only_a_catalogue_items_evidence_quote_is_timed() -> None:
    quote = "Applications are due January 10, 2027 at 5:00 PM ET."
    assert assess.assess(opp(evidence_quote=quote), None).deadline_at is not None
    assert assess.assess(opp(evidence_quote=quote, origin="ai"), None).deadline_at is None
    cadence = f"Deadline evidence (read 2026-12-20): {quote}"
    assert assess.assess(opp(cadence=cadence, origin="ai"), None).deadline_at is not None


@pytest.mark.parametrize(
    "text",
    [
        "The $5,000 cost includes housing and meals.",
        "A $2,000 charge covers housing.",
        "Housing is included in the $3,000 program fee.",
        "Housing and travel are included in the program fee.",
        "Housing costs $1,200, paid by participants.",
        "Travel and lodging are covered by the registration fee.",
        "Paid lab, ML and firmware internships.",
        "Paid research work in a lab.",
        "Paid research employment.",
    ],
)
def test_text_perks_what_the_applicant_pays_for_and_wages_are_not_funded(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert not assess.funded(got), (text, got)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Tuition, housing and travel are covered by the fellowship.", {"housing", "travel"}),
        ("Tuition and housing are fully covered.", {"housing"}),
        ("Registration fees, housing and travel are covered.", {"housing", "travel"}),
        (
            "Conference fees, lodging and airfare are covered for all scholars.",
            {"housing", "travel"},
        ),
        ("Boat fees and accommodation are covered by the harbor.", {"housing"}),
        ("All fees, housing and meals are included.", {"housing"}),
        ("No program fee; housing and travel are covered.", {"housing", "travel"}),
        ("Housing costs are covered by the program.", {"housing"}),
        ("Housing is provided free of charge, which covers all nights.", {"housing"}),
    ],
)
def test_text_perks_a_fee_in_a_list_of_things_paid_for_is_no_denial(
    text: str, want: set[str]
) -> None:
    got = values(assess.text_perks(opp(description=text)))
    assert want <= set(got), (text, got)


@pytest.mark.parametrize(
    "text",
    [
        "A few builders may get a travel stipend for part of the way.",
        "Apply early for travel support.",
        "Students may apply for travel grants.",
    ],
)
def test_text_perks_travel_help_one_may_get_is_partial(text: str) -> None:
    assert values(assess.text_perks(opp(description=text))).get("travel") == "partial", text


def test_text_perks_travel_one_may_need_to_pay_is_no_perk() -> None:
    for text in ("Students may need to cover travel.", "Travel may not be covered."):
        assert values(assess.text_perks(opp(description=text))).get("travel") != "partial", text


@pytest.mark.parametrize(
    "eligibility",
    [
        "Open to sophomores and juniors (unsure about first-years).",
        "Sophomores and juniors may join (first-years: unclear).",
    ],
)
def test_text_standing_a_doubting_aside_on_first_years_is_a_long_shot(eligibility: str) -> None:
    got = assess.assess(opp(first_year=None, eligibility=eligibility), None)
    assert got.open_score == 2, got


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Airfare and lodging are paid by the Harbor Scholarship.", {"housing", "travel"}),
        ("Housing and travel are paid for by the internship program.", {"housing", "travel"}),
        ("Housing is paid by the Scholars Program.", {"housing"}),
        ("Travel and housing are paid for by the fellowship.", {"housing", "travel"}),
        ("Round-trip airfare and housing paid for by the Fellowship.", {"housing", "travel"}),
    ],
)
def test_text_perks_paid_by_a_fellowship_is_no_fee(text: str, want: set[str]) -> None:
    got = values(assess.text_perks(opp(description=text)))
    assert want <= set(got), (text, got)


@pytest.mark.parametrize(
    "text",
    [
        "Participants cannot apply for travel support.",
        "Students cannot apply for travel grants.",
        "International students are not able to apply for travel funding.",
        "You may not apply for travel support.",
        "Graduate students may apply for travel support; undergraduates may not.",
        "Sailors may apply for travel funding from their home institution.",
        "Students may apply for a travel grant from their home university.",
        "Applicants who need help may apply for travel scholarships offered by other organizations.",
        "Travel is not funded, but students can apply for travel grants elsewhere.",
        # what the applicant pays for, with the perk inside it
        "Fee: $500 (includes housing).",
        "Program fee $500 (covers housing).",
        "Fees: $2,000, including housing.",
        "Cost: $4,500 including housing and travel.",
        "Participants pay $3,000, which covers housing and meals.",
        "A $1,000 deposit covers housing.",
        "The program is $4,500 and includes housing.",
        "Housing included with tuition.",
        "$4,500 tuition; housing included.",
        "Tuition: $4,500; housing included.",
    ],
)
def test_text_perks_help_denied_elsewhere_or_paid_for_is_not_funded(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert not assess.funded(got), (text, got)


@pytest.mark.parametrize(
    "text",
    [
        "Small grants for odd inventions, with a Travel for Kite Makers track",
        "Students may apply for travel grants.",
    ],
)
def test_text_perks_a_grant_programs_travel_track_is_partial_travel(text: str) -> None:
    assert values(assess.text_perks(opp(description=text))).get("travel") == "partial", text


@pytest.mark.parametrize(
    "eligibility",
    [
        "Open to first-years (unverified).",
        "First-year undergraduates are eligible (unclear).",
        "Open to every class year, also freshmen (not stated on the page; inferred).",
        "Open to undergraduates of all years (unverified for 2027).",
    ],
)
def test_text_standing_a_claim_the_entry_doubts_scores_no_more_than_unsure(
    eligibility: str,
) -> None:
    got = assess._text_standing(opp(first_year=None, eligibility=eligibility), None)
    assert got is not None and got.score == 3, got
    assert got.quote is not None and got.quote in eligibility  # verbatim, aside and all
    assert "(" in got.quote


def test_text_standing_an_aside_doubting_something_else_leaves_the_limit() -> None:
    text = "Open only to juniors and seniors (stipend amount unclear)."
    got = assess._text_standing(opp(first_year=None, eligibility=text), None)
    assert got is not None and got.score == 1 and got.quote == text, got
    text = "Open only to juniors and seniors (unverified)."
    got = assess._text_standing(opp(first_year=None, eligibility=text), None)
    assert got is not None and got.score == 2 and got.quote == text, got
    assert "class-year limit" in got.reason and "doubts" not in got.reason


@pytest.mark.parametrize(
    ("text", "want"),
    [
        # a small fee the applicant pays buys nothing the item gives
        ("Application fee: $25. Housing and round-trip airfare provided.", {"housing", "travel"}),
        ("Application fee of $35; housing and travel included.", {"housing", "travel"}),
        ("$75 registration fee. Lodging and airfare included.", {"housing", "travel"}),
        ("Conference registration fee: $0. Housing and travel provided.", {"housing", "travel"}),
        (
            "Housing, meals and travel provided. Optional excursions cost $50.",
            {"housing", "travel"},
        ),
        ("Students pay a $200 lab fee; housing and travel are provided.", {"housing", "travel"}),
        ("Program fee: $0. Housing and travel provided.", {"housing", "travel"}),
        ("$1,200 housing fee; travel covered.", {"travel"}),
        (
            "The default ticket price is $450; limited travel support is available to those who qualify.",
            {"travel"},
        ),
        # a price beside a funder's word is the perk's worth
        ("Travel that costs $2,000 per student is fully covered by the grant.", {"travel"}),
        ("Housing (normally costs $1,200 per month) is provided free.", {"housing"}),
        # a weekly stipend beside the perk is no price of it
        ("Placeholder camp; $575/week, plus a cabin, housing and meals.", {"housing"}),
        ("$660/week plus free housing and travel up to $430.", {"housing", "travel"}),
        ("$720/week plus $210/week for housing; travel up to $880.", {"housing", "travel"}),
        # the program pays, from no one else
        ("Fellows may apply for travel support from the program.", {"travel"}),
        ("Undergraduates and PhD students can apply for travel funding.", {"travel"}),
    ],
)
def test_text_perks_a_small_or_named_fee_leaves_the_perks(text: str, want: set[str]) -> None:
    got = values(assess.text_perks(opp(description=text)))
    assert want <= set(got) and all(got[k] != "none" for k in want), (text, got)


@pytest.mark.parametrize(
    "text",
    [
        # a price for housing or travel is a cost
        "Housing is $1,200 per month.",
        "On-campus housing: $3,000 for the summer.",
        "Room and board: $2,400.",
        "Dorm rooms are $45/night.",
        "Students contribute $1,500 toward housing.",
        "The program charges $2,000 for housing and meals.",
        "Airfare is approximately $800 round-trip.",
        # a fee that may buy the perk still needs a funder's word
        "Program fee: $3,000. Housing and travel included.",
        # travel one may apply for from someone else, or rarely gets
        "Students may apply for travel support from the Wayfarer program.",
        "Students may apply for travel grants from the American Physical Society.",
        "Students may apply for travel funding, but it is rarely granted to undergraduates.",
        "Students can apply for travel grants through their dean's office.",
        "Students should apply for travel funding from their advisors.",
        # a travel track that is a topic, not a grant for travel
        "Grants for projects in the Arts track, the Science track and a Travel writing track.",
    ],
)
def test_text_perks_a_price_or_someone_elses_help_is_not_funded(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert not assess.funded(got), (text, got)


def test_catalogue_standing_a_hedged_sentence_decides_nothing() -> None:
    text = (
        "For 'a handful of college students'; the page sets no citizenship or year-of-study"
        " rule. Unclear if first-years may apply."
    )
    got = assess.assess(opp(first_year="unclear", eligibility=text), None)
    assert got.open_score == 3, got


@pytest.mark.parametrize(
    ("text", "want"),
    [
        # a denial that governs a whole list of things: none of them is given
        ("The page has no mention of boats, housing or travel support.", set()),
        ("No dates, eligibility rules or travel funding appear in this listing.", set()),
        ("Old note: no lodging, travel, or pay stated.", set()),
        ("Visa, boots, housing and flights are not covered.", set()),
        ("Whether lodging, meals or flights are funded is not stated here.", set()),
        (
            "Covers the entry and hotel nights; not flights, boats or meals.",
            {"housing"},
        ),
        # the applicant or someone else pays
        ("Travel to and from the pier is mostly self-paid.", set()),
        ("Participants must pay for their own flights and most meals.", set()),
        (
            "Boat fees and travel are paid by each team, not the harbor.",
            set(),
        ),
        (
            (
                "Example FAQ: 'The host provides lodging.' 'Travel costs to and from the"
                " region are self-funded by each attendee.'"
            ),
            {"housing"},
        ),
        # travel that is a duty, or that the text says nothing about paying for
        (
            "Housing is not travel, and nobody says anything about covering the way there.",
            set(),
        ),
        (
            "The job includes travel to other harbors, but what is paid was not verified.",
            set(),
        ),
        (
            "The page never states that flights are paid, so any travel cover is only inferred.",
            set(),
        ),
        # housing on top of a fee is a cost
        ("There is a fee ($1,800-2,300 plus housing), but need-based scholarships exist.", set()),
    ],
)
def test_text_perks_a_denied_list_or_someone_elses_cost_gives_nothing(
    text: str, want: set[str]
) -> None:
    got = assess.text_perks(opp(description=text))
    given = {p.kind for p in got if p.kind in ("housing", "travel") and p.value != "none"}
    assert given == want, (text, got)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (
            "Fees waived; free lodging and a daily food allowance.",
            {"housing": None},
        ),
        ("Twelve seats; fees waived; a travel grant of up to EUR 900.", {"travel": "partial"}),
        (
            "Housing and food provided, plus a $400 travel stipend (partial: anything over $400 is not covered).",
            {"housing": None, "travel": "partial"},
        ),
        (
            "Free travel allowance, plus campus housing and meals (amounts not given).",
            {"travel": "partial"},
        ),
        ("Return airfare, accommodation and meals are covered, though visa fees are not.", None),
    ],
)
def test_text_perks_a_denial_of_something_else_leaves_the_perk(
    text: str, want: dict[str, str | None] | None
) -> None:
    got = assess.text_perks(opp(description=text))
    assert assess.funded(got), (text, got)
    if want is not None:
        assert values(got) == want, (text, got)


def test_text_perks_a_segment_that_doubts_itself_claims_nothing() -> None:
    # conservative: a doubt outside an aside drops the whole segment (docs/known-limits.md)
    got = assess.text_perks(opp(description="Funding: a 'tiny stipend', the sum not stated."))
    assert values(got) == {}
    got = assess.text_perks(opp(description="$580 stipend and free housing, travel not mentioned."))
    assert values(got) == {}
    # the same doubt in its own ";" clause leaves the rest
    text = "$580 stipend and free housing; travel not mentioned."
    assert values(assess.text_perks(opp(description=text))) == {"stipend": None, "housing": None}


def test_text_perks_a_denied_list_ends_at_a_conjunction() -> None:
    text = "Says the whole trip is paid yet names no airfare or hotels, so travel is partial."
    assert values(assess.text_perks(opp(description=text))) == {"travel": "partial"}


def test_text_perks_reads_a_long_list_quickly() -> None:
    import time

    start = time.monotonic()
    assess.text_perks(opp(description="housing, travel and meals or " * 400 + "not covered"))
    assert time.monotonic() - start < 2


# ---- live-data regressions: doubted, denied or limited funding is no claim ---------------

_MONEY_KINDS = ("travel", "housing", "stipend")


@pytest.mark.parametrize(
    "text",
    [
        (
            "Page: 'Costs on site are paid for us', apart from the trip to and "
            "from Examplecity, which teams pay."
        ),
        (
            "The harbor's form asks 'What do you need?' (Travel/Lodging) but nothing says trips "
            "are paid."
        ),
        ("Helpers get a free pass (40 seats) but must show booked rooms and tickets."),
        "Does not pay for conferences, stipends or costs already incurred",
        (
            "Not on the Example listing; travel/lodging coverage is unverified, so ask "
            "the organisers"
        ),
        "Support for travel/lodging is unverified.",
        (
            "Funding (unverified): a hidden form on the site lets invited guests request "
            "travel reimbursement."
        ),
        "Funding: Formerly refunded mileage for driving to events.",
        (
            "Recalled, not checked on the page: this award may give a monthly "
            "allowance, fees and a flight."
        ),
        (
            "Funding (read 2026-12-19): In past years a cabin, a stipend and travel, paid by a "
            "sponsor."
        ),
        "Funding: Probably a standard package (stipend, lodging, airfare).",
        "Whether 2027 brings travel support is unconfirmed (earlier rounds gave PARTIAL help)",
        ("So the overseas trip appears to be paid for, though no list of covered costs is given."),
        "Earlier years had grants for fees, travel and childcare.",
        "Stipend was $3,100 historically (an old page).",
        "Prior note: earlier groups had meals, rooms and travel refunded.",
    ],
)
def test_text_perks_a_doubted_or_denied_segment_claims_no_money(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    assert [p for p in got if p.kind in _MONEY_KINDS and p.value != "none"] == [], got


def test_text_perks_a_kind_the_entry_doubts_elsewhere_is_not_claimed() -> None:
    text = (
        "Twelve months of language classes abroad, fully funded. "
        "Whether the stipend and airfare are paid is unverified."
    )
    got = assess.text_perks(opp(description=text))
    assert [p for p in got if p.kind in _MONEY_KINDS and p.value != "none"] == [], got
    # a kind nobody doubts is still read
    got = assess.text_perks(opp(description="Housing is provided. Stipend amount unverified."))
    assert [p.kind for p in got] == ["housing"], got


@pytest.mark.parametrize(
    "text",
    [
        (
            "Funding: Part of the travel, capped at EUR 90 for guests from other islands, paid "
            "after the event."
        ),
        "Travel is covered up to $500.",
        "Travel is reimbursed at 50% of the fare.",
        "Travel is paid, at most $300.",
        "Meals and flights (with regional caps) are covered for all participants.",
        "Hotel and travel are covered for most participants from outside the city.",
        "Travel is fully covered, the host says, though one past workshop paid only part.",
    ],
)
def test_text_perks_limited_travel_is_never_full(text: str) -> None:
    got = assess.text_perks(opp(description=text))
    travel = [p for p in got if p.kind == "travel"]
    assert travel and all(p.value == "partial" for p in travel), got


# ---- live-data regressions: a soft or doubted class-year note never hides an item --------


@pytest.mark.parametrize(
    "eligibility",
    [
        "Aimed at rising seniors; other years may be considered if a berth is free.",
        (
            "Undergraduates from any country. No class year is named on the official page. "
            "Historically most attendees were second- and third-years."
        ),
    ],
)
def test_text_standing_a_soft_or_unstated_limit_is_a_long_shot_not_a_no(
    eligibility: str,
) -> None:
    got = assess._text_standing(opp(first_year=None, eligibility=eligibility), None)
    assert got is not None and got.score == 2, got


def test_text_standing_a_hard_limit_with_no_soft_words_is_still_a_no() -> None:
    got = assess._text_standing(opp(first_year=None, eligibility="Rising seniors only."), None)
    assert got is not None and got.score == 1, got


@pytest.mark.parametrize(
    "eligibility",
    [
        ("The example page failed to load; confirm whether first-years may attend."),
        (
            "U.S. citizens; sophomores, juniors or seniors who can tie three knots. "
            "Current first-years will be sophomores by then, so possibly eligible; confirm "
            "with the Example Foundation."
        ),
        "First-years appear to be eligible.",
        "First-years may be eligible.",
    ],
)
def test_text_standing_an_unsure_sentence_never_scores_above_unsure(eligibility: str) -> None:
    got = assess._text_standing(opp(first_year=None, eligibility=eligibility), None)
    assert got is None or 2 <= got.score <= 3, got


def test_early_career_with_students_in_the_clause_is_no_long_shot() -> None:
    text = "Matches students and early-career researchers with boats."
    got = assess._text_standing(opp(first_year=None, description=text), None)
    assert got is None or got.score == 3, got
    assert standing(text) is None
    got = standing("Open to early-career researchers.")
    assert got is not None and got.score == 2
    assert standing("For postdocs and undergraduate students alike.") is None
    got = standing("This fellowship is for postdoctoral researchers.")
    assert got is not None and got.score == 1


def test_text_perks_a_capped_travel_stipend_is_partial_not_none() -> None:
    text = (
        "Funding: a $450 travel stipend (partial: travel beyond $450 is not covered), plus "
        "housing and meals"
    )
    got = values(assess.text_perks(opp(description=text)))
    assert got == {"travel": "partial", "housing": None}, got
    assert values(assess.text_perks(opp(description="No $500 travel stipend."))) == {}


@pytest.mark.parametrize(
    "text",
    [
        "Organisers hope to support lodging. No airfare listed.",
        "Prior note: travel and housing not mentioned.",
        "No flights mentioned.",
        "No travel was found on the page.",
    ],
)
def test_text_perks_travel_not_listed_is_unknown_not_none(text: str) -> None:
    assert "travel" not in values(assess.text_perks(opp(description=text)))


def test_text_perks_a_quoted_official_line_escapes_a_doubt_elsewhere() -> None:
    cadence = (
        "Official page: 'Sign up when the ice melts.' 'The Kite Society will pay for lodging and soup for every "
        "sailor.' 'Sailors are responsible for paying for their own travel.' "
        "Lodging was covered before, but that is unverified for 2027."
    )
    got = values(assess.text_perks(opp(cadence=cadence)))
    assert got == {"travel": "none", "housing": None}, got
    unquoted = "The Kite Society will cover lodging. Lodging has historically been covered."
    assert values(assess.text_perks(opp(cadence=unquoted))) == {}


def test_text_perks_a_ticket_that_includes_housing_is_a_fee() -> None:
    text = "A standard ticket of \u20ac310-350 included lodging, meals and snacks."
    assert values(assess.text_perks(opp(description=text))) == {}
    text = "A $300 ticket covers lodging."
    assert values(assess.text_perks(opp(description=text))) == {}
    text = "The program provides a $900 air ticket and free housing."
    assert values(assess.text_perks(opp(description=text))) == {
        "travel": "full",
        "housing": None,
    }


def test_text_perks_a_stipend_to_cover_travel_is_partial_travel_and_no_housing() -> None:
    text = "$470 stipend to cover travel, lodging and soup."
    got = values(assess.text_perks(opp(description=text)))
    assert got == {"stipend": None, "travel": "partial"}, got
    text = "A $3,000 stipend covers airfare and housing."
    got = values(assess.text_perks(opp(description=text)))
    assert got == {"stipend": None, "travel": "partial"}, got


def test_text_perks_possible_support_claims_nothing() -> None:
    text = "Paid hourly; a few students might also get help with rent or flights."
    assert values(assess.text_perks(opp(description=text))) == {}


@pytest.mark.parametrize(
    "eligibility",
    [
        "First- and second-years (historic)",
        "US citizens; many harbors take first-years",
        "Members only. First-years qualify only if a captain agrees.",
        (
            "A copied listing says applicants should be past second year, with strong "
            "first-years also considered."
        ),
    ],
)
def test_text_standing_a_hedged_first_year_claim_is_not_a_yes(eligibility: str) -> None:
    got = assess._text_standing(opp(first_year=None, eligibility=eligibility), None)
    assert got is None or got.score <= 3, got
    got = assess._catalogue_standing(opp(first_year=None, eligibility=eligibility))
    assert got.score <= 3, got


def test_text_perks_a_deposit_or_another_funders_denial_is_no_capped_stipend() -> None:
    text = "Travel to the start city is not covered, and the $350 deposit is kept."
    assert values(assess.text_perks(opp(description=text))) == {"travel": "none"}
    text = "Applicants whose departments provide no money for travel or lodging get priority."
    assert "travel" not in values(assess.text_perks(opp(eligibility=text)))
    text = "Free tuition, a small food stipend and campus housing."
    assert "housing" in values(assess.text_perks(opp(description=text)))


def test_text_perks_a_fee_that_includes_flights_keeps_no_travel_denial() -> None:
    text = (
        "The fee covers food, rooms, local trips, flights and travel "
        "insurance. Travel to the first or last stop is not covered."
    )
    assert "travel" not in values(assess.text_perks(opp(description=text)))
    text = "Tuition is $4,000, which includes housing. Travel is not covered."
    assert values(assess.text_perks(opp(description=text))) == {"travel": "none"}


def test_text_perks_a_recalled_claim_claims_nothing() -> None:
    text = "Example contest; finalists flown in for free (recalled)"
    assert values(assess.text_perks(opp(description=text))) == {}


def test_text_perks_a_travel_denial_naming_separate_grants_wins_over_an_earlier_claim() -> None:
    text = (
        "There is an Example subsidy beside it to cover travel. "
        "Travel and lodging are not covered (separate Kite grants exist)."
    )
    assert values(assess.text_perks(opp(description=text))) == {"travel": "none"}
    text = (
        "Travel and lodging are not covered (separate Kite grants exist). "
        "There is an Example subsidy beside it to cover travel."
    )
    assert values(assess.text_perks(opp(description=text))) == {"travel": "none"}
    text = "There is an Example subsidy beside it to cover travel. Travel is not covered."
    assert values(assess.text_perks(opp(description=text))) == {"travel": "partial"}


def test_text_perks_a_travel_award_applied_for_separately_is_not_a_perk() -> None:
    text = "Students can apply separately to an Example Travel Award."
    assert "travel" not in values(assess.text_perks(opp(description=text)))
    text = "Students can seek an Example Travel Award."
    assert values(assess.text_perks(opp(description=text))) == {"travel": "partial"}


@pytest.mark.parametrize(
    "text",
    [
        "Outside blogs report free rooms and a living allowance.",
        "Funding: free housing, as one report says.",
    ],
)
def test_text_perks_a_reported_claim_claims_nothing(text: str) -> None:
    assert values(assess.text_perks(opp(description=text))) == {}
