"""Faculty status of people (atelier.appointments): core, elsewhere, part-time, unverified."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.appointments import (
    ADJUNCT,
    CORE,
    ELSEWHERE,
    EMERITUS,
    GROUP_TIEBREAK_PENALTY,
    INCOMING,
    MOVED,
    MOVED_NOTE,
    NON_TENURE_LINE,
    PARTNER,
    STATUSES,
    TRAINEE,
    UNVERIFIED,
    VISITING,
    add_status_tiebreak,
    apply_faculty_status,
    classify,
    group,
)
from atelier.models import (
    Contacts,
    Enrichment,
    LabProfile,
    Opportunity,
    OppType,
    Quote,
    make_opportunity,
)
from atelier.profile import FacultyStatus, Profile, load_profile
from atelier.rank import rank

TODAY = date(2026, 12, 18)
ON = FacultyStatus()


def person(
    summary: str | None = None,
    title: str | None = None,
    extras_title: str | None = None,
    departments: tuple[str, ...] = ("Computer Science",),
) -> Opportunity:
    item = make_opportunity(type=OppType.LAB, title="Azra Example", today=TODAY)
    profile = LabProfile(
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
        checked=TODAY,
        title=Quote(title, "https://x.example.edu/azra") if title else None,
    )
    extras = Enrichment(title=extras_title) if extras_title else None
    return replace(
        item,
        profile=profile,
        extras=extras,
        departments=departments,
        origin="directory",
        in_directory=True,
    )


PRYSTOUSK = (
    "Gwendolen Prystousk works on soil acoustics. He has an adjoint (affiliated) appointment at "
    "TTIC, while his main academic home is Example State University."
)


@pytest.mark.parametrize(
    ("item", "status", "note"),
    [
        (person(PRYSTOUSK), ELSEWHERE, "primary appointment elsewhere: Example State University"),
        (
            person("Her primary appointment is at Argonne National Laboratory; she also..."),
            CORE,
            "Argonne joint appointment",
        ),
        (
            person("His primary appointment is at Fermilab."),
            CORE,
            "Fermilab joint appointment",
        ),
        (
            person("Her primary appointment is at Stanford University."),
            ELSEWHERE,
            "primary appointment elsewhere: Stanford University",
        ),
        (
            person("His homepage now says that his main position is at Example State University."),
            ELSEWHERE,
            "primary appointment elsewhere: Example State University",
        ),
        (
            person("His main academic home is the Toyota Technological Institute at Chicago."),
            ELSEWHERE,
            "primary appointment elsewhere: Toyota Technological Institute at Chicago",
        ),
        (person("His primary appointment is at the University of Chicago."), CORE, None),
        (person(departments=("TTIC",)), "partner", "partner institute: TTIC"),
        (
            person(departments=("PME CASE members",)),
            "trainee",
            "research staff or associate listing (PME CASE members)",
        ),
        (person(departments=("TTIC", "PME CASE members")), "partner", "partner institute: TTIC"),
        (
            person(departments=("Chicago Quantum Exchange (Argonne)",)),
            CORE,
            "Argonne joint appointment",
        ),
        (
            person(departments=("Physics", "Chicago Quantum Exchange (Fermilab)")),
            CORE,
            "Fermilab joint appointment",
        ),
        (
            person("She is a professor emeritus.", departments=("PME CASE members",)),
            EMERITUS,
            "emeritus: retired from active appointment",
        ),
        (person(departments=("TTIC", "Computer Science")), CORE, None),
        (
            person(title="Professor Emeritus"),
            EMERITUS,
            "emeritus: retired from active appointment (title: Professor Emeritus)",
        ),
        (
            person(extras_title="Visiting Associate Professor"),
            VISITING,
            "visiting: temporary appointment (title: Visiting Associate Professor)",
        ),
        (
            person(title="Adjoint Professor"),
            ADJUNCT,
            "adjunct or affiliated appointment, not core faculty (title: Adjoint Professor)",
        ),
        (
            person(title="Professor (by courtesy)"),
            ADJUNCT,
            "adjunct or affiliated appointment, not core faculty (title: Professor (by courtesy))",
        ),
        (
            person("She is a visiting scholar from ETH."),
            VISITING,
            "visiting: temporary appointment",
        ),
        (
            person("He is a professor emeritus of physics."),
            EMERITUS,
            "emeritus: retired from active appointment",
        ),
        (
            person("She is an adjunct professor of law."),
            ADJUNCT,
            "adjunct or affiliated appointment, not core faculty",
        ),
        (
            person("He holds a courtesy appointment in Statistics."),
            ADJUNCT,
            "adjunct or affiliated appointment, not core faculty",
        ),
        (person("She studies visiting patterns of bees and affiliated networks."), CORE, None),
        (person(title="Professor of Computer Science"), CORE, None),
        (person(title=" ; "), CORE, None),
        (person(), CORE, None),
        (
            person(title="Professor, Emeritus"),
            EMERITUS,
            "emeritus: retired from active appointment (title: Professor, Emeritus)",
        ),
        (
            person(title="Affiliated Faculty, Data Science Institute"),
            ADJUNCT,
            (
                "adjunct or affiliated appointment, not core faculty "
                "(title: Affiliated Faculty, Data Science Institute)"
            ),
        ),
    ],
)
def test_classify(item: Opportunity, status: str, note: str | None) -> None:
    assert classify(item, ON) == (status, note)


# Each phrase must not change a core person's status (2026-12-18 review, FIX-FIRST).
@pytest.mark.parametrize(
    "summary",
    [
        # a UChicago unit named as the primary home is UChicago
        "Her primary appointment is in the Department of Ecology and Evolution.",
        "His main academic home is the Pritzker School of Molecular Engineering.",
        "Her primary affiliation is with Chicago Booth.",
        "His primary appointment is in the Crown Family School.",
        "Her primary appointment is at the Harris School of Public Policy.",
        "His primary appointment is in the Institute for Molecular Engineering.",
        "Her primary appointment is at the Marine Biological Laboratory.",
        "His primary appointment is at UChicago Medicine.",
        "Her primary appointment is in Medicine.",
        "His primary position is Associate Professor of Statistics.",
        # past roles
        "He was a visiting professor at Oxford in 2012.",
        "She has been a visiting scholar at MIT and now leads a lab here.",
        "He formerly held an adjunct professor post at Rice.",
        "She previously served as a visiting researcher at Google.",
        "He served as adjunct faculty at DePaul.",
        # other people's roles
        "She trained with Joran Doe, professor emeritus at Harvard.",
        "He did his PhD under Jurek Roe, a visiting professor at the time.",
        "She worked with an adjunct professor on soil chemistry.",
        # secondary roles
        "He is also an affiliated faculty member of DSI.",
        "She is also a visiting professor at Oxford.",
    ],
)
def test_summary_phrases_that_do_not_downgrade(summary: str) -> None:
    assert classify(person(summary), ON) == (CORE, None)


@pytest.mark.parametrize(
    "title",
    [
        "Professor of Chemistry; Affiliate, Committee on Neurobiology",
        "Professor of Physics, Affiliated Faculty, Enrico Fermi Institute",
        "Affiliate, Committee on Neurobiology; Professor of Chemistry",
        "Member, Committee on Genetics; Associate Professor of Medicine",
        "Assistant Professor of Statistics; Visiting Fellow, Paris",
        "Professor of Medicine; Director, Clinical Research Center",
        "Professor of Economics, Emeritus Dean of the College",
    ],
)
def test_titles_read_only_the_primary_role(title: str) -> None:
    assert classify(person(title=title), ON) == (CORE, None)


@pytest.mark.parametrize(
    "title",
    [
        "Lecturer",
        "Senior Lecturer in Public Policy",
        "Research Associate",
        "Instructor of Medicine",
        "Clinical Associate of Medicine",
        "Clinical Professor of Medicine",
        "Clinical Assistant Professor of Pediatrics",
        "Staff Scientist",
        "Research Professional, Harris School",
        "Assistant Instructional Professor",
        "Senior Instructional Professor in Romance Languages",
    ],
)
def test_non_tenure_line_titles(title: str) -> None:
    status, note = classify(person(title=title), ON)
    assert status == NON_TENURE_LINE
    assert note == f"non-tenure-line title, may not run a lab (title: {title})"
    assert group(replace(person(), faculty_status=status)) == 1


@pytest.mark.parametrize(
    "title",
    [
        "Research Associate Professor of Medicine",
        "Associate Professor of Medicine",
        "Assistant Professor and Clinical Example Lead",
        "Lecturer; Associate Professor of Economics",
        # the field after " of " is not the rank
        "Professor of Clinical Pharmacology",
        "Associate Professor of Clinical Medicine",
        "Assistant Professor of Instructional Design",
    ],
)
def test_research_associate_professor_is_not_non_tenure_line(title: str) -> None:
    assert classify(person(title=title), ON) == (CORE, None)


def test_other_institutions_are_configurable() -> None:
    summary = "Her primary appointment is at Rush Medical Center."
    assert classify(person(summary), ON) == (CORE, None)  # unknown place: never elsewhere
    rush = FacultyStatus(other_institutions=(r"\bRush\b",))
    assert classify(person(summary), rush) == (
        ELSEWHERE,
        "primary appointment elsewhere: Rush Medical Center",
    )


def test_unverified_comes_from_the_faculty_check_even_when_disabled() -> None:
    off = FacultyStatus(enabled=False)
    item = replace(person(PRYSTOUSK), faculty_check="affiliation")
    assert classify(item, off) == (UNVERIFIED, "unverified: not in a UChicago faculty directory")
    assert classify(person(PRYSTOUSK), off) == (CORE, None)
    assert classify(replace(person(), faculty_check="listed"), ON) == (CORE, None)


def test_non_people_get_no_status() -> None:
    event = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY)
    assert classify(event, ON) == (None, None)
    assert group(event) == 0
    plain = make_opportunity(type=OppType.LAB, title="Bo Example", today=TODAY)
    plain = replace(plain, source_urls=("https://x.uchicago.edu/bo",))
    assert classify(plain, ON) == (CORE, None)  # no profile at all


def test_apply_keeps_unchanged_items_identical() -> None:
    item = replace(person(), faculty_status=CORE)
    (out,) = apply_faculty_status([item], ON)
    assert out is item
    (out,) = apply_faculty_status([person(PRYSTOUSK)], ON)
    assert out.faculty_status == ELSEWHERE


def test_groups_order_core_then_part_time_then_unverified() -> None:
    assert STATUSES == (
        CORE, ELSEWHERE, ADJUNCT, EMERITUS, VISITING, NON_TENURE_LINE, UNVERIFIED, MOVED,
        "partner", "trainee", "incoming",
    )  # fmt: skip
    groups = {s: group(replace(person(), faculty_status=s)) for s in STATUSES}
    assert groups == {
        CORE: 0, ELSEWHERE: 1, ADJUNCT: 1, EMERITUS: 1, VISITING: 1, NON_TENURE_LINE: 1,
        UNVERIFIED: 2, MOVED: 2, "partner": 0, "trainee": 1, "incoming": 0,
    }  # fmt: skip


PROFILE = Profile(1, "x", "any", ("vision",), ())


def test_rank_pins_non_core_people_below_core_and_labels_them() -> None:
    prystousk = replace(person(PRYSTOUSK), title="Gwendolen Prystousk", fields=("vision", "vision"))
    core = replace(person(), title="Core Person", fields=())
    unv = replace(person(), title="Unverified", fields=("vision",), faculty_check="affiliation")
    ranked = rank([unv, prystousk, core], PROFILE)
    assert [i.title for i in ranked] == ["Core Person", "Gwendolen Prystousk", "Unverified"]
    assert ranked[1].why_match.startswith(
        "Primary appointment elsewhere: Example State University. Matches your interests"
    )
    assert rank(ranked, PROFILE)[1].why_match.count("Primary appointment") == 1
    off = replace(PROFILE, faculty_status=FacultyStatus(enabled=False))
    assert [i.title for i in rank([unv, prystousk, core], off)][-1] == "Unverified"


# ---- config -------------------------------------------------------------------------------


def _with(tmp_path: Path, extra: str) -> Path:
    p = tmp_path / "profile.toml"
    p.write_text(f'class_year = 1\ncitizenship = "x"\npay = "any"\n{extra}')
    return p


def test_faculty_status_config(tmp_path: Path) -> None:
    assert load_profile(_with(tmp_path, "")).faculty_status == FacultyStatus()
    assert FacultyStatus().outside_directories == {}
    assert FacultyStatus().joint_directories == {}
    p = _with(
        tmp_path,
        '[faculty_status]\nenabled = false\noutside_directories = {X = "Y"}\n'
        'joint_directories = {C = "Lab"}\nother_institutions = ["\\\\bRush\\\\b"]\n',
    )
    assert load_profile(p).faculty_status == FacultyStatus(
        False, {"X": "Y"}, {"C": "Lab"}, (r"\bRush\b",)
    )


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("faculty_status = 1\n", "must be a table"),
        ("[faculty_status]\nmode = 1\n", "unknown settings: mode"),
        ('[faculty_status]\nenabled = "no"\n', "enabled"),
        ("[faculty_status]\noutside_directories = 3\n", "outside_directories"),
        ('[faculty_status]\noutside_directories = {X = ""}\n', "outside_directories"),
        ("[faculty_status]\njoint_directories = 3\n", "joint_directories"),
        ("[faculty_status]\nother_institutions = 3\n", "other_institutions"),
        ("[faculty_status]\nother_institutions = [3]\n", "other_institutions"),
        ('[faculty_status]\nother_institutions = ["("]\n', "other_institutions"),
    ],
)
def test_faculty_status_rejects_bad_settings(tmp_path: Path, table: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_profile(_with(tmp_path, table))


def test_national_lab_staff_are_elsewhere_and_joint_appointees_stay_core() -> None:
    from atelier.collectors.labstaff import ARGONNE, FERMILAB, staff_source

    staff = replace(
        person(departments=("Argonne",)), sources=(staff_source(ARGONNE),), origin="openalex"
    )
    assert classify(staff, ON) == (ELSEWHERE, "primary appointment elsewhere: Argonne")
    both = replace(
        staff,
        departments=("Argonne", "Fermilab"),
        sources=(staff_source(ARGONNE), staff_source(FERMILAB)),
    )
    assert classify(both, ON) == (ELSEWHERE, "primary appointment elsewhere: Argonne, Fermilab")
    joint = replace(
        staff, departments=("Physics", "Argonne"), sources=("Physics", staff_source(ARGONNE))
    )
    assert classify(joint, ON) == (CORE, "Argonne joint appointment")


def test_uchicago_joint_lab_staff_stay_core_with_a_joint_note() -> None:
    from atelier.collectors.labstaff import ARGONNE, JOINT_DEPARTMENT, staff_source

    item = replace(
        person(departments=("Argonne", JOINT_DEPARTMENT)),
        sources=(staff_source(ARGONNE),),
        origin="openalex",
    )
    assert classify(item, ON) == (CORE, "Argonne joint appointment")


def test_moved_people_get_the_moved_status_and_sort_with_the_unverified() -> None:
    item = make_opportunity(type=OppType.LAB, title="Azra Example", today=date(2026, 12, 18))
    moved = replace(item, faculty_check="moved")
    status, note = classify(moved, FacultyStatus())
    assert status == MOVED and note == MOVED_NOTE
    assert group(replace(moved, faculty_status=status)) == 2


def test_status_tiebreak_sorts_verified_core_above_the_rest_at_equal_fit() -> None:
    rows = [
        {"id": "core", "faculty_status": "core", "tiebreak": 5.0},
        {"id": "none", "tiebreak": 5.0},
        {"id": "adj", "faculty_status": "adjunct", "tiebreak": 111.0},
        {"id": "unv", "faculty_status": "unverified", "tiebreak": 111.0},
        {"id": "moved", "faculty_status": "moved", "tiebreak": 111.0},
        {"id": "unrated", "faculty_status": "unverified", "tiebreak": None},
        {"id": "odd", "faculty_status": "core", "tiebreak": True},
    ]
    add_status_tiebreak(rows)
    got = {r["id"]: r["tiebreak"] for r in rows}
    assert got["core"] == 5.0 and got["none"] == 5.0 and got["odd"] is True
    assert got["adj"] == 111.0 - GROUP_TIEBREAK_PENALTY
    assert got["unv"] == got["moved"] == 111.0 - 2 * GROUP_TIEBREAK_PENALTY
    assert got["unrated"] is None
    assert got["core"] > got["adj"] > got["unv"]
    assert {r["id"]: r["rank_group"] for r in rows}["unv"] == 2


# ---- people audit P2: emeritus, trainees, rosters, partners, departures, incoming ----------

LATE_2026 = date(2026, 12, 18)


def who(
    summary: str | None = None,
    *,
    title: str | None = None,
    contacts_title: str | None = None,
    one_liner: str | None = None,
    departments: tuple[str, ...] = ("Computer Science",),
    **changes: object,
) -> Opportunity:
    item = person(summary, title=title, departments=departments)
    assert item.profile is not None
    item = replace(item, profile=replace(item.profile, one_liner=one_liner))
    if contacts_title is not None:
        page = "https://dept.uchicago.edu/azra"
        item = replace(item, contacts=Contacts(title=contacts_title, page_url=page))
    return replace(item, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "title",
    [
        "Professor Emeritus of Chemistry",
        "Research Professor (Retired)",
        "Associate Professor, Emeritus",
        "Emeritus/Emerita, Professor",
        "Distinguished Service Professor Emeritus in Physics",
    ],
)
def test_emeritus_anywhere_in_any_title(title: str) -> None:
    assert classify(who(title=title), ON)[0] == EMERITUS
    assert classify(who(contacts_title=title), ON)[0] == EMERITUS


@pytest.mark.parametrize(
    ("summary", "one_liner"),
    [
        ("Azra Example is a retired research professor who built instruments.", None),
        (None, "Emeritus professor of geochemistry; isotope experiments"),
        ("She is now emerita and no longer takes students.", None),
    ],
)
def test_emeritus_from_the_summary_or_one_liner(summary: str | None, one_liner: str | None) -> None:
    assert classify(who(summary, one_liner=one_liner), ON)[0] == EMERITUS


def test_old_admin_titles_and_other_peoples_retirement_do_not_count() -> None:
    assert classify(who(title="Professor of Economics, Emeritus Dean of the College"), ON) == (
        CORE,
        None,
    )
    summary = "She trained with a retired professor at Example University."
    assert classify(who(summary), ON) == (CORE, None)


@pytest.mark.parametrize(
    "title",
    [
        "Associate Fellow, KICP",
        "Postdoctoral Scholar",
        "Teaching Fellow in the Humanities",
        "Visiting Scholar",
        "Lab/Research Manager",
        "Assistant scientist, Nanoscience, Example National Laboratory",
        "I am a postdoctoral fellow at the Example Institute for Coastal Studies",
        "PhD Student",
    ],
)
def test_trainee_and_staff_titles(title: str) -> None:
    status, note = classify(who(title=title), ON)
    assert status == TRAINEE
    assert note is not None and note.startswith("trainee or staff, not faculty (title: ")
    assert classify(who(contacts_title=title), ON)[0] == TRAINEE


@pytest.mark.parametrize(
    "summary",
    [
        "Azra Example is a postdoc at the Example Institute who maps dark matter.",
        "She is a postdoctoral fellow at the Example Institute.",
        "He is the research staff lead (Lab Manager) of the shared instrument room.",
        "She is a teaching fellow and does not head a lab.",
    ],
)
def test_trainees_from_the_summary(summary: str) -> None:
    assert classify(who(summary), ON) == (TRAINEE, "trainee or staff, not faculty")


@pytest.mark.parametrize(
    "summary",
    [
        "She is a former postdoc of the Example Lab and now leads her own group.",
        "He mentors a postdoc and two students.",
        "Azra Example was a postdoctoral fellow at Example University.",
    ],
)
def test_past_or_other_peoples_trainee_roles_do_not_count(summary: str) -> None:
    assert classify(who(summary), ON) == (CORE, None)


KICP = "Kavli Institute for Cosmological Physics associates"
CS_AFFILIATES = "Computer Science affiliated faculty"
STATS_AFFILIATES = "Statistics affiliates and visiting scholars"


@pytest.mark.parametrize(
    ("departments", "title", "status", "note"),
    [
        ((KICP,), None, TRAINEE, f"research staff or associate listing ({KICP})"),
        (
            (STATS_AFFILIATES,),
            "Professor of Linguistics",
            ADJUNCT,
            f"listed only as an associate or affiliate ({STATS_AFFILIATES})",
        ),
        ((KICP, "Physics"), None, CORE, None),
        (
            ("PME CASE members",),
            None,
            TRAINEE,
            "research staff or associate listing (PME CASE members)",
        ),
        (("PME CASE members", "Physics"), None, CORE, None),
        (("TTIC",), "Research Assistant Professor", PARTNER, "partner institute: TTIC"),
        (("TTIC", CS_AFFILIATES), "Assistant Professor", PARTNER, "partner institute: TTIC"),
        (("TTIC", "Computer Science"), None, CORE, None),
        (
            (CS_AFFILIATES,),
            "Professor of Statistics",
            ADJUNCT,
            f"listed only as an associate or affiliate ({CS_AFFILIATES})",
        ),
        (
            (CS_AFFILIATES,),
            None,
            ADJUNCT,
            f"listed only as an associate or affiliate ({CS_AFFILIATES})",
        ),
    ],
)
def test_roster_statuses(
    departments: tuple[str, ...], title: str | None, status: str, note: str | None
) -> None:
    assert classify(who(title=title, departments=departments), ON) == (status, note)


def test_an_emeritus_title_wins_over_a_partner_roster() -> None:
    item = who(title="Professor Emeritus", departments=("TTIC", CS_AFFILIATES))
    assert classify(item, ON)[0] == EMERITUS


def test_partner_and_associate_rosters_are_configurable() -> None:
    off = FacultyStatus(partner_directories=(), associate_directories=())
    assert classify(who(departments=("TTIC",)), off) == (CORE, None)
    assert classify(who(departments=(KICP,)), off) == (CORE, None)
    outside = FacultyStatus(outside_directories={"TTIC": "TTIC"}, partner_directories=())
    assert classify(who(departments=("TTIC",)), outside) == (
        ELSEWHERE,
        "primary appointment elsewhere: TTIC",
    )


@pytest.mark.parametrize(
    "summary",
    [
        "Note: Azra Example joined Example University as an Associate Professor in September 2025.",
        (
            "Wikipedia says Azra Example has moved to Westbrook University as a Founders Professor, "
            "while her UChicago pages now list her as a Research Professor."
        ),
        (
            "The group is now based in Example Harbor, Norway, at Example State University's coastal "
            "station."
        ),
        "She is now a professor at Example State University.",
    ],
)
def test_departures_named_in_the_profile_text(summary: str) -> None:
    # someone on no UChicago faculty roster (on one, see the core-roster test below)
    status, note = classify(who(summary, departments=(), last_checked=LATE_2026), ON)
    assert status == MOVED
    assert note is not None and note.startswith("probably moved on: ")


@pytest.mark.parametrize(
    "summary",
    [
        "Azra Example joined Example University in 2009 and moved to Chicago in 2015.",
        "He has been at the University of Chicago since 2025.",
        "She has joined the Pritzker School of Molecular Engineering.",
        "She previously moved to Example University in 2025, then came back.",
        "He joined Example University as a postdoc in 2010.",
    ],
)
def test_history_and_uchicago_moves_are_not_departures(summary: str) -> None:
    assert classify(who(summary, last_checked=LATE_2026), ON) == (CORE, None)


def test_departure_from_the_one_liner() -> None:
    item = who(
        one_liner="Quantum optics; now at Example University",
        departments=(),
        last_checked=LATE_2026,
    )
    assert classify(item, ON)[0] == MOVED


def _lab(url: str, departments: tuple[str, ...]) -> Opportunity:
    item = who(departments=departments)
    assert item.profile is not None
    return replace(item, profile=replace(item.profile, lab_url=url))


@pytest.mark.parametrize(
    ("url", "departments", "status"),
    [
        ("https://empulse.example.edu/", ("PME CASE members",), ELSEWHERE),
        ("https://cims.example.edu/~azra/", (), MOVED),
        ("https://lab.example.ac.uk/", (KICP,), ELSEWHERE),
        ("https://empulse.example.edu/", ("Physics",), CORE),  # a core roster wins
        ("https://www.cs.example.edu/~azra/", ("TTIC",), ELSEWHERE),
        ("https://home.ttic.edu/~azra/", ("TTIC",), PARTNER),
        ("https://azra.chicagobooth.edu/", (), CORE),
        ("https://lab.uchicago.edu/", (), CORE),
        ("https://azra.github.io/", (), CORE),
    ],
)
def test_a_lab_site_at_another_university(
    url: str, departments: tuple[str, ...], status: str
) -> None:
    assert classify(_lab(url, departments), ON)[0] == status


def test_the_lab_site_rule_reads_contacts_and_the_lab_check() -> None:
    from atelier.models import LabCrawl

    base = who(departments=())
    found = replace(base, contacts=Contacts(lab_url="https://azra.example.edu/"))
    assert classify(found, ON) == (MOVED, "probably moved on: lab site is at example.edu")
    crawl = LabCrawl("https://azra.example.edu/", TODAY, "ok", "none found")
    assert classify(replace(base, lab_crawl=crawl), ON)[0] == MOVED


PROFILE_URL = "https://physics.uchicago.edu/people/azra-example/"


@pytest.mark.parametrize(
    ("in_directory", "status", "note"),
    [
        (False, MOVED, "probably moved on: UChicago profile page is gone"),
        (True, CORE, "check: UChicago profile page is gone (still on a directory)"),
    ],
)
def test_every_uchicago_profile_broken(in_directory: bool, status: str, note: str) -> None:
    item = who(
        source_urls=(PROFILE_URL, "https://reporter.example.gov/p/1"),
        link_status=((PROFILE_URL, "broken"),),
        in_directory=in_directory,
    )
    assert classify(item, ON) == (status, note)
    alive = replace(item, source_urls=(PROFILE_URL, "https://efi.uchicago.edu/azra/"))
    assert classify(alive, ON) == (CORE, None)


@pytest.mark.parametrize(
    ("origin", "urls", "status"),
    [
        ("reporter", ("https://reporter.example.gov/p/1",), CORE),  # an NIH grant at UChicago
        ("ai", (), UNVERIFIED),
        ("parser", ("https://ccrf.uchicago.edu/content/azra",), CORE),
        ("parser", (), CORE),  # a lab listing parser always read a UChicago page
        ("reporter", ("https://reporter.example.gov/p/1", "https://chem.uchicago.edu/f"), CORE),
        ("directory", (), CORE),
    ],
)
def test_directoryless_people_need_a_uchicago_page(
    origin: str, urls: tuple[str, ...], status: str
) -> None:
    item = who(origin=origin, in_directory=False, source_urls=urls, departments=())
    got = classify(item, ON)
    assert got[0] == status
    if status == UNVERIFIED:
        assert got[1] == "unverified: no UChicago profile page found"


def test_a_uchicago_contact_page_counts_as_a_uchicago_page() -> None:
    item = who(origin="ai", in_directory=False, departments=())
    assert classify(replace(item, contact_url="https://x.uchicago.edu/azra"), ON) == (CORE, None)
    page = replace(item, contacts=Contacts(page_url="https://x.uchicago.edu/azra"))
    assert classify(page, ON) == (CORE, None)


@pytest.mark.parametrize(
    ("title", "summary", "note"),
    [
        (
            "incoming Assistant Professor in the Department of Geology",
            "He joins UChicago's geology faculty as Assistant Professor, starting January 2027.",
            "incoming Jan 2027",
        ),
        (None, "She will join the department in September 2027.", "incoming Sep 2027"),
        ("Incoming Assistant Professor", None, "incoming"),
        (None, "Her appointment starts in 2027.", "incoming 2027"),
    ],
)
def test_incoming_faculty(title: str | None, summary: str | None, note: str) -> None:
    item = who(summary, title=title, last_checked=LATE_2026)
    assert classify(item, ON) == (INCOMING, note)


@pytest.mark.parametrize(
    "summary",
    [
        "He joined UChicago as an Assistant Professor in January 2025.",
        "She joins UChicago's geology faculty as Assistant Professor, starting January 2026.",
        "He starts at Example University in 2027.",
        "He starts as an assistant professor at Example University in 2027.",
        "She will join the Example Policy Institute as a research fellow in 2027.",
    ],
)
def test_past_starts_and_starts_elsewhere_are_not_incoming(summary: str) -> None:
    assert classify(who(summary, last_checked=LATE_2026), ON)[0] != INCOMING


def test_new_statuses_sort_groups() -> None:
    groups = {s: group(replace(person(), faculty_status=s)) for s in (PARTNER, INCOMING, TRAINEE)}
    assert groups == {PARTNER: 0, INCOMING: 0, TRAINEE: 1}
    rows = [{"faculty_status": PARTNER, "tiebreak": 5.0}, {"faculty_status": TRAINEE}]
    add_status_tiebreak(rows)
    assert rows[0]["tiebreak"] == 5.0 and rows[0]["rank_group"] == 0
    assert rows[1]["rank_group"] == 1


def test_faculty_status_roster_config(tmp_path: Path) -> None:
    default = FacultyStatus()
    assert default.partner_directories == ("TTIC",)
    assert KICP in default.associate_directories
    assert CS_AFFILIATES in default.associate_directories
    assert "PME CASE members" in default.associate_directories
    assert default.joint_directories == {}
    assert default.outside_directories == {}
    p = _with(
        tmp_path,
        '[faculty_status]\npartner_directories = ["X Institute"]\n'
        'associate_directories = ["Y associates"]\n',
    )
    got = load_profile(p).faculty_status
    assert got.partner_directories == ("X Institute",)
    assert got.associate_directories == ("Y associates",)


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("[faculty_status]\npartner_directories = 3\n", "partner_directories"),
        ("[faculty_status]\npartner_directories = [3]\n", "partner_directories"),
        ('[faculty_status]\nassociate_directories = [""]\n', "associate_directories"),
    ],
)
def test_roster_config_rejects_bad_settings(tmp_path: Path, table: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_profile(_with(tmp_path, table))


def test_example_profile_lists_the_partner_and_associate_rosters() -> None:
    example = load_profile(Path(__file__).parent.parent / "profile.example.toml").faculty_status
    assert example.partner_directories == ("TTIC",)
    assert example.associate_directories == FacultyStatus().associate_directories
    assert example.joint_directories == {} and example.outside_directories == {}


def test_a_trailing_status_word_and_configured_joint_rosters() -> None:
    assert classify(who(title="Professor, Visiting"), ON)[0] == VISITING
    joint = FacultyStatus(joint_directories={"Lab members": "Example Lab"})
    item = who(departments=("Physics", "Lab members"))
    assert classify(item, joint) == (CORE, "Example Lab joint appointment")


# ---- review fixes (people audit P2, round 2) ------------------------------------------------


@pytest.mark.parametrize(
    ("title", "extras_title"),
    [("Assistant Professor", None), (None, "Professor of Psychology")],
)
@pytest.mark.parametrize("contacts_title", ["Lecturer", "Instructor", "Postdoctoral Scholar"])
def test_a_professorship_in_any_title_beats_a_lecturer_read_elsewhere(
    title: str | None, extras_title: str | None, contacts_title: str
) -> None:
    item = who(title=title, contacts_title=contacts_title)
    item = replace(item, extras=Enrichment(title=extras_title) if extras_title else None)
    assert classify(item, ON) == (CORE, None)


def test_a_professorship_elsewhere_never_hides_an_emeritus_title() -> None:
    item = who(title="Professor of Physics", contacts_title="Professor Emeritus")
    assert classify(item, ON)[0] == EMERITUS


def test_a_contacts_title_without_a_page_read_is_not_used() -> None:
    # a name-keyed cache entry (no profile page) may be another person with the same name
    item = who(contacts_title="Professor Emeritus")
    assert item.contacts is not None
    item = replace(item, contacts=replace(item.contacts, page_url=None))
    assert classify(item, ON) == (CORE, None)


def test_reporter_people_without_a_uchicago_page_stay_core_with_a_check_note() -> None:
    item = who(
        origin="reporter",
        in_directory=False,
        source_urls=("https://reporter.example.gov/p/1",),
        departments=("Chemistry",),
    )
    assert classify(item, ON) == (CORE, "check: no UChicago profile page found (NIH grant)")


@pytest.mark.parametrize(
    "summary",
    [
        "She has joined forces with Harvard researchers to study X.",
        "He is now an active collaborator with researchers at Stanford.",
        "She has joined a consortium led by MIT to map the brain.",
        "He is now working with a team at Example University.",
    ],
)
@pytest.mark.parametrize("departments", [("Computer Science",), ()])
def test_loose_move_phrases_are_not_departures(summary: str, departments: tuple[str, ...]) -> None:
    item = who(summary, departments=departments, last_checked=LATE_2026)
    assert classify(item, ON) == (CORE, None)


@pytest.mark.parametrize(
    ("summary", "status", "note"),
    [
        (
            "She has joined Example University as a professor.",
            CORE,
            "check: profile says has joined Example University as a professor",
        ),
        (
            "She is now a professor at Example State University.",
            CORE,
            "check: profile says is now a professor at Example State University",
        ),
        (
            "He has moved to Westbrook University as a Founders Professor.",
            MOVED,
            "probably moved on: profile says has moved to Westbrook University as a Founders Professor",
        ),
    ],
)
def test_a_move_claim_about_someone_on_a_core_roster(summary: str, status: str, note: str) -> None:
    assert classify(who(summary, last_checked=LATE_2026), ON) == (status, note)


@pytest.mark.parametrize(
    "summary",
    [
        "She is a dedicated mentor to postdocs.",
        "He is a leader in training postdoctoral researchers.",
        "She is an advisor for graduate students.",
    ],
)
def test_mentoring_trainees_is_not_being_one(summary: str) -> None:
    assert classify(who(summary), ON) == (CORE, None)


@pytest.mark.parametrize(
    "summary",
    [
        "Her lab is focused on retired workers.",
        "He studies how retired scientists mentor.",
        "She examines retired military members and their health.",
        "His lab is the best place to study emeritus scholars' archives.",
    ],
)
def test_studying_retired_people_is_not_being_retired(summary: str) -> None:
    assert classify(who(summary), ON) == (CORE, None)


@pytest.mark.parametrize(
    "summary",
    [
        "Azra Example is a senior postdoctoral fellow in the lab.",
        "Azra Example is now retired.",
        "He is retired and no longer takes students.",
    ],
)
def test_own_trainee_or_retired_phrases_still_count(summary: str) -> None:
    assert classify(who(summary), ON)[0] in (TRAINEE, EMERITUS)


@pytest.mark.parametrize(
    "title",
    [
        "Dean Emeritus and Professor of Law",
        "Professor of Law; Dean Emeritus",
        "Director Emeritus, Example Institute; Professor of Egyptology",
        "Professor of Economics, Chair Emeritus",
        "Provost Emeritus; Professor",
        "Professor of Economics, Emeritus Dean of the College",
    ],
)
def test_a_past_admin_role_emeritus_is_not_retirement(title: str) -> None:
    assert classify(who(title=title), ON) == (CORE, None)
    assert classify(who(contacts_title=title), ON) == (CORE, None)


@pytest.mark.parametrize(
    "summary",
    [
        "Her group will start a new NSF project in 2027 with colleagues across the department.",
        "His appointment as editor begins with the journal in 2027.",
    ],
)
def test_future_projects_are_not_incoming_starts(summary: str) -> None:
    assert classify(who(summary, last_checked=LATE_2026), ON) == (CORE, None)


def test_an_incoming_postdoc_is_a_trainee() -> None:
    summary = "She joins the department in September 2027 as a postdoctoral scholar."
    assert classify(who(summary, last_checked=LATE_2026), ON)[0] == TRAINEE
    titled = who(summary, title="Postdoctoral Scholar", last_checked=LATE_2026)
    assert classify(titled, ON)[0] == TRAINEE


def test_an_emeritus_title_wins_over_an_incoming_start() -> None:
    summary = "He joins UChicago in January 2027."
    item = who(summary, title="Professor Emeritus", last_checked=LATE_2026)
    assert classify(item, ON)[0] == EMERITUS


def test_a_mismatched_or_pi_lab_crawl_is_not_their_own_lab() -> None:
    from atelier.models import LabCrawl

    base = who(departments=())
    for check in ("mismatch", "pi_lab"):
        crawl = LabCrawl("https://azra.example.edu/", TODAY, "ok", "none found", lab_check=check)
        assert classify(replace(base, lab_crawl=crawl), ON) == (CORE, None)


def test_an_unconfirmed_lab_link_is_not_evidence_of_a_move() -> None:
    from atelier.models import LAB_UNCONFIRMED

    for status in LAB_UNCONFIRMED:
        found = Contacts(lab_url="https://azra.example.edu/", lab_status=status)
        assert classify(replace(who(departments=()), contacts=found), ON) == (CORE, None)


def test_an_affiliate_with_an_outside_lab_is_elsewhere_not_moved() -> None:
    item = _lab("https://lab.example.edu/", ("Statistics affiliates and visiting scholars",))
    assert classify(item, ON) == (ELSEWHERE, "primary appointment elsewhere: example.edu")


def test_associate_roster_staff_get_a_neutral_note() -> None:
    assert classify(who(departments=(KICP,)), ON) == (
        TRAINEE,
        f"research staff or associate listing ({KICP})",
    )


@pytest.mark.parametrize(
    "summary",
    [
        "Many alumni of the lab have moved to Harvard, MIT and Stanford.",
        "Several of his students have since moved to Google and DeepMind.",
        "Her postdoc Jurek Roe has moved to Stanford as an assistant professor.",
        "The lab has moved to Example University's new building.",
        "Has moved to Example University as a professor.",
    ],
)
def test_someone_else_moving_does_not_move_a_rostered_person(summary: str) -> None:
    status, note = classify(who(summary, last_checked=LATE_2026), ON)
    assert status == CORE
    assert note is None or note.startswith("check: ")


@pytest.mark.parametrize("subject", ["She", "They", "Azra", "Example", "Azra Example"])
def test_the_person_moving_is_still_a_strong_claim(subject: str) -> None:
    summary = f"Wikipedia says {subject} has moved to Westbrook University as a Founders Professor."
    assert classify(who(summary, last_checked=LATE_2026), ON)[0] == MOVED


@pytest.mark.parametrize(
    "rank",
    [
        "Assistant Instructional Professor",
        "Senior Instructional Professor of Computer Science",
        "Associate Clinical Professor",
    ],
)
def test_a_bare_directory_professor_does_not_cancel_a_more_specific_rank(rank: str) -> None:
    # an older page parse dropped "Instructional": "Professor" from the page, the rank from
    # the profile and the roster
    item = replace(who(title=rank, contacts_title="Professor"), extras=Enrichment(title=rank))
    assert classify(item, ON)[0] == NON_TENURE_LINE


def test_a_page_professorship_still_outranks_a_menu_lecturer_title() -> None:
    assert classify(who(title="Lecturer", contacts_title="Professor of Physics"), ON)[0] == CORE
