"""The panels of a lab and of a person on Research, and labs side by side (DESIGN.md 56), in
headless Chromium on the invented world. ``test_D…`` names the ledger entry it protects.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from test_redesign_browser import CONTRAST as TABLE_CONTRAST
from test_redesign_browser import HANGING
from v6_helpers import details, launch, msg, open_url, press, ready

pytestmark = pytest.mark.browser

CONTRAST = TABLE_CONTRAST.replace("#detail *", "#detail *, #compare *")
SIZES = ((1280, 800), (1440, 900), (1920, 1080))
LAB, WHO = F.LABS, F.PEOPLE
RIVERS = "How rivers carve clay and carry it to the sea"
READERS = "Listed in the 2025 list of invented places: paid yes; volunteers yes."
NO_AI = "No AI work described; the topic is river clay"
CATALOG = "https://catalog.example.edu/arts"

DOES = "Builds looms that weave the sound of a room into cloth, and shows them running."
ART = {
    "what_they_do": DOES,
    "medium": ["textile", "sound", "software"],
    "uses_software": "Yes. Writes the programs that drive the looms.",
    "works": [
        {"title": "Loom for One Voice", "year": "2025", "line": "A loom that weaves a sung note.",
         "link": "https://fenwick.example.edu/loom"},
        {"title": "Quiet Cloth", "year": "2023", "line": "Eleven silences, woven.", "url": None},
    ],
    "now": [
        {"what": "Solo show Warp and Weather, Imaginary Hall, Chicago",
         "date": "September 19, 2026 to January 23, 2027", "link": "https://hall.example.edu/warp"},
        {"what": "Group show Soft Machines, Invented Museum", "date": "3 Apr to 11 Jul 2026",
         "url": "https://museum.example.edu/soft"},
        {"what": "Residency at the Made-up Mill", "date": "March 2027", "link": None},
        {"what": "A print edition", "date": "2026, no day given", "link": None},
    ],
    "teaches": [
        {"code": "ARTV 20001", "title": "Weaving with Code", "quarter": "Winter",
         "note": "No earlier course is asked for.", "link": CATALOG},
        {"course": "ARTV 20002 Sound and Cloth", "quarter": None, "first_year": None, "url": CATALOG},
    ],
    "works_with_students": {"quote": "Students run the looms on open days.", "link": CATALOG},
    "site": "https://fenwick.example.edu/",
    "checked": "2026-12-15",
}  # fmt: skip


def world() -> dict[str, Any]:
    data = F.payload()
    by_id = {i["id"]: i for i in data["items"]}
    labs = {lab["id"]: lab for lab in data["labs"]}

    def who(handle: str) -> dict[str, Any]:
        found: dict[str, Any] = by_id[WHO[handle]]
        return found

    solo = who("solo")
    solo["contact_email"] = "wren@example.edu"
    solo["contact_url"] = "https://dept.example.edu/people/wren"
    solo["evidence"] = {
        "fit": 5, "why": "Asks how people argue with machines, the question you started from.",
        "ai_role": "builds_ai", "ai_evidence": "models that argue back", "fields": ["CS"],
    }  # fmt: skip
    solo["extras"] = {
        "awards": [{"text": "Invented Early Career Prize", "url": "https://prize.example.edu/"}],
        "grants": [{"title": "Arguing at Scale", "fiscal_year": 2026, "source": "NSF",
                    "url": "https://grants.example.edu/1", "end": "2028-08-31"}],
    }  # fmt: skip
    who("artist")["art_profile"] = ART
    # rated, never profiled, and not about AI: the rating's negative line is not a research line
    for handle, why in (
        ("more11", "Studies how rivers carve clay and carry it to the sea; no AI or modelling."),
        ("more12", "Studies old maps of the coast; only a loose link to computation."),
        ("nofield", "Only a department listing; no description of their work."),
    ):
        item = who(handle)
        item["profile"] = None
        item["works_on"] = None
        item["evidence"] = {"fit": 1, "why": why, "ai_role": "none", "ai_evidence": NO_AI}
    # nothing but a paper's title, and no rating
    who("silent")["profile"] = {
        "stub": True, "checked": "2000-01-01", "one_liner": "A paper on tide tables",
        "one_liner_key": "k",
    }  # fmt: skip
    who("nolab_artist")["art_profile"] = {
        "medium": "printmaking", "works": None, "now": None, "teaches": None,
        "works_with_students": 'No role stated. The page says: "reach out" (https://merrin.example.edu/)',
    }  # fmt: skip
    # one with a lab link nobody read, one whose lab pages were read and are silent
    who("nolab")["profile"] = None
    who("nolab")["lab_url"] = "https://ashdown.example.edu/"
    who("member")["lab_crawl"] = {
        "signal": "none found", "status": "ok", "pages": 6, "lab_check": "verified",
        "lab_url": "https://orrell.example.edu/", "flags": [],
    }  # fmt: skip
    who("affiliate")["lab_crawl"] = {
        "signal": "unread", "status": "dead", "pages": 0, "lab_check": "dead",
        "lab_url": "https://oakes.example.edu/", "flags": [],
    }  # fmt: skip
    labs[LAB["neuro_2"]]["how_to_join"] = {"quote": None, "url": None, "checked": F.READ}
    # its evidence on art and software is the very line on its work
    line = labs[LAB["neuro_5"]]["works_on"]
    labs[LAB["neuro_5"]]["art_software"] = {
        "kind": "makes art with software", "evidence": line, "url": "https://list.example.edu/",
    }  # fmt: skip
    # a survey reader's line about a page, not the page's words
    for what in ("undergrads", "how_to_join"):
        labs[LAB["studio"]][what] = {
            "quote": READERS, "url": "https://list.example.edu/", "checked": F.READ, "own": False,
        }  # fmt: skip
    labs[LAB["studio"]]["undergrads"]["code"] = "open"
    return data


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> str:
    out: Path = tmp_path_factory.mktemp("panel") / "site"
    return F.write_research(out, world()).as_uri()


# no groups, so the rows ⇧↓ chooses stand one under the other
FLAT = "localStorage.setItem('atelier.ui.v1', JSON.stringify({group: {all: 'none'}}));"


@pytest.fixture
def page(browser: Any, site: str) -> Iterator[Any]:
    o = open_url(browser, site, state=F.state(), init=FLAT)
    ready(o.page)
    yield o.page
    assert o.errors == []
    o.context.close()


# The label and the value of each line apart: read as one text they run together ("leadsCopper")
# whenever the browser has not laid the line out yet.
TOLD = "(ns) => ns.map((n) => Array.from(n.children, (c) => c.innerText.trim()).join(' '))"


def show(page: Any, rec: str) -> str:
    """Open the panel for ``rec``: on its own row, or for a person the list leaves out, under labs,
    from the row under the cursor."""
    if not page.evaluate("document.body.classList.contains('with-panel')"):
        details(page)
    row = page.locator(f".panel:not([hidden]) tr[data-key='{rec}']")
    if row.count():
        row.locator("td.relevance").click()
    else:
        page.evaluate(
            """(id) => { document.querySelector('.panel:not([hidden]) tr.sel').dataset.parent = id;
                 AtlrResearch.kit().restore(false); }""",
            rec,
        )
    text: str = page.inner_text("#detail")
    return text


def section(page: Any, heading: str) -> str:
    text: str = page.evaluate(
        """(h) => { const s = [...document.querySelectorAll('#detail .d-sec')].find((n) => {
             const k = n.querySelector(':scope > .d-h'); return k && k.textContent === h; });
           return s ? s.innerText : ''; }""",
        heading,
    )
    return text


def headings(page: Any) -> list[str]:
    got: list[str] = page.locator("#detail .d-h").all_inner_texts()
    return got


def compare(page: Any, handles: list[str]) -> None:
    """Choose these records' rows and press v."""
    keys = [LAB.get(h) or WHO[h] for h in handles]
    page.evaluate(
        """(ids) => { const rows = [...document.querySelectorAll('.panel:not([hidden]) tr[data-nav]')];
             ids.forEach((id, i) => { rows[i].dataset.parent = id; }); }""",
        keys,
    )
    press(page, "Home", *["Shift+ArrowDown"] * (len(keys) - 1), "v")


def grid(page: Any) -> dict[str, list[str]]:
    """The table: the fact's name -> its cells."""
    got: dict[str, list[str]] = page.evaluate(
        """() => Object.fromEntries([...document.querySelectorAll('#compare .cmp tr[data-fact]')].map(
             (tr) => [tr.dataset.fact, [...tr.querySelectorAll('.cmp-c')].map((c) => c.innerText)]))"""
    )
    return got


def at(page: Any) -> list[str]:
    got: list[str] = page.evaluate(
        """() => { const c = document.querySelector('#compare .cur');
             return [c.closest('tr').dataset.fact, c.dataset.rec, document.activeElement === c]; }"""
    )
    return got


# ---- the lab's panel ----------------------------------------------------------------------------


def test_a_labs_panel_reads_in_the_persons_order(page: Any) -> None:
    text = show(page, LAB["one_leader"])
    assert page.inner_text("#detail .d-title") == "Lantern Language Lab (LLL)"
    mast = page.inner_text("#detail .d-mast")
    assert "AI and machine learning" in mast and "also Society" in mast
    assert "Led by Wren Halloway" in mast
    got = headings(page)
    order = ["Why it fits", "Undergrads", "How to join", "About the lab", "Recent work",
             "Awards and grants", "People", "Your note"]  # fmt: skip
    assert [h for h in got if h in order] == order
    # it stands in for its one leader: page, address and email status are here
    links = page.locator("#detail .d-links :is(a, [data-address])").all_inner_texts()
    assert links[:2] == ["Lab site ↗", "Faculty page ↗"] and links[-1] == "wren@example.edu"
    assert page.locator("#detail .d-stage .act.on").inner_text() == "sent"
    assert "your email to Wren Halloway" in text
    assert "the question you started from" in section(page, "Why it fits")
    assert "Nov 2026" in section(page, "Recent work")
    awards = section(page, "Awards and grants")
    assert "Invented Early Career Prize" in awards and "Arguing at Scale" in awards
    people = section(page, "People")
    assert (
        "Tamsin Orrell" in people
        and "Nils Example" in people
        and "Percival Stroud · former" in people
    )
    assert "Wren Halloway" not in people  # said once, at the top
    assert "Entry checked Dec 15, 2026" in text


def test_a_labs_other_names_stand_on_one_line(page: Any) -> None:
    show(page, LAB["neuro_3"])
    line = page.locator("#detail .d-mast .d-called")
    assert line.inner_text() == "also called Dormouse Laboratory · Night, Rest & Memory Group"
    show(page, LAB["neuro_5"])
    assert page.locator("#detail .d-called").count() == 0


def test_several_leaders_keep_their_own_email_status(page: Any) -> None:
    text = show(page, LAB["two_leaders"])
    assert page.locator("#detail .d-stage").count() == 0
    assert "each leader has their own" in text
    assert "Ilse Varnhagen" in section(page, "Why it fits")  # whose fit it is


def test_a_lab_with_no_known_leader_says_so(page: Any) -> None:
    show(page, LAB["no_leader"])
    assert "lead not found" in page.inner_text("#detail .d-mast")
    assert "Why it fits" not in headings(page)
    show(page, LAB["leader_unlisted"])
    assert "Led by Dorrit Example" in page.inner_text("#detail .d-mast")


def test_an_outside_lab_names_its_organization(page: Any) -> None:
    show(page, LAB["at_ttic"])
    assert "TTIC" in page.inner_text("#detail .d-mast")


def test_a_lab_shows_whose_star_it_has_and_stars_itself(page: Any) -> None:
    text = show(page, LAB["one_leader"])  # its leader was starred before labs were records
    star = page.locator('#detail .act[data-act="star"]')
    assert star.inner_text() == "x starred" and "your star on Wren Halloway" in text
    star.click()
    assert star.inner_text() == "x star"
    got = page.evaluate("(ids) => ids.map((i) => AtlrResearch.kit().rec(i).star)",
                        [LAB["one_leader"], WHO["solo"], WHO["member"]])  # fmt: skip
    # turned round (addendum 11, ledger D011): the leader lost a star that was given to them
    assert got == [False, True, True]
    press(page, "Meta+z")
    assert star.inner_text() == "x starred"


def test_a_star_taken_off_in_the_starred_section_leaves_the_panel_on_the_lab(page: Any) -> None:
    """The copy goes; the cursor and the panel stay with the lab, on its own row in the table."""
    page.click(f"tr[data-key='{LAB['one_leader']}'] td.relevance")
    press(page, "x", "x")  # the lab shows its leader's star no more, then has one of its own
    page.click(f"tr[data-key='star:{LAB['one_leader']}'] td.relevance")
    details(page)
    page.click('#detail .act[data-act="star"]')
    assert page.inner_text("#detail .d-title") == "Lantern Language Lab (LLL)"
    assert page.inner_text('#detail .act[data-act="star"]') == "x star"
    assert page.evaluate("document.querySelector('tr.sel').dataset.key") == LAB["one_leader"]


def test_D004_a_lab_row_says_what_the_lab_does(page: Any) -> None:
    """The lab's own words, not its professor's; a professor's line only when there are none."""
    show(page, LAB["one_leader"])
    about = section(page, "About the lab")
    assert "How invented systems behave when nobody is looking." in about
    assert "argue with machines" not in about
    show(page, LAB["neuro_2"])  # nothing of its own
    assert "From Emrys Vale's research line" in section(page, "About the lab")


def test_D020_a_lab_says_if_it_can_be_approached(page: Any) -> None:
    show(page, LAB["one_leader"])
    under = section(page, "Undergrads")
    assert "welcomes undergrads" in under
    assert "“Undergraduates at Lantern Language Lab (LLL): open.”" in under and "source" in under
    join = section(page, "How to join")
    assert "“Write to us with the paper of ours you liked least.”" in join and "source" in join
    show(page, LAB["same_name_a"])
    assert "says it does not take undergrads" in section(page, "Undergrads")


def test_D030_a_survey_readers_line_has_no_quotation_marks(page: Any) -> None:
    """D030, D028: marks only round the page's own words; the reader's line keeps its source."""
    show(page, LAB["studio"])
    for name in ("Undergrads", "How to join"):
        said = section(page, name)
        assert READERS in said and "source" in said
        assert "\u201c" not in said and "Summary" not in said


def test_the_line_on_the_work_is_said_once(page: Any) -> None:
    show(page, LAB["neuro_5"])
    about = section(page, "About the lab")
    assert "makes art with software" in about
    assert about.count("How invented systems behave when nobody is looking.") == 1


def test_D031_unread_is_not_silence(page: Any) -> None:
    """Silence is claimed only for pages that were read; everything else says it was not read."""
    show(page, LAB["same_name_b"])  # nobody looked
    assert "not read yet" in section(page, "Undergrads and how to join")
    assert "How to join" not in headings(page)
    show(page, LAB["no_leader"])  # read, and silent; how to join was never looked for
    assert "not stated on their pages" in section(page, "Undergrads")
    assert "not collected yet" in section(page, "How to join")
    show(page, LAB["neuro_2"])  # read, and silent on joining
    assert "not stated on their pages" in section(page, "How to join")
    # people
    show(page, WHO["nolab"])
    under = section(page, "Undergrads")
    assert "not read yet" in under and "not mentioned" not in under
    # a page of theirs may be quoted right below it: only this question was never asked there
    assert "nobody has opened" not in under
    show(page, WHO["econ"])
    assert "not read yet: no lab site of theirs is known" in section(page, "Undergrads")
    show(page, WHO["affiliate"])
    assert "not read yet: the lab link does not open" in section(page, "Undergrads")
    show(page, WHO["member"])
    assert "none found after reading 6 lab pages" in section(page, "Undergrads")


# ---- the person's panel ---------------------------------------------------------------------------


def test_D027_a_research_line_says_what_someone_does(page: Any) -> None:
    lines = page.evaluate(
        "(ids) => ids.map((i) => { const k = AtlrResearch.kit(); return k.researchText(k.findItem(i)); })",
        [WHO["more11"], WHO["more12"], WHO["solo"]],
    )
    assert lines == [RIVERS, "Old maps of the coast", "How people argue with machines."]
    press(page, "g")  # people
    assert RIVERS in page.inner_text("#panel-people")
    text = show(page, WHO["more11"])
    assert text.count("rivers carve clay") == 1  # the reason says it; not a second time below


@pytest.mark.parametrize(
    ("why", "line"),
    [
        ("Studies tide pools, with no AI or modelling angle described.", "Tide pools"),
        ("Works in cosmology as a fellow; dental imaging, not neural computation.",
         "Cosmology as a fellow; dental imaging"),
        ("Runs trials of a rare drug, and studies ethics, with no modelling.",
         "Runs trials of a rare drug, and studies ethics"),
        ("Writes on looms; touches the design thread, but no AI angle is described.", "Looms"),
        ("Studies not-for-profit hospitals without walls.", "Not-for-profit hospitals without walls"),
        ("No AI work described.", "—"),
        ("Only a department listing and a broad tag.", "—"),
        ("", "—"),
    ],
)  # fmt: skip
def test_D027_the_line_keeps_the_work_and_drops_the_rest(page: Any, why: str, line: str) -> None:
    got = page.evaluate(
        """(why) => AtlrResearch.kit().researchText({id: 'none', title: 'A B',
             evidence: {fit: 1, why, ai_role: 'none', ai_evidence: 'No AI work described'}})""",
        why,
    )
    assert got == line


def test_D027_a_papers_title_gives_way_to_what_they_do(page: Any) -> None:
    ask = """(e) => AtlrResearch.kit().researchText({id: 'none', title: 'A B',
      evidence: Object.assign({fit: 4, ai_role: 'studies_ai'}, e)})"""
    title = "Can Invented Agents Learn to Trust Each Other?"
    does = "Tests whether invented agents trust each other."
    assert page.evaluate(ask, {"ai_evidence": title, "why": does}) == does[:-1]
    assert page.evaluate(ask, {"ai_evidence": title, "why": "Only a listing."}) == title
    plain = "agents that learn whom to trust; no AI project named"
    assert page.evaluate(ask, {"ai_evidence": plain, "why": does}) == plain.split(";")[0]


def test_D036_no_label_that_says_nothing(page: Any) -> None:
    assert "No AI" not in page.inner_text("#panel-people")
    text = show(page, WHO["more11"])
    assert NO_AI not in text and "research unknown" not in text
    show(page, WHO["nofield"])  # nothing known: a dash, not a sentence about nothing
    assert section(page, "What they work on").split() == [
        "What",
        "they",
        "work",
        "on",
        "not",
        "collected",
        "yet",
    ]


def test_a_papers_title_is_labelled_where_nothing_better_is_known(page: Any) -> None:
    text = show(page, WHO["silent"])
    assert "A paper on tide tables" in section(page, "What they work on")
    assert "From recent paper titles (not profiled yet)." in text


def test_a_person_names_their_labs_with_their_part_in_them(page: Any) -> None:
    show(page, WHO["both"])
    ties = page.locator("#detail .d-ties .d-fact").evaluate_all(TOLD)
    flat = [" ".join(t.split()) for t in ties]
    assert flat == ["leads Copper Robotics Lab, Tidewater Autonomy Center"]
    show(page, WHO["member"])
    assert "Lantern Language Lab" in page.inner_text("#detail .d-ties")
    # their lab's own words on joining, and whose they are
    join = section(page, "How to join")
    assert "liked least" in join and "Lantern Language Lab" in join


def test_a_person_with_no_confirmed_post_says_where_they_were_seen(page: Any) -> None:
    text = show(page, WHO["listed"])
    assert "no UChicago post confirmed" in text
    assert page.locator(f'#detail a[href="{F.FELLOWS}"]').count() == 1


def test_an_artist_shows_the_work(page: Any) -> None:
    show(page, WHO["artist"])
    work = section(page, "What they work on")
    assert "invented thread" not in work  # their pages' words, not the rating's beside them
    assert DOES in work and "textile, sound, software" in work
    assert "Writes the programs that drive the looms." in work
    look = section(page, "Works to look at")
    assert "Loom for One Voice" in look and "2025" in look and "A loom that weaves" in look
    assert page.locator('#detail a[href="https://fenwick.example.edu/loom"]').count() == 1
    now = section(page, "On now and next")
    assert "Warp and Weather" in now and "Made-up Mill" in now
    assert "Soft Machines" not in now and "print edition" not in now
    past = section(page, "Lately")
    assert "Soft Machines" in past and "2026, no day given" in past
    courses = section(page, "Courses")
    assert "Weaving with Code" in courses and "ARTV 20001 · Winter" in courses
    assert "No earlier course is asked for." in courses
    assert "“Students run the looms on open days.”" in section(page, "Working with students")
    assert page.locator('#detail .d-fact a[href="https://fenwick.example.edu/"]').count() == 1
    # a studio stands in for its one leader, so it shows them too
    show(page, LAB["studio"])
    assert "Loom for One Voice" in section(page, "Works to look at")
    assert "Printing machines that draw" in section(page, "About the lab")


def test_an_artist_with_little_on_record_says_what_was_looked_for(page: Any) -> None:
    show(page, WHO["nolab_artist"])
    assert "printmaking" in section(page, "What they work on")
    assert "Works to look at" not in headings(page) and "Courses" not in headings(page)
    assert "nothing found" in section(page, "On now and next")
    said = section(page, "Working with students")
    assert "https://" not in said and "source" in said


@pytest.mark.parametrize(
    ("said", "state"),
    [
        ("until 17 Jan 2027", "now"),
        ("August 3, 2026 to March 21, 2027", "now"),
        ("July 7, 2026 to summer 2027", "now"),
        ("4 Oct 2026 to 15 Aug 2027 (dates as the news page has them)", "now"),
        ("October 2027 to January 2028", "next"),
        ("listed as forthcoming 2027", "next"),
        ("April 3-21, 2026", "past"),
        ("28 Jan to 11 Apr 2026", "past"),
        ("June to August 2026", "past"),
        ("December 3, 2026 to March 2027 (closed)", "past"),
        ("2026", "undated"),
        ("undated on the site, seen 21 December 2026", "undated"),
        ("in development; its page opened December 21, 2026", "now"),
        ("June 9 to 15, 2026", "past"),
        ("", "undated"),
    ],
)
def test_what_is_on_now_is_read_from_the_pages_own_dates(page: Any, said: str, state: str) -> None:
    got = page.evaluate("(s) => AtlrLabPanel.showing(s, new Date(2026, 11, 22))", said)
    assert got == state


# ---- labs side by side ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("why", "said"),
    [
        ("Writes choral music; touches the making of art, but shows no AI, computation or modelling angle.",
         "Writes choral music; touches the making of art."),
        ("Makes conceptual art from erased texts, with no AI or computation.",
         "Makes conceptual art from erased texts."),
        ("Builds looms that listen; close to what you make.", "Builds looms that listen; close to what you make."),
    ],
)  # fmt: skip
def test_an_artists_reason_does_not_say_what_they_do_not_do(page: Any, why: str, said: str) -> None:
    """DESIGN 60: art is an interest of its own. Others keep the whole reason."""
    got = page.evaluate(
        """([why]) => { const k = AtlrResearch.kit();
             const of = (more) => k.fitWhy({id: 'none', evidence: {fit: 2, why}, ...more}, false);
             return [of({field_main: 'art'}), of({field_main: 'hist', art_profile: {}}), of({field_main: 'med'})]; }""",
        [why],
    )
    assert got == [said, said, why]


def test_D011_labs_can_be_starred_and_compared(page: Any) -> None:
    """On Starred, v puts the starred labs side by side: work, undergrads, how to join, overlap."""
    for lab in ("one_leader", "two_leaders"):
        page.click(f"tr[data-key='{LAB[lab]}'] td.relevance")
        press(page, "x", "x")  # off with the star it had from its leader, on with its own
    press(page, "}")
    press(page, "v")
    got = grid(page)
    assert [c.split("\n")[0] for c in got["name"]] == [
        "x Lantern Language Lab",
        "x Harbor Vision Group",
    ]
    assert got["lead"] == ["Wren Halloway", "Ilse Varnhagen, Tobiah Quist"]
    assert got["work"][0] == "How invented systems behave when nobody is looking."
    assert "“Undergraduates at Lantern Language Lab (LLL): open.”" in got["undergrads"][0]
    assert "liked least" in got["join"][0] and got["join"][1] == "not collected yet"
    assert "5 of 5" in got["overlap"][0] and "you started from" in got["overlap"][0]
    assert got["email"][0] == "sent Dec 10 to Wren Halloway"
    assert page.locator("#compare .cmp-bar").inner_text().startswith("comparing 2 labs")


def test_compare_keys_and_return(page: Any) -> None:
    compare(page, ["one_leader", "ttic", "neuro_1"])
    key = page.evaluate("document.querySelector('.panel:not([hidden]) tr.sel').dataset.key")
    assert at(page) == ["name", LAB["one_leader"], True]
    press(page, "ArrowDown", "ArrowRight")
    assert at(page) == ["lead", LAB["ttic"], True]
    press(page, "End")
    assert at(page)[0] == "note"
    press(page, "Home", "ArrowUp")
    assert at(page)[0] == "name"  # the ends hold
    # x acts on the lab under the cursor, says nothing (D082), and undo keeps the table open
    press(page, "x")
    assert msg(page) == "" and "x Solheim" in grid(page)["name"][1]
    press(page, "Meta+z")
    assert "x Solheim" not in grid(page)["name"][1] and at(page)[1] == LAB["ttic"]
    press(page, "n")
    page.keyboard.type("Ask in spring.")
    press(page, "Enter")
    assert grid(page)["note"][1] == "Ask in spring." and at(page)[1] == LAB["ttic"]
    # d marks the lab, in words
    press(page, "d")
    assert "not doing" in grid(page)["name"][1]
    press(page, "d")
    # other letters do not reach the hidden list
    press(page, "g")
    assert "while comparing" in msg(page)
    press(page, "Escape")
    assert page.locator("#compare").count() == 0
    now = page.evaluate(
        "[document.querySelector('.panel:not([hidden]) tr.sel').dataset.key,"
        " document.activeElement.classList.contains('stop')]"
    )
    assert now == [key, True]


def test_a_click_a_copy_and_the_sidebar_from_the_table(page: Any) -> None:
    compare(page, ["one_leader", "ttic"])
    page.locator('#compare tr[data-fact="work"] .cmp-c').nth(1).click()
    assert at(page) == ["work", LAB["ttic"], True]
    press(page, "Meta+c")
    assert page.evaluate("window.__copied") == [
        "How invented systems behave when nobody is looking."
    ]
    press(page, "ArrowLeft", "ArrowLeft")
    assert page.evaluate("Boolean(document.activeElement.closest('#pages'))")
    press(page, "ArrowRight")
    assert at(page) == ["work", LAB["one_leader"], True]


def test_enter_opens_the_source_and_says_when_there_is_none(page: Any) -> None:
    compare(page, ["one_leader", "same_name_a"])
    press(page, "ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown")
    assert at(page)[0] == "undergrads"
    with page.context.expect_page() as opened:
        press(page, "Enter")
    assert "lantern" in opened.value.url
    opened.value.close()
    press(page, "ArrowUp", "ArrowUp")
    assert at(page)[0] == "work"
    press(page, "Enter")
    assert msg(page) == "No source is recorded for this."


def test_a_gap_every_lab_shares_is_said_once(page: Any) -> None:
    compare(page, ["same_name_b", "ttic"])
    got = grid(page)
    assert not {"recent", "undergrads", "join", "awards"} & set(got)
    foot = page.inner_text("#compare .cmp-gap")
    assert foot == (
        "Not collected yet for any of these: recent work, undergrads, how to join, awards and grants."
    )


@pytest.mark.parametrize(("width", "fits"), [(1280, 3), (1440, 4), (1920, 5)])
def test_more_labs_than_fit_move_past_the_last(
    browser: Any, site: str, width: int, fits: int
) -> None:
    o = open_url(browser, site, width=width, state=F.state(), init=FLAT)
    ready(o.page)
    compare(o.page, [f"neuro_{n}" for n in range(1, 7)])
    bar = o.page.locator("#compare .cmp-bar")
    assert f"1–{fits} of 6 labs" in bar.inner_text()
    press(o.page, *["ArrowRight"] * fits)
    assert f"2–{fits + 1} of 6 labs" in bar.inner_text()
    assert at(o.page)[1] == LAB[f"neuro_{fits + 1}"]
    press(o.page, *["ArrowLeft"] * fits)
    assert f"1–{fits} of 6 labs" in bar.inner_text()
    o.context.close()


def test_what_cannot_be_compared_says_why(page: Any) -> None:
    press(page, "v")
    assert msg(page) == "v compares rows side by side: choose two or more with ⇧↑↓ first"
    compare(page, ["one_leader", "solo"])
    assert (
        msg(page) == "Compare labs with labs or people with people: 1 lab and 1 person are chosen."
    )
    assert page.locator("#compare").count() == 0


def test_people_compare_without_the_labs_rows(page: Any) -> None:
    compare(page, ["solo", "nolab"])
    got = grid(page)
    assert "lead" not in got and "join" not in got
    assert got["labs"][0] == "leads Lantern Language Lab" and got["labs"][1] == "no lab listed"
    assert "comparing 2 people" in page.inner_text("#compare .cmp-bar")
    # another page closes it
    press(page, "3")
    assert page.locator("#compare").count() == 0


# ---- how it looks -------------------------------------------------------------------------------------

CLIPPED = """() => [...document.querySelectorAll('#compare .cmp-c, #compare th, #detail p, #detail dd, #detail li, #detail .d-title')]
  .filter((n) => n.getClientRects().length && n.scrollWidth > n.clientWidth + 1).map((n) => n.textContent.slice(0, 60))"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(("width", "height"), SIZES)
def test_nothing_is_cut_or_faint(
    browser: Any, site: str, width: int, height: int, scheme: str
) -> None:
    o = open_url(browser, site, width=width, height=height, state=F.state(), init=FLAT,
                 color_scheme=scheme)  # fmt: skip
    ready(o.page)
    for rec in (LAB["one_leader"], LAB["long_name"], LAB["studio"], WHO["artist"], WHO["both"]):
        show(o.page, rec)
        assert o.page.evaluate(CLIPPED) == [], rec
        assert o.page.evaluate(HANGING) == [], rec
        assert o.page.evaluate(CONTRAST) == [], rec
    details(o.page)
    compare(o.page, ["one_leader", "long_name", "studio"])
    for _ in range(12):
        assert o.page.evaluate(CLIPPED) == []
        assert o.page.evaluate(CONTRAST) == []
        press(o.page, "ArrowDown")
    # one deep fill: the cell the cursor is on
    fills = o.page.evaluate(
        """() => { const want = getComputedStyle(document.querySelector('#compare .cur')).backgroundColor;
             return [...document.querySelectorAll('#compare *')].filter((n) =>
               getComputedStyle(n).backgroundColor === want).length; }"""
    )
    assert fills == 1 and o.errors == []
    o.context.close()
