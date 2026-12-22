"""⌘K finds labs and exact names (DESIGN.md 42, design plan P10).

Typing a lab's acronym listed an internship and another program of that prefix before the lab,
a surname typed whole put a longer first name that only starts with it first, and one person
showed three times.

The acceptance, from the plan:
- "weft" -> the first result is the Orrin Fen / WEFT lab, and Enter lands on it in People.
- "fen" -> Orrin Fen ranks above Fenella R Ostrander.
- No two results share an id.

Headless Chromium against a small synthetic world; the clock is pinned by ``open_url``.
"""

from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from site_demo import lab_profile, person, program
from v6_helpers import V2_KEY, Loaded, launch, open_url, patch_items, press, ready, sel, write

from atelier.fit import config_json, load_fit
from atelier.models import OppType

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[1]
Opener = Callable[..., Loaded]

ORRIN = "Orrin Fen"
WEFT_LAB = "Lakeshore Interactive Fabrics Lab (WEFT)"
WEFT_ROW = "Lakeshore Interactive + Fabrics (WEFT) Lab"  # a record titled with the lab's name
FENELLA = "Fenella R Ostrander"
LIO = "Lio-Ren Abercast"  # three records nothing ties together and nothing tells apart
LEE = "Lee Park"  # two different people (different lab links) with one name
KELP_A = "Ines Brackwell"  # co-directors of one lab: one lab row in People
KELP_B = "Tavish Aster"
KELP = "KELP Lab"
QUINN = "Quinn Mercer"
QMG = "Quantum Matter Group"
ODILE = "Odile Quine"  # fit 2: an exact-word tie with Bea, broken by a star
BEA = "Bea Quine"  # fit 5
BRAM = "Bram Ostrow"  # co-leads a lab the data has no name for; the summary names it
TOBY = "Toby Ng"  # "the Tidewater AI Lab": two letters are no acronym
# QA of P10 (2026-12-22): the names below each reproduce one live-data regression
WREXLEY = "Delphine Wrexley"  # two people (different lab links) whose departments are roster labels
MARSH_T = "Ambrose T. Marsh"  # read twice, nothing ties or splits the two: one result
MARSH = "Ambrose Marsh"  # another person: the middle initial tells them apart
QUELL = "Nora Quell"  # People's row; "Nora P. Quell" is a bare copy folded into it
QUELL_COPY = "Nora P. Quell"
LOC = "Hằng Chiêu Lộc"  # an accented letter is a letter, not a word break
CHIEUVAN = "Chieuvan Holt"
DUNMORE = "Halden Dunmore"  # "Dunmore's Group Home Page": a lab name that only repeats a surname
VALE = "Teodor Vale"  # "Vale Lab": the same
ODUNMORE = "Oswin S. Dunmore"  # a middle initial is no whole word for "s"
SORREL = "Sorrel Thistlewood"  # and "Sorrel S. Thistlewood", a row of its own: the initial decides
SORREL_S = "Sorrel S. Thistlewood"
QMG_ROW = "Quantum Materials Research (QMG) Group"  # a record titled as a lab
PIA = "Pia Ross"  # in the "Vale Lab" with Teodor Vale: found by the lab name, below him
MARISOL = "Marisol Ione Wickham"  # and "Marisol I. Wickham": one professor of the Mind Harbor Lab
MARISOL_I = "Marisol I. Wickham"
# QA of the P10 fix (2026-12-22): the names below each reproduce one more live-data finding
WENNA_LIS = "Wenna Lis"  # "lis" is her surname, not the "lis" of "Email list"
LUCAN = "Lucan Hallam-Greer"  # typed exactly, he comes before the longer spelling
LUCAN_P = "Lucan Pryor Hallam-Greer"
ROWSE = "Fintan Rowse"  # "rowse lab" and "rowse lab members": one lab, two raw labels
RHEA = "Rhea Moss"
IDRIS = "Idris Calloway"
HOLLIS = "Perrin Hollis"  # a crawl's "lab name" that is a sentence about recruiting
HOLLIS_LAB = "The Perrin Hollis Group is now recruiting new members for spring, with funded pla"
GALLERY = "Gallery Night"  # one title, one organiser, three days: the day tells them apart

FITS = {ORRIN: 5, WEFT_ROW: 5, FENELLA: 1, LIO: 3, LEE: 3, KELP_A: 5, KELP_B: 4, QUINN: 4}
FITS |= {ODILE: 2, BEA: 5, BRAM: 5, TOBY: 3}
FITS |= {WREXLEY: 3, MARSH_T: 3, MARSH: 3, QUELL: 3, QUELL_COPY: 3, LOC: 3, CHIEUVAN: 3}
FITS |= {
    DUNMORE: 3,
    VALE: 3,
    ODUNMORE: 3,
    SORREL: 5,
    SORREL_S: 1,
    QMG_ROW: 2,
    PIA: 5,
    MARISOL: 4,
    MARISOL_I: 3,
}
FITS |= {WENNA_LIS: 3, LUCAN: 2, LUCAN_P: 5, ROWSE: 3, RHEA: 3, IDRIS: 3, HOLLIS: 3}
LABS = {
    ORRIN: ("https://lakeshoreweft.example.io/", WEFT_LAB),
    KELP_A: ("https://inesbrackwell.example.edu/", KELP),
    KELP_B: ("https://kelplab.example.edu/", KELP),
    QUINN: ("https://qmg.example.edu/", QMG),
    MARSH: ("https://ambrosemarsh.example.org/", ""),
    QUELL: ("https://quell.example.edu/", ""),
    QUELL_COPY: ("https://quell.example.edu/", ""),
    DUNMORE: ("https://dunmore.example.edu/", "Dunmore's Group Home Page"),
    VALE: ("https://valelab.example.edu/", "Vale Lab"),
    PIA: ("https://valelab.example.edu/", "Vale Lab"),
    MARISOL: ("https://mindharbor.example.edu/", "Mind Harbor Lab"),
    MARISOL_I: ("https://mindharbor.example.edu/", "Mind Harbor Lab"),
    ROWSE: ("https://rowselab.example.edu/", "rowse lab"),
    RHEA: ("https://rowselab.example.edu/", "rowse lab members"),
    IDRIS: ("https://rowselab.example.edu/", "rowse lab"),
    HOLLIS: ("https://hollislab.example.edu/", HOLLIS_LAB),
}
STATS = (
    "Computer Science affiliates and visiting scholars",
    "Computational and Applied Mathematics",
)
CHD = ("Near Eastern Languages and Civilizations faculty associates",)
DATAHACKS = "Tidepool Hacks"


def _p(name: str, summary: str) -> Any:
    return lab_profile(name, summary, ("machine learning",))


def world() -> list[Any]:
    cs = ("Computer Science",)
    out = [
        person(
            ORRIN,
            "cs",
            0.5,
            departments=cs,
            profile=_p(ORRIN, "Orrin Fen leads the Lakeshore Interactive + Fabrics (WEFT) Lab."),
        ),
        person(WEFT_ROW, "cs", 0.5, departments=(), profile=_p(WEFT_ROW, "Woven sensors.")),
        person(
            FENELLA,
            "ling",
            0.5,
            departments=("Linguistics",),
            profile=_p(FENELLA, "Phonology."),
        ),
        person(LIO, "stat", 0.5, departments=("Statistics",), profile=_p(LIO, "Sampling.")),
        person(LIO, "music", 0.5, departments=("Music",)),
        person(LIO, "x", 0.5, departments=(), in_directory=False),
        person(LEE, "physics", 0.5, departments=("Physics",), profile=_p(LEE, "Dark matter.")),
        person(LEE, "econ", 0.5, departments=("Economics",), profile=_p(LEE, "Labor.")),
        person(KELP_A, "cs", 0.5, departments=cs, profile=_p(KELP_A, "Tidal sensing.")),
        person(KELP_B, "cs", 0.5, departments=cs, profile=_p(KELP_B, "Coastal robots.")),
        person(
            QUINN,
            "physics",
            0.5,
            departments=("Physics",),
            profile=_p(
                QUINN,
                "Quinn Mercer runs the Quantum Matter Group (QMG), funded by the National "
                "Science Foundation (NSF).",
            ),
        ),
        person(ODILE, "math", 0.5, departments=("Mathematics",), profile=_p(ODILE, "Logic.")),
        person(BEA, "math", 0.5, departments=("Mathematics",), profile=_p(BEA, "Sets.")),
        person(
            BRAM,
            "cs",
            0.5,
            departments=cs,
            profile=_p(BRAM, "Bram Ostrow co-leads the GLINT Lab (Graphs, Language and Intent)."),
        ),
        person(TOBY, "cs", 0.5, departments=cs, profile=_p(TOBY, "Leads the Tidewater AI Lab.")),
        person(WREXLEY, "cs", 0.5, departments=STATS, profile=_p(WREXLEY, "Graph search.")),
        person(WREXLEY, "nelc", 0.5, departments=CHD),
        person(MARSH_T, "humanities", 0.5, departments=("Humanities Division directory",)),
        person(MARSH_T, "arth", 0.5, departments=("Art History",)),
        person(MARSH, "anth", 0.5, departments=("Anthropology",)),
        person(QUELL, "chem", 0.5, departments=("Chemistry",), profile=_p(QUELL, "Catalysis.")),
        person(QUELL_COPY, "chem", 0.5, in_directory=False),
        person(LOC, "math", 0.5, departments=("Mathematics",)),
        person(CHIEUVAN, "math", 0.5, departments=("Mathematics",)),
        person(DUNMORE, "physics", 0.5, departments=("Physics",), profile=_p(DUNMORE, "Quantum.")),
        person(VALE, "chem", 0.5, departments=("Chemistry",), profile=_p(VALE, "Crystals.")),
        person(ODUNMORE, "econ", 0.5, departments=("Economics",)),
        person(SORREL, "hist", 0.5, departments=("History",)),
        person(SORREL_S, "classics", 0.5, departments=("Classics",)),
        person(QMG_ROW, "physics", 0.5, departments=()),
        person(PIA, "chem", 0.5, departments=("Chemistry",)),
        person(MARISOL, "psych", 0.5, departments=("Psychology",)),
        person(MARISOL_I, "psych", 0.5, departments=("Psychology",), in_directory=False),
        person(WENNA_LIS, "cs", 0.5, departments=cs),
        person(LUCAN, "math", 0.5, departments=("Mathematics",)),
        person(LUCAN_P, "physics", 0.5, departments=("Physics",)),
        person(ROWSE, "pme", 0.5, departments=("Chemistry",)),
        person(RHEA, "pme", 0.5, departments=("Chemistry",)),
        person(IDRIS, "pme", 0.5, departments=("Chemistry",)),
        person(HOLLIS, "pme", 0.5, departments=("Chemistry",)),
        program("A*STAR Singapore Research Attachment", OppType.POSITION),
        program("Rising Star Fund", OppType.FUNDING),
        program("Open Science Fund", OppType.FUNDING),
        program("Do Good Fund", OppType.FUNDING),
        program("Coastal Co-op Fellowship", OppType.POSITION),
        program(DATAHACKS, OppType.EVENT),
        program(DATAHACKS + " MLH", OppType.EVENT),
        program("WEFT research internship", OppType.POSITION),
        program("Weftwork Builders Challenge 2027", OppType.FUNDING),
        program("Weftline Board Member", OppType.POSITION),
        *(
            program(f"{GALLERY} {day}", OppType.FUNDING, deadline=date(2027, 1, day))
            for day in (8, 9, 10)
        ),
    ]
    return out


def crawl(url: str, name: str) -> dict[str, Any]:
    return {
        "lab_url": url,
        "lab_name": name,
        "lab_check": "verified",
        "signal": "not_mentioned",
        "status": "ok",
        "pages": 2,
        "members": 4,
        "undergrads": 0,
        "alumni_undergrads": 0,
        "evidence": "",
        "evidence_kind": None,
        "source_url": url,
        "flags": [],
        "about": "",
        "title": name,
    }


def shape(items: list[dict[str, Any]]) -> None:
    for item in items:
        if item["title"].startswith(DATAHACKS):  # two events of one name, by two organizers
            mlh = item["title"].endswith("MLH")
            item["title"] = DATAHACKS
            item["organisation"] = "Major League Hacking" if mlh else "Example Data Science Club"
        if item["title"].startswith(GALLERY):  # one organiser's title on three days
            item["title"] = GALLERY
            item["organisation"] = "Neubauer Collegium"
        if item["type"] != "lab":
            continue
        t = item["title"]
        item["faculty_status"] = "core"
        item["fit_tier"] = "core"
        item["evidence"] = {
            "fit": FITS[t],
            "why": f"why {t}",
            "ai_role": "builds_ai",
            "ai_evidence": f"evidence of {t}",
            "insufficient": False,
        }
        if t in LABS:
            item["lab_crawl"] = crawl(*LABS[t])
        if t == WREXLEY:  # two people by p6's rule: each record's own lab link says so
            cs = "Computer Science affiliates and visiting scholars" in item["departments"]
            link = "https://wrexley.example.edu/" if cs else "https://dw-nelc.example.org/"
            item["lab_crawl"] = crawl(link, "")
        if t == LEE:  # two people: each record's own lab link says so
            physics = "Physics" in item["departments"]
            link = "https://parklab.example.edu/" if physics else "https://leepark.example.org/"
            item["lab_crawl"] = crawl(link, "")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("jump-labs") / "site"
    write(out, world(), fit=config_json(load_fit(ROOT / "fit.example.toml")))
    patch_items(out, shape)
    return out


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(hash_: str = "", **kw: Any) -> Loaded:
        loaded = open_url(browser, (site / "index.html").as_uri() + hash_, **kw)
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def jump(page: Any, text: str) -> list[dict[str, str]]:
    press(page, "Meta+k")
    assert page.locator("#jump").is_visible()
    page.keyboard.type(text)
    found: list[dict[str, str]] = page.eval_on_selector_all(
        "#jump-list .jump-opt",
        """os => os.map(o => ({id: o.dataset.id || '',
            name: o.querySelector('.jump-name').textContent,
            kind: o.querySelector('.jump-kind').textContent}))""",
    )
    return found


def names(found: list[dict[str, str]]) -> list[str]:
    return [f["name"] for f in found]


def item_id(site: Path, title: str) -> str:
    import json

    payload = json.loads((site / "data.json").read_text(encoding="utf-8"))
    return next(str(i["id"]) for i in payload["items"] if i["title"] == title)


# ---- the acceptance ----------------------------------------------------------------------------


def test_weft_finds_the_weft_lab_first(opener: Opener) -> None:
    page = opener("#deadlines").page
    found = jump(page, "weft")
    assert found[0]["name"] == WEFT_LAB
    # the lab says it is a lab, and whose: the one word the list adds
    assert found[0]["kind"] == "lab · " + ORRIN
    # the internship and "Weftwork" still match, below the lab
    assert "WEFT research internship" in names(found)
    assert names(found).index("WEFT research internship") > 0


def test_enter_on_a_one_professor_lab_lands_on_its_professor_in_people(
    opener: Opener, site: Path
) -> None:
    page = opener("#deadlines").page
    jump(page, "weft")
    press(page, "Enter")
    assert page.locator("#jump").is_hidden()
    assert page.evaluate("document.body.dataset.tab") == "people"
    cur = sel(page)
    assert cur["key"] == item_id(site, ORRIN) and cur["focus"]
    # the row names the lab by its short name in the dept/lab cell (p6)
    dept = page.locator(".panel:not([hidden]) tr.sel td.dept").inner_text()
    assert dept.startswith("WEFT")


def test_enter_on_a_lab_with_two_professors_lands_on_the_lab_row(opener: Opener) -> None:
    page = opener("#deadlines").page
    found = jump(page, "kelp")
    assert found[0]["name"] == KELP
    # whose lab: its professors by name, the better-rated first (QA: "2 professors" said nobody)
    assert found[0]["kind"] == f"lab · {KELP_A} and {KELP_B}"
    press(page, "Enter")
    assert page.evaluate("document.body.dataset.tab") == "people"
    cur = sel(page)
    assert cur["key"] is not None and cur["key"].startswith("lab:") and cur["focus"]
    row = page.locator(".panel:not([hidden]) tr.sel td.name").inner_text()
    assert row.startswith(KELP)


def test_labs_first_lands_on_a_one_professor_labs_own_row(opener: Opener) -> None:
    page = opener().page
    press(page, "g")  # labs first: a named lab is a row even with one professor
    press(page, "3")
    jump(page, "weft")
    press(page, "Enter")
    cur = sel(page)
    assert cur["key"] is not None and cur["key"].startswith("lab:") and cur["focus"]
    assert ORRIN in page.locator(".panel:not([hidden]) tr.sel td.name").inner_text()


def test_fen_ranks_orrin_fen_above_fenella(opener: Opener) -> None:
    page = opener().page
    got = names(jump(page, "fen"))
    assert got.index(ORRIN) < got.index(FENELLA)
    assert got[0] == ORRIN  # an exact whole word beats a prefix


def test_no_two_results_share_an_id(opener: Opener) -> None:
    page = opener().page
    for query in ("fen", "weft", "lab", "a", "lio-ren"):
        press(page, "Escape")
        ids = [f["id"] for f in jump(page, query)]
        assert all(ids) and len(ids) == len(set(ids)), query
        press(page, "Escape")


def test_one_person_read_three_times_is_one_result(opener: Opener) -> None:
    page = opener().page
    found = jump(page, "lio-ren")
    assert names(found) == [LIO]
    assert found[0]["kind"] == "person"  # no department needed: there is only one
    press(page, "Enter")
    assert page.evaluate("document.body.dataset.tab") == "people"
    assert sel(page)["name"] == LIO


def test_two_people_who_share_a_name_are_told_apart_by_department(opener: Opener) -> None:
    page = opener().page
    found = [f for f in jump(page, "lee park") if f["name"] == LEE]
    assert sorted(f["kind"] for f in found) == ["person · Economics", "person · Physics"]


# ---- the rules behind it -----------------------------------------------------------------------


def test_an_acronym_in_the_summary_finds_the_lab_but_an_unrelated_one_does_not(
    opener: Opener,
) -> None:
    page = opener().page
    assert names(jump(page, "qmg"))[:1] == [QMG]
    press(page, "Escape")
    # "(NSF)" in the same summary abbreviates the funder, not the lab
    assert QMG not in names(jump(page, "nsf"))


def test_a_person_is_found_by_the_lab_their_summary_names(opener: Opener) -> None:
    page = opener().page
    assert names(jump(page, "glint"))[:1] == [BRAM]  # the data has no lab name for GLINT
    press(page, "Escape")
    assert TOBY not in names(jump(page, "ai"))
    press(page, "Escape")
    # Orrin Fen is found through the WEFT lab's own result, not a second "weft" match
    found = jump(page, "weft")
    assert ORRIN not in names(found)
    press(page, "Escape")
    # and the line says why it matched: the lab the summary names (QA: "kelp" listed one member bare)
    found = jump(page, "glint")
    assert found[0]["kind"] == "person · GLINT Lab"


def test_exact_word_ties_break_by_fit_then_by_star(browser: Any, site: Path) -> None:
    run = open_url(browser, (site / "index.html").as_uri())
    ready(run.page)
    try:
        got = names(jump(run.page, "quine"))
        assert got.index(BEA) < got.index(ODILE)  # fit 5 before fit 2
    finally:
        run.context.close()
    starred = {
        "version": 2,
        "items": {item_id(site, ODILE): {"star": True, "star_at": "2026-12-01T00:00:00Z"}},
        "manual": [],
    }
    run = open_url(browser, (site / "index.html").as_uri(), state=starred)
    ready(run.page)
    try:
        got = names(jump(run.page, "quine"))
        assert got.index(ODILE) < got.index(BEA)  # your star wins the tie
        assert run.page.evaluate(f"!!localStorage.getItem({V2_KEY!r})")
    finally:
        run.context.close()


def test_the_jump_list_adds_no_new_chrome(opener: Opener) -> None:
    page = opener().page
    found = jump(page, "qu")
    at = [names(found).index(QMG), names(found).index(QUINN)]
    assert len(found) > max(at) + 1
    press(page, *["ArrowDown"] * (max(at) + 1))  # neither line compared is selected
    lab = page.locator("#jump-list .jump-opt", has_text=QMG).first
    person_opt = page.locator("#jump-list .jump-opt", has_text=QUINN).first
    assert (
        lab.get_attribute("aria-selected") == person_opt.get_attribute("aria-selected") == "false"
    )
    style = "e => [getComputedStyle(e).color, getComputedStyle(e).fontSize, getComputedStyle(e).fontWeight]"
    # a lab's line is set exactly like a person's: same name and kind styles
    assert lab.locator(".jump-name").evaluate(style) == person_opt.locator(".jump-name").evaluate(
        style
    )
    assert lab.locator(".jump-kind").evaluate(style) == person_opt.locator(".jump-kind").evaluate(
        style
    )


# ---- QA of P10 (2026-12-22): what the first build broke ---------------------------------------


def pages_of(page: Any) -> list[str]:
    press(page, "Meta+k")
    got = [f["name"] for f in jump_list(page) if f["kind"].startswith("page")]
    press(page, "Escape")
    return got


def jump_list(page: Any) -> list[dict[str, str]]:
    found: list[dict[str, str]] = page.eval_on_selector_all(
        "#jump-list .jump-opt",
        """os => os.map(o => ({id: o.dataset.id || '',
            name: o.querySelector('.jump-name').textContent,
            kind: o.querySelector('.jump-kind').textContent}))""",
    )
    return found


def test_every_page_is_reached_by_its_first_letters(opener: Opener) -> None:
    """A page's first letters put it above every person and program: "fund" is Funded, not a
    wall of "... Fund" programs; "s" is Status, Starred and Settings, not "Oswin S. Dunmore"."""
    page = opener().page
    labels = pages_of(page)
    assert {"Funded", "Starred", "Status", "Settings", "Applications", "Done", "To do"} <= set(
        labels
    )
    for label in labels:
        low = label.lower()
        for q in {low[:1], low[:2], low[:4], low} | ({"to d"} if low == "to do" else set()):
            found = jump(page, q)
            press(page, "Escape")
            at = next(
                (
                    n
                    for n, f in enumerate(found)
                    if f["name"] == label and f["kind"].startswith("page")
                ),
                None,
            )
            assert at is not None, (q, label)
            above = [f["name"] for f in found[:at] if not f["kind"].startswith("page")]
            assert above == [], (q, label, above)


def test_a_long_department_note_never_squeezes_the_name(browser: Any, site: Path) -> None:
    """Two people of one name are told apart by department, named as a department ("Statistics"),
    not as the roster it came from, and the note never pushes the name or itself out of the box."""
    for width in (1280, 1440, 1920):
        run = open_url(browser, (site / "index.html").as_uri(), width=width, height=800)
        ready(run.page)
        try:
            found = jump(run.page, "wrexley")
            assert sorted(f["kind"] for f in found if f["name"] == WREXLEY) == [
                "person · CS, Applied Math",  # People's own short names (DEPT_SHORT)
                "person · Near Eastern Languages and Civilizations",
            ]
            boxes = run.page.eval_on_selector_all(
                "#jump-list .jump-opt",
                """os => os.map(o => { const n = o.querySelector('.jump-name');
                    const k = o.querySelector('.jump-kind'); const r = o.getBoundingClientRect();
                    return {name: n.textContent, nameCut: n.scrollWidth > n.clientWidth + 1,
                            kindRight: k.getBoundingClientRect().right,
                            right: r.right - parseFloat(getComputedStyle(o).paddingRight)} })""",
            )
            for b in boxes:
                assert not b["nameCut"], (width, b)
                assert b["kindRight"] <= b["right"] + 0.5, (width, b)
            press(run.page, "Escape")
            # a long title keeps its short note whole: the name gives way, never "progr…"
            jump(run.page, "a*star")
            kind = run.page.locator("#jump-list .jump-opt .jump-kind").first
            assert kind.evaluate("k => k.scrollWidth <= k.clientWidth + 1"), width
            assert run.errors == []
        finally:
            run.context.close()


def test_a_person_is_found_by_the_name_people_shows(opener: Opener, site: Path) -> None:
    """Typing a name as written finds that person first: the middle initial is part of it, so
    "Ambrose T. Marsh" is not merged into Ambrose Marsh, and a copy People folded into a row
    still finds the row by the copy's own name."""
    page = opener().page
    found = jump(page, "ambrose t. marsh")
    assert found[0]["name"] == MARSH_T
    assert names(found).count(MARSH_T) == 1  # read twice, nothing tells them apart: one result
    press(page, "Escape")
    found = jump(page, "ambrose marsh")
    assert found[0]["name"] == MARSH
    assert MARSH_T in names(found)
    press(page, "Escape")
    found = jump(page, "nora p. quell")
    assert found[0]["name"] == QUELL
    assert found[0]["id"] == item_id(site, QUELL)
    press(page, "Escape")
    found = jump(page, "nora p quell")
    assert found[0]["name"] == QUELL
    press(page, "Escape")
    # an initial typed beside other words is a whole word: it beats the "s" of "Sorrel"
    assert names(jump(page, "sorrel s. thistlewood"))[:2] == [SORREL_S, SORREL]
    press(page, "Escape")
    assert names(jump(page, "sorrel thistlewood"))[:1] == [SORREL]


def test_an_accented_letter_is_a_letter(opener: Opener) -> None:
    page = opener().page
    # "ch" is the start of "Chiêu", not a whole word ending at "iê"
    found = jump(page, "ch")
    assert found[0]["name"] != LOC
    press(page, "Escape")
    found = jump(page, "chieu")
    assert names(found).index(LOC) < names(found).index(CHIEUVAN)  # a whole word beats a start
    press(page, "Escape")
    assert names(jump(page, "loc"))[:1] == [LOC]


def test_a_lab_name_that_only_repeats_a_surname_is_no_lab_result(opener: Opener) -> None:
    """ "Dunmore's Group Home Page" and "Vale Lab" say nothing the person's own line doesn't: the
    person is the result, found by the lab's name too, and the note says which lab."""
    page = opener().page
    found = jump(page, "dunmore")
    assert "Dunmore's Group Home Page" not in names(found)
    assert DUNMORE in names(found)
    press(page, "Escape")
    found = jump(page, "vale lab")
    assert "Vale Lab" not in names(found)
    assert found[0]["name"] == VALE and found[0]["kind"] == "person · Vale Lab"
    press(page, "Escape")
    found = jump(page, "vale")
    assert all(f["kind"] != "lab · " + VALE for f in found)
    # a name of one's own outranks a lab's name, even for a better-rated lab member
    assert names(found).index(VALE) < names(found).index(PIA)
    press(page, "Escape")
    # one letter means a page or a name's first letter, never a lab name or acronym
    for q in ("v", "p", "s"):
        assert not [f for f in jump(page, q) if " Lab" in f["kind"]], q
        press(page, "Escape")


def test_a_lab_note_names_each_professor_once(opener: Opener) -> None:
    page = opener().page
    found = jump(page, "mind harbor")
    assert found[0]["name"] == "Mind Harbor Lab"
    assert found[0]["kind"] == "lab · " + MARISOL  # "Marisol I. Wickham" is the same professor


def test_a_record_titled_as_the_lab_is_not_a_second_lab_line(opener: Opener) -> None:
    """A "person" record titled with the lab's own name (WEFT_ROW) for Orrin Fen's lab: the
    lab's own line finds it; a second line labelled "person" read as a bug."""
    page = opener().page
    found = jump(page, "weft")
    assert found[0]["name"] == WEFT_LAB
    assert WEFT_ROW not in names(found)
    press(page, "Escape")
    assert names(jump(page, "lakeshore interactive"))[:1] == [WEFT_LAB]
    press(page, "Escape")
    assert names(jump(page, WEFT_ROW))[:1] == [WEFT_LAB]  # its own title finds the lab
    press(page, "Escape")
    found = names(jump(page, QMG_ROW.lower()))  # words the lab's own name doesn't have
    assert found[:1] == [QMG] and QMG_ROW not in found


def test_two_programs_of_one_name_say_who_runs_them(opener: Opener) -> None:
    page = opener().page
    found = [f for f in jump(page, "tidepool hacks") if f["name"] == DATAHACKS]
    assert sorted(f["kind"] for f in found) == [
        "program · Example Data Science Club",
        "program · Major League Hacking",
    ]


# ---- QA of the P10 fix (2026-12-22): what the fix itself broke -------------------------------


# each text's own width (a Range measures the words, not the box they were given)
NOTE_FITS = """os => os.map(o => { const n = o.querySelector('.jump-name');
    const k = o.querySelector('.jump-kind'); const cs = getComputedStyle(o);
    const text = (e) => { const r = document.createRange(); r.selectNodeContents(e);
                          return r.getBoundingClientRect().width; };
    const room = o.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const gap = parseFloat(cs.columnGap) || 0;
    return {name: n.textContent, kind: k.textContent,
            kindCut: k.scrollWidth > k.clientWidth + 1, nameCut: n.scrollWidth > n.clientWidth + 1,
            needs: text(n) + gap + text(k), room} })"""


def test_a_note_is_cut_only_when_the_line_needs_the_room(browser: Any, site: Path) -> None:
    """QA: a fixed 45% cap cut "person · Near Eastern Languages…" with half the line empty. A
    note is whole whenever the name and the note fit side by side; when they don't, the name
    keeps at least 40% and a short note like "program" is never the one cut."""
    for width in (1280, 1440, 1920):
        run = open_url(browser, (site / "index.html").as_uri(), width=width, height=800)
        ready(run.page)
        try:
            for q in ("wrexley", "tidepool", "a*star", "rowse", "gallery"):
                jump(run.page, q)
                for b in run.page.eval_on_selector_all("#jump-list .jump-opt", NOTE_FITS):
                    assert not b["nameCut"], (width, q, b)
                    if b["kindCut"]:
                        assert b["needs"] > b["room"], (width, q, b)
                press(run.page, "Escape")
            notes = [f["kind"] for f in jump(run.page, "wrexley") if f["name"] == WREXLEY]
            assert "person · Near Eastern Languages and Civilizations" in notes
            press(run.page, "Escape")
            assert run.errors == []
        finally:
            run.context.close()


def test_one_organisers_title_on_several_days_says_the_day(opener: Opener) -> None:
    """QA: the organiser on every copy of one exhibition's title told nothing
    apart. Copies from one organiser say their day; two
    organisers still say who runs each (Tidepool Hacks)."""
    page = opener().page
    found = [f for f in jump(page, "gallery night") if f["name"] == GALLERY]
    assert sorted(f["kind"] for f in found) == [
        "program · Jan 10",
        "program · Jan 8",
        "program · Jan 9",
    ]


def test_a_page_comes_first_by_its_first_word_not_by_a_surname(opener: Opener) -> None:
    """QA: "lis" put Email list first because "list" starts with it, over Wenna Lis. A page leads
    when its first word starts the query's way, or when no person has the query as a word."""
    page = opener().page
    assert names(jump(page, "lis"))[:1] == [WENNA_LIS]
    press(page, "Escape")
    found = jump(page, "email")
    assert found[0]["name"] == "Email list" and found[0]["kind"].startswith("page")
    press(page, "Escape")
    found = jump(page, "to")
    assert found[0]["name"] == "To do" and found[0]["kind"].startswith("page")


def test_a_name_typed_exactly_comes_before_a_longer_spelling(opener: Opener) -> None:
    """QA: "Lucan Hallam-Greer" typed in full put "Lucan Pryor Hallam-Greer" (the better fit) first."""
    page = opener().page
    assert names(jump(page, "lucan hallam-greer"))[:2] == [LUCAN, LUCAN_P]
    press(page, "Escape")
    assert names(jump(page, "lucan pryor hallam-greer"))[:1] == [LUCAN_P]


def test_a_lab_note_reads_as_a_name_not_a_roster_or_a_page(opener: Opener) -> None:
    """QA: "rowse" listed members as "person · rowse lab" and "person · rowse lab
    members"; "home page" found "Dunmore's Group Home Page"; a recruiting sentence was a lab."""
    page = opener().page
    found = jump(page, "rowse")
    assert found[0]["name"] == ROWSE
    notes = {f["name"]: f["kind"] for f in found}
    assert notes[RHEA] == notes[IDRIS] == "person · Rowse Lab"
    press(page, "Escape")
    found = jump(page, "home page")
    assert DUNMORE not in names(found)
    assert not [f for f in found if "Home Page" in f["kind"] + f["name"]]
    press(page, "Escape")
    found = jump(page, "recruiting")
    assert not [f for f in found if "recruiting" in f["kind"] + f["name"]]
    press(page, "Escape")
    assert names(jump(page, "hollis"))[:1] == [HOLLIS]
