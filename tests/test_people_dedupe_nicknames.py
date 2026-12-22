"""People dedupe through nicknames, leading initials and shared lab roots (the name rules in
``person_names`` applied to roster, OpenAlex and lab-crawl records)."""

from dataclasses import replace

from test_people_dedupe import crawl, openalex_copy, roster, run

from atelier.models import Contacts


def test_one_person_on_rosters_of_one_family_is_one_row() -> None:
    a = roster("Zachary Neaprebylt", "a", "Computer Science", "Data Systems Example")
    b = roster("Zachary Neaprebylt", "b", "Mathematics")
    c = roster("Zach Neaprebylt", "c", "Statistics", email="zach@institute.example.edu")
    items, report = run(a, b, c)
    assert [i.id for i in items] == ["a"] and set(items[0].merged_ids) == {"b", "c"}
    assert report.merges[0].rules == ("department family",)


def test_ambiguous_nicknames_and_middle_initials_need_an_identifier() -> None:
    a = roster("Jerry Grusydriv", "a", "Microbiology")
    b = roster("Gerald Grusydriv", "b", "Microbiology research staff")
    items, report = run(a, b)
    assert len(items) == 2
    assert report.ambiguous[0].reason == "ambiguous nickname, no shared identifier"
    a2 = replace(a, contact_email="jgrusydriv@uchicago.edu")
    b2 = replace(b, contact_email="jgrusydriv@uchicago.edu")
    assert len(run(a2, b2)[0]) == 1
    c = roster("Joran A. Thiskeanysk", "c", "Physics")
    d = roster("Joran B. Thiskeanysk", "d", "Physics research scientists")
    assert run(c, d)[1].ambiguous[0].reason == "different middle initials"
    assert run(a, roster("Siwan Quarry", "s", "Microbiology"))[1].ambiguous == ()


def test_a_nickname_or_initial_with_a_shared_lab_host_is_one_person_and_keeps_the_star() -> None:
    """The user starred the OpenAlex copy; the directory record survives and lists the starred
    id in ``merged_ids`` so the star moves to it."""
    kris = roster(
        "Kris Roe",
        "kris",
        "Computer Science",
        "Example Quantum Center",
        email="kroe@cs.example.edu",
        contacts=Contacts(lab_url="https://www.lab-roe.cs.uchicago.edu/"),
        faculty_status="core",
    )
    starred = replace(
        openalex_copy("Kristopher Q. Roe", "starred", "https://www.lab-roe.cs.uchicago.edu/"),
        faculty_check="affiliation",
        faculty_status="unverified",
    )
    items, _ = run(starred, kris, previous=("kris", "starred"))
    assert [i.id for i in items] == ["kris"]
    assert items[0].merged_ids == ("starred",) and items[0].faculty_status == "core"
    short = replace(
        roster("Y. Quinn Doe", "m1", "Physics"), lab_crawl=crawl("https://yqd.example.org")
    )
    full = replace(
        roster("Yara Quinn Doe", "m2", "Chemistry"), lab_crawl=crawl("https://yqd.example.org/")
    )
    assert len(run(short, full)[0]) == 1


def test_a_weak_name_agreement_never_joins_on_a_shared_paper() -> None:
    """A listed short form, a leading initial or different middle initials need an email, an
    OpenAlex author or a page: a shared work title is what co-authors have in common."""
    paper = ("A Shared Paper on Things",)
    phil = roster("Phil Roe", "c", "Chemistry", works=paper)
    phillip = roster("Phillip Roe", "cr", "Physics", works=paper)
    assert len(run(phil, phillip)[0]) == 2
    mid_a = roster("Joran A. Roe", "ja", "Chemistry", works=paper)
    mid_b = roster("Joran B. Roe", "jb", "Physics", works=paper)
    assert len(run(mid_a, mid_b)[0]) == 2
    init_a = roster("Y. Quinn Roe", "ya", "Chemistry", works=paper)
    init_b = roster("Yara Quinn Roe", "yb", "Physics", works=paper)
    assert len(run(init_a, init_b)[0]) == 2
    same_a = roster("Ailsa Roe", "sa", "Chemistry", works=paper)
    same_b = roster("Ailsa Roe", "sb", "Physics", works=paper)
    assert len(run(same_a, same_b)[0]) == 1
    oa = ("https://openalex.org/A5",)
    assert len(run(replace(phil, source_urls=oa), replace(phillip, source_urls=oa))[0]) == 1


def test_a_pi_lab_root_shared_with_a_trainee_or_another_person_is_not_an_identifier() -> None:
    """A PI's lab site inherited by lab members is not one person's page: a root is personal
    only when everyone holding it has one name, and never when a trainee or a partner holds
    it."""
    root = "https://roe-lab.example.org/"
    pi = roster("Phil Roe", "pi", "Chemistry", contacts=Contacts(lab_url=root))
    trainee = roster(
        "Phillip Roe",
        "tr",
        "Physics",
        contacts=Contacts(lab_url=root),
        faculty_status="trainee",
    )
    assert len(run(pi, trainee)[0]) == 2
    # the PI's own OpenAlex copy does not join through a root that another person holds
    ann = roster("Ailsa Tse", "ann", "Chemistry", contacts=Contacts(lab_url=root))
    bo = roster("Bo Kobayashi", "bo", "Chemistry", contacts=Contacts(lab_url=root))
    copy = openalex_copy("Ailsa Tse", "oa", root)
    assert len([i for i in run(ann, bo, copy)[0] if i.title == "Ailsa Tse"]) == 2
    # without the other holder it is Ailsa Tse's own site
    assert len([i for i in run(ann, copy)[0] if i.title == "Ailsa Tse"]) == 1
