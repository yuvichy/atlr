"""People's = key across refreshes (DESIGN 50, re-QA 4): a join made on either row survives any
run of full and light refreshes with the page opened between them, undo takes back exactly the
join it names, and the message says what happens in the space it has.

The real ``run_full`` and ``run_light`` over two or three invented directories that list the
same name again on every full run, and the real page opened (headless) on what they wrote."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import SOURCES_TOML, Web, make_env, make_web, setup_root, site_data
from v6_helpers import detail, launch, msg, open_url, press, stored, stored_items

from atelier.pipeline import Paths, run_full, run_light

pytestmark = pytest.mark.browser

NAME = "Jun Park"
LONG = "Fake Interdisciplinary Committee on the Comparative and Historical Surveys of Placeholders"
DIRECTORIES = {"CS": "cs", "Physics": "phys", "Law": "law"}
MSG_FITS = (
    "() => { const m = document.getElementById('msg'); return m.scrollWidth <= m.clientWidth; }"
)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


class World:
    """The pipeline and the page, sharing one tracking file as ``atelier serve`` does."""

    def __init__(self, browser: Any, root: Path) -> None:
        self.browser = browser
        self.root = root
        self.paths: Paths = setup_root(root)
        self.web: Web = make_web()

    def list_in(self, *names: str) -> None:
        """The directories that list the name from now on."""
        toml = SOURCES_TOML
        for name in names:
            host = DIRECTORIES.get(name) or name.split()[0].lower()
            url = f"https://{host}.example.edu/people/"
            if f'name = "{name}"' not in toml:
                toml += (
                    f'\n[[source]]\nname = "{name}"\nurl = "{url}"\nkind = "lab"\n'
                    f'fields = ["{host}"]\nselector_hint = "div.card :: .name :: a"\n'
                )
            card = f'<a href="/people/jun-park"><span class="name">{NAME}</span></a>'
            self.web.pages[url] = (200, f'<div class="card">{card}</div>')
        (self.root / "sources.toml").write_text(toml, encoding="utf-8")

    def refresh(self, kind: str) -> list[dict[str, Any]]:
        (run_full if kind == "full" else run_light)(self.paths, make_env(self.web))
        return self.rows()

    def rows(self) -> list[dict[str, Any]]:
        return [i for i in site_data(self.paths)["items"] if i["title"] == NAME]

    def row_in(self, name: str) -> str:
        found = [str(i["id"]) for i in self.rows() if name in i["sources"]]
        assert len(found) == 1, (name, found)
        return found[0]

    def page(self, *keys: str, on: str = "", width: int = 1440) -> tuple[str, str]:
        """Open the page, press ``keys`` on the row ``on``, save. The panel and the message."""
        path = self.paths.tracking
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        url = (self.paths.site / "index.html").as_uri() + "#people"
        run = open_url(self.browser, url, width=width, height=900, state=state)
        page = run.page
        page.wait_for_selector("#panel-people .grid tbody tr[data-nav]")
        said = ("", "")
        if on:
            page.locator("#search").fill(NAME)
            page.wait_for_timeout(300)
            page.locator(f'#panel-people tbody tr[data-key*="{on}"] td.name').first.click()
            if page.evaluate("() => document.getElementById('detail').hidden"):
                press(page, "Enter")
                page.wait_for_function("() => !document.getElementById('detail').hidden")
            press(page, *keys)
            assert page.evaluate(MSG_FITS), msg(page)
            said = (detail(page), msg(page))
        if (saved := stored(page)) is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(saved), encoding="utf-8")
        self.same = {k: v["same"] for k, v in stored_items(page).items() if v.get("same")}
        assert run.errors == []
        run.context.close()
        return said


@pytest.fixture
def world(browser: Any, tmp_path: Path) -> World:
    return World(browser, tmp_path / "root")


def _survivor(world: World) -> tuple[str, str]:
    """Two rows: the id that survives their fold, and the other one."""
    world.list_in("CS", "Physics")
    assert len(world.refresh("full")) == 2
    a, b = world.row_in("CS"), world.row_in("Physics")
    saved = world.paths.state.read_text(encoding="utf-8")
    world.paths.tracking.parent.mkdir(parents=True, exist_ok=True)
    world.paths.tracking.write_text(
        json.dumps({"version": 2, "items": {a: {"same": [b]}}}), encoding="utf-8"
    )
    [row] = world.refresh("light")
    world.paths.tracking.unlink()
    world.paths.state.write_text(saved, encoding="utf-8")
    assert len(world.refresh("full")) == 2
    return (a, b) if row["id"] == a else (b, a)


@pytest.mark.parametrize("pressed", ["survivor", "other"])
@pytest.mark.parametrize(
    "steps",
    [
        "full page full page full page full",
        "light page full full page light page full",
        "full full page page full light page full",
    ],
)
def test_a_join_survives_every_refresh_and_page_load(
    world: World, pressed: str, steps: str
) -> None:
    """Re-QA 4: = on the row whose id the fold drops saved ``same: [A]`` on B; the page moved
    B's record to A, where it named only A itself, and the next full refresh showed two."""
    survivor, other = _survivor(world)
    on = survivor if pressed == "survivor" else other
    _, said = world.page("=", on=on)
    assert [k for k, ids in world.same.items() if ids] == [on]
    assert "The next refresh folds the two rows" in said, said
    for n, step in enumerate(steps.split()):
        if step == "page":
            world.page()
            assert list(world.same) == [survivor], (n, world.same)
            continue
        rows = world.refresh(step)
        assert len(rows) == 1, (steps, n, world.same)
        assert rows[0]["id"] == survivor and other in rows[0]["merged_ids"]


@pytest.mark.parametrize("first", ["CS", "Physics"])
@pytest.mark.parametrize("on_new", [True, False])
def test_undo_leaves_an_earlier_join_alone(world: World, first: str, on_new: bool) -> None:
    """Re-QA 4: once A and B were one row, = and = again on a third row's join dropped the
    saved join of A and B too, and the next full refresh split them."""
    world.list_in("CS", "Physics")
    world.refresh("full")
    world.page("=", on=world.row_in(first))
    assert len(world.refresh("full")) == 1
    world.page()
    world.list_in("CS", "Physics", "Law")
    assert len(world.refresh("full")) == 2
    before = world.same
    on = world.row_in("Law" if on_new else "CS")
    world.page("=", on=on)
    assert world.same != before
    # undone from either row
    _, said = world.page("=", on=world.row_in("Law"))
    assert "two people again" in said, said
    assert world.same == before
    rows = world.refresh("full")
    assert sorted(len(r["sources"]) for r in rows) == [1, 2], rows
    # and all three fold, and stay folded, when it is said again
    world.page("=", on=on)
    for step in ("full", "page", "full", "light", "page", "full"):
        if step == "page":
            world.page()
        else:
            assert len(world.refresh(step)) == 1, step


def test_undo_on_a_third_row_takes_out_that_row_only(world: World) -> None:
    """Three rows apart: a join of two, then the third joined to them. = on the third takes it
    out again; the two you had joined before stay joined, and the panel says so first."""
    world.list_in("CS", "Physics", "Law")
    assert len(world.refresh("full")) == 3
    cs, phys, law = (world.row_in(n) for n in ("CS", "Physics", "Law"))
    world.paths.tracking.parent.mkdir(parents=True, exist_ok=True)
    world.paths.tracking.write_text(
        json.dumps({"version": 2, "items": {cs: {"same": [cs, phys]}}}), encoding="utf-8"
    )
    panel, said = world.page("=", on=law)
    assert "folds the 3 rows" in said, said
    assert "= takes this row out; 2 other rows stay joined" in panel, panel
    _, said = world.page("=", on=law)
    assert "its own row again; 2 other rows stay joined" in said, said
    assert world.same == {cs: [cs, phys]}
    rows = world.refresh("full")
    assert sorted(len(r["sources"]) for r in rows) == [1, 2], rows


def test_an_undone_join_does_not_return_with_a_row_that_was_away(world: World) -> None:
    """A row both sides were joined to is off the list while you undo: it stays with the row
    that keeps the join, so its return never joins the two again."""
    world.list_in("CS", "Physics")
    world.refresh("full")
    cs, phys = world.row_in("CS"), world.row_in("Physics")
    away = "feedfeedfeedfeed"
    world.paths.tracking.parent.mkdir(parents=True, exist_ok=True)
    items = {cs: {"same": [cs, away]}, phys: {"same": [phys, cs, away]}}
    world.paths.tracking.write_text(json.dumps({"version": 2, "items": items}), encoding="utf-8")
    _, said = world.page("=", on=phys)
    assert "two people again" in said, said
    assert world.same == {cs: [cs, away]}


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_message_says_what_happens_in_the_space_it_has(world: World, width: int) -> None:
    """Re-QA 4: long department names pushed "The next refresh folds …" and "= undoes" past
    the ellipsis on 54 of 196 rows at 1280."""
    world.list_in("CS", LONG, "Placeholder Institute for the Mapping of Invented Winds and Tides")
    world.refresh("full")
    panel, said = world.page("=", on=world.row_in("CS"), width=width)  # page() asserts it fits
    assert said.startswith(f"{NAME} and "), said
    assert "The next refresh folds the " in said and said.endswith("until then = undoes."), said
    assert LONG in panel, panel
