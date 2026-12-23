"""site/when.js (DESIGN.md 53): one function says how long is left, on every page.

The rules of 2026-12-22 (ledger D174, which replaces D171's set-aside 14 days, and D131):
red means 3 days or less, a stated time inside 24 hours counts in hours and then minutes, a date
with no stated time never shows hours, and an "anywhere on Earth" time is shown in both clocks.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from v6_helpers import launch

pytestmark = pytest.mark.browser

WHEN_JS = Path(__file__).resolve().parents[1] / "site" / "when.js"
NOW = "2026-12-22T16:00:00-06:00"  # Tuesday, 4 PM in Chicago


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


@pytest.fixture(scope="module")
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context(timezone_id="America/Chicago")
    page = context.new_page()
    page.set_content("<p id=a></p><p id=b></p>")
    page.evaluate(WHEN_JS.read_text(encoding="utf-8"))
    yield page
    context.close()


def when(page: Any, at: str | None, *, now: str = NOW, **due: bool) -> dict[str, Any]:
    out: dict[str, Any] = page.evaluate(
        """([at, due, now]) => AtlrWhen.when(
             Object.assign({at: at && new Date(at)}, due), new Date(now))""",
        [at, due, now],
    )
    return out


@pytest.mark.parametrize(
    ("at", "left", "phrase"),
    [
        ("2026-12-22T22:30:00-06:00", "6 hours left", "in 6 hours"),  # rounded down
        ("2026-12-22T17:00:00-06:00", "1 hour left", "in 1 hour"),
        ("2026-12-22T16:40:00-06:00", "40 minutes left", "in 40 minutes"),
        ("2026-12-22T16:01:00-06:00", "1 minute left", "in 1 minute"),
        ("2026-12-22T16:00:20-06:00", "<1 minute left", "in under a minute"),
        ("2026-12-23T15:59:00-06:00", "23 hours left", "in 23 hours"),
        ("2026-12-23T16:00:00-06:00", "1d", "in 1 day"),  # a full day is no longer hours
        ("2026-12-26T22:00:00-06:00", "4d", "in 4 days"),
    ],
)
def test_a_stated_time_counts_hours_under_a_day(page: Any, at: str, left: str, phrase: str) -> None:
    w = when(page, at, exact=True)
    assert (w["left"], w["phrase"]) == (left, phrase)
    assert w["hours"] is (not left.endswith("d"))


def test_a_date_with_no_stated_time_never_shows_hours(page: Any) -> None:
    # the end of the day and its midnight both mean the day, never a time
    for at in ("2026-12-22T23:59:00-06:00", "2026-12-22T00:00:00-06:00"):
        w = when(page, at)
        assert (w["left"], w["hours"], w["red"], w["date"]) == ("today", False, True, "Dec 22")
    assert when(page, "2026-12-23T23:59:00-06:00")["left"] == "1d"
    assert when(page, "2026-12-23T00:00:00-06:00")["left"] == "1d"


def test_anywhere_on_earth_counts_to_the_exact_instant(page: Any) -> None:
    """11:59 PM AoE on Dec 22 is 5:59 AM on Dec 23 in Chicago: 13 hours after 4 PM, not 7."""
    aoe = "2026-12-22T23:59:00-12:00"
    w = when(page, aoe, exact=True)
    assert (w["left"], w["date"]) == ("13 hours left", "Dec 23, 5:59 AM")
    words = "([iso, now]) => AtlrWhen.aoeWords(iso, new Date(now))"
    assert page.evaluate(words, [aoe, NOW]) == "Dec 22, 11:59 PM anywhere on Earth"
    assert (
        page.evaluate(words, ["2028-01-10T23:59:00-12:00", NOW])
        == "Jan 10, 2028, 11:59 PM anywhere on Earth"
    )
    # another zone is not said twice: the page's own sentence stands in the panel
    for iso in ("2027-01-10T17:00:00-05:00", "2027-01-10T17:00:00Z", "2027-01-10", ""):
        assert page.evaluate(words, [iso, NOW]) == ""


def test_red_is_three_days_or_less(page: Any) -> None:
    """The number shown and the red agree: 3d is red, 4d is not."""
    for day, left, red in (("24", "2d", True), ("25", "3d", True), ("26", "4d", False)):
        for exact in (True, False):
            w = when(page, f"2026-12-{day}T23:00:00-06:00", exact=exact)
            assert (w["left"], w["red"]) == (left, red)
    # what is over, is not a deadline, or needs nothing more from you is never red
    assert not when(page, "2026-12-21T23:59:00-06:00")["red"]
    assert not when(page, "2026-12-23T12:00:00-06:00", exact=True, settled=True)["red"]
    event = when(page, "2026-12-22T18:00:00-06:00", exact=True, happens=True)
    assert (event["left"], event["red"]) == ("in 2 hours", False)


def test_a_deadline_before_six_is_the_evening_befores(page: Any) -> None:
    """The groups count by `days`; a night deadline more than a day off never reads "today"."""
    w = when(page, "2026-12-27T05:59:00-06:00", exact=True)
    assert (w["left"], w["days"]) == ("4d", 4)
    w = when(page, "2026-12-23T05:00:00-06:00", exact=True, now="2026-12-22T04:00:00-06:00")
    assert (w["left"], w["days"]) == ("1d", 0)


def test_passed_and_missing_dates(page: Any) -> None:
    assert when(page, "2026-12-22T15:00:00-06:00", exact=True)["phrase"] == "earlier today"
    assert when(page, "2026-12-20T15:00:00-06:00", exact=True)["left"] == "2d ago"
    assert when(page, "2026-12-21T00:00:00-06:00")["phrase"] == "1 day ago"
    none = when(page, None)
    assert (none["state"], none["date"], none["left"], none["red"]) == (
        "none",
        "not announced",
        "",
        False,
    )
    assert when(page, "2028-01-10T17:00:00-06:00", exact=True)["date"] == "Jan 10, 2028"


def test_the_words_stay_right_while_the_page_is_open(page: Any) -> None:
    got = page.evaluate(
        """() => {
          const a = document.getElementById('a'), b = document.getElementById('b');
          const t = (s) => new Date('2026-12-22T' + s + ':00-06:00');
          const seen = [];
          AtlrWhen.paint(a, {at: t('18:30'), exact: true}, t('16:00'));
          AtlrWhen.paint(b, {at: new Date('2026-12-26T00:00:00-06:00')}, t('16:00'),
                         {passed: 'closed', panel: true});
          const look = (turned) => seen.push([a.textContent, a.className, a.dataset.hours || '',
                                              b.textContent, b.className, turned]);
          look(null);
          AtlrWhen.paint(b, {at: new Date('2026-12-23T17:30:00-06:00'), exact: true}, t('16:00'));
          seen.push(b.textContent, AtlrWhen.tick(t('17:31')), b.textContent);  // hours begin
          AtlrWhen.paint(b, {at: new Date('2026-12-26T00:00:00-06:00')}, t('16:00'),
                         {passed: 'closed', panel: true});
          look(AtlrWhen.tick(t('17:45')));
          look(AtlrWhen.tick(t('18:31')));
          look(AtlrWhen.tick(new Date('2026-12-23T09:00:00-06:00')));
          look(AtlrWhen.tick(new Date('2026-12-27T09:00:00-06:00')));
          AtlrWhen.paint(b, {at: null});
          seen.push(b.textContent + '|' + (b.dataset.when || ''));
          return seen;
        }"""
    )
    assert got == [
        ["2 hours left", "urgent", "1", "4d left", "", None],
        "1d",
        True,
        "23 hours left",
        ["45 minutes left", "urgent", "1", "4d left", "", False],
        ["passed", "", "", "4d left", "", True],  # its group is another one now
        ["passed", "", "", "3d left", "urgent", False],  # what is over is left to the redraw
        ["passed", "", "", "closed", "", True],
        "|",
    ]


def test_the_page_repaints_by_itself(browser: Any) -> None:
    context = browser.new_context(timezone_id="America/Chicago")
    page = context.new_page()
    page.clock.install(time=NOW)
    page.set_content("<p id=a></p>")
    page.evaluate(WHEN_JS.read_text(encoding="utf-8"))
    page.evaluate(
        """() => { window.turns = 0;
          AtlrWhen.paint(document.getElementById('a'),
            {at: new Date('2026-12-22T17:01:30-06:00'), exact: true});
          AtlrWhen.start(() => { window.turns++; }); }"""
    )
    assert page.text_content("#a") == "1 hour left"
    page.clock.run_for(3 * 60_000)
    assert page.text_content("#a") == "58 minutes left"
    assert page.evaluate("turns") == 0
    page.clock.run_for(60 * 60_000)
    assert page.text_content("#a") == "passed"
    assert page.evaluate("turns") == 1
    page.clock.run_for(8 * 60 * 60_000)  # past midnight, with nothing live left on the page
    assert page.evaluate("turns") == 2
    context.close()


# ---- a program with several rounds (DESIGN 67) ------------------------------------------------

ROUNDS = [
    {"day": "2026-12-22", "word": "first", "at": None},
    {"day": "2027-01-10", "word": "second", "at": "2027-01-10T23:59:00-12:00"},
    {"day": "2027-02-09", "word": "third", "at": None},
]


@pytest.mark.parametrize(
    ("now", "day", "shown"),
    [
        (NOW, "2026-12-22", None),  # open through its day
        ("2026-12-23T00:01:00-06:00", "2026-12-22", "second"),
        ("2027-01-11T05:58:00-06:00", "2027-01-10", None),  # one minute left on Earth
        ("2027-01-11T06:00:00-06:00", "2027-01-10", "third"),
        ("2027-01-11T06:00:00-06:00", "2026-12-22", "third"),  # two rounds went by
        ("2027-02-10T00:00:00-06:00", "2027-02-09", None),  # it was the last one
        ("2027-02-10T00:00:00-06:00", "2026-12-30", None),  # a date that is no round
    ],
)
def test_the_next_round_takes_over(page: Any, now: str, day: str, shown: str | None) -> None:
    word = page.evaluate(
        """([rounds, day, now]) => {
             const r = AtlrWhen.nextRound(rounds, day, new Date(now)); return r && r.word; }""",
        [ROUNDS, day, now],
    )
    assert word == shown


def test_a_program_with_no_rounds_has_no_next(page: Any) -> None:
    assert page.evaluate("AtlrWhen.nextRound(undefined, '2026-12-22', new Date())") is None
