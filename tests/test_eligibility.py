"""Eligibility tags: class years, majors, mentor rules and citizenship (tags only, never a
filter). Texts are invented in the shape of the department pages (tests/fixtures)."""

from datetime import date
from pathlib import Path

import pytest

from atelier.collectors.fetch import page_text
from atelier.eligibility import eligibility_tags, with_eligibility
from atelier.models import OppType, make_opportunity

FIXTURES = Path(__file__).parent / "fixtures"

FENWICK = (
    "Fenwick Internships fund a summer of independent lab work. Awards go to 2nd and 3rd year "
    "students majoring in Geology. Each intern must work with a faculty sponsor to plan a "
    "project that fits the ten summer weeks."
)


def test_fenwick_is_second_and_third_year_geology_majors_with_a_pi() -> None:
    assert eligibility_tags(FENWICK) == (
        "2nd–3rd years",
        "geology majors",
        "faculty mentor needed",
    )


def test_a_program_page_years_and_mentor_submission() -> None:
    text = page_text((FIXTURES / "dept_program.html").read_text())
    tags = eligibility_tags(text)
    assert "1st–3rd years" in tags
    assert "faculty mentor submits the application" in tags
    assert "neuroscience majors" not in tags  # "A Neuroscience major is not required"


def test_a_fellowship_page_prefers_but_does_not_limit_years() -> None:
    text = page_text((FIXTURES / "quantum_summer_fellowship.html").read_text())
    tags = eligibility_tags(text)
    assert "preferred: 2nd–3rd years" in tags
    assert "2nd–3rd years" not in tags


@pytest.mark.parametrize(
    ("text", "tag"),
    [
        ("First-, second-, or third- year students at Example College", "1st–3rd years"),
        ("Open to rising third- and fourth-year College students.", "3rd–4th years"),
        ("Open to juniors and seniors only.", "3rd–4th years"),
        (
            "Example University first-, second- and third-years",
            "1st–3rd years",
        ),
        ("For sophomores.", "2nd years"),
        (
            "Second-, and third-year College students who major or minor in geology",
            "2nd–3rd years",
        ),
        ("Must be U.S. citizens or permanent residents.", "US citizens or permanent residents"),
        ("Applicants must be US citizens.", "US citizens"),
        ("International students are not eligible.", "not open to international students"),
        ("The program is open to international students.", "open to international students"),
        ("Requires a letter from your PI / faculty mentor.", "faculty mentor needed"),
        ("A faculty member must nominate the student.", "faculty mentor submits the application"),
        ("Open to first and third year students.", "1st, 3rd years"),
    ],
)
def test_single_phrases(text: str, tag: str) -> None:
    assert tag in eligibility_tags(text)


@pytest.mark.parametrize(
    "text",
    [
        "Students give a full year to one project.",
        "The first year of the program is funded.",
        "Senior members of the institute.",
        "Mentors are provided by the host lab.",
        "",
        "Neuroscience majors and non-majors alike are welcome; any major may apply.",
    ],
)
def test_no_false_tags(text: str) -> None:
    tags = eligibility_tags(text)
    assert not [t for t in tags if t.endswith("years") or t == "faculty mentor needed"]
    assert "neuroscience majors" not in tags


def test_major_list_is_kept_short() -> None:
    assert "physics majors" in eligibility_tags("Open to Physics majors.")
    assert eligibility_tags("Open to " + "x" * 50 + " majors.") == ()
    assert eligibility_tags("Open majors meet weekly.") == ()  # no subject left


def test_with_eligibility_adds_tags_first_and_keeps_stated_limits() -> None:
    item = make_opportunity(
        type=OppType.FUNDING,
        title="Neuroscience Research Fenwick Internship",
        today=date(2026, 12, 17),
        restrictions=("must stay all summer",),
    )
    out = with_eligibility(item, FENWICK)
    assert out.restrictions == (
        "2nd–3rd years",
        "geology majors",
        "faculty mentor needed",
        "must stay all summer",
    )
    assert with_eligibility(out, FENWICK) == out  # idempotent
    assert with_eligibility(item, "nothing here") is item


def test_the_page_class_years_replace_older_class_year_tags() -> None:
    # the listing said "2nd-3rd years"; the program's own page only prefers them: one year
    # tag, the page's, and the listing's own words and other tags stay
    item = make_opportunity(
        type=OppType.FUNDING,
        title="Commons Summer",
        today=date(2026, 12, 17),
        restrictions=(
            "2nd–3rd years",
            "not open to: 4th years",
            "preferred: 1st years",
            "neuroscience majors",
            "Open to second and third years",
        ),
    )
    out = with_eligibility(item, "Second and third years are preferred.")
    assert out.restrictions == (
        "preferred: 2nd–3rd years",
        "neuroscience majors",
        "Open to second and third years",
    )
    # a page that names no class years leaves the listing's year tags alone
    other = with_eligibility(item, "Open to Biology majors.")
    assert other.restrictions == ("biology majors", *item.restrictions)


# ---- negations and preferences ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("Graduating seniors are not eligible.", ("not open to: 4th years",)),
        ("This program is not open to first-year students.", ("not open to: 1st years",)),
        ("First-year students are ineligible to apply.", ("not open to: 1st years",)),
        (
            "Open to second and third year students. Fourth-year students are excluded.",
            ("2nd–3rd years", "not open to: 4th years"),
        ),
        ("Graduating seniors are eligible to apply.", ()),
        ("Students majoring in Physics are excluded.", ()),
        ("Economics majors are ineligible.", ()),
        ("A faculty mentor is not required.", ()),
        ("Faculty sponsors are excluded from the review.", ()),
        ("U.S. citizenship is not required.", ("US citizenship not required",)),
        ("Applicants need not be US citizens.", ("US citizenship not required",)),
        ("Non-U.S. citizens are ineligible.", ("US citizens",)),
        ("US citizens are excluded from this award.", ()),
        ("Preference is given to students majoring in Biology.", ("preferred: biology majors",)),
        ("Neuroscience majors are preferred.", ("preferred: neuroscience majors",)),
        (
            "Prioritizes first and second years… open to all undergraduates.",
            ("preferred: 1st–2nd years",),
        ),
        (
            "We encourage students to apply once their second or third years are done.",
            ("preferred: 2nd–3rd years",),
        ),
        ("Students are encouraged… after second or third years.", ("preferred: 2nd–3rd years",)),
        ("Priority is given to third year students.", ("preferred: 3rd years",)),
        ("The ideal applicant is a second year student.", ("preferred: 2nd years",)),
        (
            "Fourth year students will be strongly considered.",
            ("preferred: 4th years",),
        ),
        ("Chemistry majors are encouraged to apply.", ("preferred: chemistry majors",)),
    ],
)
def test_negations_flip_or_suppress_and_preferences_are_marked(
    text: str, tags: tuple[str, ...]
) -> None:
    assert eligibility_tags(text) == tags


@pytest.mark.parametrize(
    "text",
    [
        "First-year students are not encouraged to apply.",
        "First-years will not be prioritized.",
        "First-years won't be prioritized.",
        "This program is not ideal for first-year students.",
        "Priority deadline for fourth-year students: January 5.",
        "Biology majors are not preferred.",
    ],
)
def test_a_negated_preference_or_a_priority_deadline_is_no_preference(text: str) -> None:
    assert eligibility_tags(text) == ()


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("Open to all students except first-years.", ("not open to: 1st years",)),
        ("Open to all students except for first-year students.", ("not open to: 1st years",)),
        ("Open to students other than fourth-years.", ("not open to: 4th years",)),
        ("No first-year students.", ("not open to: 1st years",)),
        ("First-years are never eligible.", ("not open to: 1st years",)),
        (
            "First-year students should apply to the Commons program instead.",
            ("not open to: 1st years",),
        ),
        ("Selection is on a first-come, first-served basis.", ()),
        ("Instead of a transcript, first-year students submit a short essay.", ()),
        ("First-years may submit a portfolio instead of a writing sample.", ()),
        ("First-year students should instead apply to Commons Start.", ("not open to: 1st years",)),
        ("First-years should apply instead to the Commons program.", ("not open to: 1st years",)),
        ("First-year students should apply to Commons Start instead!", ("not open to: 1st years",)),
        # only the years right after "except" are excluded, not the sentence's other years
        (
            "Open to second and third years, except students on leave.",
            ("2nd–3rd years",),
        ),
        (
            "Open to second, third and fourth years except fourth-years in the BS track.",
            ("2nd–3rd years", "not open to: 4th years"),
        ),
        ("There is no fee. Open to first-year students.", ("1st years",)),
    ],
)
def test_except_no_never_and_instead_exclude_the_years_they_name(
    text: str, tags: tuple[str, ...]
) -> None:
    assert eligibility_tags(text) == tags


def test_a_limit_and_a_stated_opening_are_not_contradicted_by_exclusion() -> None:
    # stated as allowed somewhere and excluded elsewhere: the limit wins, no contradiction
    text = "Open to fourth year students. Fourth-year students are not eligible for housing."
    assert eligibility_tags(text) == ("4th years",)


@pytest.mark.parametrize(
    ("text", "tag"),
    [
        (
            "Example College students beyond their first year; a course prerequisite applies.",
            "2nd–4th years",
        ),
        ("Meant for undergraduates already beyond their first year.", "2nd–4th years"),
        (
            "Studying overseas in the second or a later year of sailing.",
            "2nd–4th years",
        ),
        ("Students in their third or later year of study.", "3rd–4th years"),
        ("Must be a sophomore or junior when applying.", "2nd–3rd years"),
        ("Applicants must be a junior or senior.", "3rd–4th years"),
    ],
)
def test_later_years_and_a_single_class_word_after_must_be(text: str, tag: str) -> None:
    tags = eligibility_tags(text)
    assert tag in tags
    assert not [t for t in tags if t.endswith("years") and t != tag]


@pytest.mark.parametrize(
    "text",
    [
        "Mentored by a junior faculty member.",
        "A senior researcher leads each team.",
        "You must be a member of a senior design team.",
        "Beyond the first year, fellows may renew.",
    ],
)
def test_single_class_words_and_beyond_elsewhere_add_no_years(text: str) -> None:
    assert not [t for t in eligibility_tags(text) if t.endswith("years")]


@pytest.mark.parametrize(
    ("text", "tag"),
    [
        (
            ("Any Freshman OR Sophomore OR Junior OR Senior at an accredited college may enter."),
            "1st–4th years",
        ),
        ("Open to a freshman, sophomore or junior.", "1st–3rd years"),
        ("Sophomore/Junior applicants are welcome.", "2nd–3rd years"),
    ],
)
def test_a_list_of_class_words_names_every_year_in_it(text: str, tag: str) -> None:
    tags = eligibility_tags(text)
    assert tag in tags and not [t for t in tags if t.endswith("years") and t != tag]


def test_a_list_of_ranks_is_no_class_year() -> None:
    assert not [
        t for t in eligibility_tags("Junior and senior researchers mentor.") if "years" in t
    ]
