"""The contacts step and the researchers-only view in the pipeline (fake world, no network)."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pipeline_world import (
    AZRA_URL,
    TODAY,
    FakeRunner,
    Web,
    make_env,
    make_web,
    setup_root,
    site_data,
)

from atelier import pipeline
from atelier.collectors.browser import load_queue, registry_urls
from atelier.models import make_id
from atelier.pipeline import (
    FULL_STEPS,
    Paths,
    regenerate_site,
    run_full,
    run_light,
    run_profiles,
)
from atelier.state import load_state

BECKY_URL = "https://cs.example.edu/people/bob"
BECKY_ID = make_id("Becky Sample", key_url=BECKY_URL)
AZRA_PAGE = (
    "<html><body><p>Associate Professor of Computer Science</p>"
    '<a href="mailto:azra.example@example.edu">azra.example@example.edu</a>'
    '<a href="https://azra-lab.example.org/">Example Lab</a>'
    "<p>Her research focuses on fake qubits.</p></body></html>"
)
BECKY_PAGE = "<html><body><p>Senior Lecturer in Computer Science</p></body></html>"


class World(Web):
    """The standard fake web, with OpenAlex author *searches* answering no UChicago author."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = parse_qs(urlsplit(str(request.url)).query)
        if request.url.path == "/authors" and "search" in query:
            self.requests.append(str(request.url))
            if query["search"] == ["Becky Sample"]:
                # A real UChicago author whose only works are older than the window: a genuine
                # zero (not "nobody matched", which is unknown and must not move anyone).
                match = {
                    "id": "https://openalex.org/A9999",
                    "display_name": "Becky Sample",
                    "counts_by_year": [{"year": 2019, "works_count": 3}],
                }
                return httpx.Response(200, json={"results": [match]})
            return httpx.Response(200, json={"results": []})
        return super().__call__(request)


def world(bob: tuple[int, str] = (200, BECKY_PAGE)) -> World:
    web = World(make_web().pages)
    web.pages[AZRA_URL] = (200, AZRA_PAGE)
    web.pages[BECKY_URL] = bob
    return web


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def titles(paths: Paths) -> set[str]:
    return {i["title"] for i in site_data(paths)["items"]}


def test_contacts_and_researchers_only(paths: Paths) -> None:
    log: list[str] = []
    web = world()
    run_full(paths, make_env(web=web, log=log))
    assert log == list(FULL_STEPS)
    assert "enrich: contacts and research activity" in log

    data = site_data(paths)
    azra = next(i for i in data["items"] if i["title"] == "Azra Example")
    assert azra["contacts"]["email"] == "azra.example@example.edu"
    assert azra["contacts"]["lab_url"] == "https://azra-lab.example.org/"
    assert azra["contacts"]["lab_status"] == "on profile page"
    assert azra["contact_email"] == "azra.example@example.edu"
    assert azra["research_active"] is True
    assert "lab page: https://azra-lab.example.org/" in azra["research_evidence"]
    assert azra["lab_url"] == "https://azra-lab.example.org/"

    # Becky: page read, no signal, OpenAlex has no UChicago author by his name: moved.
    assert "Becky Sample" not in titles(paths)
    moved = json.loads(paths.non_research.read_text())["people"]
    assert [p["name"] for p in moved] == ["Becky Sample"]
    assert moved[0]["title"] == "Senior Lecturer in Computer Science"
    assert any("Researchers only: 1 people" in w for w in data["warnings"])
    # Kept in the state (only the site hides him), with the cache written.
    state = {i.title: i for i in load_state(paths.state, today=TODAY, warnings=[])}
    assert state["Becky Sample"].research_active is False
    assert json.loads(paths.contacts.read_text())["people"]


def test_tracked_people_and_the_switch_keep_everyone(paths: Paths) -> None:
    paths.tracking.write_text(json.dumps({"version": 2, "items": {BECKY_ID: {"star": True}}}))
    run_full(paths, make_env(web=world()))
    assert "Becky Sample" in titles(paths)
    assert json.loads(paths.non_research.read_text())["people"] == []

    paths.tracking.unlink()
    profile = paths.profile.read_text() + "\n[researchers]\nonly_active = false\n"
    paths.profile.write_text(profile)
    items = load_state(paths.state, today=TODAY, warnings=[])
    regenerate_site(paths, items, [], today=TODAY, now=make_env().now)
    assert "Becky Sample" in titles(paths)


def test_walled_profile_off_uchicago_is_never_queued(paths: Paths) -> None:
    # Profile URLs come from scraped pages: only https uchicago.edu pages may reach the
    # headed browser, so an example.edu page that looks walled stays out of the queue.
    run_full(paths, make_env(web=world(bob=(403, "denied"))))
    allowed = registry_urls(paths.sources, contacts=paths.contacts)
    assert load_queue(paths.needs_human, allowed) == []
    data = site_data(paths)
    assert any("1 profile page hit a bot check" in w for w in data["warnings"])
    assert "Becky Sample" in titles(paths)  # unknown: never hidden


def test_contacts_step_crash_is_isolated(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "read_contacts", boom)
    run_full(paths, make_env(web=world()))
    data = site_data(paths)
    assert "Contacts" in data["failed"]
    assert "Becky Sample" in titles(paths)


def test_openalex_rate_limit_skips_recent_works(paths: Paths) -> None:
    web = world()
    web.pages["https://api.openalex.org/works"] = (429, "slow down")
    run_full(paths, make_env(web=web))
    assert not any("search=" in r for r in web.requests if "/authors" in r)
    assert any("recent works skipped" in w for w in site_data(paths)["warnings"])
    assert "Becky Sample" in titles(paths)  # OpenAlex unknown: not moved


def test_unreadable_profile_shows_everyone(paths: Paths) -> None:
    run_full(paths, make_env(web=world()))
    items = load_state(paths.state, today=TODAY, warnings=[])
    paths.profile.write_text("not = [valid")
    regenerate_site(paths, items, [], today=TODAY, now=make_env().now)
    data = site_data(paths)
    assert "Researchers only" in data["failed"]
    assert "Becky Sample" in titles(paths)


# ---- `atelier contacts` ---------------------------------------------------------------------


def test_run_contacts_on_saved_items(paths: Paths) -> None:
    from atelier.pipeline import run_contacts

    run_full(paths, make_env(web=world(bob=(500, "down"))))
    assert "Becky Sample" in titles(paths)  # page unread: unknown, shown
    log: list[str] = []
    index = run_contacts(paths, make_env(web=world(), log=log), budget=5)
    assert index.exists() and log[-2:] == ["save state", "write site"]
    assert "Becky Sample" not in titles(paths)
    assert not any(
        w.startswith("Contacts: 1 profile page could") for w in site_data(paths)["warnings"]
    )


def _bob_title(paths: Paths) -> str | None:
    bob = next(i for i in load_state(paths.state, today=TODAY, warnings=[]) if i.id == BECKY_ID)
    return bob.contacts.title if bob.contacts is not None else None


def _as_read_by_the_old_parser(paths: Paths) -> None:
    raw = json.loads(paths.contacts.read_text())
    for entry in raw["people"].values():
        entry.pop("parser", None)
    paths.contacts.write_text(json.dumps(raw))


@pytest.mark.parametrize("rerun", ["light", "profiles"])
def test_reruns_drop_titles_the_old_parser_read(paths: Paths, rerun: str) -> None:
    # a light or profiles run re-ranks saved people without reading pages: a title an
    # older parser read ("Lecturer" from a page menu) must not decide their status
    run_full(paths, make_env(web=world()))
    assert _bob_title(paths) == "Senior Lecturer in Computer Science"
    _as_read_by_the_old_parser(paths)
    if rerun == "light":
        run_light(paths, make_env(web=world()))
    else:
        run_profiles(paths, make_env(runner=FakeRunner()), budget=1)
    assert _bob_title(paths) is None
