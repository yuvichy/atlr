"""Reading a lab's own website: scope, links, statements, people lists, own words."""

from collections.abc import Callable
from functools import partial
from typing import Any

import pytest
from linear_timing import (
    MIN_GROWTH,
    SCALE,
    SUPERLINEAR,
    assert_costs_at_most,
    assert_linear,
    growth,
    repeat_to,
)
from selectolax.lexbor import LexborHTMLParser

from atelier.enrich import labsite as L

PEOPLE = """<html><head><title>Smith Lab | University of Chicago</title>
<meta name="description" content="The Smith Lab studies how neural circuits compute decisions in mice."></head>
<body><h1>Smith Lab</h1><h2>Research areas</h2><ul><li>Decision making</li><li>Neural circuits</li>
<li>x</li></ul><h2>People</h2>
<h3>Graduate Students</h3><ul><li>Ailsa Leung, PhD student</li><li>Bo Cheung</li></ul>
<h3>Undergraduate Researchers (2)</h3><ul><li>Jurek Doe (BS 2027)</li><li>Al Roe</li><li>Al Roe</li></ul>
<h3>Alumni</h3><h4>Undergraduates</h4><ul><li>Old Timer</li></ul>
<h3>Collaborators</h3><ul><li>Cy Visitor</li></ul>
<p><b>Postdocs</b></p><p><b>Postdocs</b></p><p>Pat Kim</p>
<script>var x = "Undergraduates Zed Zed";</script></body></html>"""


@pytest.mark.parametrize(
    ("host", "domain"),
    [
        ("lab.example.com", "example.com"),
        ("www.lab.co.uk", "lab.co.uk"),
        ("a.b.uchicago.edu.", "uchicago.edu"),
    ],
)
def test_registrable(host: str, domain: str) -> None:
    assert L.registrable(host) == domain


def test_own_domain_scope_allows_subdomains_only_on_the_same_domain() -> None:
    scope = L.lab_scope("https://smith-lab.org/")
    assert scope.prefix is None
    assert L.in_scope(scope, "https://people.smith-lab.org/x")
    assert not L.in_scope(scope, "https://other.org/x")
    assert not L.in_scope(scope, "ftp://smith-lab.org/x")
    assert not L.in_scope(scope, "https://smith-lab.org:8080/x")
    assert not L.in_scope(scope, "https://[bad/")


@pytest.mark.parametrize(
    ("home", "prefix"),
    [
        ("https://cs.uchicago.edu/people/jurek-bennett/", "/people/jurek-bennett"),
        ("https://voices.uchicago.edu/smithlab/", "/smithlab"),
        ("https://sites.google.com/view/quill-lab/home", "/view/quill-lab"),
        ("https://sites.google.com/view/quill-lab/home/people", "/view/quill-lab"),
        ("https://x.github.io/index.html", ""),
        ("https://people.cs.uchicago.edu/~jane/index.html", "/~jane"),
        ("https://smith.uchicago.edu/", ""),
    ],
)
def test_shared_hosts_are_limited_to_the_labs_own_path(home: str, prefix: str) -> None:
    assert L.lab_scope(home).prefix == prefix


def test_shared_host_scope_checks_host_and_path() -> None:
    scope = L.lab_scope("https://voices.uchicago.edu/smithlab/")
    assert L.in_scope(scope, "https://voices.uchicago.edu/smithlab/people")
    assert L.in_scope(scope, "https://www.voices.uchicago.edu/SmithLab")
    assert not L.in_scope(scope, "https://voices.uchicago.edu/otherlab/people")
    assert not L.in_scope(scope, "https://voices.uchicago.edu/smithlab2")
    assert not L.in_scope(scope, "https://cs.uchicago.edu/smithlab")
    whole = L.lab_scope("https://smith.uchicago.edu/")
    assert L.in_scope(whole, "https://smith.uchicago.edu/anything")


def test_candidate_links_ranks_undergrad_and_join_before_people() -> None:
    html = """<a href="/people">People</a><a href="/jobs">Join us</a>
    <a href="/ug">Undergraduates</a><a href="https://x.com/people">P</a><a href="/f.pdf">people</a>
    <a href="mailto:a@b.c">people</a><a href="">people</a><a href="/people#top">Team</a>
    <a href="/news">News</a><a href="/lab-members">x</a><a href="/people/">again</a>"""
    scope = L.lab_scope("https://smith.org/")
    links = L.candidate_links(html, "https://smith.org/", scope)
    assert links == [
        (100, "https://smith.org/ug"),
        (90, "https://smith.org/jobs"),
        (70, "https://smith.org/people"),
        (70, "https://smith.org/lab-members"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Motivated undergraduates are welcome to join our group.",
        "Undergraduates are welcome to apply.",
        "Prospective undergraduate students should email me.",
        "Undergraduate research positions are currently available.",
        "Positions are available for undergraduate researchers.",
        "If you are a UChicago undergraduate interested in the lab, write to me.",
        "Undergrads who want to join should email me with a CV.",
        "Keen undergraduate and graduate students are always welcome here.",
        "We often take undergraduates for the summer.",
    ],
)
def test_invitations_are_welcomes(text: str) -> None:
    [found] = L.statements([text])
    assert (found.signal, found.quote) == ("welcomes", text)


@pytest.mark.parametrize(
    "text",
    [
        "We are not currently accepting undergraduate students.",
        "Unfortunately we cannot take undergraduates this year.",
        "We don't have room for undergraduates.",
        "No undergraduate positions are available.",
        "Undergraduates are not being considered at this time.",
        "Undergraduate positions are currently full.",
    ],
)
def test_refusals_are_not_taking(text: str) -> None:
    [found] = L.statements([text])
    assert (found.signal, found.quote) == ("not taking", text)


def test_not_only_is_not_a_refusal_and_past_work_is_has_undergrads() -> None:
    assert L.statements(["Not only graduate students but also undergraduate students."]) == []
    [found] = L.statements(["The lab has mentored many undergraduates since 2011."])
    assert found.signal == "past undergrads"
    assert L.statements(["Nothing here.", ""]) == []


def test_a_sentence_both_refused_and_invited_counts_once_as_refusal() -> None:
    text = "We are not accepting undergraduates but welcome interested undergraduates later."
    signals = {s.signal for s in L.statements([text])}
    assert signals == {"not taking"}


def test_repeated_sentences_are_reported_once() -> None:
    text = "We welcome undergraduates."
    assert len(L.statements([text, text])) == 1


def test_window_is_a_short_verbatim_slice_cut_at_words() -> None:
    long = "Intro words. " + "alpha " * 60 + "we welcome undergraduates " + "omega " * 60 + "end."
    start = long.index("welcome")
    quote = L.window(long, start, start + 7)
    assert 0 < len(quote) <= L.QUOTE_MAX
    assert "welcome" in quote
    assert quote in long
    tiny = "One. Welcome undergrads! Two."
    s = tiny.index("Welcome")
    assert L.window(tiny, s, s + 7) == "Welcome undergrads!"
    huge = "welcome " + "x" * 400
    assert len(L.window(huge, 0, 7)) <= L.QUOTE_MAX


def test_undergrad_snippets_are_capped_and_distinct() -> None:
    blocks = [
        "Undergrads help. Undergrads help.",
        "College students too.",
        "a",
        "undergrad 3",
        "undergrad 4",
        "undergrad 5",
    ]
    out = L.undergrad_snippets(blocks, limit=3)
    assert len(out) == 3 and len(set(out)) == 3
    assert L.undergrad_snippets(["nothing"]) == []
    assert len(L.undergrad_snippets(blocks)) == 4


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Jurek Q. Doe, BS student", "Jurek Q. Doe"),
        ("Dr. Ailsa Leung", "Ailsa Leung"),
        ("Pat van der Berg (2025)", "Pat van der Berg"),
        ("Join the lab", None),
        ("Jurek", None),
        ("Jurek Doe Smith Jones Extra", None),
        ("Research Group", None),
        ("jurek doe", None),
        ("Room 12 Doe", None),
    ],
)
def test_name_of(text: str, name: str | None) -> None:
    assert L.name_of(text) == name


def test_scan_members_counts_current_and_alumni_undergrads_and_members() -> None:
    scan = L.scan_members(PEOPLE)
    assert scan.undergrads == ["Jurek Doe", "Al Roe"]
    assert scan.undergrad_alumni == ["Old Timer"]
    assert scan.members == ["Ailsa Leung", "Bo Cheung", "Jurek Doe", "Al Roe", "Pat Kim"]
    assert scan.has_member_heading
    assert scan.heading == "Undergraduate Researchers (2)"
    assert scan.evidence == "Undergraduate Researchers (2) Jurek Doe (BS 2027)"
    assert scan.evidence in L.text_of(PEOPLE)


def test_a_role_inside_another_section_counts_as_undergraduate() -> None:
    html = "<h2>Members</h2><ul><li>Ailsa Leung, undergraduate researcher</li><li>Bo Cheung, PhD</li></ul>"
    scan = L.scan_members(html)
    assert scan.undergrads == ["Ailsa Leung"]
    assert scan.members == ["Ailsa Leung", "Bo Cheung"]
    assert scan.heading is None


def test_card_layouts_and_name_headings_are_items() -> None:
    html = (
        "<h2>Undergraduates</h2><div class='member'><h4>Ailsa Leung</h4></div>"
        "<div class='team-card'>Bo Cheung</div><div class='plain'>Cy Dee</div>"
        "<table><tr><td>Di Ezzlin</td></tr></table>"
    )
    assert L.scan_members(html).undergrads == ["Ailsa Leung", "Bo Cheung", "Di Ezzlin"]


def test_heading_only_and_page_without_sections() -> None:
    scan = L.scan_members("<h1>Undergraduate Students</h1><p>Welcome to the lab.</p>")
    assert scan.undergrads == [] and scan.evidence is None
    assert scan.evidence is None
    empty = L.scan_members("<p>Hello</p><div></div>")
    assert not empty.has_member_heading and empty.members == []
    alum = L.scan_members("<h2>Alumni</h2><h3>Undergraduates</h3><ul><li>Old Timer</li></ul>")
    assert alum.undergrad_alumni == ["Old Timer"] and alum.alumni_evidence == "Old Timer"


def test_page_pieces() -> None:
    assert L.title_of(PEOPLE) == "Smith Lab | University of Chicago"
    assert L.title_of("<h1> Lab   X </h1>") == "Lab X"
    assert L.title_of("<p>x</p>") is None
    assert L.first_heading(PEOPLE) == "Smith Lab"
    assert L.first_heading("<p>x</p>") is None
    text = L.text_of(PEOPLE)
    assert L.about_of(PEOPLE, text) == (
        "The Smith Lab studies how neural circuits compute decisions in mice."
    )
    prose = (
        "<p>Short.</p><p>Our group investigates how proteins fold inside crowded living cells.</p>"
    )
    assert L.about_of(prose, L.text_of(prose)) == (
        "Our group investigates how proteins fold inside crowded living cells."
    )
    assert L.about_of("<p>Hi</p>", "Hi") is None
    assert L.themes_of(PEOPLE) == ("Decision making", "Neural circuits")
    heads = "<h2>Research</h2><h3>Quantum optics</h3><h3>x</h3><h2>News</h2><h3>Ignored item</h3>"
    assert L.themes_of(heads) == ("Quantum optics",)


def test_segments_are_verbatim_slices_of_the_page_text() -> None:
    html = "<p>One <b>bold</b>ly.</p><ul><li>Two</li></ul><script>no</script>"
    segs = L.segments(html)
    assert segs == ["One boldly.", "Two"]
    assert all(s in L.text_of(html) for s in segs)


def test_dash_only_lines_are_not_headings() -> None:
    assert L.scan_members("<p>\u2014</p><p>Undergraduates</p><p>Ailsa Leung</p>").undergrads == [
        "Ailsa Leung"
    ]


def test_alumni_pages_and_dated_sentences_are_past_not_current() -> None:
    text = "We welcome undergraduates."
    assert [s.signal for s in L.statements([text], past_page=True)] == ["past undergrads"]
    refusal = "We are not accepting undergraduate students."
    assert L.statements([refusal], past_page=True) == []
    news = "March 2021 - The Orrel Lab welcomes undergraduate sailor Nell Jiorith."
    assert [s.signal for s in L.statements([news], year=2026)] == ["past undergrads"]
    assert [s.signal for s in L.statements([news], year=2021)] == ["welcomes"]
    scan = L.scan_members("<h2>Members</h2><ul><li>Ailsa Leung</li></ul>", alumni_page=True)
    assert scan.members == []
    page = "<h2>Undergraduates</h2><ul><li>Old Timer</li></ul>"
    assert L.scan_members(page, alumni_page=True).undergrad_alumni == ["Old Timer"]


def test_a_role_item_is_its_own_evidence() -> None:
    scan = L.scan_members("<h2>Members</h2><ul><li>Ailsa Leung, undergraduate researcher</li></ul>")
    assert scan.evidence == "Ailsa Leung, undergraduate researcher"


ROLE_NEXT_BLOCK = (
    "<h2>Members</h2><p>Pellam Deistion</p><p>(PhD Student)</p><p>Marisol Jeirnell</p>"
    "<p>(Undergraduate)</p><h2>Former Members</h2><p>Wystan Broulten</p><p>Undergraduate Student (2009-2010)</p>"
)
ROLE_IN_PARENS = (
    "<h3>Visiting Students</h3><p>Briallen Skiffince (Sample Institute undergraduate)</p>"
    "<p>Honora Couspell (Example MS)</p><h3>Alumni</h3><p>Old Timer (undergraduate)</p>"
)
ROLE_PLAIN_LINE = (
    "<h2>Current members</h2><p>Ulric Kryrnane</p><p>Undergraduate Student</p><p>Lattice models</p>"
    "<h2>Past members</h2><p>Linnet Queltith</p><p>Undergraduate Student</p>"
)


def test_role_labels_in_the_next_block_or_in_parentheses() -> None:
    mc = L.scan_members(ROLE_NEXT_BLOCK)
    assert mc.undergrads == ["Marisol Jeirnell"] and mc.undergrad_alumni == []
    assert mc.evidence == "Marisol Jeirnell (Undergraduate)"
    assert L.scan_members(ROLE_IN_PARENS).undergrads == ["Briallen Skiffince"]
    plain = L.scan_members(ROLE_PLAIN_LINE)
    assert plain.undergrads == ["Ulric Kryrnane"] and plain.undergrad_alumni == ["Linnet Queltith"]
    assert plain.evidence == "Ulric Kryrnane Undergraduate Student"
    assert "Ulric Kryrnane Undergraduate Student" in L.text_of(ROLE_PLAIN_LINE)


def test_site_titles_and_navigation_are_not_people() -> None:
    assert L.name_of("QX Lambion") is None
    html = "<nav><h2>Undergraduates</h2><p>Ailsa Leung</p></nav><h2>People</h2><p>x</p>"
    assert L.scan_members(html).undergrads == []


def test_dated_roster_pieces_split_current_from_past() -> None:
    block = (
        "Filippo Braeltion, Undergraduate 2012-2014. Now at Example Corp. Evadne Paenolt, "
        "REU Student 2017. Hollis Maerkane, Undergraduate 2026. Jules Hiothince, Undergraduate 2024-present"
    )
    got = L.dated_roles([block], year=2026)
    assert [(c, n) for c, n, _ in got] == [
        (False, "Filippo Braeltion"),
        (False, "Evadne Paenolt"),
        (True, "Hollis Maerkane"),
        (True, "Jules Hiothince"),
    ]
    assert (
        all(q in block for _, _, q in got)
        and got[0][2] == "Filippo Braeltion, Undergraduate 2012-2014"
    )
    assert L.dated_roles(["Nothing here 2020"], year=2026) == []


def test_a_bold_former_students_line_ends_the_current_list() -> None:
    html = (
        "<h3>Current Students</h3><p>Ailsa Leung</p>"
        "<p><b>Past Visitors and Undergraduate Students</b></p>"
        "<p>Yestin Skoulkince</p>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == [] and scan.members == ["Ailsa Leung"]


def test_a_bare_colon_heading_is_not_a_statement_but_the_sentence_after_it_is() -> None:
    blocks = [
        "Openings for Undergraduate Students:",
        "Each term we host a few undergraduates on small research projects.",
    ]
    found = L.statements(blocks)
    assert [s.quote for s in found] == [blocks[1]]
    assert L.statements(blocks[:1]) == []


@pytest.mark.parametrize(
    "home",
    [
        "https://faculty.chicagobooth.edu/example-person",
        "https://home.ttic.edu/~example/",
        "https://labsite.example.edu/~qx/",
    ],
)
def test_a_personal_page_on_a_school_site_stays_on_its_own_path(home: str) -> None:
    scope = L.lab_scope(home)
    assert scope.prefix
    assert not L.in_scope(scope, "https://www.business.example.edu/undergraduate")
    assert not L.in_scope(scope, "https://www.ttic.edu/students/")
    assert L.in_scope(scope, home.rstrip("/") + "/people")


def test_a_lab_with_its_own_domain_is_not_limited_by_a_home_path() -> None:
    assert L.lab_scope("https://smith-lab.org/home").prefix is None
    assert L.lab_scope("https://faculty.example.org/").prefix is None


def test_visitors_and_where_are_they_now_are_past_context() -> None:
    html = (
        "<h2>Group</h2><ul><li>Ailsa Leung (PhD)</li></ul>"
        "<h2>Recent Visitors</h2><ul><li>Leopold Skinane (REU student, Example University)</li></ul>"
        "<h2>Where are they now?</h2><h3>Undergraduates</h3><ul><li>Bo Cheung</li></ul>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == []
    assert scan.undergrad_alumni == ["Leopold Skinane", "Bo Cheung"]


def test_a_mixed_students_heading_under_alumni_names_past_undergrads() -> None:
    html = (
        "<h2>Current Students</h2><ul><li>Ailsa Leung (PhD)</li></ul>"
        "<h2>Alumni</h2><h3>Masters/Undergraduate Students</h3><ul><li>Bo Cheung</li></ul>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == [] and scan.undergrad_alumni == ["Bo Cheung"]
    current = "<h2>People</h2><h3>Masters/Undergraduate Students</h3><ul><li>Bo Cheung</li></ul>"
    assert L.scan_members(current).undergrad_alumni == []


def test_current_list_wins_over_the_alumni_list_on_one_page() -> None:
    html = (
        "<h2>Undergraduate Students</h2><ul><li>Cy Phan</li></ul>"
        "<h2>Alumni</h2><h3>Undergraduate Alumni</h3><ul><li>Old Timer</li></ul>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == ["Cy Phan"] and scan.undergrad_alumni == ["Old Timer"]


def test_reu_headings_followed_by_an_invitation_welcome_undergraduates() -> None:
    heads = frozenset(
        {"Summer REUs", "Undergraduate research positions", "REU", "Summer REUs (2009 and 2010)"}
    )
    blocks = [
        "Summer REUs",
        "We host REU students each summer on small modelling projects in the group.",
    ]
    found = L.statements(blocks, year=2026, headings=heads)
    assert found[0].signal == "welcomes"
    assert found[0].quote.startswith("Summer REUs We host")
    jobs = L.statements(
        ["Undergraduate research positions", "Email me with your CV and interests."], headings=heads
    )
    assert jobs[0].signal == "welcomes"
    old = L.statements(
        [
            "Summer REUs (2009 and 2010)",
            "Students joined us to work on graph sampling and sketches.",
        ],
        year=2026,
        headings=heads | {"Summer REUs (2009 and 2010)"},
    )
    assert old == []  # no invitation word: a description of what students did
    old = L.statements(
        [
            "Summer REUs (2009 and 2010)",
            "We hosted students to work on graph sampling.",
        ],
        year=2026,
        headings=heads,
    )
    assert old[0].signal == "past undergrads"
    assert L.statements(blocks, year=2026) == []  # not an <h*> element: a bold line or a list item
    assert L.statements(["Summer REUs"], headings=heads) == []
    assert L.statements(["REU", "ok"], headings=heads) == []
    assert L.heading_texts("<h2>Summer REUs</h2><p>x</p><h3> </h3><h3>" + "w " * 60 + "</h3>") == {
        "Summer REUs"
    }


def test_in_past_section_looks_up_to_the_nearest_heading() -> None:
    blocks = [
        "Alumni",
        "Ailsa Leung",
        "Quorra spent her college years here as a Sample Institute undergraduate.",
    ]
    quote = "Quorra spent her college years here as a Sample Institute undergraduate."
    assert L.in_past_section(blocks, quote)
    assert not L.in_past_section(["Members", "Ailsa Leung", quote], quote)
    assert not L.in_past_section(["Alumni", "Members", "Ailsa Leung", quote], quote)
    assert not L.in_past_section(blocks, "not on the page")
    assert L.in_past_section(["Former Members", *["Ailsa Leung"] * 5, quote], quote) is True
    assert not L.in_past_section(["Alumni", *["Ailsa Leung"] * 40, quote], quote)
    assert L.in_past_section(["Where are they now?", quote], quote)


CARDS_IN_DIVS = (
    "<h1>Team</h1>"  # a page title, not a members heading
    + "".join(
        f"<div><h2>{n}</h2><div><p>{r}</p></div></div>"
        for n, r in (
            ("Una Poudgeith, PhD", "Principal Investigator"),
            ("Fergus Zospax", "Undergraduate researcher"),
            ("Gisela Nyvrith", "Graduate Student"),
            ("Saoirse Jontock", "Undergraduate researcher"),
        )
    )
)
MEMBER_ROWS = (
    "".join(
        f'<div class="member-row"><div class="member-info"><h4>{n}</h4>'
        f'<p class="member-role">{r}</p></div></div>'
        for n, r in (
            ("Yarrick Theilker", "Undergraduate Student"),
            ("Yannick Kathock", "Lab Manager"),
            ("Davrin Treindell", "Undergraduate Student"),
            ("Orsolya Syvrock", "Principal Investigator"),
        )
    )
    + '<p class="former-members">Former members: Teodric Bulute (Undergraduate Student)</p>'
)
ARTICLE_CARDS = "<div>Group Members</div>" + "".join(
    f"<article><h2><a><span>{n}</span></a></h2><div><div>{r}</div></div></article>"
    for n, r in (
        ("Rhoswen Zovrard", "Graduate student"),
        ("Kittredge Stivrell", "Undergraduate Research Assistant"),
        ("Yolanda Theimick", "Undergraduate Research Assistant"),
    )
)


@pytest.mark.parametrize(
    ("html", "names"),
    [
        (CARDS_IN_DIVS, ["Fergus Zospax", "Saoirse Jontock"]),
        (MEMBER_ROWS, ["Yarrick Theilker", "Davrin Treindell"]),
        (ARTICLE_CARDS, ["Kittredge Stivrell", "Yolanda Theimick"]),
    ],
)
def test_cards_with_a_name_and_a_role_line_and_no_headings(html: str, names: list[str]) -> None:
    scan = L.scan_members(html)
    assert scan.undergrads == names
    assert scan.ug_first is not None and "Undergraduate" in scan.ug_first.title()
    assert names[0] in scan.ug_first
    if html is MEMBER_ROWS:
        assert scan.undergrad_alumni == ["Teodric Bulute"]


BIO_STUDENTS = (
    "<h1>Graduate Students</h1><div><h2>Jasper Jounith</h2><p>Graduate Student</p><p>Likes puzzles.</p></div>"
    "<h1>Student Assistants</h1><div><h4>Sunniva Laerer</h4><p>Student Assistant</p>"
    "<p><span>I am a third-year Linguistics major in the College, "
    "with a second major in Statistics.</span></p></div>"
    "<h1>Lab Alumni</h1><div><h2>Piers Trythen</h2><p>Lab Technician</p>"
    "<p>I was a third-year student in the College when I worked here.</p></div>"
)
BIO_FIRST_YEAR = (
    "<p><strong>Clio Jandane</strong></p><p>Background: my bachelor's degree is from "
    "Sample Institute.</p><p><strong>Mireille Drylmen</strong></p>"
    "<p>Hello! I am a first-year in the College and plan to study "
    "chemistry.</p><p>Outside the lab I paint.</p>"
)


def test_bios_that_say_the_person_is_a_college_student_count_unless_under_alumni() -> None:
    stu = L.scan_members(BIO_STUDENTS)
    assert stu.undergrads == ["Sunniva Laerer"] and stu.undergrad_alumni == []
    assert stu.ug_first is not None and "third-year Linguistics major" in stu.ug_first
    bio = L.scan_members(BIO_FIRST_YEAR)
    assert bio.undergrads == ["Mireille Drylmen"]
    assert bio.ug_first is not None and "first-year in the College" in bio.ug_first
    prof = "<h2>Jurek Roe</h2><p>I teach first-year undergraduates and am a professor.</p>"
    assert L.scan_members(prof).undergrads == []


INLINE_CAPS_LABELS = (
    "<p><strong>GRADUATE STUDENTS</strong></p><p>Lumen Flollard, B.A. Physics</p>"
    "<p><strong>UNDERGRADUATES</strong> Ottoline Jeskey Hamza Theilard</p>"
    "<p><strong>SUMMER RESEARCHERS</strong></p><p>Ivo Billick Sample Academy</p>"
    "<p><strong>ALUMNI</strong> Hesper Floulmell, M.A.</p>"
)


def test_an_inline_heading_with_names_quotes_the_names_and_a_caps_label_is_no_name() -> None:
    scan = L.scan_members(INLINE_CAPS_LABELS)
    assert scan.undergrads == ["Ottoline Jeskey", "Hamza Theilard"]
    assert scan.evidence == "UNDERGRADUATES Ottoline Jeskey Hamza Theilard"
    assert L.name_of("SUMMER RESEARCHERS") is None
    gone = "<p><strong>ALUMNI</strong></p><p><strong>UNDERGRADUATES</strong> Ottoline Jeskey Hamza Theilard</p>"
    assert L.scan_members(gone).undergrads == []
    assert L.scan_members("<p>UNDERGRADUATES</p>").undergrads == []


def test_inline_lists_need_capitalised_names() -> None:
    assert L.scan_members("<p>Undergraduates Are Welcome to apply here</p>").undergrads == []
    odd = "<p><strong>UNDERGRADUATES</strong> Ottoline Jeskey Hamza</p>"
    assert L.scan_members(odd).undergrads == ["Ottoline Jeskey Hamza"]


def test_a_label_block_followed_by_one_block_per_name() -> None:
    html = (
        "<p><strong>UNDERGRADUATES</strong></p><p>Ottoline Jeskey</p><p>Hamza Theilard</p>"
        "<p><strong>SUMMER RESEARCHERS</strong></p><p>Vesper Tustute</p>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == ["Ottoline Jeskey", "Hamza Theilard"]
    assert scan.evidence == "UNDERGRADUATES Ottoline Jeskey"
    loose = "<div>UNDERGRADUATES</div><div>Ottoline Jeskey</div><div>Hamza Theilard</div><div>ALUMNI</div>"
    again = L.scan_members(loose)
    assert again.undergrads == ["Ottoline Jeskey", "Hamza Theilard"]
    assert again.evidence == "UNDERGRADUATES Ottoline Jeskey Hamza Theilard"
    role = "<p>Undergraduate Student Researcher</p><p>Ailsa Leung</p>"
    assert L.scan_members(role).undergrads == []
    long = "<p>UNDERGRADUATES</p>" + "".join("<p>Aaaaaaaa Bbbbbbbbbbb</p>" for _ in range(6))
    assert len(L.scan_members(long).evidence or "") <= L.QUOTE_MAX


def test_a_lone_role_line_right_after_a_name_is_that_persons_role() -> None:
    members = (
        "<h1>Team</h1><div><h4>Elske Kumbith</h4><p>Undergraduate Researcher</p></div>"
        "<div><h2>Corentin Raespane</h2><p>Staff Scientist</p></div>"
    )
    scan = L.scan_members(members)
    assert scan.undergrads == ["Elske Kumbith"]
    assert scan.ug_first == "Elske Kumbith Undergraduate Researcher"
    # a heading after a name is a section, not that person's role
    section = "<h1>Team</h1><p>Ailsa Leung</p><h3>Undergraduate Researcher</h3><p>Bo Cheung</p>"
    assert L.scan_members(section).undergrads == ["Bo Cheung"]


def test_masters_and_undergrads_group_of_links_counts_as_undergraduates() -> None:
    html = (
        "<h3>PhDs</h3><div><a>Ailsa Leung</a><a>Bo Cheung</a><a>Cy Phan</a></div>"
        "<h3>Masters &amp; Undergrads</h3><div><a>Dee Wu</a><a>Ed Fox</a><a>Flo Gray</a></div>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == ["Dee Wu", "Ed Fox", "Flo Gray"]
    assert scan.heading == "Masters & Undergrads"
    assert scan.ug_first == "Dee Wu"
    two = "<h3>Masters &amp; Undergrads</h3><div><a>Dee Wu</a><a>Ed Fox</a></div>"
    assert L.scan_members(two).undergrads == []  # two links are not a list
    gone = "<h2>Alumni</h2><h3>Masters &amp; Undergrads</h3><div><a>Dee Wu</a><a>Ed Fox</a><a>Flo Gray</a></div>"
    assert L.scan_members(gone).undergrads == []


def test_a_bio_about_a_graduate_student_is_not_an_undergraduate() -> None:
    bio = (
        "<h2>Jory Piornen</h2><p>Jory, a first-generation college student, is now in the "
        "hydrology PhD program.</p>"
    )
    assert L.scan_members(bio).undergrads == []


def test_in_member_list_needs_a_member_heading_above_the_quote() -> None:
    blocks = ["Students", "Ailsa Leung, undergraduate"]
    assert L.in_member_list(blocks, "Ailsa Leung, undergraduate")
    assert not L.in_member_list(
        ["Research", "Ailsa Leung, undergraduate"], "Ailsa Leung, undergraduate"
    )
    assert not L.in_member_list(
        ["Alumni", "Ailsa Leung, undergraduate"], "Ailsa Leung, undergraduate"
    )
    assert not L.in_member_list(blocks, "not on the page")


def test_role_line_adjacency_skips_loose_text_and_needs_a_sibling() -> None:
    loose = "<h1>Team</h1><h2>Cy Phan</h2> and <p>Undergraduate Researcher</p>"
    assert L.scan_members(loose).undergrads == ["Cy Phan"]
    first = (
        "<h1>Team</h1><h2>Cy Phan</h2><section><p>Undergraduate Researcher</p><p>x</p></section>"
    )
    assert L.scan_members(first).undergrads == []


def test_a_past_members_heading_survives_bold_lines_below_it() -> None:
    html = (
        "<h1>Lab Members</h1><h2>Ailsa Leung</h2><h1>Past Members</h1><h5>Nikolai Pernow, MS</h5>"
        "<p>Undergraduate Researcher</p><p><strong>Postdocs</strong></p>"
        "<h5>Thea Caespell, PhD</h5><p>Undergraduate Researcher</p><p>Undergraduate Researcher</p>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == [] and scan.undergrad_alumni == ["Nikolai Pernow", "Thea Caespell"]


def test_third_person_bio_joined_as_a_second_year_undergraduate() -> None:
    html = (
        "<h1>Team</h1><p><strong>Philippa Soultey <span>Research Intern</span></strong></p>"
        "<p>Philippa joined the group as a second year undergraduate in astronomy.</p>"
        "<h1>Former Members</h1><p><strong>Fennick Nolane <span>Intern</span></strong></p>"
        "<p>Fennick joined the lab as a 2nd-year undergraduate in 2015.</p>"
    )
    scan = L.scan_members(html)
    assert scan.undergrads == ["Philippa Soultey"] and scan.undergrad_alumni == ["Fennick Nolane"]
    assert scan.ug_first == "Philippa joined the group as a second year undergraduate in astronomy."


def test_a_name_under_a_faculty_heading_is_the_lead_and_open_position_is_no_name() -> None:
    def has(block: str) -> bool:
        return block == "Urbano Flyshax"

    assert L.listed_as_lead(["People", "Faculty", "Urbano Flyshax", "Postdocs", "Ailsa Leung"], has)
    assert not L.listed_as_lead(["People", "Postdocs", "Urbano Flyshax"], has)
    assert not L.listed_as_lead(["Faculty", "Urbano Flyshax " + "word " * 9], has)
    assert not L.listed_as_lead(["Faculty", "Ailsa Leung"], has)
    assert L.name_of("Open Position: Post-doctoral Fellow in Example Chemistry") is None


def test_figure_captions_under_a_masters_and_undergrads_heading() -> None:
    def fig(n: str) -> str:
        return f"<figure><img alt='{n}'><figcaption><a href='/x'>{n}</a></figcaption></figure>"

    html = (
        "<h3>PhDs</h3>"
        + fig("Ailsa Leung")
        + "<h3>Masters &amp; Undergrads</h3>"
        + fig("Dee Wu")
        + fig("Tovrin (Tiv) Midgeick")
    )
    scan = L.scan_members(html)
    assert scan.undergrads == ["Dee Wu"] and scan.heading == "Masters & Undergrads"


def _linear[T](fn: Callable[[T], object], build: Callable[[int], T], n: int, **kw: Any) -> None:
    """``fn(build(size))`` scales linearly with ``size`` (see ``linear_timing``)."""
    assert_linear(lambda size: partial(fn, build(size)), n, label=getattr(fn, "__name__", ""), **kw)


def test_hostile_text_cannot_make_the_parsers_quadratic() -> None:
    big = 50_000
    # dated_roles reads at most BLOCK_MAX characters and name_of 120 of the stripped text. Past
    # the cap the time cannot grow, so a ratio there would pass a quadratic regex too: the
    # scaling is proven on inputs no longer than the cap, and one input past it proves the
    # cap is applied (it must not grow with the input at all).
    for chunk in ("A", "Ab ", " "):
        _linear(L.dated_roles, lambda n, chunk=chunk: [repeat_to(chunk, n)], L.BLOCK_MAX)
    assert growth(lambda n: partial(L.dated_roles, ["A" * n]), 20 * L.BLOCK_MAX) < MIN_GROWTH
    _linear(L.name_of, lambda n: repeat_to("A ", n), 120)
    assert growth(lambda n: partial(L.name_of, repeat_to("A ", n)), 2 * big) < MIN_GROWTH
    _linear(L.name_of, lambda n: " " * n, big)
    _linear(L.scan_members, lambda n: "<p>Former members: " + "A" * n + "</p>", big)
    _linear(L.scan_members, lambda n: "<p>Former members: " + repeat_to("Ab ", n) + "</p>", big)
    _linear(L.statements, lambda n: [repeat_to("we are always ", n)], big)
    blocks = L.segments("<p>" + "word " * big + "</p>")
    assert len(blocks) == 1 and len(blocks[0]) <= L.BLOCK_MAX


def test_every_module_regex_is_linear_on_repetitive_input() -> None:
    import re

    from atelier.enrich import labcrawl as C

    def inputs(size: int) -> list[str]:
        return [
            repeat_to(chunk, size)
            for chunk in (
                "A",
                " ",
                "Ab Cd, ",
                "undergraduate ",
                "we are always ",
                "(",
                "I am a ",
                "Ab Cd Undergraduate ",
            )
        ]

    def scan(pattern: re.Pattern[str], texts: list[str]) -> None:
        for text in texts:
            for _ in pattern.finditer(text):
                pass
            pattern.match(text)

    # Quadratic on a long whitespace run (``\s*\|`` retried at every space), which is harmless
    # only because its one caller splits ``source[:200]``; it must still not be catastrophic.
    bounded = {"atelier.enrich.labcrawl._PARTS": SCALE**2 * 2.5}
    seen: list[str] = []
    for module in (L, C):
        for name, value in vars(module).items():
            if isinstance(value, re.Pattern):
                label = f"{module.__name__}.{name}"
                seen.append(label)
                # an anchored pattern may stop at once on any size, so it need not grow
                assert_linear(
                    lambda size, value=value: partial(scan, value, inputs(size)),
                    3000,
                    must_grow=False,
                    limit=bounded.get(label, SUPERLINEAR),
                    label=label,
                )
    assert set(bounded) <= set(seen)  # an exemption outlives its pattern only by mistake


def test_hidden_elements_are_not_read_as_lab_content() -> None:
    html = (
        "<h2>Undergraduates</h2><p hidden>Ailsa Leung</p><p style='display:none'>Bo Cheung</p>"
        "<p aria-hidden='true'>Cy Phan</p><p>Dee Wu</p>"
    )
    assert L.scan_members(html).undergrads == ["Dee Wu"]
    assert L.segments(html) == ["Undergraduates", "Dee Wu"]


def test_hostile_page_shapes_are_rejected_in_linear_time() -> None:
    cases = {
        "self-closing divs": "<body>" + "<div/>" * 60_000 + "Ailsa Leung",
        "stray closes": "<body>" + "<div></x>" * 60_000 + "Ailsa Leung",
        "deep but short": "<body>" + "<div>" * 19_000 + "Ailsa Leung",
        "tag bomb": "<" + "a" * 999_999,
        "long tags": ("<a" + "x" * 1990) * (L.MAX_HTML // 1992),
    }
    shapes: dict[str, Callable[[int], str]] = {
        "self-closing divs": lambda n: "<body>" + "<div/>" * n + "Ailsa Leung",
        "stray closes": lambda n: "<body>" + "<div></x>" * n + "Ailsa Leung",
        "deep but short": lambda n: "<body>" + "<div>" * n + "Ailsa Leung",
        "tag bomb": lambda n: "<" + "a" * n,
        "long tags": lambda n: ("<a" + "x" * 1990) * n,
    }
    # Parsing nested markup is quadratic, so below MAX_TAGS opening tags it is by design; the
    # tag shapes are timed from 21,000 to 84,000 tags, all past the cap: a page with more tags
    # is turned away by counting, before any parse. Raising the cap past 21,000 fails here.
    sizes = {"tag bomb": 999_999, "long tags": L.MAX_HTML // 1992}
    for name, shape in shapes.items():
        _linear(
            L.too_complex, lambda n, shape=shape: shape(n)[: L.MAX_HTML], sizes.get(name, 84_000)
        )
    # Below the cap the page is parsed, and the parse of deep nesting is itself quadratic, so
    # a ratio cannot see a quadratic walk on top of it: the walk is timed against the parse of
    # the same page instead. It stops at MAX_DEPTH, so too_complex costs about one parse.
    deep = cases["deep but short"]
    assert_costs_at_most(partial(L.too_complex, deep), partial(LexborHTMLParser, deep))
    assert L.too_complex(cases["self-closing divs"]) and L.too_complex(cases["stray closes"])
    assert L.too_complex(cases["deep but short"]) and not L.too_complex(cases["tag bomb"])
    flat = "<h2>People</h2><div>" + "<a href='#'>Ailsa Leung</a>" * 19_000 + "</div>"
    assert not L.too_complex(flat)
    _linear(
        L.scan_members,
        lambda n: "<h2>People</h2><div>" + "<a href='#'>Ailsa Leung</a>" * n + "</div>",
        19_000,
    )
    assert L.scan_members(flat).undergrads == []
    assert not L.too_complex("<p>hi<!-- note --></p><br/>")
    assert not L.too_complex("")


def test_screen_reader_offscreen_and_zero_size_text_is_dropped() -> None:
    html = (
        "<h2>Undergraduates</h2><p class='sr-only'>Ailsa Leung</p><p style='font-size:0'>Bo Cheung</p>"
        "<p style='position:absolute; left:-9999px'>Cy Phan</p><span class='visually-hidden'>"
        "Di Wu</span><p style='clip: rect(0,0,0,0)'>Ed Fox</p><p class='sr-only-not'>Flo Gray</p>"
    )
    assert L.scan_members(html).undergrads == ["Flo Gray"]
