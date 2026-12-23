"""Retake the README screenshots from the synthetic demo site (a tool, not a test).

    uv run python scripts/readme_shots.py docs/images         # the two pictures of the README
    uv run python scripts/readme_shots.py /tmp/shots --all    # the other pages too, to look at

The two pictures in the README show the public demo page (``scripts/demo_site.py``); its moving picture
is recorded from the same page. The others (``--all``) show ``tests/`` data.

Everything shown is invented: the labs and people of ``tests/research_fixture`` on Research, the
``tests/site_demo`` people (example.edu) on the other pages, a few stars and email
stages seeded into a throwaway browser profile, kits and interest areas written to a temp folder.
Nothing is read from ``local/``. Headless Chromium with its sandbox on; the clock is pinned to
noon in Chicago on 17 Dec 2026 so deadlines and the "local time" column are stable.
"""

import json
import sys
import tempfile
import threading
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import demo_site
from playwright.sync_api import Browser, sync_playwright
from research_fixture import payload, write_research
from research_fixture import state as research_state
from site_demo import program
from site_fixtures import CLOCK, PROGRAM_EXTRAS, all_items, extras_for, inject
from v6_helpers import V2_KEY, answer_locally, colour_programs, ids_of, patch_items, write

from atelier.me.areas import FILE_NAME
from atelier.models import Coverage, DeadlineKind, OppType
from atelier.server import TrackingStore, make_server

KIT = """# {title}

## At a glance

- **Deadline:** {note}
{due}- **Link:** https://example.edu/{slug}.

## Exactly what they ask

- Name, email, class year
- A one-page statement of interest

## Submit steps

1. Open https://example.edu/{slug}/apply.
"""
KITS = {
    "2026-12-17-winter-travel-grant": ("Lakeshore Winter Travel Grant", "2026-12-17T23:59-06:00"),
    "2026-12-18-quantum-summer": ("Quantum summer program", "2026-12-18T17:00-06:00"),
    "2026-12-21-second-year-fellowship": ("Harlow Second-Year Research Fellowship", None),
    "2027-01-10-neuro-fellowship": ("Neuroscience summer fellowship", None),
}
AREAS = [
    {"name": "Robotics", "weight": 1.0, "description": "robot learning and manipulation"},
    {"name": "Machine learning", "weight": 0.67, "description": "robustness and generalization"},
    {"name": "Quantum sensing", "weight": 0.33, "description": "diamond defects, metrology"},
]


def demo_state(site_items: list) -> dict:
    i = ids_of(site_items)
    days = lambda n: (CLOCK.replace(day=CLOCK.day - n)).isoformat().replace("+00:00", "Z")
    items: dict = {}
    for n, name in enumerate(
        ("Madoc Okafor", "Rainier Ortega", "Edric Sorensen", "Saffi Marchetti")
    ):
        items[i[name]] = {"star": True, "star_at": days(8 - n)}
    items[i["Edric Sorensen"]].update(
        level="replied", dates={"interested": days(14), "emailed": days(10), "replied": days(2)}
    )
    items[i["Rainier Ortega"]].update(
        level="emailed", dates={"interested": days(12), "emailed": days(9)}
    )
    items[i["Madoc Okafor"]]["level"] = "interested"
    return {"version": 2, "items": items, "manual": []}


# Invented names for the fixture programs (only in this script's data; tests keep the originals).
RENAMES = {
    "Argonne summer internship": "Riverbend National Lab Summer Internship",
    "Winter research travel grant": "Lakeshore Winter Travel Grant",
    "Second-year research fellowship": "Harlow Second-Year Research Fellowship",
    "Applied already award": "Tarwyk Undergraduate Research Award",
    "Maybe-soon scholarship": "Fenwick Summer Scholarship",
    "First-year friendly research program": "Prairie First-Year Research Program",
}


def extra_programs() -> list:
    """More funded and travel items, so the Funded tab has several rows."""
    return [
        program(
            "Midwest Conference Travel Fund",
            OppType.FUNDING,
            deadline=date(2027, 1, 28),
            deadline_kind=DeadlineKind.REAL,
            fields=("travel",),
            paid=True,
            score=0.6,
        ),
        program(
            "Prairie Poster Symposium Travel Award",
            OppType.FUNDING,
            deadline=date(2027, 2, 12),
            deadline_kind=DeadlineKind.REAL,
            fields=("travel",),
            paid=True,
            score=0.5,
        ),
        program(
            "Summer Housing and Research Stipend",
            OppType.POSITION,
            deadline=date(2027, 3, 5),
            deadline_kind=DeadlineKind.REAL,
            paid=True,
            score=0.6,
        ),
        program(
            "Computing Credits for Student Projects",
            OppType.FUNDING,
            deadline=date(2027, 2, 25),
            deadline_kind=DeadlineKind.REAL,
            score=0.4,
        ),
    ]


def perk(kind: str, value: str | None = None, amount: str | None = None) -> dict:
    return {
        "kind": kind,
        "value": value,
        "amount": amount,
        "provider": None,
        "quote": "As stated on the program page.",
        "by": "code",
    }


# title -> (open_score, label, reason, confidence, funded, perks, deadline_at, deadline_text)
OPEN = "explicitly open to first-years or all class years"
LIKELY = "the catalogue entry says first-years can apply"
UNCLEAR = "the page does not say whether first-years can apply"
READINGS: dict[str, tuple] = {
    "Prairie First-Year Research Program": (
        5,
        "open to first-years",
        OPEN,
        "high",
        False,
        [],
        None,
        None,
    ),
    "Commons Inquiry Grants": (
        5,
        "open to first-years",
        OPEN,
        "high",
        True,
        [perk("stipend", amount="$6,000")],
        "2027-02-01T23:59:00-12:00",
        "Applications close February 1, 2027, 11:59 p.m. AoE",
    ),
    "Midwest Conference Travel Fund": (
        5,
        "open to first-years",
        OPEN,
        "high",
        True,
        [perk("travel", "full")],
        "2027-01-28T23:59:00-06:00",
        "Deadline: January 28, 2027, 11:59 p.m. Central Time",
    ),
    "Summer Undergraduate Research in Quantum": (
        5,
        "open to first-years",
        OPEN,
        "high",
        False,
        [],
        None,
        None,
    ),
    "Summer Housing and Research Stipend": (
        5,
        "open to first-years",
        OPEN,
        "high",
        True,
        [perk("housing"), perk("stipend", amount="$5,500")],
        None,
        None,
    ),
    "Neuroscience summer fellowship": (
        4,
        "likely open",
        LIKELY,
        "high",
        True,
        [perk("stipend", amount="$7,000")],
        None,
        None,
    ),
    "CS undergraduate research award": (
        4,
        "likely open",
        LIKELY,
        "high",
        True,
        [perk("grant")],
        None,
        None,
    ),
    "Prairie Poster Symposium Travel Award": (
        4,
        "likely open",
        LIKELY,
        "high",
        True,
        [perk("travel", "partial")],
        None,
        None,
    ),
    "Computing Credits for Student Projects": (
        4,
        "likely open",
        LIKELY,
        "high",
        True,
        [perk("credits", amount="$500")],
        None,
        None,
    ),
    "Fenwick Summer Scholarship": (
        3,
        "unclear",
        UNCLEAR,
        "low",
        False,
        [],
        "2026-12-21T17:00:00-06:00",
        "Closes December 21, 2026 at 5 p.m. Central Time",
    ),
    "Data science clinic research assistant": (3, "unclear", UNCLEAR, "low", False, [], None, None),
    "Riverbend National Lab Summer Internship": (
        3,
        "unclear",
        UNCLEAR,
        "low",
        False,
        [],
        None,
        None,
    ),
    "Tarwyk Undergraduate Research Award": (
        2,
        "stretch",
        "prefers students who already have a lab placement",
        "high",
        False,
        [],
        None,
        None,
    ),
    "Lakeshore Winter Travel Grant": (
        2,
        "stretch",
        "prefers upper-year students",
        "high",
        True,
        [perk("travel", "full")],
        "2026-12-21T23:59:00-12:00",
        "Due December 21, 2026, 11:59 p.m. AoE",
    ),
    "Harlow Second-Year Research Fellowship": (
        1,
        "not open",
        "only second- to fourth-year students can apply",
        "high",
        False,
        [],
        None,
        None,
    ),
}


def rename_and_read(rows: list[dict]) -> None:
    """Give the fixture programs invented names and page readings (``assessment``) in the shape
    the pipeline writes."""
    for row in rows:
        row["title"] = RENAMES.get(row["title"], row["title"])
        r = READINGS.get(row["title"])
        if not r or row.get("type") == "lab":
            continue
        score, label, reason, conf, funded, perks, at, text = r
        row["assessment"] = {
            "citizenship": None,
            "citizenship_quote": None,
            "confidence": conf,
            "deadline_at": at,
            "deadline_note": "time of day stated on the page" if at else None,
            "deadline_text": text,
            "funded": funded,
            "open_by": "catalogue",
            "open_label": label,
            "open_quote": None,
            "open_reason": reason,
            "open_score": score,
            "perks": perks,
            "provenance": "page",
            "source_url": None,
            "unreadable": None,
        }


def one_liners(rows: list[dict]) -> None:
    """The people table's "what they work on" column reads the AI one-liner; write a short
    invented one from each profile's tags."""
    for row in rows:
        prof = row.get("profile")
        if isinstance(prof, dict) and prof.get("tags"):
            tags = [str(t).lower() for t in prof["tags"][:3]]
            prof["one_liner"] = "Work on " + ", ".join(tags)
            prof["one_liner_key"] = "demo"


# What the invented labs and people of the Research pictures work on (tests keep their own lines).
WORK = {
    "Lantern Language Lab (LLL)": "Language models that say what would change their mind",
    "Harbor Vision Group": "Seeing depth and motion from a single moving camera",
    "Copper Robotics Lab": "Robot hands that learn to fold, pour and tie from a few examples",
    "Northlight Data Group": "Databases that explain why a query gave the answer it did",
    "Quiet Systems Laboratory": "Operating systems that keep running through hardware faults",
    "Tidewater Autonomy Center": "Small boats that map rivers without a satellite signal",
    "Slow Neutron Lab": "Neutron lifetimes and the first minutes of the universe",
    "Kestrel Catalysis Lab": "Catalysts that make old air useful again",
    "Tidepool Circuits Lab": "How small circuits in the brain keep a rhythm",
    "Vale Memory Lab": "Why some memories survive the night and others do not",
    "Tarn Sleep Lab": "What the sleeping brain rehearses",
    "Paper Machines Studio": "Printing machines that draw what they hear",
    "Perceptual Tides Group": "Vision models tested against human eyes",
    "Solheim Learning Lab": "When a learned model should be trusted, and when not",
    "Clementine Ashdown": "Proofs that a language model can check for itself",
    "Wren Halloway": "How people and language models argue",
    "Tamsin Orrell": "Finding the training example behind an answer",
    "Tobiah Quist": "Statistics for data that arrives late or not at all",
}

WHY = {
    "Wren Halloway": "Builds tests of whether a language model changes its mind for a good reason.",
}


def tell_work(data: dict) -> dict:
    """The research payload with a believable line for each lab and person in the pictures."""
    for lab in data["labs"]:
        lab["works_on"] = WORK.get(lab["name"], lab["works_on"])
    for item in data["items"]:
        line = WORK.get(item["title"])
        prof = item.get("profile")
        if line and isinstance(prof, dict):
            prof["one_liner"], prof["one_liner_key"] = line, "demo"
        if line and isinstance(item.get("evidence"), dict):
            item["evidence"]["why"] = WHY.get(item["title"], line)
    return data


def demo_shots(browser: Browser, page_dir: Path, out_dir: Path) -> None:
    """The README's two pictures: a lab's details beside the list, and the programs that are worth it."""
    day = date(2026, 12, 23)
    index = demo_site.build(page_dir, day)
    for name, tab, cell, keys in (
        ("research-detail.png", "research", "tr.labrow:nth-of-type(8) td.research", ("Enter",)),
        ("opportunities.png", "deadlines", "", ("ArrowDown", "ArrowDown")),
    ):
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            device_scale_factor=2,
            color_scheme="light",
            reduced_motion="reduce",
            timezone_id="America/Chicago",
        )
        ctx.route(
            "**/*", lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort()
        )
        page = ctx.new_page()
        page.on("pageerror", lambda e: print("PAGE ERROR", e))
        page.clock.set_fixed_time(datetime(day.year, day.month, day.day, 18, tzinfo=UTC))
        page.goto(f"{index.as_uri()}#{tab}")
        page.wait_for_selector(".panel:not([hidden]) tr[data-key]")
        page.wait_for_timeout(900)
        if cell:
            page.click(f".panel:not([hidden]) {cell}")
        for k in keys:
            page.keyboard.press(k)
            page.wait_for_timeout(150)
        page.wait_for_timeout(400)
        page.screenshot(path=str(out_dir / name))
        ctx.close()


def main(out_dir: Path, everything: bool = False) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        site = root / "site"
        items = all_items() + colour_programs() + extra_programs()
        write(
            site,
            items,
            coverage=[Coverage("Physics", "https://physics.example.edu/people", "ok", 70, "")],
            fit={"interests": [], "exclusions": []},
        )
        inject(site, extras_for(), PROGRAM_EXTRAS)
        patch_items(site, one_liners)
        patch_items(site, rename_and_read)
        local = root / "local"
        kits = local / "applications"
        kits.mkdir(parents=True)
        for slug, (title, due) in KITS.items():
            line = f"- **Due:** {due} (the kit's own words)\n" if due else ""
            text = KIT.format(title=title, slug=slug, note=slug[:10], due=line)
            (kits / f"{slug}.md").write_text(text, encoding="utf-8")
        weights = local / FILE_NAME
        weights.write_text(json.dumps({"areas": AREAS}), encoding="utf-8")
        srv = make_server(
            site,
            TrackingStore(local / "tracking.json", backups=local / "backups"),
            port=0,
            kits_dir=kits,
            weights_path=weights,
        )
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        state = json.dumps(json.dumps(demo_state(items)))
        labs = write_research(root / "research", tell_work(payload()))
        labs_url = (labs if labs.is_dir() else labs.parent).as_uri() + "/index.html"
        labs_state = json.dumps(json.dumps(research_state()))
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True)

            def shot(
                name: str,
                tab: str,
                scheme: str = "light",
                keys: tuple[str, ...] = (),
            ) -> None:
                research = tab == "research"
                ctx = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    device_scale_factor=2,
                    color_scheme=scheme,
                    reduced_motion="reduce",
                    timezone_id="America/Chicago",
                )
                ctx.route(
                    "**/*",
                    lambda r: (
                        r.continue_()
                        if r.request.url.startswith(("file:", "http://127.0.0.1"))
                        else answer_locally(r)
                    ),
                )
                ctx.add_init_script(
                    f"if (!localStorage.getItem('{V2_KEY}')) localStorage.setItem('{V2_KEY}', {labs_state if research else state});"
                    "localStorage.setItem('atelier.notice.x-stars.v1', 'seen');"
                    "localStorage.setItem('atelier.notice.keys.v2', 'seen');"
                    "localStorage.setItem('atelier.notice.research.v1', 'seen');"
                )
                page = ctx.new_page()
                page.on("pageerror", lambda e: print("PAGE ERROR", e))
                page.clock.set_fixed_time(CLOCK)
                page.goto(labs_url if research else url)
                page.wait_for_selector(".panel:not([hidden])")
                page.evaluate(f"location.hash = '#{tab}'")
                page.wait_for_timeout(900)
                for k in keys:
                    page.keyboard.press(k)
                    page.wait_for_timeout(150)
                page.wait_for_timeout(300)
                page.screenshot(path=str(out_dir / name))
                ctx.close()

            if everything:
                shot("research.png", "research")
                shot("email-list.png", "email")
                shot("funded.png", "deadlines", keys=("}",))
                shot("todo.png", "todo", keys=("ArrowDown",))
                shot("settings.png", "settings", keys=("ArrowDown",))
                shot("dark.png", "research", scheme="dark")
            demo_shots(browser, root / "demo", out_dir)
            browser.close()
        srv.shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]), "--all" in sys.argv[2:])
