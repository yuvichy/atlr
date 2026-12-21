"""Importing hand-researched lab sites and using them in the pipeline (fake world, no network)."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pipeline_world import AZRA_URL, TODAY, make_env, setup_root, site_data
from test_pipeline_contacts import World, world
from test_site import profile

from atelier.enrich import lab_research, labcrawl
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    LAB_VERIFIED,
    Contacts,
    LabCrawl,
    Opportunity,
    OppType,
    make_opportunity,
)
from atelier.pipeline import (
    Paths,
    run_contacts,
    run_full,
    run_import_labs,
    run_labcrawl,
    run_light,
)
from atelier.site import _item_json, lab_url
from atelier.state import load_state

AZRA_LAB = "https://azra-lab.example.org/"  # printed on Azra's profile page in the fake world
AZRA_RESEARCHED = "https://azra-research.example.org/"
BECKY_RESEARCHED = "https://sample-lab.example.org/"
BECKY_LAB_PAGE = (
    "<title>Sample Lab | University of Chicago</title><h1>Sample Lab</h1>"
    "<p>Becky Sample is the principal investigator. We welcome undergraduates.</p>" + "x " * 300
)


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    made = setup_root(tmp_path / "root")
    # Becky Sample has no research signal in the fake world: keep him on the page
    made.profile.write_text(made.profile.read_text() + "\n[researchers]\nonly_active = false\n")
    return made


def person(paths: Paths, title: str) -> dict[str, object]:
    [item] = [i for i in site_data(paths)["items"] if i["title"] == title]
    return item  # type: ignore[no-any-return]


def contacts_of(paths: Paths, title: str) -> dict[str, object]:
    found = person(paths, title)["contacts"]
    assert isinstance(found, dict)
    return found


def research_file(tmp_path: Path, rows: list[tuple[str, str, str]], name: str = "a") -> Path:
    path = tmp_path / f"{name}.toml"
    body = "".join(
        f'[[person]]\nid = "{pid}"\nname = "{who}"\nlab_url = "{url}"\nundergrads = "welcomes"\n'
        'undergrad_quote = "Undergraduates welcome."\nemail = ""\n\n'
        for pid, who, url in rows
    )
    body += '[[person]]\nid = "nobody"\nname = "No Body"\nlab_url = ""\nundergrads = "no"\n'
    path.write_text(f"Here is the TOML.\n```toml\n{body}```\n", encoding="utf-8")
    return path


def ids(paths: Paths) -> tuple[str, str]:
    return str(person(paths, "Azra Example")["id"]), str(person(paths, "Becky Sample")["id"])


def test_paths_keep_research_with_the_personal_files(paths: Paths) -> None:
    assert paths.lab_research == paths.profile.with_name("lab_research.json")
    assert paths.lab_research.parent.name == "local"


def test_import_keeps_page_links_fills_empty_ones_and_the_crawl_confirms(
    paths: Paths, tmp_path: Path
) -> None:
    web = world()
    web.pages[BECKY_RESEARCHED] = (200, BECKY_LAB_PAGE)
    web.pages[AZRA_LAB] = (200, BECKY_LAB_PAGE.replace("Becky Sample", "Azra Example"))
    run_full(paths, make_env(web=world()))
    azra_id, bob_id = ids(paths)
    answer = research_file(
        tmp_path,
        [(azra_id, "Azra Example", AZRA_RESEARCHED), (bob_id, "Becky Sample", BECKY_RESEARCHED)],
    )
    index, report = run_import_labs(paths, make_env(web=web), [answer])
    assert index.exists()
    assert (report.accepted, report.urls) == (2, 2)
    assert report.rejected == [("nobody", "unknown person id")]
    stored = lab_research.load_research(paths.lab_research, today=TODAY, warnings=[])
    assert stored[bob_id].lab_url == BECKY_RESEARCHED

    # Azra's profile page prints her lab link: it stays; the research is only an alternative
    azra = contacts_of(paths, "Azra Example")
    assert person(paths, "Azra Example")["lab_url"] == AZRA_LAB
    assert (azra["lab_status"], azra["research_lab_url"]) == (LAB_FROM_PAGE, AZRA_RESEARCHED)
    assert (azra["undergrads"], azra["undergrad_quote"]) == ("welcomes", "Undergraduates welcome.")
    # Becky had none: the research fills it, flagged unverified until a crawl names him there
    bob = person(paths, "Becky Sample")
    assert bob["lab_url"] == BECKY_RESEARCHED
    assert contacts_of(paths, "Becky Sample")["lab_status"] == LAB_FROM_RESEARCH
    assert bob["link_status"] == {BECKY_RESEARCHED: LAB_FROM_RESEARCH}

    crawl_log: list[str] = []
    run_labcrawl(paths, make_env(web=web, log=crawl_log))
    assert crawl_log[0] == "lab sites: reading 2 labs"
    bob = person(paths, "Becky Sample")
    crawl = bob["lab_crawl"]
    assert isinstance(crawl, dict) and crawl["lab_url"] == BECKY_RESEARCHED
    assert crawl["lab_check"] == "verified" and bob["link_status"] == {}
    azra_crawl = person(paths, "Azra Example")["lab_crawl"]
    assert isinstance(azra_crawl, dict) and azra_crawl["lab_url"] == AZRA_LAB

    run_full(paths, make_env(web=world()))
    again = person(paths, "Becky Sample")
    assert again["lab_url"] == BECKY_RESEARCHED and isinstance(again["lab_crawl"], dict)
    assert person(paths, "Azra Example")["lab_url"] == AZRA_LAB

    run_contacts(paths, make_env(web=world()))
    assert person(paths, "Becky Sample")["lab_url"] == BECKY_RESEARCHED
    assert contacts_of(paths, "Azra Example")["research_lab_url"] == AZRA_RESEARCHED


def test_a_second_import_merges_with_the_first(paths: Paths, tmp_path: Path) -> None:
    run_full(paths, make_env(web=world()))
    _, bob_id = ids(paths)
    run_import_labs(
        paths, make_env(web=world()), [research_file(tmp_path, [(bob_id, "Becky Sample", "")])]
    )
    other = tmp_path / "other.toml"
    other.write_text(
        f'[[person]]\nid = "{bob_id}"\nname = "Becky Sample"\nlab_url = ""\n'
        'undergrads = "none found"\n',
        encoding="utf-8",
    )
    _, report = run_import_labs(paths, make_env(web=world()), [other])
    assert report.no_url == 1
    stored = lab_research.load_research(paths.lab_research, today=TODAY, warnings=[])
    assert stored[bob_id].signal == "none found"


def test_a_bad_file_changes_nothing(paths: Paths, tmp_path: Path) -> None:
    run_full(paths, make_env(web=world()))
    bad = tmp_path / "bad.toml"
    bad.write_text("x = 1", encoding="utf-8")
    with pytest.raises(ValueError, match="bad.toml"):
        run_import_labs(paths, make_env(web=world()), [bad])
    assert not paths.lab_research.exists()


def test_import_drops_the_crawl_of_a_replaced_research_link(paths: Paths, tmp_path: Path) -> None:
    web = world()
    web.pages[BECKY_RESEARCHED] = (200, BECKY_LAB_PAGE)
    run_full(paths, make_env(web=world()))
    _, bob_id = ids(paths)
    run_import_labs(
        paths,
        make_env(web=web),
        [research_file(tmp_path, [(bob_id, "Becky Sample", BECKY_RESEARCHED)])],
    )
    run_labcrawl(paths, make_env(web=web))
    assert isinstance(person(paths, "Becky Sample")["lab_crawl"], dict)
    newer = research_file(tmp_path, [(bob_id, "Becky Sample", "https://sample2.example.org/")], "b")
    run_import_labs(paths, make_env(web=web), [newer])
    assert person(paths, "Becky Sample")["lab_crawl"] is None


# ---- labs verified by hand (private-data/labs.toml) --------------------------------------------

HAND = "https://lantern.example.org/"


def verify(paths: Paths, *rows: tuple[str, str, str], url: str = HAND) -> None:
    """Write ``labs.toml`` with (id, name, role) rows for the Lantern Lab."""
    paths.labs.parent.mkdir(exist_ok=True)
    body = "".join(
        f'[[person]]\nid = "{pid}"\nname = "{who}"\nlab_name = "Lantern Lab"\n'
        f'lab_url = "{url}"\nrole = "{role}"\nevidence_url = "{url}team/"\n'
        "checked = 2026-12-16\n\n"
        for pid, who, role in rows
    )
    paths.labs.write_text(body, encoding="utf-8")


def shown_lab(paths: Paths, title: str) -> tuple[object, object, object]:
    item = person(paths, title)
    return item["lab_url"], item["lab_name"], contacts_of(paths, title)["lab_status"]


def test_a_verified_leader_beats_research_and_a_member_keeps_their_own(
    paths: Paths, tmp_path: Path
) -> None:
    run_full(paths, make_env(web=world()))
    azra_id, bob_id = ids(paths)
    verify(paths, (bob_id, "Becky Sample", "leader"), (azra_id, "Azra Example", "member"))
    answer = research_file(tmp_path, [(bob_id, "Becky Sample", BECKY_RESEARCHED)])
    run_import_labs(paths, make_env(web=world()), [answer])
    assert shown_lab(paths, "Becky Sample") == (HAND, "Lantern Lab", LAB_VERIFIED)
    bob = contacts_of(paths, "Becky Sample")
    assert (bob["undergrads"], bob["research_lab_url"]) == ("welcomes", BECKY_RESEARCHED)
    assert shown_lab(paths, "Azra Example") == (AZRA_LAB, None, LAB_FROM_PAGE)

    # the row goes: the hand-verified link goes with it, and the research link is back
    paths.labs.unlink()
    run_labcrawl(paths, make_env(web=world()), budget=0)
    assert shown_lab(paths, "Becky Sample") == (BECKY_RESEARCHED, None, LAB_FROM_RESEARCH)


DIRECTORY_LINK = "https://dept.example.org/directory/azra-example"


def misleading_world() -> World:
    """Azra's profile page as the reader gets it wrong: her lab under its own name, and a
    "Homepage" link that leads to another directory page of hers."""
    web = world()
    page = (
        "<html><body><p>Associate Professor of Computer Science</p>"
        f'<a href="{DIRECTORY_LINK}">Homepage</a> <a href="{HAND}">Lantern Lab</a>'
        "<p>Her research focuses on fake qubits.</p></body></html>"
    )
    web.pages[AZRA_URL] = (200, page)
    return web


def refresh(
    paths: Paths, tmp_path: Path, web: World, command: str, pid: str, who: str = "Becky Sample"
) -> None:
    """Run ``command``; "import" brings in a researched link for ``who``."""
    env = make_env(web=web)
    if command == "full":
        run_full(paths, env)
    elif command == "contacts":
        run_contacts(paths, env)
    elif command == "labcrawl":
        run_labcrawl(paths, env)
    elif command == "light":
        run_light(paths, env)
    else:
        run_import_labs(paths, env, [research_file(tmp_path, [(pid, who, AZRA_RESEARCHED)])])


@pytest.mark.parametrize("command", ["full", "contacts", "labcrawl", "light", "import"])
def test_a_verified_lab_survives_every_refresh(paths: Paths, tmp_path: Path, command: str) -> None:
    web = misleading_world()
    run_full(paths, make_env(web=web))
    azra_id, _ = ids(paths)
    verify(paths, (azra_id, "Azra Example", "leader"))
    run_labcrawl(paths, make_env(web=web), budget=0)
    want = (HAND, "Lantern Lab", LAB_VERIFIED)
    assert shown_lab(paths, "Azra Example") == want

    paths.contacts.unlink()  # every page is due: Azra's is read again
    web.requests.clear()
    refresh(paths, tmp_path, web, command, azra_id, "Azra Example")
    if command in ("full", "contacts"):
        assert AZRA_URL in web.requests
    assert shown_lab(paths, "Azra Example") == want
    [saved] = [i for i in load_state(paths.state, today=TODAY, warnings=[]) if i.id == azra_id]
    assert saved.contacts is not None and saved.contacts.lab_url == HAND


def test_a_changed_lab_drops_the_crawl_of_the_link_before(paths: Paths) -> None:
    web = world()
    for url in (AZRA_LAB, HAND):
        web.pages[url] = (200, BECKY_LAB_PAGE.replace("Becky Sample", "Azra Example"))
    run_full(paths, make_env(web=world()))
    azra_id, _ = ids(paths)

    def crawled() -> object:
        crawl = person(paths, "Azra Example")["lab_crawl"]
        return crawl["lab_url"] if isinstance(crawl, dict) else None

    run_labcrawl(paths, make_env(web=web))
    assert crawled() == AZRA_LAB
    verify(paths, (azra_id, "Azra Example", "leader"))
    run_labcrawl(paths, make_env(web=web), budget=0)
    assert crawled() is None
    run_labcrawl(paths, make_env(web=web))
    assert crawled() == HAND
    paths.labs.unlink()
    run_labcrawl(paths, make_env(web=web), budget=0)
    assert crawled() is None


@pytest.mark.parametrize("url", [HAND, None])
@pytest.mark.parametrize("command", ["full", "contacts", "labcrawl", "light", "import"])
def test_a_broken_labs_file_changes_no_verified_lab(
    paths: Paths, tmp_path: Path, command: str, url: str | None
) -> None:
    web = misleading_world()
    run_full(paths, make_env(web=web))
    azra_id, bob_id = ids(paths)
    verify(paths, (azra_id, "Azra Example", "leader"))
    if url is None:  # a lab with no site of its own: only the name is by hand
        paths.labs.write_text(
            paths.labs.read_text().replace(f'lab_url = "{HAND}"\n', ""), encoding="utf-8"
        )
    run_labcrawl(paths, make_env(web=web), budget=0)
    want = shown_lab(paths, "Azra Example")
    assert want[1] == "Lantern Lab" and (want[2] == LAB_VERIFIED) == (url is not None)

    paths.labs.write_text("not toml")
    paths.contacts.unlink()  # every page is due: the contacts are rebuilt without the list
    refresh(paths, tmp_path, web, command, bob_id)
    assert shown_lab(paths, "Azra Example") == want
    assert contacts_of(paths, "Azra Example")["lab_name_status"] == LAB_VERIFIED
    assert shown_lab(paths, "Becky Sample")[1] is None
    # mended without her row: the lab goes, so nothing was fixed in place
    paths.labs.write_text("")
    run_contacts(paths, make_env(web=web))
    assert contacts_of(paths, "Azra Example")["lab_name_status"] is None


def test_a_broken_labs_file_keeps_the_saved_labs_and_its_warning_ends_with_the_fix(
    paths: Paths,
) -> None:
    run_full(paths, make_env(web=world()))
    azra_id, _ = ids(paths)
    verify(paths, (azra_id, "Azra Example", "leader"))
    run_labcrawl(paths, make_env(web=world()), budget=0)
    good = paths.labs.read_text()
    paths.labs.write_text("not toml")
    run_labcrawl(paths, make_env(web=world()), budget=0)
    assert shown_lab(paths, "Azra Example") == (HAND, "Lantern Lab", LAB_VERIFIED)
    run_full(paths, make_env(web=world()))
    assert shown_lab(paths, "Azra Example") == (HAND, "Lantern Lab", LAB_VERIFIED)

    def warned() -> list[str]:
        return [w for w in site_data(paths)["warnings"] if w.startswith("labs.toml")]

    assert len(warned()) == 1 and paths.labs.read_text() == "not toml"
    # each command that reads the file again replaces the saved run's warning
    run_labcrawl(paths, make_env(web=world()), budget=0)
    assert len(warned()) == 1
    paths.labs.write_text(good)
    run_contacts(paths, make_env(web=world()))
    assert warned() == [] and shown_lab(paths, "Azra Example")[0] == HAND


# ---- the page's lab link and the crawler's alternatives ---------------------------------------

DAY = date(2026, 12, 21)
LINK = "https://quill-lab.example.org/"
PROFILE_LINK = "https://profile.example.org/"


def _crawl(url: str, check: str) -> LabCrawl:
    return LabCrawl(lab_url=url, checked=DAY, status="ok", signal="none found", lab_check=check)


def _ann(contacts: Contacts, **more: Any) -> Opportunity:
    base = make_opportunity(type=OppType.LAB, title="Ailsa Quill", today=DAY, id="ann1")
    return replace(base, contacts=contacts, **more)


@pytest.mark.parametrize(
    ("status", "crawl", "want"),
    [
        (LAB_FROM_RESEARCH, None, PROFILE_LINK),
        (LAB_FROM_RESEARCH, _crawl(LINK, "unverified"), PROFILE_LINK),
        (LAB_FROM_RESEARCH, _crawl(PROFILE_LINK, "verified"), PROFILE_LINK),
        (LAB_FROM_RESEARCH, _crawl(LINK, "verified"), LINK),
        (LAB_FROM_SEARCH, _crawl(LINK, "verified"), PROFILE_LINK),
        (LAB_FROM_PAGE, None, LINK),
    ],
)
def test_research_links_rank_like_search_links_until_a_crawl_verifies_them(
    status: str, crawl: LabCrawl | None, want: str
) -> None:
    found = Contacts(lab_url=LINK, lab_status=status)
    assert lab_url(_ann(found, lab_crawl=crawl)) == LINK  # no other link: it is shown
    assert lab_url(_ann(found, lab_crawl=crawl, profile=profile(lab_url=PROFILE_LINK))) == want


def test_the_page_flags_an_unverified_research_link() -> None:
    found = Contacts(lab_url=LINK, lab_status=LAB_FROM_RESEARCH)
    assert _item_json(_ann(found))["link_status"] == {LINK: LAB_FROM_RESEARCH}
    verified = _ann(found, lab_crawl=_crawl(LINK, "verified"))
    assert _item_json(verified)["link_status"] == {}


def test_the_crawler_reads_the_research_link_when_the_lab_link_fails() -> None:
    found = Contacts(
        lab_url="https://old.example.org/", lab_status=LAB_FROM_PAGE, research_lab_url=LINK
    )
    [target] = labcrawl.targets([_ann(found)])
    assert target.url == "https://old.example.org/" and LINK in target.alts
