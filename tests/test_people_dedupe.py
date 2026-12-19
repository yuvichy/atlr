"""One row per real person: cross-listed faculty records fold into one."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from atelier.models import (
    LAB_FROM_PAGE,
    LAB_VERIFIED,
    Contacts,
    LabCrawl,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.people_dedupe import (
    PeopleReport,
    dedupe_people,
    namesakes,
    person_key,
    said_same,
    split_conflicts,
)

TODAY = date(2026, 12, 19)


def person(
    name: str,
    pid: str,
    *,
    email: str | None = None,
    url: str | None = None,
    depts: tuple[str, ...] = (),
    fields: tuple[str, ...] = (),
    works: tuple[str, ...] = (),
    urls: tuple[str, ...] = (),
    directory: bool = True,
    **kw: object,
) -> Opportunity:
    item = make_opportunity(
        id=pid,
        type=OppType.LAB,
        title=name,
        today=TODAY,
        source_urls=urls or ((url,) if url else ()),
        fields=fields,
        contact_name=name,
        contact_url=url,
        contact_email=email,
        recent_works=works,
        origin="directory" if directory else "openalex",
    )
    return replace(item, in_directory=directory, departments=depts, **kw)  # type: ignore[arg-type]


def run(
    *items: Opportunity, previous: tuple[str, ...] = ()
) -> tuple[list[Opportunity], PeopleReport]:
    return dedupe_people(list(items), previous_ids=previous)


def test_person_key_rules() -> None:
    assert person_key("Medrean A. Tryn") == "medrean tryn"
    assert person_key("R. Tamsin Oyelle (Tam)") == "tamsin oyelle"
    assert person_key("Dr. Jorén Núñez, MD PhD") == "joren nunez"
    assert person_key("J. Smith") == "j smith"
    assert person_key("Dr.") == ""


def test_same_email_merges_and_unions_departments() -> None:
    a = person(
        "Ysolde Marrable",
        "a1",
        email="ymarrable@dept-c.uchicago.edu",
        depts=("Dept A",),
        url="https://dept-a.uchicago.edu/p/ym",
    )
    b = person(
        "Ysolde Marrable",
        "b1",
        email="ymarrable@dept-c.uchicago.edu",
        depts=("Dept B", "Dept C"),
        url="https://dept-b.uchicago.edu/p/ym",
    )
    items, report = run(a, b)
    assert len(items) == 1
    one = items[0]
    assert one.departments == ("Dept A", "Dept B", "Dept C")
    assert one.merged_ids == ("b1",)
    assert set(one.source_urls) == {
        "https://dept-a.uchicago.edu/p/ym",
        "https://dept-b.uchicago.edu/p/ym",
    }
    assert report.merges[0].ids == ("a1", "b1")
    assert report.ambiguous == ()


def test_same_local_part_on_uchicago_subdomains_matches() -> None:
    a = person("Aiko Gesoust", "a", email="gesoust@cs.uchicago.edu")
    b = person("Aiko P. Gesoust", "b", email="gesoust@math.uchicago.edu")
    items, _ = run(a, b)
    assert len(items) == 1


def test_different_emails_never_merge_even_with_same_fields() -> None:
    f = ("machine learning", "statistics")
    a = person("Wenxi Tsai", "a", email="wzhapadaex@uchicago.edu", fields=f)
    b = person("Wenxi Tsai", "b", email="wtsai@uchicago.edu", fields=f)
    items, report = run(a, b)
    assert len(items) == 2
    assert report.ambiguous[0].ids == ("a", "b")
    assert "email" in report.ambiguous[0].reason


def test_same_name_without_corroboration_is_ambiguous() -> None:
    a = person("Wenxi Tsai", "a", depts=("Chemistry",), fields=("chemistry",))
    b = person("Wenxi Tsai", "b", depts=("Medicine",), fields=("oncology",))
    items, report = run(a, b)
    assert [i.id for i in items] == ["a", "b"]
    assert report.merges == ()
    assert report.ambiguous[0].names == ("Wenxi Tsai", "Wenxi Tsai")


def test_shared_profile_or_openalex_url_merges() -> None:
    oa = "https://openalex.org/A1"
    a = person("Aldis Desk", "a", urls=("https://pme/x", oa))
    b = person("Aldis P. Desk", "b", urls=(oa,), directory=False)
    items, _ = run(a, b)
    assert len(items) == 1
    assert items[0].in_directory


def test_shared_contact_or_lab_url_merges() -> None:
    a = person("Breatal Seo", "a", url="https://lab.example.org/breatal/")
    b = person("Breatal Seo", "b", url="https://lab.example.org/breatal")
    assert len(run(a, b)[0]) == 1
    c = person("Doug Roe", "c", contacts=Contacts(lab_url="https://roe.org/lab/"))
    d = person("Doug Roe", "d", contacts=Contacts(page_url="https://roe.org/lab"))
    assert len(run(c, d)[0]) == 1


def test_shared_work_title_merges() -> None:
    a = person("Melisende Tse", "a", works=("A  Paper on Things",))
    b = person("Melisende Tse", "b", works=("a paper on things",))
    assert len(run(a, b)[0]) == 1


def test_topics_alone_never_merge_but_are_noted() -> None:
    a = person("Medrean Tryn", "a", fields=("quantum information", "quantum optics", "x"))
    b = person("Medrean A. Tryn", "b", fields=("Quantum Information", "Quantum Optics"))
    items, report = run(a, b)
    assert len(items) == 2
    assert report.ambiguous[0].reason == "same name, only topics overlap"
    c = person("Medrean Tryn", "c", fields=("physics",))
    d = person("Medrean Tryn", "d", fields=("Physics", "chemistry"))
    assert run(c, d)[1].ambiguous[0].reason == "same name, no corroboration"


def test_generic_fields_do_not_corroborate() -> None:
    a = person("Wenxi Tsai", "a", fields=("machine learning", "statistics"))
    b = person("Wenxi Tsai", "b", fields=("machine learning", "statistics"))
    assert len(run(a, b)[0]) == 2


def test_nickname_and_initial_match() -> None:
    a = person("R. Tamsin Oyelle (Tam)", "a", email="m@uchicago.edu", directory=False)
    b = person("Tamsin Oyelle", "b", email="m@uchicago.edu")
    items, _ = run(a, b)
    assert len(items) == 1
    assert items[0].id == "b"  # directory record outranks an OpenAlex-only one


def test_same_directory_two_links_is_two_people() -> None:
    a = person("Wenxi Tsai", "a", url="https://d.edu/1", sources=("Dir",), fields=("alpha", "beta"))
    b = person("Wenxi Tsai", "b", url="https://d.edu/2", sources=("Dir",), fields=("alpha", "beta"))
    items, report = run(a, b)
    assert len(items) == 2
    assert "directory" in report.ambiguous[0].reason


def test_conflicting_group_is_not_merged() -> None:
    # a~b and b~c by a shared page, but a and c have different emails: all stay apart
    a = person("Li Wenxi", "a", email="x1@uchicago.edu", urls=("https://u/a",), directory=False)
    b = person("Li Wenxi", "b", urls=("https://u/a", "https://u/c"), directory=False)
    c = person("Li Wenxi", "c", email="y2@uchicago.edu", urls=("https://u/c",), directory=False)
    items, report = run(a, b, c)
    assert len(items) == 3
    assert {x.reason for x in report.ambiguous} >= {
        "different emails (joined through a third record)"
    }


def test_survivor_prefers_previous_id_then_directory_then_order() -> None:
    a = person("Ailsa Leung", "a", email="al@uchicago.edu", directory=False)
    b = person("Ailsa Leung", "b", email="al@uchicago.edu")
    c = person("Ailsa Leung", "c", email="al@uchicago.edu")
    assert run(a, b, c)[0][0].id == "b"
    items, _ = run(a, b, c, previous=("c",))
    assert items[0].id == "c"
    assert set(items[0].merged_ids) == {"a", "b"}


def test_merge_keeps_best_fields_and_position() -> None:
    other = person("Zed Z", "z")
    head = person("Ailsa Leung", "a", email="al@uchicago.edu", url="https://pme/ann")
    dup = person(
        "Ailsa A. Leung",
        "b",
        email="al@uchicago.edu",
        url="https://lee-lab.org/",
        fields=("f1",),
        works=("w1", "w2"),
        former_ids=("old",),
        merged_ids=("m",),
        faculty_status="core",
        faculty_note="Argonne joint appointment",
        faculty_check="listed",
        research_active=True,
        research_evidence=("papers",),
        contacts=Contacts(email="al@uchicago.edu", lab_url="https://lee-lab.org/"),
        sources=("Dir B",),
    )
    items, _ = run(head, other, dup)
    assert [i.id for i in items] == ["a", "z"]
    one = items[0]
    assert one.merged_ids == ("b", "old", "m")
    assert one.faculty_status == "core" and one.faculty_note == "Argonne joint appointment"
    assert one.faculty_check == "listed" and one.research_active is True
    assert one.research_evidence == ("papers",)
    assert one.contacts is not None and one.contacts.lab_url == "https://lee-lab.org/"
    assert one.contact_url == "https://pme/ann"
    assert one.recent_works == ("w1", "w2") and one.fields == ("f1",)
    assert "Dir B" in one.sources


def test_head_values_win_and_blanks_fill() -> None:
    head = person(
        "Ailsa Leung",
        "a",
        email="al@uchicago.edu",
        faculty_status="adjunct",
        faculty_note="n",
        contacts=Contacts(email="al@uchicago.edu"),
        research_active=False,
    )
    dup = person(
        "Ailsa Leung",
        "b",
        email="al@uchicago.edu",
        faculty_status="core",
        faculty_note="m",
        contacts=Contacts(lab_url="x"),
    )
    one = run(head, dup)[0][0]
    assert one.faculty_status == "adjunct" and one.faculty_note == "n"
    assert one.contacts == Contacts(email="al@uchicago.edu", lab_url="x")
    assert one.research_active is False


def test_unverified_status_is_replaced_and_missing_email_filled() -> None:
    head = person(
        "Ailsa Leung",
        "a",
        url="https://pme/ann",
        faculty_status="unverified",
        urls=("https://pme/ann", "https://oa/1"),
    )
    dup = person(
        "Ailsa Leung",
        "b",
        email="al@uchicago.edu",
        url="https://other/ann",
        faculty_status="emeritus",
        urls=("https://oa/1",),
    )
    one = run(head, dup)[0][0]
    assert one.faculty_status == "emeritus"
    assert one.contact_email == "al@uchicago.edu"


def test_non_people_and_blank_names_untouched() -> None:
    opp = make_opportunity(
        id="o", type=OppType.POSITION, title="Ailsa Leung", today=TODAY, source_urls=("https://p",)
    )
    opp2 = replace(opp, id="o2")
    blank1, blank2 = (
        person("Dr.", "x", email="e@uchicago.edu"),
        person("Dr.", "y", email="e@uchicago.edu"),
    )
    items, report = run(opp, opp2, blank1, blank2)
    assert len(items) == 4 and report == PeopleReport((), ())


def test_idempotent_and_report_counts() -> None:
    a = person("Ailsa Leung", "a", email="al@uchicago.edu")
    b = person("Ailsa Leung", "b", email="al@uchicago.edu")
    once, report = run(a, b)
    twice, again = dedupe_people(once)
    assert twice == once and again.merges == ()
    assert report.removed == 1


def test_gmail_style_foreign_domain_local_part_is_not_enough() -> None:
    a = person("Heapraix Watson", "a", email="heapraix@example.edu")
    b = person("Heapraix Watson", "b", email="heapraix@lab.example.gov")
    items, report = run(a, b)
    assert len(items) == 2 and report.ambiguous


def test_researchers_with_orcid_free_openalex_only_pair_is_ambiguous() -> None:
    a = person("Jo Kim", "a", directory=False)
    b = person("Jo Kim", "b", directory=False)
    assert len(run(a, b)[0]) == 2


def test_no_known_status_keeps_the_head_and_page_contacts_fill() -> None:
    head = person(
        "Ailsa Leung",
        "a",
        email="al@uchicago.edu",
        faculty_status="unverified",
        contacts=Contacts(),
    )
    dup = person(
        "Ailsa Leung",
        "b",
        email="al@uchicago.edu",
        contacts=Contacts(
            page_url="https://p",
            page_read=True,
            title="Prof",
            email="al@uchicago.edu",
            email_url="https://e",
            lab_url="https://lab",
            lab_status="page",
        ),
    )
    one = run(head, dup)[0][0]
    assert one.faculty_status == "unverified"
    assert one.contacts is not None and one.contacts.page_url == "https://p"
    assert one.contacts.title == "Prof" and one.contacts.page_read
    assert one.contacts.email_url == "https://e" and one.contacts.lab_url == "https://lab"


def test_a_fold_keeps_the_lab_verified_by_hand_and_its_name() -> None:
    link = "https://lantern.example.org/"
    hand = Contacts(
        lab_url=link, lab_status=LAB_VERIFIED, lab_name="Lantern Lab", lab_name_status=LAB_VERIFIED
    )
    page = Contacts(lab_url="https://old.example.org/", lab_status=LAB_FROM_PAGE, title="Prof")
    a = person("Ailsa Leung", "a", email="al@example.edu", contacts=page)
    b = person("Ailsa Leung", "b", email="al@example.edu", contacts=hand)
    for pair in ((a, b), (b, a)):
        [one] = run(*pair)[0]
        assert one.contacts is not None and one.contacts.lab_url == link
        assert one.contacts.lab_status == LAB_VERIFIED and one.contacts.lab_name == "Lantern Lab"
    # a name without a site of its own never costs the other record its link
    named = replace(b, contacts=replace(hand, lab_url=None, lab_status=None))
    [one] = run(a, named)[0]
    assert one.contacts is not None
    assert (one.contacts.lab_url, one.contacts.lab_name) == (page.lab_url, "Lantern Lab")


def test_a_directory_listing_page_is_not_a_person_page() -> None:
    listing = "https://dir.example.edu/people/"
    a = person("Wenxi Tsai", "a", urls=(listing,), sources=("Dir",))
    b = person("Wenxi Tsai", "b", urls=(listing,), sources=("Dir",))
    items, report = run(a, b)
    assert len(items) == 2 and "directory" in report.ambiguous[0].reason
    c = person("Wenxi Tsai", "c", urls=(listing,), sources=("Dir A",))
    d = person("Wenxi Tsai", "d", urls=(listing,), sources=("Dir B",))
    assert len(run(c, d)[0]) == 2  # no profile link on either: the page is the directory's


def test_configured_listing_urls_never_count() -> None:
    listing = "https://dir.example.edu/people/"
    a = person("Wenxi Tsai", "a", url="https://a.edu/wz", urls=("https://a.edu/wz", listing))
    b = person("Wenxi Tsai", "b", url="https://b.edu/wz", urls=("https://b.edu/wz", listing))
    assert len(dedupe_people([a, b])[0]) == 1
    assert len(dedupe_people([a, b], listing_urls=[listing])[0]) == 2


def test_same_directory_same_profile_link_is_one_person() -> None:
    a = person("Ailsa Leung", "a", url="https://d.edu/ann", sources=("Dir",))
    b = person("Ailsa Leung", "b", url="https://d.edu/ann/", sources=("Dir",))
    assert len(run(a, b)[0]) == 1


def test_split_conflicts_restores_originals_when_emails_now_differ() -> None:
    a = person("Ailsa Leung", "a", url="https://pme/ann", email="al@uchicago.edu")
    b = person("Ailsa Leung", "b", url="https://pme/ann", email="aleung@uchicago.edu")
    c = person("Zed Z", "z")
    folded = person(
        "Ailsa Leung", "a", url="https://pme/ann", email="al@uchicago.edu", merged_ids=("b",)
    )
    got = replace(folded, contacts=Contacts(email="other@elsewhere.edu"), faculty_check="listed")
    items, split = split_conflicts([got, c], {"a": [a, b]})
    assert split == {"a"} and [i.id for i in items] == ["a", "b", "z"]
    assert items[0].contacts == got.contacts and items[0].faculty_check == "listed"
    assert items[1] == b


def test_split_conflicts_keeps_consistent_merges_and_unknown_items() -> None:
    a = person("Ailsa Leung", "a", email="al@uchicago.edu")
    b = person("Ailsa Leung", "b", url="https://p/ann")
    merged = replace(a, contacts=Contacts(email="al@uchicago.edu"))
    other = person("Zed Z", "z")
    items, split = split_conflicts([merged, other], {"a": [a, b]})
    assert items == [merged, other] and split == set()
    # survivor not among the originals (renamed id): nothing to give its contacts to, still safe
    items, split = split_conflicts(
        [merged], {"a": [b, replace(b, id="c", contact_email="x@y.edu")]}
    )
    assert split == {"a"} and len(items) == 2  # a record with another address contradicts it


def test_apart_ids_are_never_remerged() -> None:
    a = person("Ailsa Leung", "a", email="al@uchicago.edu")
    b = person("Ailsa Leung", "b", email="al@uchicago.edu")
    items, report = dedupe_people([a, b], apart={"a", "b"})
    assert len(items) == 2 and "split" in report.ambiguous[0].reason
    assert len(dedupe_people([a, b], apart={"a"})[0]) == 1


def test_a_shared_profile_lab_url_or_email_merges_and_keeps_every_department() -> None:
    def with_profile(item: Opportunity, **kw: object) -> Opportunity:
        base = dict(  # noqa: C408
            lab_url=None, summary=None, own_words=None, own_words_url=None, tags=(),
            undergrad_quote=None, undergrad_quote_url=None, undergrad_policy="not_mentioned",
            strict_rule_quote=None, strict_rule_url=None, checked=TODAY,
        )  # fmt: skip
        base.update(kw)
        return replace(item, profile=LabProfile(**base))  # type: ignore[arg-type]

    a = with_profile(
        person("Pat Example", "a", depts=("Statistics",)), lab_url="https://b.uchicago.edu/lab"
    )
    b = with_profile(
        person("Pat Example", "b", depts=("Neuroscience",), directory=False),
        lab_url="https://b.uchicago.edu/lab",
    )
    out, report = run(a, b)
    assert len(out) == 1 and set(out[0].departments) == {"Statistics", "Neuroscience"}
    assert report.removed == 1
    c = with_profile(person("Pat Roe", "c"), email="proe@uchicago.edu")
    d = person("Pat Roe", "d", email="proe@uchicago.edu", directory=False)
    assert len(run(c, d)[0]) == 1
    other = with_profile(
        person("Pat Example", "e", directory=False), lab_url="https://elsewhere.org/lab"
    )
    assert len(run(a, other)[0]) == 2


def test_host_only_urls_and_role_addresses_never_prove_two_people_are_one() -> None:
    a = person("Tirion Poe", "a", url="https://dept.example.edu/", depts=("A",))
    b = person("Tirion Poe", "b", url="https://dept.example.edu", directory=False)
    assert len(run(a, b)[0]) == 2
    c = person("Kasia Leung", "c", email="info@cs.uchicago.edu")
    d = person("Kasia Leung", "d", email="info@cs.uchicago.edu", directory=False)
    assert len(run(c, d)[0]) == 2
    e = person("Kasia Leung", "e", email="kleung@cs.example.edu")
    f = person("Kasia Leung", "f", email="kleung@cs.example.edu", directory=False)
    assert len(run(e, f)[0]) == 1


def test_a_shared_email_or_page_never_joins_different_names() -> None:
    a = person("Ailsa Roe", "a", email="lab@x.uchicago.edu", url="https://x.example.edu/lab")
    b = person("Becky Roe", "b", email="lab@x.uchicago.edu", url="https://x.example.edu/lab")
    assert len(run(a, b)[0]) == 2


# ---- cross-roster matching (department families, affiliate rosters, lab rows) ---------------


def roster(
    name: str, pid: str, *sources: str, origin: str = "directory", **kw: object
) -> Opportunity:
    """A record read off UChicago rosters ``sources`` (a directory, or an AI-read page)."""
    directory = origin == "directory"
    item = person(name, pid, depts=sources if directory else (), directory=directory, **kw)
    return replace(item, sources=sources, origin=origin, contact_name=name if directory else None)


def crawl(url: str) -> LabCrawl:
    return LabCrawl(lab_url=url, checked=TODAY, status="ok", signal="welcomes", pages=2)


def test_an_interdisciplinary_roster_lists_a_department_member() -> None:
    a = roster("Seawast Leapir", "a", "Example Collegium")
    b = roster("Seawast Z. Leapir", "b", "Law School", email="leapir@uchicago.edu")
    items, report = run(a, b)
    assert len(items) == 1 and report.merges[0].rules == ("affiliate roster",)
    assert items[0].title == "Seawast Leapir"


def test_a_department_less_uchicago_record_joins_a_roster_record() -> None:
    nih = person(
        "Bexa P. Thiskeanysk", "n", directory=False, origin="reporter", sources=("NIH RePORTER",)
    )
    a = roster("Bexa Thiskeanysk", "a", "Neuroscience Institute")
    items, report = run(a, nih)
    assert len(items) == 1 and report.merges[0].rules == ("affiliate roster",)
    # two department-less records alone never join on a name
    nih2 = replace(nih, id="n2")
    assert len(run(nih, nih2)[0]) == 2


def test_display_name_is_cleaned_and_the_tail_kept_as_a_topic() -> None:
    a = roster("Geketh Vebean, PhD", "a", "Medicine: Genetic Medicine")
    b = roster("Geketh  Vebean", "b", "Human Genetics", origin="ai")
    c = roster("Jurek Doe – Example Imaging & AI", "c", "Medicine dept: Radiology", origin="ai")
    d = roster("Astronomy undergraduate research (open meetings)", "d", "Astronomy", origin="ai")
    items, _ = run(a, b, c, d)
    assert [i.title for i in items] == [
        "Geketh Vebean",
        "Jurek Doe",
        "Astronomy undergraduate research (open meetings)",
    ]
    assert items[0].contact_name == "Geketh Vebean"
    assert items[1].contact_name is None and "Example Imaging & AI" in items[1].fields


def test_common_names_need_a_concrete_shared_identifier() -> None:
    a = roster("Wenxi Tsai", "a", "Computer Science")
    b = roster("Wenxi Tsai", "b", "Statistics")
    items, report = run(a, b)
    assert len(items) == 2
    assert report.ambiguous[0].reason == "common name, no shared identifier"
    oa = "https://openalex.org/A123"
    a2, b2 = replace(a, source_urls=(*a.source_urls, oa)), replace(b, source_urls=(oa,))
    items, report = run(a2, b2)
    assert len(items) == 1 and report.merges[0].rules == ("openalex",)
    c = roster("Orrin Cheung", "c", "Computational and Applied Mathematics")
    d = person("Orrin Cheung", "d", directory=False, faculty_check="affiliation")
    assert len(run(c, d)[0]) == 2


def test_different_departments_in_different_families_never_join() -> None:
    econ = roster("Corwin Sonind", "a", "Mathematics")
    phil = roster("Corwin Sonind", "b", "Music")
    items, report = run(econ, phil)
    assert len(items) == 2
    assert report.ambiguous[0].reason == "different departments and topics"
    neuro = roster("Traifen Prequaineav", "c", "Neuroscience Institute")
    english = roster("Traifen Prequaineav", "d", "English Language and Literature")
    items, report = run(neuro, english)
    assert len(items) == 2 and report.ambiguous[0].reason == "different department families"
    # a department-less record cannot bridge them
    nih = person("Traifen Prequaineav", "n", directory=False, origin="reporter")
    assert len(run(neuro, english, nih)[0]) == 2


def test_shared_topics_let_different_departments_join_a_family_roster() -> None:
    f = ("rare-event sampling", "molecular simulation")
    a = roster("Thuhull Rearn", "a", "Chemistry", fields=f)
    b = roster("Thuhull Rearn", "b", "Statistics", fields=f)
    assert run(a, b)[1].ambiguous[0].reason == "different department families"
    c = roster("Thuhull Rearn", "c", "Chemistry", fields=f)
    d = roster("Thuhull Rearn", "d", "James Franck Institute", "Statistics", fields=f)
    assert len(run(c, d)[0]) == 1


def test_one_profile_path_joins_rosters_in_different_families() -> None:
    """Divisions publish one central directory on several department hosts, so the same
    profile path on two UChicago hosts is one entry: it joins an uncommon name across
    department families and home departments (a chemist on the applied-math roster), also
    when a group on either side brings more records. A common name never joins on a path."""
    a = roster(
        "Odo Sample",
        "a",
        "Chemistry",
        url="https://jfi.uchicago.edu/people/profile/odo-sample/",
    )
    b = roster(
        "Odo Sample",
        "b",
        "Computational and Applied Mathematics",
        url="https://cam.uchicago.edu/people/profile/odo-sample/",
    )
    nih = person("Odo R. Sample", "n", directory=False, origin="reporter", urls=(a.source_urls))
    items, report = run(a, b, nih)
    assert len(items) == 1 and "profile path" in report.merges[0].rules
    econ_dir = roster(
        "Mabon Example",
        "h",
        "Economics",
        url="https://economics.uchicago.edu/directory/mabon-example",
    )
    socio = roster(
        "Mabon Example",
        "ps",
        "Sociology faculty associates",
        url="https://sociology.uchicago.edu/directory/Mabon-Example",
    )
    assert len(run(econ_dir, socio)[0]) == 1
    # a record from a division's central directory vouches for its profile path
    classics = roster(
        "Mabon Example",
        "p",
        "Classics",
        "Humanities Division directory",
        url="https://classics.uchicago.edu/faculty/example",
    )
    econ_fac = roster(
        "Mabon Example", "l", "Economics", url="https://economics.uchicago.edu/faculty/example"
    )
    assert len(run(classics, econ_fac)[0]) == 1
    c = roster(
        "Ailsa Tsai", "c", "Chemistry", url="https://chem.uchicago.edu/people/profile/ailsa-tsai"
    )
    d = roster(
        "Ailsa Tsai", "d", "Statistics", url="https://stat.uchicago.edu/people/profile/ailsa-tsai"
    )
    assert len(run(c, d)[0]) == 2


def test_different_emails_still_veto_a_context_join() -> None:
    a = roster("Jarvis Drokyst", "a", "Astronomy and Astrophysics", email="jd@uchicago.edu")
    b = roster("Jarvis Drokyst", "b", "Kavli Institute", email="drokyst@kavli.example.edu")
    items, report = run(a, b)
    assert len(items) == 2 and report.ambiguous[0].reason == "different emails"
    # a group mailbox is nobody's own address
    c = roster("Liadan Hovel", "c", "Physics", email="hovelgroup@uchicago.edu")
    d = roster(
        "Liadan Hovel",
        "d",
        "Physics faculty",
        email="lh@uchicago.edu",
    )
    assert len(run(c, d)[0]) == 1


def test_a_leading_initial_needs_an_identifier() -> None:
    """ "Y. Quinn Doe" and "Yara Quinn Doe" are compared (their given initials differ, so
    records are bucketed by surname) but join only on a concrete shared identifier."""
    a = roster("Y. Quinn Doe", "a", "Pritzker School of Molecular Engineering")
    b = roster("Yara Quinn Doe", "b", "Pritzker School of Molecular Engineering faculty")
    items, report = run(a, b)
    assert len(items) == 2
    assert report.ambiguous[0].reason == "leading initial, no shared identifier"
    a2 = replace(a, contact_email="yqdoe@example.edu")
    b2 = replace(b, contact_email="yqdoe@example.edu")
    assert len(run(a2, b2)[0]) == 1


def test_elsewhere_and_openalex_only_records_never_join_on_context() -> None:
    a = roster("Ottoline Pougreall", "a", "Physics")
    staff = person(
        "Ottoline Pougreall", "b", directory=False, sources=("OpenAlex lab staff: Example Lab",)
    )
    assert len(run(a, staff)[0]) == 2
    listed = replace(staff, id="c", faculty_check="listed")
    assert len(run(a, listed)[0]) == 1
    p = roster("Pat Thiskeanysk", "p", "Physics", origin="parser")
    q = person("Pat Thiskeanysk", "q", directory=False, faculty_check="listed")
    assert len(run(p, q)[0]) == 2  # neither is read off a roster


def test_a_conflicting_member_blocks_a_context_join_of_groups() -> None:
    a = roster("Brisen Naipusk", "a", "Surgery", origin="ai", email="bp@uchicago.edu")
    b = roster("Brisen P. Naipusk", "b", "Medicine: Example Section A", email="bp@uchicago.edu")
    c = roster("Brisen Naipusk", "c", "Medicine: Example Section B", email="other@uchicago.edu")
    items, report = run(a, b, c)
    assert len(items) == 2 and {m.rules for m in report.merges} == {("email",)}


def test_profile_path_on_two_uchicago_hosts() -> None:
    a = roster(
        "Pogresh Betyll",
        "a",
        "Computer Science",
        url="https://cs.uchicago.edu/people/pogresh-betyll/",
    )
    b = roster(
        "Pogresh Betyll",
        "b",
        "Example Collegium",
        url="https://computerscience.uchicago.edu/people/pogresh-betyll",
    )
    items, report = run(a, b)
    assert len(items) == 1 and report.merges[0].rules == ("profile path",)
    e = roster(
        "Pogresh Betyll",
        "e",
        "Example Collegium",
        contacts=Contacts(page_url="https://dsi.uchicago.edu/people/pogresh-betyll"),
    )
    f = roster(
        "Pogresh Betyll",
        "f",
        "TTIC",
        url="https://ttic.uchicago.edu/people/pogresh-betyll/",
    )
    assert run(e, f)[1].merges[0].rules == ("profile path",)
    c = roster(
        "Pogresh Betyll",
        "c",
        "Physics",
        url="https://elsewhere.org/people/pogresh-betyll",
    )
    d = roster("Pogresh Betyll", "d", "Statistics", url="https://other.org/people/pogresh-betyll")
    assert len(run(c, d)[0]) == 2


def test_a_lab_row_folds_into_its_pi_and_carries_the_lab() -> None:
    pi = roster("Dorita Yevrandt", "pi", "Neuroscience Institute")
    lab = roster(
        "Yevrandt Laboratory (Dorita Yevrandt)",
        "lab",
        "Neurobiology",
        origin="ai",
        lab_crawl=crawl("https://primatelab.example.edu/"),
    )
    lab2 = roster(
        "Yevrandt Laboratory – Dorita Yevrandt (Neurobiology)",
        "lab2",
        "Computational Neuroscience program roster",
        origin="ai",
    )
    other = roster("Lomeand L. Yevrandt", "w", "Astronomy and Astrophysics")
    items, report = run(lab, pi, lab2, other, previous=("lab", "pi", "lab2"))
    assert [i.id for i in items] == ["pi", "w"]
    one = items[0]
    assert one.title == "Dorita Yevrandt" and set(one.merged_ids) == {"lab", "lab2"}
    assert one.lab_crawl is not None and one.lab_crawl.lab_url == "https://primatelab.example.edu/"
    assert "Neurobiology" in one.sources
    assert report.merges[0].rules == ("department family",)


def test_lab_rows_of_one_lab_without_a_pi_row_stay_a_lab() -> None:
    a = roster("Thilen L. Thirk Lab", "a", "Molecular Genetics and Cell Biology", origin="ai")
    b = roster("Thilen L. Thirk Lab", "b", "Organismal Biology and Anatomy", origin="ai")
    items, _ = run(a, b)
    assert len(items) == 1 and items[0].title == "Thilen L. Thirk Lab"
    solo = roster("Sigrim Lab", "e", "Medicine dept: Pathology", origin="ai")
    assert run(solo)[0] == [solo]


def test_a_lab_named_for_a_surname_folds_into_the_one_pi_of_its_family() -> None:
    pi = roster("Joran Brestaiv", "pi", "Human Genetics", origin="ai")
    lab = roster("Brestaiv Lab", "lab", "Ecology and Evolution", origin="ai")
    poet = roster("Ailsa Brestaiv", "x", "English Language and Literature")
    items, report = run(pi, lab, poet)
    assert [i.id for i in items] == ["pi", "x"] and items[0].merged_ids == ("lab",)
    assert report.merges[0].rules == ("lab named for the surname",)
    # two Yangs in the family: the lab row stays
    y1 = roster("Fintan Yeung", "y1", "Ben May Department for Cancer Research")
    y2 = roster("Tobias Yeung", "y2", "Human Genetics", origin="ai")
    yang = roster("Yorin Lab", "lab", "Medicine dept: Pathology", origin="ai")
    assert len(run(y1, y2, yang)[0]) == 3
    # the same lab page also proves it; a conflicting record never takes it
    page = "https://thuprairk.uchicago.edu/lab"
    kom = roster("Wan Thuprairk", "k", "Physics", contacts=Contacts(lab_url=page))
    kl = roster(
        "Thuprairk Lab", "kl", "Medicine dept: Pathology", origin="ai", lab_crawl=crawl(page)
    )
    assert len(run(kom, kl)[0]) == 1
    no_pi = roster("Sigrim Lab", "e", "Medicine dept: Pathology", origin="ai")
    assert len(run(no_pi, poet)[0]) == 2


def test_merged_row_takes_the_best_evidenced_profile_and_why() -> None:
    def prof(summary: str) -> LabProfile:
        return LabProfile(
            lab_url=None, summary=summary, own_words=None, own_words_url=None, tags=(),
            undergrad_quote=None, undergrad_quote_url=None, undergrad_policy="not_mentioned",
            strict_rule_quote=None, strict_rule_url=None, checked=TODAY,
        )  # fmt: skip

    head = roster("Pogresh Betyll", "a", "Computer Science", profile=prof("NLP."), why_match="nlp")
    rich = roster(
        "Pogresh Betyll",
        "b",
        "TTIC",
        profile=prof("Studies how language models generate text and why decoding fails."),
        why_match="language models and decoding",
    )
    one = run(head, rich, previous=("a", "b"))[0][0]
    assert one.id == "a"
    assert one.profile is not None and one.profile.summary.startswith("Studies")  # type: ignore[union-attr]
    assert one.why_match == "language models and decoding"


def test_a_starred_duplicate_keeps_its_star_through_merged_ids() -> None:
    """Stars live in the browser under item ids; the page moves a star saved under a merged
    id to the survivor (``site/app.js``, re-keyed items), so the duplicate's id and its own
    former ids must all reach the survivor's ``merged_ids``."""
    starred = roster(
        "Macsen Phan", "starred", "Computer Science", former_ids=("older",), email="m@uchicago.edu"
    )
    keeper = roster("Macsen Phan", "keeper", "Example Collegium", email="m@uchicago.edu")
    items, _ = run(starred, keeper, previous=("keeper",))
    assert [i.id for i in items] == ["keeper"]
    assert set(items[0].merged_ids) == {"starred", "older"}


def test_report_lists_the_rules() -> None:
    import json
    import tempfile
    from pathlib import Path

    from atelier.people_dedupe import save_report

    _, report = run(
        roster("Seawast Leapir", "a", "Example Collegium"),
        roster("Seawast Leapir", "b", "Law School"),
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "r.json"
        save_report(path, report.merges, report.ambiguous, TODAY)
        assert json.loads(path.read_text())["merged"][0]["rules"] == ["affiliate roster"]


# ---- a personal lab site is a concrete identifier ------------------------------------------


def openalex_copy(name: str, pid: str, lab: str, **kw: object) -> Opportunity:
    """An OpenAlex record of a UChicago author (no department), carried with its lab crawl."""
    item = person(
        name,
        pid,
        directory=False,
        urls=(f"https://openalex.org/A{pid}",),
        sources=("OpenAlex: machine learning",),
        faculty_check="listed",
        **kw,
    )
    return replace(item, contact_name=None, lab_crawl=crawl(lab))


def test_a_shared_personal_lab_site_joins_even_a_common_name() -> None:
    """A lab site at the root of its own host ("https://azra-tse.github.io/") is one person's
    page: it joins a directory record and its OpenAlex copy, common name or not."""
    li = roster(
        "Azra Tse",
        "dir",
        "Computer Science",
        "Computational and Applied Mathematics",
        email="tl@uchicago.edu",
        contacts=Contacts(lab_url="https://azra-tse.github.io/"),
    )
    items, report = run(li, openalex_copy("Azra Tse", "oa", "https://azra-tse.github.io/"))
    assert [i.id for i in items] == ["dir"] and items[0].merged_ids == ("oa",)
    assert report.merges[0].rules == ("page",)


def test_three_copies_of_one_person_with_one_lab_site_are_one_row() -> None:
    site = "https://example-cm.github.io/"
    a = replace(
        roster("Ailsa Seo", "a", "Statistics", "Data Science Institute"), lab_crawl=crawl(site)
    )
    b = replace(
        roster("Ailsa Seo", "b", "Computational and Applied Mathematics", email="cm@uchicago.edu"),
        contacts=Contacts(lab_url=site),
    )
    c = openalex_copy("Ailsa Seo", "c", site)
    items, _ = run(a, b, c)
    assert len(items) == 1 and set(items[0].merged_ids) == {"b", "c"}


def test_a_department_or_platform_host_is_never_a_lab_identifier() -> None:
    """Two people of a common name whose "lab" is a department's home page (a host that
    serves many people's pages, or a configured listing's host) or a platform root stay apart."""
    dept = "https://chemistry.uchicago.edu/"
    a = replace(roster("Ailsa Tsai", "a", "Chemistry"), lab_crawl=crawl(dept))
    b = replace(roster("Ailsa Tsai", "b", "Physics"), lab_crawl=crawl(dept))
    others = [
        roster(n, n, "Chemistry", url=f"https://chemistry.uchicago.edu/people/{n}")
        for n in ("ailsa-roe", "becky-poe", "cy-doe", "di-moe")
    ]
    assert len([i for i in run(a, b, *others)[0] if i.title == "Ailsa Tsai"]) == 2
    items, _ = dedupe_people([a, b], listing_urls=["https://chemistry.uchicago.edu/faculty"])
    assert len(items) == 2
    gh = "https://github.io/"
    c = replace(roster("Ailsa Tsai", "c", "Chemistry"), lab_crawl=crawl(gh))
    d = replace(roster("Ailsa Tsai", "d", "Physics"), lab_crawl=crawl(gh))
    assert len(run(c, d)[0]) == 2
    # a lab page the crawl found belongs to the PI's lab, not this person: never an identifier
    e = replace(a, id="e", lab_crawl=replace(crawl("https://pi.example.org/"), lab_check="pi_lab"))
    f = replace(b, id="f", lab_crawl=replace(crawl("https://pi.example.org/"), lab_check="pi_lab"))
    assert len(run(e, f)[0]) == 2


# ---- review fixes: weak names, shared lab roots, profile paths, freshness ------------------


def test_coauthors_whose_given_names_start_alike_stay_apart_on_a_shared_paper() -> None:
    """Regression: "Yori S. Kobayashi" and "Yorin P. Kobayashi" (and "Wuxin" and "Wuxing Kobayashi") agreed as
    a short form, so one co-authored paper folded two people into one row."""
    paper = ("A Shared Paper on Things",)
    yan = roster("Yori S. Kobayashi", "yan", "Medicine", works=paper)
    yang = person(
        "Yorin P. Kobayashi",
        "yang",
        directory=False,
        urls=("https://openalex.org/A77",),
        faculty_check="listed",
        works=paper,
    )
    assert len(run(yan, yang)[0]) == 2
    wx = roster("Wuxin Kobayashi", "wx", "Chemistry", works=paper)
    wg = roster("Wuxing Kobayashi", "wg", "Physics", works=paper)
    assert len(run(wx, wg)[0]) == 2


def test_a_listing_or_an_unaliased_slug_path_never_joins_across_families() -> None:
    """Regression: two name-only directory entries share their listings' path
    ("people/faculty") and two unrelated department sites use one slug template; neither is
    one profile published on two hosts."""
    phil = roster(
        "Mabon Example",
        "p",
        "Philosophy",
        urls=("https://philosophy.uchicago.edu/people/faculty",),
    )
    surg = roster(
        "Mabon Example", "s", "Surgery", urls=("https://surgery.uchicago.edu/people/faculty",)
    )
    listings = [
        "https://philosophy.uchicago.edu/people/faculty",
        "https://surgery.uchicago.edu/people/faculty",
    ]
    assert len(dedupe_people([phil, surg], listing_urls=listings)[0]) == 2
    assert len(run(phil, surg)[0]) == 2  # a directory entry's source URL is its listing
    a = roster(
        "Mabon Example",
        "a",
        "Philosophy",
        url="https://philosophy.uchicago.edu/directory/mabon-example",
    )
    b = roster(
        "Mabon Example",
        "b",
        "Surgery",
        url="https://surgery.uchicago.edu/directory/mabon-example",
    )
    items, report = run(a, b)
    assert len(items) == 2 and report.ambiguous[0].reason == "different departments and topics"
    # in one family an unaliased path is still a context join (checked after the families)
    c = roster("Ailsa Example", "c", "Chemistry", url="https://chem.uchicago.edu/p/ailsa-example")
    d = roster("Ailsa Example", "d", "Physics", url="https://phys.uchicago.edu/p/ailsa-example")
    assert run(c, d)[1].merges[0].rules == ("profile path",)
    e = roster("Ailsa Example", "e", "Philosophy", url="https://philosophy.uchicago.edu/x/ailsa-ex")
    f = person(
        "Ailsa Example",
        "f",
        directory=False,
        origin="reporter",
        urls=("https://surgery.uchicago.edu/x/ailsa-ex",),
    )
    assert run(e, f)[1].merges[0].rules == ("profile path",)


def test_a_rekeyed_directory_record_survives_over_a_carried_copy_with_fresh_data() -> None:
    """After carry-over, last run's OpenAlex copy (id in the previous run, old data) meets
    this run's re-keyed directory record (its old id in ``former_ids``): the directory record
    survives, and its freshly read contacts and status are kept."""
    old = date(2026, 11, 1)
    oa = ("https://openalex.org/A42",)
    carried = replace(
        person("Ailsa Roe", "oa", directory=False, urls=oa, faculty_check="listed"),
        last_checked=old,
        contacts=Contacts(
            lab_url="https://old-lab.example.org/",
            page_url="https://old.example.org/ann",
            title="Professor",
        ),
        faculty_status="core",
    )
    fresh = replace(
        roster("Ailsa Roe", "new", "Chemistry"),
        source_urls=oa,
        former_ids=("dir-old",),
        contacts=Contacts(lab_url="https://new-lab.example.org/"),
        faculty_status="moved",
    )
    items, _ = run(carried, fresh, previous=("oa", "dir-old"))
    assert [i.id for i in items] == ["new"] and items[0].merged_ids == ("oa",)
    one = items[0]
    assert one.contacts is not None and one.contacts.lab_url == "https://new-lab.example.org/"
    assert one.contacts.title == "Professor"  # blanks still filled from the others
    assert one.faculty_status == "moved" and one.last_checked == TODAY
    # a newly listed directory record (unknown id) still beats the carried copy
    unknown = replace(fresh, id="brand-new", former_ids=())
    assert [i.id for i in run(carried, unknown, previous=("oa",))[0]] == ["brand-new"]


def test_fresh_fields_win_even_when_a_carried_record_is_the_head() -> None:
    """A carried person row survives over this run's lab row, but contacts, status, faculty
    check and enrichment come from the freshest record, and a dismissal that came with a
    re-keyed record is kept."""
    old = date(2026, 11, 1)
    site = "https://roe.example.org/"
    carried = replace(
        roster("Ailsa Roe", "row", "Chemistry"),
        last_checked=old,
        stale=True,
        contacts=Contacts(
            lab_url=site,
            email="old@uchicago.edu",
            page_url="https://old.example.org/ann",
            title="Professor",
        ),
        faculty_status="core",
        faculty_check="affiliation",
    )
    lab = replace(
        roster("Ailsa Roe Lab", "lab", "Chemistry labs"),
        contact_name=None,
        contacts=Contacts(lab_url=site, email="old@uchicago.edu"),
        faculty_status="emeritus",
        faculty_check="listed",
        former_ids=("lab-old",),
        status=Status.DISMISSED,
    )
    items, _ = run(carried, lab, previous=("row", "lab-old"))
    assert [i.id for i in items] == ["row"]
    one = items[0]
    assert one.faculty_status == "emeritus" and one.faculty_check == "listed"
    assert one.contacts is not None and one.contacts.title == "Professor"
    assert one.status is Status.DISMISSED and not one.stale and one.last_checked == TODAY
    # a dismissed merged copy without a re-key never hides the person
    plain = replace(lab, former_ids=())
    assert run(carried, plain, previous=("row",))[0][0].status is Status.ACTIVE


def test_a_malformed_url_never_stops_the_merges() -> None:
    """One malformed lab URL anywhere (carried AI text) used to raise in the whole
    ``dedupe_people`` call, so every merge was lost."""
    bad = roster(
        "Zed Poe",
        "z",
        "Physics",
        url="https://[bad]/x",
        contacts=Contacts(lab_url="https://[bad]/x", page_url="https://[bad]/y"),
    )
    a = person("Melisende Tse", "a", works=("A Paper on Things",))
    b = person("Melisende Tse", "b", works=("a paper on things",))
    items, _ = run(bad, a, b, replace(bad, id="z2"))
    assert [i.id for i in items].count("a") == 1 and "b" not in [i.id for i in items]


def test_a_lab_row_named_for_the_surname_shares_its_pi_root() -> None:
    """A lab row named only for a surname ("Roe Lab") holding the PI's own root does not
    make the root shared: the lab folds into its PI through that page. A lab row of another
    surname holding it does."""
    root = "https://roe.example.org/"
    pi = roster("Ailsa Roe", "pi", "Chemistry", contacts=Contacts(lab_url=root))
    lab = replace(
        roster("Roe Lab", "lab", "Medicine"), contact_name=None, contacts=Contacts(lab_url=root)
    )
    items, report = run(pi, lab)
    assert [i.id for i in items] == ["pi"] and report.merges[0].rules == (
        "lab named for the surname",
    )
    other = replace(lab, id="poe", title="Poe Lab")
    assert len(run(pi, lab, other)[0]) == 3


def test_contradicting_names_never_fold_through_a_third_record() -> None:
    """Two co-authors with different middle initials share one paper and stay apart; an
    OpenAlex record without a middle initial listing the paper must not fold them into one
    person. Neither do two different given names joined through a leading-initial record."""
    x = person("Yorin P. Kobayashi", "x", depts=("Medicine",), works=("Paper P",))
    z = person("Yorin S. Kobayashi", "z", depts=("Physics",), works=("Paper P",))
    assert len(run(x, z)[0]) == 2
    y = person("Yorin Kobayashi", "y", directory=False, works=("Paper P",), faculty_check="listed")
    items, report = run(x, z, y)
    assert [i.id for i in items] == ["x", "z", "y"] and not report.merges
    reasons = {a.ids: a.reason for a in report.ambiguous}
    assert reasons[("x", "z")] == "different names (joined through a third record)"
    yan = person("Yori Kobayashi", "yan", depts=("Medicine",), url="https://example.org/p1")
    yang = person("Yorin Kobayashi", "yang", depts=("Medicine",), url="https://example.org/p2")
    initial = person(
        "Y. Kobayashi",
        "init",
        directory=False,
        urls=("https://example.org/p1", "https://example.org/p2"),
    )
    items, report = run(yan, yang, initial)
    assert len(items) == 3 and not report.merges


def test_a_known_dismissal_survives_a_fresh_unknown_copy() -> None:
    """The user dismissed a person known by id A; A's roster failed, so A is carried with old
    data, and this run reads a new copy B (never seen). B survives for its fresh data, but the
    person stays dismissed: the user never saw B."""
    old = date(2026, 11, 1)
    oa = ("https://openalex.org/A42",)
    known = replace(
        roster("Ailsa Roe", "A", "Chemistry", urls=oa), last_checked=old, status=Status.DISMISSED
    )
    fresh = person("Ailsa Roe", "B", directory=False, urls=oa, faculty_check="listed")
    items, _ = dedupe_people([known, fresh], previous_ids=("A",), dismissed=("A",))
    assert [(i.id, i.status) for i in items] == [("B", Status.DISMISSED)]
    # another known, not dismissed record of the person keeps it shown
    other = replace(person("Ailsa Roe", "C", urls=oa), sources=("Other",))
    items, _ = dedupe_people([known, fresh, other], previous_ids=("A", "C"), dismissed=("A",))
    assert len(items) == 1 and items[0].status is Status.ACTIVE


def test_a_copy_dismissed_under_its_own_id_never_hides_the_person() -> None:
    """A merged copy dismissed under its own current id (it also has an unrelated former id)
    never hides the survivor; a dismissal that came through its former id does."""
    oa = ("https://openalex.org/A42",)
    head = roster("Ailsa Roe", "D", "Chemistry", urls=oa)
    copy = replace(
        person("Ailsa Roe", "C", directory=False, urls=oa, faculty_check="listed"),
        former_ids=("C-old",),
        status=Status.DISMISSED,
    )
    items, _ = dedupe_people([head, copy], previous_ids=("D", "C"), dismissed=("C",))
    assert [(i.id, i.status) for i in items] == [("D", Status.ACTIVE)]
    items, _ = dedupe_people([head, copy], previous_ids=("D", "C"), dismissed=("C-old",))
    assert [(i.id, i.status) for i in items] == [("D", Status.DISMISSED)]
    # the survivor's own dismissal always stands
    gone = replace(head, status=Status.DISMISSED)
    items, _ = dedupe_people([gone, copy], previous_ids=("D", "C"), dismissed=("C", "D"))
    assert [(i.id, i.status) for i in items] == [("D", Status.DISMISSED)]


def test_people_you_said_are_one_person_fold() -> None:
    """Re-QA (DESIGN 50): two rows of one common name with no shared identifier stay apart
    (one on each of two rosters); People's = says they are one
    person, and that is the identifier. A former or merged id counts as the record's own."""
    a = person("Tobias Park", "a", depts=("Computer Science",))
    b = person("Tobias Park", "b", depts=("Example Collegium",))
    items, report = run(a, b)
    assert len(items) == 2 and report.ambiguous[0].reason == "common name, no shared identifier"
    items, report = dedupe_people([a, b], together=[("b", "a")])
    assert len(items) == 1 and report.merges[0].rules == ("you said so",)
    old = replace(b, id="b2", former_ids=("b",))
    items, _ = dedupe_people([a, old], together=[("a", "b")])
    assert len(items) == 1
    # someone else's pair, or a pair of one id, joins nothing
    items, _ = dedupe_people([a, b], together=[("a", "z"), ("a", "a")])
    assert len(items) == 2


def test_a_conflict_still_keeps_what_you_said_apart() -> None:
    """Two different own emails are two people even when you said one: the report says why."""
    a = person("Tobias Park", "a", email="jp@uchicago.edu", depts=("Physics",))
    b = person("Tobias Park", "b", email="jpark@cs.uchicago.edu", depts=("Physics",))
    items, report = dedupe_people([a, b], together=[("a", "b")])
    assert len(items) == 2
    assert report.ambiguous[0].reason.startswith("you said one person, but ")


def test_namesakes_are_the_rows_you_said_so_would_fold() -> None:
    """Re-QA 2 (DESIGN 50): People's = matched printed names, so it missed 30 of 91 groups the
    dedupe reads as one name ("Wren M Hollis" / "Wren M. Hollis", "Pat Tamsin" / "Patricia L.
    Tamsin"). ``namesakes`` is the dedupe's own reading: every row it offers, said to be one
    person, folds; a conflict is named; different middle initials and other names are left
    out."""
    a = person("Wren M Hollis", "a", depts=("Physics",))
    b = person("Wren M. Hollis", "b", depts=("Example Collegium",))
    c = person("Wren Hollis", "c", depts=("History",), directory=False)
    d = person("Wren Q. Hollis", "d", depts=("Art",), directory=False)  # middle clashes with a, b
    e = person("Pat Tamsin", "e", depts=("Music",))
    f = person("Patricia L. Tamsin", "f", depts=("Law",), directory=False)
    g = person("Tirion Orley", "g", email="so@uchicago.edu", depts=("Music",))
    h = person("Tirion Orley", "h", email="sorley@uchicago.edu", depts=("Law",))
    lab = person("Oskar Venn Lab", "lab", contact_name=None, depts=("Physics",))
    pi = person("Oskar Venn", "pi", depts=("Chemistry",), directory=False)
    other = person("Wendell Hollis", "x", depts=("Physics",))
    prog = replace(person("Wren Hollis", "prog"), type=OppType.EVENT)
    got = namesakes([a, b, c, d, e, f, g, h, lab, pi, other, prog])
    ids = {k: sorted(n["id"] for n in v) for k, v in got.items()}
    assert ids["a"] == ["b", "c"] and ids["b"] == ["a", "c"]
    assert ids["c"] == ["a", "b", "d"] and ids["d"] == ["c"]
    assert ids["e"] == ["f"] and ids["lab"] == ["pi"]
    assert "x" not in got and "prog" not in got
    assert got["g"] == [{"id": "h", "apart": "different emails"}]
    assert all(n["apart"] is None for k in "abcdef" for n in got[k])
    # what = offers, the refresh folds
    items, _ = dedupe_people([a, b], together=[("a", "b")])
    assert len(items) == 1
    items, _ = dedupe_people([e, f], together=[("e", "f")])
    assert len(items) == 1
    items, _ = dedupe_people([lab, pi], together=[("pi", "lab")])
    assert len(items) == 1
    items, _ = dedupe_people([g, h], together=[("g", "h")])
    assert len(items) == 2


def _hidden_clash() -> list[Opportunity]:
    """Two rows a shared page proves one person, and a third whose name fits only one of them."""
    page = ("https://example.org/tarrow",)
    return [
        person("Alder Tarrow", "a", depts=("Physics",)),
        person("D. Alder Tarrow", "b", depts=("Medicine",), urls=page, directory=False),
        person("Dorita Alder Tarrow", "c", depts=("Music",), urls=page, directory=False),
    ]


def test_what_you_said_never_blocks_a_fold_the_dedupe_proves() -> None:
    """Re-QA 3 (DESIGN 50): = on a row whose other half clashes with a third record split the
    whole group, so three rows stayed three although two share a page. What you said joins
    last: refused, and reported, it leaves every other join as it was."""
    rows = _hidden_clash()
    items, report = dedupe_people(rows, together=[("a", "b")])
    assert [set(m.ids) for m in report.merges] == [{"b", "c"}] and len(items) == 2
    assert [(a.ids, a.reason) for a in report.ambiguous] == [
        (("a", "b"), "you said one person, but different names with a row it is joined to")
    ]
    # the same for a join on context: the emails of the first two differ
    e = person("Wilmot Quarl", "e", email="wq@uchicago.edu", depts=("Physics",))
    f = person("Wilmot Quarl", "f", depts=("James Franck Institute",))
    g = person("Wilmot Quarl", "g", email="wilmot@uchicago.edu", depts=("Law",))
    alone, _ = dedupe_people([e, f, g])
    said, report = dedupe_people([e, f, g], together=[("f", "g")])
    assert [i.id for i in said] == [i.id for i in alone] and len(said) == 2
    assert "different emails" in report.ambiguous[-1].reason


def test_what_you_said_joins_two_of_a_group_the_dedupe_splits() -> None:
    """A page two people's records share proves nothing about a third record on it (a group
    with a conflict inside is kept apart whole), so your word on two of them decides."""
    page = ("https://example.org/orley",)
    a = person("Tirion Orley", "a", email="so@uchicago.edu", urls=page, directory=False)
    b = person("Tirion Orley", "b", email="sorley@uchicago.edu", urls=page, directory=False)
    c = person("Tirion Orley", "c", urls=page, directory=False)
    assert len(dedupe_people([a, b, c])[0]) == 3
    _, report = dedupe_people([a, b, c], together=[("a", "c")])
    assert [(set(m.ids), m.rules) for m in report.merges] == [({"a", "c"}, ("you said so",))]


def test_namesakes_say_what_the_refresh_would_do() -> None:
    """Re-QA 3: ``apart`` was read off the two rows alone, so a clash with a third record the
    refresh joins to one of them was promised as a fold. Every pair's reading is the dedupe's
    own answer to "you said so" on it, with the listing pages it is given."""
    rows = [
        *_hidden_clash(),
        person("Tirion Orley", "g", email="so@uchicago.edu", depts=("Music",)),
        person("Tirion Orley", "h", email="sorley@uchicago.edu", depts=("Law",)),
        person("Tirion Orley", "i", depts=("Art",)),
    ]
    listing = ("https://example.org/tarrow",)
    for listings in ((), listing):
        near = namesakes(rows, listing_urls=listings)
        for a, others in near.items():
            for n in others:
                b = n["id"]
                assert b is not None
                items, _ = dedupe_people(rows, listing_urls=listings, together=[(a, b)])
                one = any({a, b} <= {i.id, *i.merged_ids} for i in items)
                assert one == (n["apart"] is None), (listings, a, n)
    near = namesakes(rows)
    assert near["a"] == [{"id": "b", "apart": "different names with a row it is joined to"}]
    assert namesakes(rows, listing_urls=listing)["a"] == [{"id": "b", "apart": None}]


def test_said_same_reads_the_tracking_file(tmp_path: Path) -> None:
    path = tmp_path / "tracking.json"
    warnings: list[str] = []
    assert said_same(path, warnings) == () and warnings == []
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "items": {
                    "a": {"same": ["b", "", 3, "a"], "star": True},
                    "c": {"same": "d"},
                    "g": {"same": ["g"]},
                    # re-QA 4: moved to the id that survived the fold, the set still names both
                    "h": {"same": ["h", "i"], "moved_from": ["i"]},
                    "k": {"same": ["l", "m"]},
                    "e": "not a record",
                    "f": {"note": "x"},
                },
            }
        ),
        encoding="utf-8",
    )
    pairs = (("a", "b"), ("h", "i"), ("k", "l"), ("k", "m"), ("l", "m"))
    assert said_same(path, warnings) == pairs and warnings == []
    path.write_text("{broken", encoding="utf-8")
    assert said_same(path, warnings) == ()
    assert warnings and "could not read your tracking file" in warnings[0]
    path.write_text(json.dumps({"items": []}), encoding="utf-8")
    assert said_same(path, warnings) == () and len(warnings) == 2
