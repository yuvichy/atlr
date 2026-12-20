"""Settings can add your own email and to-do statuses (state.statuses): they are saved, show up in
the status control and the Settings list, are refused when bad, and can only be removed when no
item uses them. Headless Chromium, a file:// site."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import Loaded, launch, open_url, press, ready, stored, v6_state, write_v6

pytestmark = pytest.mark.browser

Opener = Callable[..., Loaded]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_v6(tmp_path_factory.mktemp("statuses") / "site").parent


@pytest.fixture
def opener(browser: Any, site: Path) -> Iterator[Opener]:
    opened: list[Loaded] = []

    def go(query: str = "", state: dict[str, Any] | None = None) -> Loaded:
        loaded = open_url(
            browser,
            (site / "index.html").as_uri() + query,
            state=state or v6_state(),
            width=1440,
        )
        ready(loaded.page)
        opened.append(loaded)
        return loaded

    yield go
    for loaded in opened:
        assert loaded.errors == []
        loaded.context.close()


def add(page: Any, row: str, word: str) -> None:
    page.locator(f'#panel-settings tr[data-key="{row}"] td.value').click()
    page.wait_for_selector("#area-dialog:not([hidden])")
    page.fill("#area-name", word)
    page.keyboard.press("Enter")


def test_an_email_and_a_to_do_status_can_be_added_and_are_saved(opener: Opener) -> None:
    page = opener("#settings").page
    add(page, "status-add-out", "Coffee  Chat")
    add(page, "status-add-app", "waitlisted")
    assert stored(page)["statuses"] == {"out": ["coffee chat"], "app": ["waitlisted"]}
    rows = page.locator("#panel-settings tbody tr[data-key]").evaluate_all(
        "rs => rs.map(r => r.dataset.key)"
    )
    assert "status-out:coffee chat" in rows and "status-app:waitlisted" in rows
    assert "1 of 6" in page.inner_text('#panel-settings tr[data-key="status-add-out"]')
    page.reload()
    ready(page)
    assert stored(page)["statuses"]["out"] == ["coffee chat"]


def test_a_new_status_is_in_the_panel_and_an_item_can_use_it(opener: Opener) -> None:
    page = opener("#settings").page
    add(page, "status-add-out", "coffee chat")
    page.evaluate("location.hash = '#starred'")
    ready(page)
    page.locator("#panel-starred tbody tr[data-nav] td.name").first.click()
    press(page, "Enter")
    page.locator('#detail button[data-kind="level"][data-value="coffee chat"]').click()
    used = [r for r in stored(page)["items"].values() if r.get("level") == "coffee chat"]
    assert len(used) == 1 and "coffee chat" in used[0]["dates"]


@pytest.mark.parametrize(
    "word", ["", "emailed", "Bad;Word", "x" * 25, "constructor", "coffee chat"]
)
def test_bad_or_repeated_statuses_are_refused(opener: Opener, word: str) -> None:
    page = opener("#settings").page
    add(page, "status-add-out", "coffee chat")
    add(page, "status-add-app", word)
    assert page.locator("#area-dialog").is_visible()
    assert page.inner_text("#area-error") != ""
    page.keyboard.press("Escape")
    assert stored(page)["statuses"].get("app", []) == []


def test_at_most_six_of_a_kind(opener: Opener) -> None:
    page = opener("#settings").page
    for n in range(6):
        add(page, "status-add-out", f"step {n}")
    add(page, "status-add-out", "one more")
    assert "At most 6" in page.inner_text("#area-error")
    page.keyboard.press("Escape")
    assert len(stored(page)["statuses"]["out"]) == 6


def test_d_removes_an_unused_status_and_refuses_a_used_one(opener: Opener) -> None:
    state = v6_state()
    first = next(iter(state["items"]))
    state["statuses"] = {"out": ["coffee chat", "intro call"]}
    state["items"][first]["level"] = "coffee chat"
    state["items"][first]["dates"] = {"coffee chat": "2026-12-01"}
    page = opener("#settings", state).page
    page.locator('#panel-settings tr[data-key="status-out:intro call"] td.value').click()
    press(page, "d")
    assert stored(page)["statuses"]["out"] == ["coffee chat"]
    page.locator('#panel-settings tr[data-key="status-out:coffee chat"] td.value').click()
    press(page, "d")
    assert "is on 1 item" in page.inner_text("#msg")
    assert stored(page)["statuses"]["out"] == ["coffee chat"]
