"""The public demo page as it is built (``scripts/demo_site.py``): what is in the folder, that all of it
is invented, and that the build stops when the page it is made from has changed under it."""

import json
import re
import runpy
import sys
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import demo_site
from strip_comments import strip_css, strip_js, tokens

from atelier.research_contract import problems
from atelier.search_index import match
from atelier.site import DATA_JS_PREFIX, STATIC_DIR, STATIC_FILES

DAY = date(2026, 12, 23)


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder: Path = tmp_path_factory.mktemp("demo") / "site"
    assert demo_site.build(folder, DAY) == folder / "index.html"
    return folder


@pytest.fixture(scope="module")
def data(out: Path) -> dict[str, Any]:
    text = (out / "data.js").read_text(encoding="utf-8")
    found: dict[str, Any] = json.loads(text.removeprefix(DATA_JS_PREFIX).removesuffix(";\n"))
    return found


def test_the_folder_is_the_real_page_and_three_files(out: Path) -> None:
    assert {p.name for p in out.iterdir()} == demo_site.FILES
    for name in set(STATIC_FILES) - {"index.html", "app.js", "research.js"}:
        real = (STATIC_DIR / name).read_text(encoding="utf-8")
        bare = strip_css(real) if name.endswith(".css") else strip_js(real)
        assert (out / name).read_text(encoding="utf-8") == bare


def test_no_comment_is_published(out: Path) -> None:
    """Comments are notes for whoever works on the page: none is left in a script, a style or the page."""
    kinds = {path.suffix for path in out.iterdir()}
    assert kinds == {".html", ".css", ".js"}
    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".js":
            assert not [t for kind, t in tokens(text) if kind == "comment"], path.name
        else:
            assert "/*" not in text and "<!--" not in text, path.name


def list_in(js: str, start: str, end: str) -> str:
    """What stands in ``js`` between the ``start`` of a list (its bracket too) and its ``end``."""
    (_, rest) = js.split(start)
    return rest[: rest.index(end)]


def test_the_lists_in_the_code_are_only_this_pages_own(out: Path) -> None:
    """The page's code names the filters and the departments of its reader's own university; the demo's
    names the invented ones and none beside them."""
    js = (out / "app.js").read_text(encoding="utf-8")
    world = demo_site.load_world()
    (filters, _), (departments, _) = demo_site.FILTERS, demo_site.DEPARTMENTS
    own = json.loads("[" + list_in(js, filters, "];") + "]")
    assert [(f["name"], f["topics"]) for f in own] == [
        (f["name"], f["topics"]) for f in world.filters
    ]
    assert json.loads("{" + list_in(js, departments, "};") + "}") == world.departments

    # and no name of the replaced lists stands anywhere else in the folder
    real = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    replaced = {
        *re.findall(r'name: "([^"]+)"', list_in(real, *demo_site.FILTERS)),
        *re.findall(r'"([^"]+)": "', list_in(real, *demo_site.DEPARTMENTS)),
    } - set(world.departments)
    assert len(replaced) > 20
    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        assert not [name for name in replaced if f'"{name}"' in text], path.name
        assert "UChicago" not in text and "TTIC" not in text, path.name

    with pytest.raises(ValueError, match="holds 0 times"):
        demo_site.code("app.js", "let a;", world)


def test_the_data_keep_the_contract(data: dict[str, Any]) -> None:
    assert problems(data) == []
    assert data["failed"] == data["warnings"] == []


def test_every_name_comes_from_the_invented_files(data: dict[str, Any]) -> None:
    source = "".join(p.read_text(encoding="utf-8") for p in demo_site.SOURCE.glob("*.toml"))
    names = {i["title"] for i in data["items"]} | {lab["name"] for lab in data["labs"]}
    assert len(names) > 5
    assert all(f'"{name}"' in source for name in names)


def test_there_is_enough_to_look_alive(data: dict[str, Any]) -> None:
    programs = [i for i in data["items"] if i["type"] != "lab"]
    assert len(data["labs"]) >= 55 and len({lab["field_main"] for lab in data["labs"]}) == 18
    assert len(programs) >= 40
    assert data["worth"]["shown"] >= 24 and data["worth"]["hidden"] >= 12
    assert all(i["evidence"] and i["evidence"]["why"] for i in data["items"] if i["type"] == "lab")
    assert all(lab["line"] and lab["works_on"] for lab in data["labs"])
    assert min(i["deadline"] for i in programs if i["deadline"]) > DAY.isoformat()


@pytest.mark.parametrize("name", [f["name"] for f in demo_site.load_world().filters])
def test_every_filter_finds_people_and_labs(data: dict[str, Any], name: str) -> None:
    """A filter is a list of words, looked for in each person's text; a lab is found by its people."""
    (topics,) = [f["topics"] for f in demo_site.load_world().filters if f["name"] == name]
    people = {
        i["id"] for i in data["items"] if i["type"] == "lab" and match(topics, i["search_blob"])
    }
    labs = [
        lab["name"]
        for lab in data["labs"]
        if people & {*lab["leaders"], *(m["id"] for m in lab["members"])}
    ]
    assert len(people) >= 3 and len(labs) >= 3
    assert len(people) < len([i for i in data["items"] if i["type"] == "lab"]) / 2  # it chooses


def test_every_address_is_kept_free_for_examples(data: dict[str, Any]) -> None:
    text = json.dumps(data)
    hosts = set(re.findall(r"https?://([^/\"]+)", text))
    assert hosts and all(re.fullmatch(r"[a-z0-9-]+\.example\.(edu|org)", h) for h in hosts)
    mail = set(re.findall(r"[\w.+-]+@([\w.-]+)", text))
    assert mail == {"example.edu"}


def test_a_labs_address_is_its_own_and_short_enough_for_one_line(data: dict[str, Any]) -> None:
    urls = [lab["url"] for lab in data["labs"]]
    assert len(set(urls)) == len(urls)
    staff = {
        re.sub(r"(?<=edu/).*", "", i["contact_url"]) for i in data["items"] if i["type"] == "lab"
    }
    assert staff.isdisjoint(urls)
    # "Lab site ↗ (copper.example.edu)": a line of the details holds 40 characters at 1440
    long = [url for url in urls if len(f"Lab site ↗ ({url[8:-1]})") > 40]
    assert {url[8:].split(".")[0] for url in long} == {"interdisciplinary", "second-heartbeat"}


def test_the_page_says_that_it_is_invented_and_names_no_author(out: Path) -> None:
    html = (out / "index.html").read_text(encoding="utf-8")
    assert demo_site.NOTE in html and demo_site.ABOUT in html
    assert "Claude" not in html


def test_a_changed_page_stops_the_build() -> None:
    with pytest.raises(ValueError, match="holds 0 times"):
        demo_site.index_html("<html></html>")


def test_it_is_not_written_over_anything_else(tmp_path: Path) -> None:
    (tmp_path / "diary.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(ValueError, match="diary.txt"):
        demo_site.build(tmp_path, DAY)
    with pytest.raises(ValueError, match="holds files|never written"):
        demo_site.build(STATIC_DIR, DAY)


def test_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "x"
    out.mkdir()
    (out / ".git").write_text("gitdir: elsewhere", encoding="utf-8")  # a checkout to publish from
    monkeypatch.setattr(sys, "argv", ["demo_site.py", str(out), "--day", "2026-12-23"])
    with pytest.raises(SystemExit, match="0"):
        runpy.run_path(str(ROOT / "scripts" / "demo_site.py"), run_name="__main__")
    assert f"index.html: {len(demo_site.FILES)} files" in capsys.readouterr().out


def test_the_public_folder_holds_only_what_can_be_read() -> None:
    for path in demo_site.SOURCE.glob("*.toml"):
        assert tomllib.loads(path.read_text(encoding="utf-8"))
