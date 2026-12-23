"""Where a person stands: field, organization, joint posts, and whether a post is confirmed
(``atelier.fields.place``; ledger D012 and D045). Everybody here is invented."""

from typing import Any

import pytest

from atelier.fields import FieldList, Placement, load_fields, place

F = load_fields()


def who(**facts: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "departments": ["Computer Science"],
        "origin": "directory",
        "in_directory": True,
        "contact_url": "https://cs.uchicago.edu/people/wren-halloway",
        "source_urls": ["https://cs.uchicago.edu/people"],
    }
    return base | facts


def put(**facts: Any) -> Placement:
    return place(who(**facts), F)


def test_the_field_comes_from_the_directory_then_a_hand_correction_then_the_department() -> None:
    row = {"fields": ["ai", "soc", "alchemy", "econ", "law"], "org": "UChicago", "post": True}
    got = put(directory=row, field_by_hand=["art"])
    assert (got.field_main, got.field_others, got.field_source) == (
        "ai",
        ("soc", "econ"),
        "directory",
    )
    # a row corrected in directory-fixes.toml says so itself
    assert put(directory=row | {"field_source": "hand"}).field_source == "hand"
    by_hand = put(directory={"fields": []}, field_by_hand=["art"])
    assert (by_hand.field_main, by_hand.field_source) == ("art", "hand")
    assert (put().field_main, put().field_source) == ("cs", "department")
    nobody = put(departments=["Athletics"])
    assert (nobody.field_main, nobody.field_others, nobody.field_source) == (None, (), None)


@pytest.mark.parametrize(
    ("department", "field"),
    [
        ("Neurosurgery", "med"),
        ("Neurobiology", "neuro"),
        ("Geophysical Sciences", "earth"),
        ("Law School", "law"),
        ("Art History", "art"),
        ("History", "hist"),
        ("Outlaw Studies", None),  # a word inside a word is no match
    ],
)
def test_a_department_gives_its_field_by_the_first_word_that_fits(
    department: str, field: str | None
) -> None:
    assert F.of_departments([department]) == field


def test_every_department_word_names_a_field_that_exists() -> None:
    assert {to for _, to in F.departments} <= set(F.ids)
    # a list without the optional tables still loads and places people
    bare = FieldList("Home", (), F.fields, {})
    assert bare.of_departments(["Chemistry"]) is None and bare.org_of_url("https://x.org") is None
    assert place({}, bare) == Placement(None, (), None, "Home", (), False, None)


def test_an_organization_is_read_from_a_name_or_an_address() -> None:
    assert F.org_of("NORC at the University of Chicago") == "NORC"  # the partner, not the home
    assert F.org_of("University of Chicago") == "UChicago"
    assert F.org_of("Tidewater University") is None and F.org_of(None) is None
    assert F.org_of_url("https://halloway.cs.uchicago.edu/") == "UChicago"
    assert F.org_of_url("https://www.anl.gov/x") == "Argonne"
    assert F.org_of_url("https://notuchicago.edu/") is None and F.org_of_url(None) is None


def test_D012_somebody_with_a_post_at_home_belongs_there_with_the_partner_as_joint() -> None:
    both = put(departments=["Computer Science", "TTIC"])
    assert (both.org, both.joint, both.post_confirmed) == ("UChicago", ("TTIC",), True)
    # an affiliate roster is no post: a partner's professor stays at the partner
    affiliate = put(departments=["TTIC", "Computer Science affiliated faculty"])
    assert (affiliate.org, affiliate.joint) == ("TTIC", ())
    # known only from the partner's list of joint posts: the other post is at home
    joint = put(departments=["Argonne", "UChicago joint"], origin="openalex", in_directory=False)
    assert (joint.org, joint.joint, joint.post_confirmed) == ("UChicago", ("Argonne",), True)
    # listed here with their employer behind the name
    guest = put(
        departments=["Tide Exchange (Argonne)"], contacts={"page_url": "x", "title": "Chemist"}
    )
    assert (guest.org, guest.post_confirmed) == ("Argonne", True)
    named = put(departments=["TTIC"], directory={"org": "TTIC", "post": True, "joint": ["Argonne"]})
    assert (named.org, named.joint) == ("TTIC", ("Argonne",))


def test_D012_a_partner_labs_own_staff_stand_there_unless_only_an_affiliation_says_so() -> None:
    staff = put(departments=["Fermilab"], origin="openalex", in_directory=False)
    assert (staff.org, staff.post_confirmed) == ("Fermilab", True)
    guess = put(
        departments=["Fermilab"],
        origin="openalex",
        in_directory=False,
        faculty_check="affiliation",
    )
    assert (guess.org, guess.post_confirmed) == ("Fermilab", False)


FELLOWS = "https://fellows.example.edu/people/fabian-thorne"


def test_D045_being_on_a_page_is_not_a_post() -> None:
    fellow = put(departments=["Neubauer Collegium"], contact_url=FELLOWS)
    assert (fellow.org, fellow.post_confirmed, fellow.post_page) == ("UChicago", False, FELLOWS)
    # a title read on their own page, or an address here, is one
    for proof in (
        {"contacts": {"page_url": FELLOWS, "title": "Professor of Tides"}},
        {"contact_email": "thorne@uchicago.edu"},
        {"profile": {"title": {"text": "Professor of Tides"}}},
        {"extras": {"title": "Professor of Tides"}},
        {"directory": {"org": "UChicago", "post": True}},
    ):
        got = put(departments=["Neubauer Collegium"], contact_url=FELLOWS, **proof)
        assert (got.post_confirmed, got.post_page) == (True, None), proof
    # a title kept without its page may be a namesake's; an address elsewhere says nothing
    for nothing in (
        {"contacts": {"page_url": None, "title": "Professor of Tides"}},
        {"contact_email": "thorne@tidewater.edu"},
        {"contact_email": "thorne"},
    ):
        got = put(departments=["Neubauer Collegium"], contact_url=FELLOWS, **nothing)
        assert not got.post_confirmed, nothing


def test_D045_who_was_read_off_a_listing_needs_more_than_the_listing() -> None:
    listing = "https://surgery.uchicago.edu/research"
    read = put(
        departments=[], origin="ai", in_directory=False, contact_url=None, source_urls=[listing]
    )
    assert (read.post_confirmed, read.post_page) == (False, listing)
    # a grant held here, or a name on a people page, is enough
    assert put(departments=[], origin="reporter", in_directory=False).post_confirmed
    assert put(
        departments=[], origin="openalex", in_directory=False, faculty_check="listed"
    ).post_confirmed
    # the directory knows they work elsewhere: whatever else is known, no post here
    away = {"org": None, "post": False, "elsewhere": True, "page": "https://tidewater.edu/x"}
    got = put(departments=["Neubauer Collegium"], contact_email="a@uchicago.edu", directory=away)
    assert (got.post_confirmed, got.post_page) == (False, "https://tidewater.edu/x")
