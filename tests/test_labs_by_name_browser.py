"""A lab is found by its own name, with or without a crawl of its site (DESIGN.md 52).

The user searched for a lab that goes by its own name and its leader was not listed: the name was
nowhere on the leader's record, and neither People search nor ⌘K read a hand-verified lab.

Headless Chromium against a small synthetic world; every person, lab and host is invented.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from site_demo import person
from test_jump_labs_browser import crawl, item_id, jump
from v6_helpers import (
    Loaded,
    detail,
    details,
    launch,
    names,
    open_url,
    patch_items,
    press,
    ready,
    sel,
    write,
)

from atelier.models import LAB_FROM_PAGE, LAB_NAMED_ON_PAGE, LAB_VERIFIED

pytestmark = pytest.mark.browser
Opener = Callable[..., Loaded]

EVA = "Eva Thorne"  # leads the Lantern Lab: verified by hand, its site never read
KIT = "Kit Arbor"  # works there: starred and better rated, a crawl of the same site
LANTERN = ("https://lantern.example.org/", "Lantern Lab")
UMA = "Uma Vell"  # verified by hand; the crawl of the same link says "mismatch"
TIDE = ("https://tide.example.org/", "Tide Pool Collective (Shores, Shells and Salt)")
NED = "Ned Osei"  # his group has no site of its own; the link collected is his own page
MARIGOLD = "Marigold Group"
NED_PAGE = "https://ned-osei.example.org/"
PIP = "Pip Larch"  # the crawl found someone else's lab behind the link
OTHER = ("https://harbor.example.org/", "Harbor Lab")
CASS = "Cass Wren"  # an ordinary crawled lab
DELTA = ("https://delta.example.org/", "Delta Works Lab")
TESS = "Tess Oakley"  # leads the Ember Collective, verified by hand
VAN = "Van Mercer"  # works there, better rated, not current faculty
ROZ = "Roz Tern"  # her page names a lab in a link and does not say it is hers
GLIMMER = ("https://glimmer.example.org/", "Glimmer Lab")
EMBER = ("https://ember.example.org/", "Ember Collective")
SOL = "Sol Hadley"  # leads the Cinder Lab, on the list without a site; her page also names it in a link
CINDER = ("https://cinder.example.org/", "Cinder Lab (Sparks, Soot and Slag)")
IVY = "Ivy Pell"  # her page names a lab in a link, and her profile gives the same link as hers
FATHOM = ("https://fathom.example.org/", "Fathom Lab")
JUN = "Jun Abbot"  # the same, but the crawl could not read the lab's name
QUARRY = ("https://quarry.example.org/", "Quarry Lab")
FITS = {
    EVA: 3,
    KIT: 5,
    UMA: 3,
    NED: 3,
    PIP: 3,
    CASS: 3,
    TESS: 2,
    VAN: 5,
    ROZ: 3,
    SOL: 3,
    IVY: 3,
    JUN: 3,
}


def verified(item: dict[str, Any], url: str | None, name: str) -> None:
    item["lab_name"] = name
    item["contacts"] = {"lab_name": name, "lab_name_status": LAB_VERIFIED}
    if url is not None:
        item["lab_url"] = url
        item["contacts"] |= {"lab_url": url, "lab_status": LAB_VERIFIED}


def named_on_page(item: dict[str, Any], url: str, name: str) -> None:
    """Their page names the lab in a link; a crawl of it found nobody named as its lead."""
    item["lab_url"] = url
    item["lab_crawl"] = crawl(url, name) | {"lab_check": "unverified"}
    item["contacts"] = {"lab_url": url, "lab_name": name, "lab_status": LAB_NAMED_ON_PAGE}


def shape(items: list[dict[str, Any]]) -> None:
    for item in items:
        t = item["title"]
        item["faculty_status"] = "core"
        item["fit_tier"] = "core"
        item["evidence"] = {"fit": FITS[t], "why": f"why {t}", "insufficient": False}
        if t == EVA:
            verified(item, *LANTERN)
        elif t == KIT:
            item["lab_crawl"] = crawl(*LANTERN) | {"lab_check": "unverified"}
        elif t == ROZ:
            named_on_page(item, *GLIMMER)
            item["link_status"] = {GLIMMER[0]: LAB_NAMED_ON_PAGE}
        elif t == SOL:
            named_on_page(item, CINDER[0], "Cinder Lab")
            item["link_status"] = {CINDER[0]: LAB_NAMED_ON_PAGE}
            item["lab_name"] = CINDER[1]
            item["contacts"] |= {"lab_name": CINDER[1], "lab_name_status": LAB_VERIFIED}
        elif t == IVY:
            named_on_page(item, *FATHOM)
            item["profile"] = {"lab_url": FATHOM[0]}
        elif t == JUN:
            named_on_page(item, *QUARRY)
            item["lab_crawl"]["lab_name"] = None
            item["profile"] = {"lab_url": QUARRY[0].rstrip("/")}
        elif t == TESS:
            verified(item, *EMBER)
        elif t == VAN:
            item["faculty_status"] = "unverified"
            item["lab_crawl"] = crawl(*EMBER)
        elif t == UMA:
            verified(item, *TIDE)
            item["lab_crawl"] = crawl(TIDE[0], "") | {"lab_check": "mismatch"}
        elif t == NED:
            verified(item, None, MARIGOLD)
            item["lab_url"] = NED_PAGE
            item["contacts"] |= {"lab_url": NED_PAGE, "lab_status": LAB_FROM_PAGE}
        elif t == PIP:
            item["lab_crawl"] = crawl(*OTHER) | {"lab_check": "mismatch"}
        else:
            item["lab_crawl"] = crawl(*DELTA)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("labs-by-name") / "site"
    write(out, [person(t, "cs", 0.5, departments=("Computer Science",)) for t in FITS])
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


def found(page: Any, query: str) -> list[str]:
    page.fill("#search", query)
    page.wait_for_timeout(300)
    return names(page)


# ---- People search -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "want"),
    [
        ("lantern lab", [LANTERN[1], KIT, EVA]),  # one lab, open on both, as for any lab of two
        ("marigold group", [NED]),
        ("tide pool", [UMA]),
        ("delta works", [CASS]),
    ],
)
def test_people_search_finds_a_labs_people_by_its_name(
    opener: Opener, query: str, want: list[str]
) -> None:
    assert found(opener("#people").page, query) == want


def test_a_lab_the_crawl_says_is_someone_elses_finds_nobody(opener: Opener) -> None:
    page = opener("#people").page
    found(page, "harbor")
    shown = page.locator(".panel:not([hidden])").inner_text()
    assert "Nothing matches “harbor” in every word" in shown and "Harbor Lab" not in shown


# ---- a lab with no crawl -----------------------------------------------------------------------


def test_the_palette_finds_a_lab_verified_by_hand_and_never_read(opener: Opener) -> None:
    page = opener("#deadlines").page
    [first, *_] = jump(page, "lantern lab")
    assert first["name"] == LANTERN[1] and first["kind"].startswith("lab · ")
    press(page, "Enter")
    cur = sel(page)
    assert cur["key"] is not None and cur["key"].startswith("lab:") and cur["focus"]
    # its row opens on both, and its panel links the site
    press(page, "Enter")  # item 21
    assert {EVA, KIT} <= set(names(page))
    assert page.locator("tr.labrow a.cell-link").first.get_attribute("href") == LANTERN[0]


def test_a_crawl_that_disagrees_does_not_hide_a_lab_verified_by_hand(
    opener: Opener, site: Path
) -> None:
    page = opener("#deadlines").page
    [first, *_] = jump(page, "tide pool")
    assert (first["name"], first["kind"]) == (TIDE[1], f"lab · {UMA}")
    press(page, "Enter")
    assert sel(page)["key"] == item_id(site, UMA)


def test_the_row_names_a_lab_without_the_words_its_name_spells_out(opener: Opener) -> None:
    page = opener("#people").page
    row = page.locator("tr.prow").filter(has_text=UMA)
    assert row.locator("td.dept .lab-name").inner_text().strip(" ·") == "Tide Pool Collective"


def test_a_lab_without_a_site_is_found_through_its_leader(opener: Opener, site: Path) -> None:
    page = opener("#deadlines").page
    [first, *_] = jump(page, "marigold")
    assert (first["name"], first["kind"]) == (NED, f"person · {MARIGOLD}")
    press(page, "Enter")
    assert sel(page)["key"] == item_id(site, NED)
    # the link collected is not the group's own site, so it does not carry the group's name
    details(page)
    said = detail(page)
    assert MARIGOLD in said and "Lab site ↗" in said and f"{MARIGOLD} ↗" not in said


def test_labs_first_draws_a_lab_never_read(opener: Opener) -> None:
    page = opener("#people").page
    press(page, "g")
    row = page.locator("tr.labrow").filter(has_text=TIDE[1])
    assert UMA in row.inner_text()
    assert row.locator("a.cell-link").get_attribute("href") == TIDE[0]
    row.locator("td.research").click()  # item 27: its name opens it down
    assert "Lab site ↗" in detail(page)


# ---- a lab the page only names ----------------------------------------------------------------


def test_a_lab_a_page_only_names_is_found_and_always_marked(opener: Opener, site: Path) -> None:
    page = opener("#people").page
    assert found(page, "glimmer") == [ROZ]
    row = page.locator("tr.prow").filter(has_text=ROZ)
    assert "Glimmer" not in row.inner_text()  # a row has no room to say it is unconfirmed
    press(page, "Escape")
    [first, *_] = jump(page, "glimmer")
    assert (first["name"], first["kind"]) == (ROZ, "person · Glimmer Lab, unconfirmed")
    press(page, "Enter")
    assert sel(page)["key"] == item_id(site, ROZ)
    details(page)
    said = detail(page)
    assert "Glimmer Lab ↗" in said and "lab link unverified" in said


def test_a_name_verified_by_hand_is_never_a_candidate(opener: Opener, site: Path) -> None:
    # the list names Sol's lab and gives no site; the link her page names it by is still collected
    page = opener("#people").page
    assert found(page, "cinder lab") == [SOL]
    row = page.locator("tr.prow").filter(has_text=SOL)
    assert row.locator("td.dept .lab-name").inner_text().strip(" ·") == "Cinder Lab"
    press(page, "Escape")
    listed = jump(page, "cinder")
    assert (listed[0]["name"], listed[0]["kind"]) == (CINDER[1], f"lab · {SOL}")
    assert not any("unconfirmed" in x["kind"] for x in listed)
    press(page, "Enter")
    assert sel(page)["key"] == item_id(site, SOL)


def test_a_lab_their_profile_links_is_theirs_though_their_page_only_names_it(
    opener: Opener,
) -> None:
    page = opener("#people").page
    assert found(page, "fathom") == [IVY]
    row = page.locator("tr.prow").filter(has_text=IVY)
    assert row.locator("td.dept .lab-name").inner_text().strip(" ·") == FATHOM[1]
    press(page, "Escape")
    listed = jump(page, "fathom")
    assert (listed[0]["name"], listed[0]["kind"]) == (FATHOM[1], f"lab · {IVY}")
    assert not any("unconfirmed" in x["kind"] for x in listed)


def test_a_lab_whose_site_gives_no_name_is_found_by_the_name_on_the_page(opener: Opener) -> None:
    [first, *_] = jump(opener("#deadlines").page, "quarry")
    assert (first["name"], first["kind"]) == (JUN, "person · Quarry Lab, unconfirmed")


# ---- its leader first --------------------------------------------------------------------------


def test_the_palette_names_the_leader_first_then_the_starred(browser: Any, site: Path) -> None:
    starred = {
        "version": 2,
        "items": {item_id(site, KIT): {"star": True, "star_at": "2026-12-01T00:00:00Z"}},
        "manual": [],
    }
    run = open_url(browser, (site / "index.html").as_uri() + "#deadlines", state=starred)
    ready(run.page)
    try:
        [first, *_] = jump(run.page, "lantern")
        assert first["kind"] == f"lab · {EVA} and {KIT}"
    finally:
        run.context.close()


def test_the_palette_lands_on_the_leader_when_the_lab_has_no_row(
    opener: Opener, site: Path
) -> None:
    # Van is better rated but folded away as not current faculty, so People draws no lab row
    page = opener("#deadlines").page
    [first, *_] = jump(page, "ember")
    assert (first["name"], first["kind"]) == (EMBER[1], f"lab · {TESS} and {VAN}")
    press(page, "Enter")
    assert sel(page)["key"] == item_id(site, TESS)
