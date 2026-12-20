"""``atelier labcrawl`` and the lab crawl attached to people (fake world, no network)."""

from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from pipeline_world import TODAY, make_env, setup_root, site_data
from test_pipeline_contacts import world

from atelier.enrich import labcrawl
from atelier.pipeline import Paths, run_full, run_labcrawl
from atelier.state import load_state

LAB = "https://azra-lab.example.org/"
LAB_PAGE = (
    "<title>Example Lab | University of Chicago</title><h1>Example Lab</h1>"
    "<p>Azra Example is the principal investigator. We welcome undergraduates.</p>" + "x " * 300
)


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return setup_root(tmp_path / "root")


def azra(paths: Paths) -> dict[str, object]:
    [item] = [i for i in site_data(paths)["items"] if i["title"] == "Azra Example"]
    return item  # type: ignore[no-any-return]


def test_labcrawl_reads_labs_attaches_results_and_is_incremental(paths: Paths) -> None:
    web = world()
    web.pages[LAB] = (200, LAB_PAGE)
    run_full(paths, make_env(web=world()))
    assert azra(paths)["lab_crawl"] is None
    log: list[str] = []
    index = run_labcrawl(paths, make_env(web=web, log=log), workers=2)
    assert index.exists() and log[0] == "lab sites: reading 1 labs"
    crawl = azra(paths)["lab_crawl"]
    assert isinstance(crawl, dict)
    assert (crawl["signal"], crawl["lab_check"], crawl["lab_name"]) == (
        "welcomes",
        "verified",
        "Example Lab",
    )
    assert crawl["evidence"] == "We welcome undergraduates."
    assert paths.labcrawl.exists()
    assert [i.lab_crawl for i in load_state(paths.state, today=TODAY, warnings=[]) if i.lab_crawl]
    again: list[str] = []
    run_labcrawl(paths, make_env(web=web, log=again))
    assert again[0] == "lab sites: reading 0 labs"
    forced: list[str] = []
    run_labcrawl(paths, make_env(web=web, log=forced), force=True, budget=0)
    assert forced[0] == "lab sites: reading 0 labs"


def test_a_full_run_keeps_the_cached_crawl_on_each_person(paths: Paths) -> None:
    web = world()
    web.pages[LAB] = (200, LAB_PAGE)
    run_full(paths, make_env(web=world()))
    run_labcrawl(paths, make_env(web=web))
    run_full(paths, make_env(web=world()))
    crawl = azra(paths)["lab_crawl"]
    assert isinstance(crawl, dict) and crawl["signal"] == "welcomes"
    assert labcrawl.load_cache(paths.labcrawl, warnings=[], today=TODAY)


def test_labcrawl_reads_pages_with_a_fresh_client_and_closes_it(paths: Paths) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text=LAB_PAGE, headers={"content-type": "text/html"})

    def boom(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the cached client must not be used for lab pages")

    run_full(paths, make_env(web=world()))
    fresh = httpx.Client(transport=httpx.MockTransport(handler))
    env = replace(
        make_env(),
        client=httpx.Client(transport=httpx.MockTransport(boom)),
        fresh_client=lambda: fresh,
    )
    run_labcrawl(paths, env, workers=1, budget=1)
    assert seen and fresh.is_closed
