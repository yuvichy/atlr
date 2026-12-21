"""The researched address (``Contacts.research_email``) is a fallback: the email link in the
People table and the detail panel uses an official address when there is one and the researched
one only when there is none. Fake people and ``example.edu`` addresses only.

Headless Chromium with its sandbox on, on the file:// site; dataset ``v6_helpers.v6_items``.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import (
    Loaded,
    detail,
    details,
    go_to,
    launch,
    open_url,
    patch_items,
    press,
    ready,
    v6_state,
    write_v6,
)

pytestmark = pytest.mark.browser

OFFICIAL = "official.person@example.edu"
RESEARCHED = "researched.person@example.edu"
OTHER_RESEARCHED = "ignored.guess@example.edu"
BOTH, ONLY_RESEARCH, NEITHER = "Madoc Okafor", "Ivan Petrov", "Rainier Ortega"


def _set(items: list[dict[str, Any]]) -> None:
    for it in items:
        t = it["title"]
        if t not in (BOTH, ONLY_RESEARCH, NEITHER):
            continue
        it["profile"] = None
        it["contact_email"] = None
        it["contacts"] = {"research_email": None}
        if t == BOTH:
            it["contact_email"] = OFFICIAL
            it["contacts"] = {"research_email": OTHER_RESEARCHED}
        if t == ONLY_RESEARCH:
            it["contacts"] = {"research_email": RESEARCHED}


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("research-email") / "site"
    write_v6(out)
    patch_items(out, _set)
    return out


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Callable[..., Loaded]]:
    opened: list[Loaded] = []

    def go(width: int = 1920, height: int = 1080) -> Loaded:
        loaded = open_url(
            browser, (site / "index.html").as_uri(), width=width, height=height, state=v6_state()
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def _address(page: Any, name: str) -> str:
    value: str = page.evaluate(
        "(n) => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        ".find(r => r.querySelector('td.name').textContent === n);"
        " const a = r.querySelector('.stop[data-key=\"email\"]'); return a ? a.dataset.address : ''; }",
        name,
    )
    return value


def _detail_text(page: Any, name: str) -> str:
    go_to(page, name)
    if page.locator("#detail .d-title").count() == 0:
        details(page)
    page.wait_for_function(
        "(n) => document.querySelector('#detail .d-title')?.textContent.includes(n)", arg=name
    )
    return detail(page)


def test_an_official_address_wins_over_the_researched_one(opener: Callable[..., Loaded]) -> None:
    page = opener().page
    assert _address(page, BOTH) == OFFICIAL
    assert OTHER_RESEARCHED not in page.content()


def test_a_researched_address_is_used_when_there_is_no_official_one(
    opener: Callable[..., Loaded],
) -> None:
    page = opener().page
    assert _address(page, ONLY_RESEARCH) == RESEARCHED


def test_no_address_at_all_gives_no_email_link(opener: Callable[..., Loaded]) -> None:
    page = opener().page
    assert _address(page, NEITHER) == ""


def test_the_detail_panel_follows_the_same_rule(opener: Callable[..., Loaded]) -> None:
    page = opener().page
    assert OFFICIAL in _detail_text(page, BOTH)
    assert OTHER_RESEARCHED not in detail(page)
    assert RESEARCHED in _detail_text(page, ONLY_RESEARCH)
    assert "@" not in _detail_text(page, NEITHER).split("Links")[-1]


def _cell_text(page: Any, name: str) -> str:
    value: str = page.evaluate(
        "(n) => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        ".find(r => r.querySelector('td.name').textContent === n);"
        " const a = r.querySelector('.stop[data-key=\"email\"]'); return a ? a.textContent : ''; }",
        name,
    )
    return value


def test_a_researched_address_is_marked_in_the_table_only_then(
    opener: Callable[..., Loaded],
) -> None:
    page = opener().page
    assert _cell_text(page, ONLY_RESEARCH).endswith("\u2020")
    assert "\u2020" not in _cell_text(page, BOTH)
    assert _cell_text(page, NEITHER) == ""


def test_a_researched_address_is_marked_in_the_detail_panel_only_then(
    opener: Callable[..., Loaded],
) -> None:
    page = opener().page
    assert "† email from AI research" in _detail_text(page, ONLY_RESEARCH)
    assert "AI research" not in _detail_text(page, BOTH)
    assert "(AI research)" not in _detail_text(page, NEITHER)


@pytest.mark.parametrize(("width", "height"), [(1280, 800), (1440, 900), (1920, 1080)])
def test_the_table_mark_is_one_visible_character_inside_its_cell(
    opener: Callable[..., Loaded], width: int, height: int
) -> None:
    page = opener(width, height).page
    box = page.evaluate(
        "(n) => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        ".find(r => r.querySelector('td.name').textContent === n);"
        " const m = r.querySelector('.stop[data-key=\"email\"] .lk-mark');"
        " if (!m) return null;"
        " const a = m.getBoundingClientRect(), c = r.querySelector('td.links').getBoundingClientRect();"
        " return { text: m.textContent, inside: a.left >= c.left && a.right <= c.right"
        " && a.top >= c.top && a.bottom <= c.bottom && a.width > 0 }; }",
        ONLY_RESEARCH,
    )
    assert box == {"text": "\u2020", "inside": True}
    for other in (BOTH, NEITHER):
        assert (
            page.evaluate(
                "(n) => { const r = Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
                ".find(r => r.querySelector('td.name').textContent === n);"
                " return !!r.querySelector('.lk-mark'); }",
                other,
            )
            is False
        )


def test_the_mark_is_explained_in_the_panel_and_the_accessible_name(
    opener: Callable[..., Loaded],
) -> None:
    page = opener().page
    # P6 audit: no header line for one mark; the panel of a † row explains it (above)
    assert page.locator("#mark-legend").is_hidden()
    label = page.evaluate(
        "(n) => Array.from(document.querySelectorAll('#panel-people tr[data-nav]'))"
        ".find(r => r.querySelector('td.name').textContent === n)"
        ".querySelector('.stop[data-key=\"email\"]').getAttribute('aria-label')",
        ONLY_RESEARCH,
    )
    assert label == f"Copy {RESEARCHED} (AI research, unverified)"


def test_c_on_the_email_list_says_a_researched_address_is_unverified(
    opener: Callable[..., Loaded],
) -> None:
    p = opener().page
    press(p, "1", "}", "}")  # Email list, a tab of People
    p.locator("#panel-email tr", has=p.locator(f"td.name:text-is('{ONLY_RESEARCH}')")).click()
    press(p, "c")
    assert p.evaluate("window.__copied") == [RESEARCHED]
    assert "(AI research, unverified)" in p.locator("#td-toast.on").inner_text()
    p.locator("#panel-email tr", has=p.locator(f"td.name:text-is('{BOTH}')")).click()
    press(p, "c")
    assert "AI research" not in p.locator("#td-toast.on").inner_text()


def test_a_copied_list_marks_only_the_researched_address(opener: Callable[..., Loaded]) -> None:
    page = opener().page
    go_to(page, ONLY_RESEARCH)
    press(page, "Shift+ArrowDown", "Shift+ArrowUp", "Shift+ArrowUp")
    press(page, "ControlOrMeta+c")
    page.wait_for_timeout(50)
    lines = page.evaluate("window.__copied[window.__copied.length - 1]").split("\n")
    assert len(lines) >= 2
    mine = [ln for ln in lines if ln.startswith(ONLY_RESEARCH)]
    assert len(mine) == 1 and f"{RESEARCHED} (AI research)" in mine[0]
    assert all("AI research" not in ln for ln in lines if not ln.startswith(ONLY_RESEARCH))
