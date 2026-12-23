"""The export says about undergraduates what the page says (``atelier.views.undergrads_of`` against
``ugShown`` in ``site/app.js``): two readers of one record, checked on every way it can be built.
Headless; every name is made up."""

import json
from collections.abc import Iterator
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from research_fixture import payload, write_research
from v6_helpers import launch

from atelier.views import undergrads_of

pytestmark = pytest.mark.browser

SITE, PAGE, ASKED = (f"https://{n}.example.edu/" for n in ("lab", "profile", "asked"))
SIGNALS = (
    "welcomes",
    "has undergrads",
    "past undergrads",
    "not taking",
    "none found",
    "unread",
    None,
)
POLICIES = ("welcomes", "has", "past", "no", "not_mentioned", None)
RESEARCH = ("welcomes", "has undergrads", "not taking", None)


def person(signal: str | None, policy: str | None, told: str | None, same: bool) -> dict[str, Any]:
    """One record; ``same``: the crawler has read the very link the AI search reported."""
    link = SITE if same else ASKED
    return {
        "id": "x",
        "type": "lab",
        "title": "Wren Halloway",
        "lab_url": link,
        "lab_crawl": signal
        and {
            "signal": signal,
            "lab_url": SITE + ("" if same else "home"),
            "evidence": "The lab's words.",
            "evidence_kind": "quote",
            "source_url": SITE + "join",
        },
        "profile": policy
        and {
            "undergrad_policy": policy,
            "undergrad_quote": "Their page's words.",
            "undergrad_quote_url": PAGE,
        },
        "contacts": told
        and {
            "undergrads": told,
            "undergrad_quote": "Reported words.",
            "research_lab_url": link.rstrip("/"),
        },
    }


CASES = [person(*case) for case in product(SIGNALS, POLICIES, RESEARCH, (True, False))]


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    yield from launch()


def test_the_export_and_the_page_read_undergraduates_alike(browser: Any, tmp_path: Path) -> None:
    index = write_research(tmp_path / "site", payload())
    page = browser.new_page()
    page.goto(index.as_uri())
    page.wait_for_function("window.AtlrResearch && window.AtlrResearch.kit()")
    shown = page.evaluate(
        """(items) => items.map((i) => {
            const u = window.AtlrResearch.kit().ugShown(i);
            return u && [u.code, u.quote || null, u.url || null];
        })""",
        CASES,
    )
    page.close()
    ours = [
        None if (u := undergrads_of(case)) is None else [u.code, u.quote, u.url] for case in CASES
    ]
    wrong = [
        (json.dumps(case), a, b) for case, a, b in zip(CASES, shown, ours, strict=True) if a != b
    ]
    assert wrong == []
    assert {u[0] for u in shown if u} == {"open", "has", "had", "no", "–"}


def test_words_the_crawler_put_together_are_no_quote() -> None:
    listed = person("has undergrads", None, None, same=True)
    listed["lab_crawl"] |= {"evidence_kind": "summary", "evidence": "Listed under Students: Nils"}
    got = undergrads_of(listed)
    assert got is not None and (got.code, got.quote, got.url) == ("has", None, SITE + "join")
