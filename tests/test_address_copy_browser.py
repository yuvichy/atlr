"""An address copies, and never opens mail (DESIGN 62).

- every address (the @ of a row, the panel, the Email list, To do, a lab's leader) is a button that
  puts the plain address on the clipboard, by Enter or a click, and opens nothing;
- it says "copied" for a moment, as the "to Docs" cell does;
- the panel shows the address as text before it is copied;
- a lab with several leaders has each leader's own address;
- no mailto: link is on any page, nor made by any file of the site.

Headless Chromium with its sandbox on; invented people; every outside URL answered locally.
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F
from v6_helpers import details, launch, open_url, patch_items, press, write_v6

pytestmark = pytest.mark.browser

SITE = Path(__file__).parent.parent / "site"
WHO = "Madoc Okafor"
ADDRESS = "madoc@example.edu"


def _address(items: list[dict[str, Any]]) -> None:
    for it in items:
        if it["title"] == WHO:
            it["contact_email"] = ADDRESS
            it["contact_url"] = "https://dept.example.edu/people/madoc"
            if it.get("profile"):
                it["profile"]["email"] = None


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("address") / "site"
    write_v6(out)
    patch_items(out, _address)
    return out


@pytest.fixture
def opened(browser: Any, site: Path) -> Iterator[Callable[..., Any]]:
    from v6_helpers import v6_state

    loaded: list[Any] = []

    def go(tab: str, base: str | None = None, **kw: Any) -> Any:
        kw = {"width": 1440, "height": 900, "state": v6_state(), **kw}
        run = open_url(browser, (base or (site / "index.html").as_uri()) + "#" + tab, **kw)
        run.page.evaluate(
            """() => { window.copies = []; window.opens = [];
              Object.defineProperty(navigator, 'clipboard', {configurable: true,
                value: {writeText: (t) => { window.copies.push(t); return Promise.resolve(); }}});
              document.addEventListener('click', (e) => {
                const a = e.target.closest('a[href]');
                if (a) { window.opens.push(a.href); e.preventDefault(); } }, true); }"""
        )
        loaded.append(run)
        return run

    yield go
    for run in loaded:
        assert run.errors == []
        run.context.close()


COPIES = "() => window.copies"
HERE = "() => document.activeElement.textContent"


def _on_the_address(page: Any, tab: str) -> None:
    page.evaluate(
        """([tab, who]) => {
          const row = [...document.querySelectorAll(`#panel-${tab} tr[data-nav]`)]
            .find((r) => r.textContent.includes(who));
          row.querySelector('.stop').scrollIntoView({block: 'center'}); }""",
        [tab, WHO],
    )
    row = page.locator(f"#panel-{tab} tr[data-nav]", has_text=WHO).first
    row.locator("td.name, td.title").first.click(position={"x": 4, "y": 4})
    if not page.evaluate("() => document.querySelector('#detail').hidden"):
        press(page, "Escape")
    for _ in range(14):
        if page.evaluate("() => document.activeElement.matches('[data-address]')"):
            return
        press(page, "ArrowRight")
    raise AssertionError("→ never reached the address")


@pytest.mark.parametrize("tab", ["people", "email"])
def test_enter_on_an_address_copies_it_and_says_so(opened: Any, tab: str) -> None:
    page = opened(tab).page
    page.wait_for_selector(f"#panel-{tab} tr[data-nav]")
    _on_the_address(page, tab)
    mark = page.evaluate(HERE)
    press(page, "Enter")
    page.wait_for_function("() => document.activeElement.textContent === 'copied'")
    assert page.evaluate(COPIES) == [ADDRESS]
    assert page.evaluate("() => window.opens") == []
    assert ADDRESS in page.inner_text("#td-toast")
    seen = page.evaluate(
        """() => { const b = document.activeElement, r = document.createRange();
          r.selectNodeContents(b); const t = r.getBoundingClientRect();
          const c = b.closest('td').getBoundingClientRect();
          return t.left >= c.left && t.right <= c.right; }"""
    )
    assert seen, "the word is cut by its cell"
    page.wait_for_function("(was) => document.activeElement.textContent === was", arg=mark)


def test_a_click_copies_once_and_opens_nothing(opened: Any) -> None:
    page = opened("people").page
    page.wait_for_selector("#panel-people tr[data-nav]")
    page.locator("#panel-people tr[data-nav]", has_text=WHO).first.locator("[data-address]").click()
    page.wait_for_function("() => window.copies.length")
    assert page.evaluate(COPIES) == [ADDRESS]
    assert page.evaluate("() => window.opens") == []
    assert page.evaluate("() => document.querySelector('#detail').hidden")


def test_cmd_c_copies_the_address_under_the_cursor(opened: Any) -> None:
    """D084, in the row and in the panel."""
    page = opened("people").page
    page.wait_for_selector("#panel-people tr[data-nav]")
    _on_the_address(page, "people")
    press(page, "ControlOrMeta+c")
    assert page.evaluate(COPIES) == [ADDRESS]
    details(page)
    page.wait_for_selector("#detail [data-address]")
    page.focus("#detail [data-address]")
    press(page, "ControlOrMeta+c")
    assert page.evaluate(COPIES) == [ADDRESS, ADDRESS]


def test_the_panel_shows_the_address_and_copies_it(opened: Any) -> None:
    page = opened("people").page
    page.wait_for_selector("#panel-people tr[data-nav]")
    _on_the_address(page, "people")
    details(page)
    line = page.locator("#detail .d-line", has=page.locator("[data-address]"))
    assert line.inner_text().strip() == ADDRESS
    page.focus("#detail [data-address]")
    press(page, "Enter")
    page.wait_for_function("() => window.copies.length")
    assert page.evaluate(COPIES) == [ADDRESS]
    # still readable, with the word beside it
    assert re.sub(r"\s+", " ", line.inner_text()).strip() == ADDRESS + " copied"
    assert page.evaluate("() => window.opens") == []
    page.wait_for_function(
        "(a) => document.querySelector('#detail [data-address]').parentNode.textContent.trim() === a",
        arg=ADDRESS,
    )


def test_a_refused_copy_is_said(opened: Any) -> None:
    page = opened("people").page
    page.wait_for_selector("#panel-people tr[data-nav]")
    page.evaluate(
        """() => { navigator.clipboard.writeText = () => Promise.reject(new Error('no'));
             document.execCommand = () => false; }"""
    )
    _on_the_address(page, "people")
    press(page, "Enter")
    page.wait_for_function("() => document.querySelector('#msg').textContent.includes('not copy')")
    assert page.evaluate(HERE) != "copied"


def test_a_lab_with_several_leaders_has_each_ones_address(
    opened: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    data = F.payload()
    lab = next(x for x in data["labs"] if len(x["leaders"]) > 1)
    ids = lab["leaders"]
    want = {}
    for n, it in enumerate(i for i in data["items"] if i["id"] in ids):
        want[it["title"]] = it["contact_email"] = f"leader{n}@example.edu"
        if it.get("profile"):
            it["profile"]["email"] = None
    assert len(want) > 1
    base = F.write_research(tmp_path_factory.mktemp("two") / "site", data).as_uri()
    page = opened("research", base=base, state=None).page
    page.wait_for_selector("#panel-people tr.labrow")
    page.locator(f'#panel-people tr[data-key="{lab["id"]}"] td.research').first.click()
    lines = page.locator("#detail .d-links .d-line", has=page.locator("[data-address]"))
    got = [re.sub(r"\s+", " ", t).strip() for t in lines.all_inner_texts()]
    assert sorted(got) == sorted(f"{who} {to}" for who, to in want.items())


@pytest.mark.parametrize(
    "tab", ["people", "email", "todo", "starred", "applications", "deadlines", "status"]
)
def test_no_page_has_a_mail_link(opened: Any, tab: str) -> None:
    page = opened(tab).page
    page.wait_for_selector(f"#panel-{tab}:not([hidden])")
    press(page, "ArrowDown", "Enter")
    assert page.locator('a[href^="mailto:" i]').count() == 0


def test_no_file_of_the_site_makes_a_mail_link() -> None:
    """The word stands only where a saved entry's own link is read (app.js, addressIn)."""
    found = {
        f.name: [line.strip() for line in f.read_text("utf-8").splitlines() if "mailto" in line]
        for f in sorted(SITE.glob("*.*"))
        if f.suffix in (".js", ".html")
    }
    found = {k: [x for x in v if not x.startswith("//")] for k, v in found.items()}
    assert {k: v for k, v in found.items() if v} == {
        "app.js": [
            'if (parsed.protocol !== "mailto:") return "";',
            'return err("Links must be web (https) or mailto: links.");',
        ]
    }
