"""Enriched demo data for the Task 10e UI: the ``site_demo`` dataset (25 synthetic professors on
example.edu, programs, coverage) plus a few more programs, with the Task 10d ``extras`` object
written straight into the payload, shaped like the Task 10d interface. Most professors have
extras, some have none (key absent) and one has ``extras: null``.

``uv run python tests/site_fixtures.py OUT_DIR [SCREENSHOT_DIR]`` writes a double-clickable demo
site into OUT_DIR (the v3 demo) and, when SCREENSHOT_DIR is given, the ui3-*.png screenshots.
"""

import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from site_demo import NOW, demo_coverage, demo_faculty, demo_programs, program

from atelier.models import DeadlineKind, Opportunity, OppType
from atelier.site import data_js, write_site

# The browser tests pin the page clock here: noon in Chicago on the generation day.
CLOCK = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)

TALK = "Seminar with Madoc Okafor on certified robustness"
NEURO_FELLOWSHIP = "Neuroscience summer fellowship"
CS_AWARD = "CS undergraduate research award"
COMMONS = "Commons Undergraduate Research Scholars"
SUMMER = "Summer Undergraduate Research in Quantum"

NO_EXTRAS = ("Halvard Tanabe", "Gerlinde Nair", "Theo Navarette", "Olumide Bankhurst")
NULL_EXTRAS = ("Kwame Asante",)


def extra_programs() -> list[Opportunity]:
    return [
        program(
            TALK,
            OppType.EVENT,
            deadline=date(2027, 1, 14),
            deadline_kind=DeadlineKind.REAL,
            score=0.7,
            new=True,
        ),
        program(
            NEURO_FELLOWSHIP,
            OppType.FUNDING,
            deadline=date(2027, 3, 15),
            deadline_kind=DeadlineKind.REAL,
            paid=True,
            score=0.6,
        ),
        program(
            CS_AWARD,
            OppType.FUNDING,
            deadline=date(2027, 4, 1),
            deadline_kind=DeadlineKind.REAL,
            score=0.5,
            # its field matches Madoc Okafor's, so it is one of her ways to fund a summer
            fields=("machine learning",),
        ),
    ]


def all_items() -> list[Opportunity]:
    return demo_faculty() + demo_programs() + extra_programs()


def ids() -> dict[str, str]:
    return {i.title: i.id for i in all_items()}


def _parts(cit: float, h: float, grants: float, awards: float, title: float) -> list[Any]:
    return [
        ["citations", round(cit, 2), "no data" if cit == 0 else f"top {100 - int(cit * 250)}%"],
        ["h-index", round(h, 2), "no data" if h == 0 else f"top {100 - int(h * 250)}%"],
        ["grants", round(grants, 2), "no data" if grants == 0 else "1 active NSF award"],
        ["awards", round(awards, 2), "no data" if awards == 0 else "1 major award"],
        ["title", round(title, 2), "Professor" if title >= 0.1 else "Assistant Professor"],
    ]


def _generic(name: str, n: int) -> dict[str, Any]:
    """Plausible extras for anyone not hand-written below (deterministic in n)."""
    cit = 0.05 + (n * 7 % 20) / 100
    h = 0.04 + (n * 5 % 20) / 100
    title = 0.15 if n % 3 == 0 else 0.05
    parts = _parts(cit, h, 0.0, 0.0, title)
    return {
        "title": "Professor" if title >= 0.1 else "Assistant Professor",
        "h_index": 10 + n * 3 % 40,
        "citations": 800 + n * 977 % 12000,
        "grants": [],
        "awards": [],
        "similar": [],
        "collaborators": [],
        "talks": [],
        "funding_routes": [],
        "digest": [],
        "prestige": round(sum(p[1] for p in parts), 2),
        "prestige_parts": parts,
    }


def extras_for() -> dict[str, dict[str, Any] | None]:
    """title -> extras (or None for an explicit null). Titles missing here get no key."""
    i = ids()
    out: dict[str, dict[str, Any] | None] = {}
    for n, p in enumerate(demo_faculty()):
        if p.title in NO_EXTRAS:
            continue
        out[p.title] = None if p.title in NULL_EXTRAS else _generic(p.title, n)
    okafor_parts = _parts(0.24, 0.2, 0.15, 0.12, 0.1)
    out["Madoc Okafor"] = {
        "title": "Associate Professor of Computer Science",
        "h_index": 38,
        "citations": 9120,
        "grants": [
            {
                "source": "NSF",
                "title": "CAREER: Provable robustness for sequence models",
                "amount": 550000,
                "end": "2029-06-30",
                "url": "https://nsf.example.edu/award/9000008",
            }
        ],
        "awards": [
            {
                "text": "Okafor received a Sloan Research Fellowship in 2025.",
                "url": "https://news.example.edu/okafor-sloan",
            }
        ],
        "similar": [i["Dyfan Reyes-Hart"], i["Gerlinde Nair"], "unknown-id", "__proto__"],
        "collaborators": [i["Saffi Marchetti"]],
        "talks": [i[TALK]],
        "funding_routes": [i[COMMONS], i[CS_AWARD]],
        "digest": [
            {
                "text": "Talking on certified robustness on Jan 14: a good moment to say hello.",
                "url": "https://college.example.edu/seminar-with-madoc-okafor-on-certified-robustness",
            },
            {
                "text": "Her NSF CAREER grant runs to 2029 and funds undergraduate summer work.",
                "url": "https://nsf.example.edu/award/9000008",
            },
            {
                "text": "Co-authors with Saffi Marchetti on causal robustness.",
                "url": "https://okaforlab.example.edu/papers",
            },
        ],
        "prestige": round(sum(p[1] for p in okafor_parts), 2),
        "prestige_parts": okafor_parts,
    }
    lind = _generic("Azra Lindqvist", 40)
    lind.update(
        prestige=0.93,
        prestige_parts=_parts(0.3, 0.28, 0.15, 0.1, 0.1),
        similar=[i["Rainier Ortega"], i["Yuki Morimoto"]],
        funding_routes=[i[SUMMER]],
    )
    out["Azra Lindqvist"] = lind
    return out


PROGRAM_EXTRAS: dict[str, dict[str, Any]] = {
    SUMMER: {
        "prestige": 0.6,
        "prestige_parts": [
            ["amount", 0.3, "$6,000 stipend"],
            ["scope", 0.2, "national"],
            ["selectivity", 0.1, "no data"],
        ],
    },
}


def inject(out_dir: Path, extras: dict[str, Any], programs: dict[str, Any]) -> None:
    """Write ``extras`` into data.json / data.js by item title (programs keep only prestige)."""
    payload = json.loads((out_dir / "data.json").read_text(encoding="utf-8"))
    for item in payload["items"]:
        title = item["title"]
        if title in extras:
            item["extras"] = extras[title]
        elif title in programs:
            base: dict[str, Any] = {
                "title": None,
                "h_index": None,
                "citations": None,
                "grants": [],
                "awards": [],
                "similar": [],
                "collaborators": [],
                "talks": [],
                "funding_routes": [],
                "digest": [],
            }
            base.update(programs[title])
            item["extras"] = base
    (out_dir / "data.json").write_text(
        json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    (out_dir / "data.js").write_text(data_js(payload), encoding="utf-8")


def write_demo2(out_dir: Path) -> Path:
    index = write_site(
        all_items(),
        coverage=demo_coverage(),
        failed=["neuroscience-institute.example.edu: HTTP 503"],
        needs_check=[("Research opportunities board", "https://jobs.example.edu/research")],
        warnings=[],
        out_dir=out_dir,
        now=NOW,
    )
    inject(out_dir, extras_for(), PROGRAM_EXTRAS)
    return index


def demo_state() -> dict[str, Any]:
    """Saved tracking state for the screenshots: a few statuses, a note, one entry of your own."""
    i = ids()

    def ago(n: int) -> str:
        return (CLOCK - timedelta(days=n)).isoformat().replace("+00:00", "Z")

    return {
        "version": 2,
        "items": {
            i["Madoc Okafor"]: {
                "level": "emailed",
                "dates": {"interested": ago(14), "emailed": ago(9)},
                "note": "Ask about the CAREER-funded summer spot",
            },
            i["Azra Lindqvist"]: {"level": "interested", "dates": {"interested": ago(3)}},
            i["Edric Sorensen"]: {
                "level": "replied",
                "dates": {"interested": ago(20), "emailed": ago(12), "replied": ago(2)},
                "note": "Meeting Tue 3pm",
            },
            i["Dyfan Reyes-Hart"]: {"nfm": True, "nfm_at": ago(5)},
            i[SUMMER]: {"app": "planning", "dates": {"planning": ago(4)}},
            i[COMMONS]: {"app": "applied", "dates": {"planning": ago(10), "applied": ago(1)}},
        },
        "manual": [
            {
                "id": "manual:demo1",
                "title": "Dr. Rivera (career fair)",
                "kind": "person",
                "url": "https://rivera.example.org",
                "added": ago(0),
            }
        ],
    }


URGENT = "Winter research travel grant"


def write_demo3(out_dir: Path) -> Path:
    """The v3 demo: the demo2 data plus one real deadline four days away (Needs attention)."""
    urgent = program(
        URGENT,
        OppType.FUNDING,
        deadline=date(2026, 12, 21),
        deadline_kind=DeadlineKind.REAL,
        paid=True,
        score=0.65,
    )
    index = write_site(
        [*all_items(), urgent],
        coverage=demo_coverage(),
        failed=["neuroscience-institute.example.edu: HTTP 503"],
        needs_check=[("Research opportunities board", "https://jobs.example.edu/research")],
        warnings=[],
        out_dir=out_dir,
        now=NOW,
    )
    inject(out_dir, extras_for(), PROGRAM_EXTRAS)
    return index


def demo3_state() -> dict[str, Any]:
    """demo_state with Madoc emailed 16 days ago, so her follow-up (default 14 days) is due."""
    state = demo_state()

    def ago(n: int) -> str:
        return (CLOCK - timedelta(days=n)).isoformat().replace("+00:00", "Z")

    state["items"][ids()["Madoc Okafor"]]["dates"] = {"interested": ago(20), "emailed": ago(16)}
    return state


def screenshots(index: Path, shots: Path) -> None:  # pragma: no cover - manual helper
    """The five ui3-*.png review screenshots at 1440x900."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.clock.set_fixed_time(CLOCK)
        page.goto(index.as_uri())
        state = json.dumps(demo3_state())
        page.evaluate("s => localStorage.setItem('atelier.status.v2', s)", state)
        page.reload()

        def keys(k: str) -> None:
            page.keyboard.press(k)
            page.wait_for_timeout(250)  # let the 120 ms transitions settle

        page.screenshot(path=str(shots / "ui3-people.png"))
        keys("ArrowDown")  # Madoc (your own entry is first)
        keys("Enter")  # the drawer opens beside the list
        page.screenshot(path=str(shots / "ui3-drawer.png"))
        keys("Escape")
        keys("n")  # edit the note in place
        page.keyboard.type(" (mention CMSC 27200)")
        page.screenshot(path=str(shots / "ui3-note.png"))
        keys("Escape")
        page.locator("#more").click()
        page.screenshot(path=str(shots / "ui3-menu.png"))
        keys("Escape")
        keys("Escape")
        keys("2")  # Timeline
        page.screenshot(path=str(shots / "ui3-timeline.png"))
        browser.close()


if __name__ == "__main__":  # pragma: no cover - manual helper
    index = write_demo3(Path(sys.argv[1]))
    print(index)
    if len(sys.argv) > 2:
        screenshots(index, Path(sys.argv[2]))
