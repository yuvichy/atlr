"""The sidebar's one-row-per-program rule never hides a real deadline (DESIGN.md 30-31): two
programs on one shared listing page stay two rows unless their distinctive words match, years,
months and seasons that differ are two cycles, a different deadline is a different row, and an
item with no organization is not a wildcard for an exact title.

Headless Chromium on a file:// site with fake data; the clock is pinned to Thu 17 Dec 2026,
noon in Chicago (``CLOCK``). Two small sites, so Closing this week never runs out of room."""

from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from site_demo import TODAY, program
from v6_helpers import Loaded, launch, open_url, patch_items, ready, write

from atelier.models import DeadlineKind, Opportunity, OppType

pytestmark = pytest.mark.browser

NOTICES = (
    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
)
LIST = "https://careers.example.edu/fake-listing"

# site one: a shared listing page names several programs
ILI_A = "Fakeiliad Fellowship: January 2027"
ILI_B = "Fakeiliad Intensive: January 2027"
SPEC_A = "Entrepreneurship - Fakeland Berth (Summer 2027)"
SPEC_B = "Innovation - Fakestate Berth (Summer 2027)"
CON_A = "FAKECON Undergraduate Travel Grant"
CON_B = "FAKECON First Voyage Travel Grant"
DUP_A = "Fake Lab Summer Scholars 2027"
DUP_B = "Fake Lab Summer Scholars"
# site two: cycles, deadlines and missing organizations
CYC_A = "FAKETULI Fall 2026"
CYC_B = "FAKETULI Summer 2027"
COMMONS = "Fake Commons"
SCHOLARS = "Fake Research Scholars"
ORG_DUP = "Fakedot Impact: Fake Safety course"
ORG_DUP_B = "Fake Safety course"

Row = tuple[str, int, dict[str, Any]]

ONE: list[Row] = [
    (ILI_A, 3, {"organisation": None, "source_urls": [LIST]}),
    (ILI_B, 3, {"organisation": None, "source_urls": [LIST]}),
    (SPEC_A, 4, {"organisation": "Fake Career Office", "source_urls": [LIST]}),
    (SPEC_B, 4, {"organisation": "Fake Career Office", "source_urls": [LIST]}),
    (CON_A, 5, {"organisation": None, "source_urls": [LIST]}),
    (CON_B, 5, {"organisation": None, "source_urls": [LIST]}),
    # the same program listed twice on one page: one row
    (DUP_A, 6, {"organisation": "Fake Lab", "source_urls": [LIST]}),
    (DUP_B, 6, {"organisation": "Fake Lab", "source_urls": [LIST]}),
]
TWO: list[Row] = [
    (CYC_A, 2, {"organisation": "Fake Lab", "source_urls": [LIST]}),
    (CYC_B, 2, {"organisation": "Fake Lab", "source_urls": [LIST]}),
    # one title, two rounds: no organization on one, another deadline
    (COMMONS + " one", 1, {"title": COMMONS, "organisation": None}),
    (COMMONS + " two", 6, {"title": COMMONS, "organisation": "Fake Infra"}),
    # one title, same day, one without an organization and another page
    (SCHOLARS + " one", 4, {"title": SCHOLARS, "organisation": None}),
    (SCHOLARS + " two", 4, {"title": SCHOLARS, "organisation": "Org Five"}),
    # the organization's words in one title, the organization on the other: one row
    (ORG_DUP, 5, {"organisation": None, "source_urls": [LIST]}),
    (ORG_DUP_B, 5, {"organisation": "Fakedot Impact", "source_urls": [LIST]}),
]


def build(out: Path, rows: list[Row]) -> Path:
    real = DeadlineKind.REAL
    items: list[Opportunity] = [
        program(t, OppType.POSITION, deadline=TODAY + timedelta(days=n), deadline_kind=real)
        for t, n, _ in rows
    ]
    write(out, items)
    fields = {t: f for t, _, f in rows}

    def change(items_: list[dict[str, Any]]) -> None:
        for item in items_:
            item.update(fields.get(item["title"], {}))

    patch_items(out, change)
    return out


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def sites(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return {
        "one": build(tmp_path_factory.mktemp("dedupe1") / "site", ONE),
        "two": build(tmp_path_factory.mktemp("dedupe2") / "site", TWO),
    }


@pytest.fixture
def due(browser: Any, sites: dict[str, Path]) -> Iterator[Callable[[str], str]]:
    opened: list[Loaded] = []

    def go(name: str) -> str:
        loaded = open_url(
            browser,
            (sites[name] / "index.html").as_uri() + "#deadlines",
            state={"version": 2, "items": {}},
            init=NOTICES,
            height=1200,
        )
        ready(loaded.page)
        opened.append(loaded)
        rows: list[str] = loaded.page.evaluate(
            "() => [...document.querySelectorAll('#due-list .due-row')].map(r => r.textContent)"
        )
        assert not any("more" in r for r in rows)
        return " | ".join(rows)

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def test_programs_on_one_listing_page_stay_apart_unless_their_own_words_match(
    due: Callable[[str], str],
) -> None:
    rows = due("one")
    for title in (ILI_A, ILI_B, SPEC_A, SPEC_B, CON_A, CON_B):
        assert title in rows, title
    assert rows.count(DUP_B) == 1  # "2027" and "Summer" are not what makes them two


def test_cycles_deadlines_and_missing_organizations_never_hide_a_row(
    due: Callable[[str], str],
) -> None:
    rows = due("two")
    assert CYC_A in rows and CYC_B in rows  # Fall 2026 and Summer 2027 are two cycles
    assert rows.count(COMMONS) == 2  # another deadline is another row
    assert rows.count(SCHOLARS) == 2  # no organization is not "the same organization"
    assert rows.count(ORG_DUP_B) == 1
