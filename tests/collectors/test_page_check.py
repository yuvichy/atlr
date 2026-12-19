"""The catalogue page check: re-read official pages politely and flag the ones that changed."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from atelier.catalogue import Catalogue, PageCheckConfig, load_catalogue
from atelier.collectors.page_check import (
    PageState,
    changed_pages,
    check_pages,
    load_checks,
    save_checks,
)
from atelier.models import SourceFailure

TODAY = date(2026, 12, 19)


def entry(slug: str, url: str, track: str = "stable") -> str:
    return f"""
[[opportunity]]
id = "{slug}"
ref = "1.1"
name = "Program {slug}"
organisation = "Org"
category = "ai_safety"
kind = "position"
url = "{url}"
description = "d"
eligibility = "e"
first_year = "yes"
status = "open"
track = "{track}"
verified = 2026-12-18
cadence = "yearly"
"""


@pytest.fixture
def catalogue(tmp_path: Path) -> Catalogue:
    text = (
        entry("a", "https://a.example/")
        + entry("b", "https://b.example/", "rss")
        + entry("c", "https://c.example/", "listing")
        + entry("d", "https://a.example/")  # same page as a: read once
    )
    path = tmp_path / "opportunities.toml"
    path.write_text(text, encoding="utf-8")
    return load_catalogue(path)


class Pages:
    def __init__(self, html: dict[str, str]) -> None:
        self.html = html
        self.fetched: list[str] = []

    def __call__(self, url: str) -> str:
        self.fetched.append(url)
        if url not in self.html:
            raise SourceFailure(f"{url}: 404")
        return self.html[url]


def test_first_check_records_a_baseline_without_flagging(catalogue: Catalogue) -> None:
    pages = Pages({"https://a.example/": "<p>Due Jan 10</p>", "https://b.example/": "<p>B</p>"})
    checks = check_pages(pages, catalogue, {}, TODAY)
    assert pages.fetched == ["https://a.example/", "https://b.example/"]  # stable and rss only
    assert set(checks) == {"https://a.example/", "https://b.example/"}
    assert all(s.checked == TODAY and s.changed is None for s in checks.values())
    assert changed_pages(checks) == {}


def test_a_changed_page_is_flagged_and_stays_flagged(catalogue: Catalogue) -> None:
    pages = Pages({"https://a.example/": "<p>Due Jan 10</p>", "https://b.example/": "<p>B</p>"})
    first = check_pages(pages, catalogue, {}, TODAY)
    pages.html["https://a.example/"] = "<p>Due Jan 17</p>"
    later = TODAY + timedelta(days=7)
    second = check_pages(pages, catalogue, first, later)
    assert changed_pages(second) == {"https://a.example/": later}
    third = check_pages(pages, catalogue, second, later + timedelta(days=7))
    assert changed_pages(third) == {"https://a.example/": later}


def test_scripts_and_whitespace_do_not_count_as_changes(catalogue: Catalogue) -> None:
    pages = Pages({"https://a.example/": "<p>Due  Jan 10</p><script>1</script>"})
    first = check_pages(pages, catalogue, {}, TODAY)
    pages.html["https://a.example/"] = "<p>Due Jan 10</p>\n<script>2</script>"
    second = check_pages(pages, catalogue, first, TODAY + timedelta(days=7))
    assert changed_pages(second) == {}


def test_pages_are_read_only_when_due_oldest_first(catalogue: Catalogue) -> None:
    pages = Pages({"https://a.example/": "A", "https://b.example/": "B"})
    old = {
        "https://a.example/": PageState("x", TODAY - timedelta(days=3), None),
        "https://b.example/": PageState("y", TODAY - timedelta(days=9), None),
    }
    config = PageCheckConfig(budget=5, interval_days=7)
    checks = check_pages(pages, catalogue, old, TODAY, config=config)
    assert pages.fetched == ["https://b.example/"]
    assert checks["https://a.example/"] == old["https://a.example/"]


def test_the_budget_limits_pages_per_run(catalogue: Catalogue) -> None:
    pages = Pages({"https://a.example/": "A", "https://b.example/": "B"})
    check_pages(pages, catalogue, {}, TODAY, config=PageCheckConfig(budget=1))
    assert pages.fetched == ["https://a.example/"]


def test_disabled_reads_nothing(catalogue: Catalogue) -> None:
    pages = Pages({})
    old = {"https://a.example/": PageState("x", TODAY, TODAY)}
    assert check_pages(pages, catalogue, old, TODAY, config=PageCheckConfig(False)) == old
    assert pages.fetched == []


def test_an_unreadable_page_keeps_its_old_state(catalogue: Catalogue) -> None:
    pages = Pages({"https://b.example/": "B"})
    old = {"https://a.example/": PageState("x", TODAY - timedelta(days=30), None)}
    checks = check_pages(pages, catalogue, old, TODAY)
    assert checks["https://a.example/"] == old["https://a.example/"]
    assert "https://b.example/" in checks


def test_checks_for_pages_no_longer_listed_are_dropped(catalogue: Catalogue) -> None:
    old = {"https://gone.example/": PageState("x", TODAY, TODAY)}
    pages = Pages({"https://a.example/": "A", "https://b.example/": "B"})
    assert "https://gone.example/" not in check_pages(pages, catalogue, old, TODAY)


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "data" / "page_checks.json"
    checks = {
        "https://a.example/": PageState("abc", TODAY, None),
        "https://b.example/": PageState("def", TODAY, date(2026, 12, 1)),
    }
    save_checks(path, checks)
    assert load_checks(path, warnings=[]) == checks
    assert json.loads(path.read_text())["version"] == 1


def test_a_missing_file_is_no_checks(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert load_checks(tmp_path / "none.json", warnings=warnings) == {}
    assert warnings == []


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        '{"version": 1, "pages": []}',
        '{"version": 1, "pages": {"https://a.example/": {"digest": 1}}}',
        '{"version": 1, "pages": {"https://a.example/": "x"}}',
        '{"version": 2, "pages": {}}',
    ],
)
def test_a_corrupt_file_is_no_checks_with_a_warning(tmp_path: Path, text: str) -> None:
    path = tmp_path / "page_checks.json"
    path.write_text(text, encoding="utf-8")
    warnings: list[str] = []
    assert load_checks(path, warnings=warnings) == {}
    assert warnings and "page checks" in warnings[0]
