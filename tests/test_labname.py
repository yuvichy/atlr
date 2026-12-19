"""The clean lab name shown beside a person (atelier.labname) and its place in the payload."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from atelier.labname import clean_lab_name, longer_name, name_key, other_names, short_name
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    LAB_NAMED_ON_PAGE,
    LAB_VERIFIED,
    Contacts,
    LabCrawl,
    LabProfile,
    OppType,
    make_opportunity,
)
from atelier.site import _item_json, build_payload, lab_name, lab_url

TODAY = date(2026, 12, 19)
BASE = make_opportunity(type=OppType.LAB, title="Medrean Tryn", today=TODAY)
PROFILE = LabProfile(
    lab_url="https://profile-lab.example",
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
)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("Tryn Group | University of Chicago", "Tryn Group"),
        ("Tryn Group - The University of Chicago", "Tryn Group"),
        ("The University of Chicago | Tryn Group", "Tryn Group"),
        ("Home | Tryn Group", "Tryn Group"),
        ("  Tryn   Group \u2014 UChicago ", "Tryn Group"),
        ("Welcome to the Tryn Lab", "Tryn Lab"),
        ("Tryn Group", "Tryn Group"),
        ("Home", None),
        ("University of Chicago", None),
        ("", None),
        (None, None),
        ("   ", None),
        ("x" * 90, None),
    ],
)
def test_clean_lab_name(raw: str | None, want: str | None) -> None:
    assert clean_lab_name(raw) == want


def test_lab_name_only_for_the_shown_link() -> None:
    link = "https://tryngroup.uchicago.edu/"
    named = Contacts(lab_url=link, lab_status=LAB_FROM_PAGE, lab_name="Tryn Group | UChicago")
    item = replace(BASE, contacts=named)
    assert lab_name(item) == "Tryn Group"
    assert lab_name(BASE) is None
    assert lab_name(replace(BASE, contacts=Contacts())) is None
    # a name read from the search-found link is not shown beside the profile's other link
    searched = replace(named, lab_status=LAB_FROM_SEARCH)
    both = replace(BASE, contacts=searched, profile=PROFILE)
    assert lab_url(both) == "https://profile-lab.example"
    assert lab_name(both) is None
    gone = replace(named, lab_url=None)
    assert lab_name(replace(BASE, contacts=gone)) is None


def test_a_name_verified_by_hand_is_shown_as_written_whatever_the_link() -> None:
    long = "Center for the Careful Study of Lanterns - and of Everything They Light Up"
    hand = Contacts(lab_name=long, lab_name_status=LAB_VERIFIED)
    assert lab_name(replace(BASE, contacts=hand)) == long
    searched = replace(hand, lab_url="https://x.example/", lab_status=LAB_FROM_SEARCH)
    assert lab_name(replace(BASE, contacts=searched, profile=PROFILE)) == long


def test_a_link_verified_by_hand_comes_first_and_carries_no_warning() -> None:
    link = "https://lantern.example.org/"
    hand = Contacts(lab_url=link, lab_status=LAB_VERIFIED)
    item = replace(BASE, contacts=hand, profile=PROFILE)
    assert lab_url(item) == link
    assert _item_json(item)["link_status"] == {}


def test_a_lab_only_named_on_the_page_is_flagged_and_never_named_as_theirs() -> None:
    link = "https://lantern.example.org/"
    found = Contacts(lab_url=link, lab_status=LAB_NAMED_ON_PAGE, lab_name="Lantern Lab")
    crawl = LabCrawl(
        lab_url=link, checked=TODAY, status="ok", signal="none found", lab_check="unverified"
    )
    for item in (replace(BASE, contacts=found), replace(BASE, contacts=found, lab_crawl=crawl)):
        out = _item_json(item)
        assert (out["lab_url"], out["lab_name"]) == (link, None)
        assert out["link_status"] == {link: LAB_NAMED_ON_PAGE}
    # any other link they have comes first
    assert lab_url(replace(BASE, contacts=found, profile=PROFILE)) == PROFILE.lab_url


@pytest.mark.parametrize("status", [LAB_NAMED_ON_PAGE, LAB_FROM_SEARCH, LAB_FROM_RESEARCH])
def test_a_link_confirmed_elsewhere_carries_no_warning(status: str) -> None:
    link = "https://lantern.example.org/"
    found = replace(BASE, contacts=Contacts(lab_url=link, lab_status=status))
    crawl = LabCrawl(
        lab_url=link.rstrip("/"),
        checked=TODAY,
        status="ok",
        signal="none found",
        lab_check="verified",
    )
    same = replace(PROFILE, lab_url="https://lantern.example.org")
    for item in (replace(found, lab_crawl=crawl), replace(found, profile=same)):
        assert _item_json(item)["link_status"] == {}
    # a crawl or a profile of another link confirms nothing about this one
    other = replace(crawl, lab_url="https://harbor.example.org/")
    for item in (replace(found, lab_crawl=other), replace(found, profile=PROFILE)):
        assert _item_json(item)["link_status"] == {link: status}


def test_payload_carries_the_lab_name() -> None:
    link = "https://tryngroup.uchicago.edu/"
    named = Contacts(lab_url=link, lab_status=LAB_FROM_PAGE, lab_name="Tryn Group")
    payload = build_payload(
        [replace(BASE, contacts=named)],
        coverage=[],
        failed=[],
        needs_check=[],
        warnings=[],
        now=datetime.now(UTC),
    )
    (got,) = payload["items"]
    assert got["lab_name"] == "Tryn Group"


@pytest.mark.parametrize(
    ("name", "short"),
    [
        ("Lantern Language Lab (LLL)", "Lantern Language Lab"),
        ("Lantern Human + AI (LHAI) Lab", "LHAI Lab"),
        ("Lantern Human and Machine Laboratory (LHML)", "LHML Lab"),  # long: it goes by its letters
        ("Lantern Human and Machine Studies (LHMLab)", "LHMLab"),
        ("The Tarwyk Laboratory", "Tarwyk Lab"),
        ("Tide Memory Laboratory / Tarwyk Research", "Tide Memory Lab"),
        ("AIDE: AI for Tides", "AIDE"),
        ("TIDE POOL LAB", "Tide Pool Lab"),
        ("the tide and the pool lab", "Tide and the Pool Lab"),
        ("TIDE LAB", "TIDE Lab"),
        ("NSF TIDES 1", "NSF TIDES 1"),
        ("FoldLab", "FoldLab"),
        ("Tide Group, Materials Division", "Tide Group"),
        ("Tides at Fermilab", "Tides at Fermilab"),  # turned round: see below
        ("Tide Center at Fermilab", "Tide Center"),
        ("Lantern Human and AI (LH&A) group", "LH&A Group"),
        ("Tide Institute at the University of Chicago", "Tide Institute"),
        ("Center for the Study of Tides", "Center for the Study of Tides"),
        (
            "Interdisciplinary Laboratory for Tides, Markets and Mutual Aid",
            "Interdisciplinary Lab for Tides, Markets and Mutual Aid",
        ),
        ("Ada B. Quill Center for Tides", "Ada B. Quill Center for Tides"),
        ("Center for Tides, Markets and Coasts (CTMC)", "CTMC Center"),
        ("Tides, Markets and Coasts Together (TMCT)", "TMCT"),
        ("University of Chicago Center for Tides", "University of Chicago Center for Tides"),
        ("Quill research (tides)", "Quill research"),
        ("Quill research group", "Quill Research Group"),
        ("(TIDE)", "TIDE"),
        ("Word & Coast", "Word & Coast"),  # a journal; the row says so apart from its name
        ("Q8R", "Q8R"),
    ],
)
def test_D002_a_short_name_drops_words_and_never_adds_one(name: str, short: str) -> None:
    """Turned round on 2026-12-22 (DESIGN 60): it ended every name in a type word ("Q8R Group"), so that a
    lab would not read as a person. A name is not changed; the arrow, the block, the lead column and the
    word beside the name tell the two apart."""
    assert short_name(name) == short


@pytest.mark.parametrize(
    ("name", "short"),
    [
        (
            "Tide Hall - Harbor Grant",
            "Tide Hall - Harbor Grant",
        ),  # not Tide Hall, which is a hospital
        ("Tide Lab - Harbor Sensing", "Tide Lab"),
        ("Tide House: Coastal Care", "Tide House: Coastal Care"),
        ("TIDE: Coastal Care", "TIDE"),
        ("Integrated Harbor Catalogue Project (TIDE)", "Integrated Harbor Catalogue Project"),
        (
            "Harbor Kite Management Center (UChicago)",
            "Harbor Kite Management Center",
        ),
        ("Tide Telescope at UChicago", "Tide Telescope at UChicago"),
    ],
)
def test_D008_a_short_name_is_never_another_organizations(name: str, short: str) -> None:
    """ "Tides at Fermilab" was cut to "Tides" before 2026-12-22: what is left of a name must still say what
    this record is, or it reads as the whole hospital, agency or telescope."""
    assert short_name(name, ("UChicago", "Tide House")) == short


def test_the_longer_name_keeps_everything_but_the_brackets() -> None:
    assert longer_name("Tide House: Coastal Care (THC)") == "Tide House: Coastal Care"
    assert longer_name("(THC)") == "(THC)"


# ---- the other names of a lab -------------------------------------------------------------------


def test_a_name_is_compared_as_a_search_reads_it() -> None:
    """The same rule as ``plainName`` in research.js: what differs only so is one name."""
    same = ("The Türn & Tide Laboratory", "turn and tide lab", "UChicago Turn and Tide Lab",
            "The University of Chicago Turn-and-Tide Lab", "Turn & Tide Lab @ UChicago", "Türn’s & Tide Lab")  # fmt: skip
    assert {name_key(n) for n in same} == {"turn and tide lab"}
    assert name_key("O'Quill Lab") == "oquill lab" and name_key("UChicago") == "uchicago"


@pytest.mark.parametrize(
    ("said", "want"),
    [
        # the name itself, its short form, its letters or its spelling: nothing new
        (["The Lantern Language Laboratory", "Lantern language lab (LLL)", "LLL"], []),
        (["Lamp Lab", "The Lamp Laboratory", "Lamp lab"], ["Lamp Lab"]),  # once
        # letters, and what letters stand for, are names; so is what says what it is
        (["Center for Lamps (CFL)"], ["Center for Lamps", "CFL"]),
        (["GLOW Lab (Great Lamps of the World)"], ["GLOW Lab", "Great Lamps of the World"]),
        (["Lamp Lab (Quill Group)"], ["Lamp Lab", "Quill Group"]),
        (["Lamp Lab (formerly Candle Lab)"], ["Lamp Lab", "Candle Lab"]),
        # a reader's note, a person, a place and a subject are none
        (["Lamp Lab (light and language)", "Lamp Lab (Ada Quill)", "Lamp Lab (Quill)"], ["Lamp Lab"]),
        (["Ada Quill", "Lamp Lab (UChicago group)", "Lamp Lab (Argonne)"], ["Lamp Lab"]),
        (["Lamp Lab (Theory of Light)", "Lamp Lab @ UChicago"], ["Lamp Lab"]),
        # another lab in brackets is where it belongs; alone it is a name both go by
        (["Lamp Lab (Harbor Lab)"], ["Lamp Lab"]),
        (["Harbor Lab"], ["Harbor Lab"]),
        ([" ", "()"], []),
    ],
)  # fmt: skip
def test_the_other_names_of_a_lab(said: list[str], want: list[str]) -> None:
    own = ("Lantern Language Lab (LLL)", "Lantern Language Lab")
    taken = {name_key("The Harbor Laboratory"), name_key("Argonne")}
    assert other_names(said, own, people=["Ada Quill"], taken=taken) == want
