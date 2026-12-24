"""The searches atlr itself sends out by a person's name (DuckDuckGo, OpenAlex): nobody whom only a mail of
the user's names is searched for, and whoever another source knows is searched for by that source's name.
docs/security.md lists them. Every name is invented; no request leaves this machine."""

import ast
import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

import httpx
import pytest
from pipeline_world import SOURCES_TOML, _item, make_env, make_web, setup_root
from test_mail_names import _functions
from test_model_calls import MailRunner

from atelier.collectors.fetch import Fetcher
from atelier.enrich import contacts, facts, thin
from atelier.models import Opportunity, OppType, make_opportunity
from atelier.pipeline import run_full, run_light
from atelier.profile import Researchers
from atelier.researchers import lookup_works

TODAY = date(2026, 12, 23)
MAIL = "listserv: ugrad"
WORDS = "Offered to Pat Student"


def person(title: str, sources: tuple[str, ...], contact_name: str | None) -> Opportunity:
    item = make_opportunity(type=OppType.LAB, title=title, today=TODAY, sources=sources)
    return replace(item, contact_name=contact_name)


PEOPLE = [
    person(f"{WORDS}: interview Tuesday 3 pm", (MAIL,), None),
    person(f"{WORDS} Bee", (MAIL,), f"{WORDS} Bee"),  # read off the mail's own title
    person(f"{WORDS} Cee", (MAIL, "Linguistics"), "Jane Roe"),
    person("Ada Example", ("Linguistics",), "Ada Example"),
]


@pytest.fixture
def asked() -> list[str]:
    return []


@pytest.fixture
def client(asked: list[str]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(unquote_plus(str(request.url)))
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404)
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"meta": {"count": 0}, "results": []})
        return httpx.Response(200, text="<html></html>")

    return httpx.Client(transport=httpx.MockTransport(answer))


SEARCHES: dict[str, Callable[[httpx.Client], object]] = {
    "a lab link on DuckDuckGo": lambda client: contacts.read_contacts(
        Fetcher(client, 0), PEOPLE, {}, TODAY, config=Researchers(), warnings=[]
    ),
    "how much they published": lambda client: lookup_works(
        client, PEOPLE, {}, Researchers(), TODAY, warnings=[]
    ),
    "their dated works": lambda client: facts.look_up_works(
        client, PEOPLE, TODAY, order=PEOPLE, warnings=[]
    ),
    "what somebody without a summary works on": lambda client: thin.enrich_thin(
        PEOPLE, {}, openalex=client, fetcher=Fetcher(client, 0), today=TODAY, warnings=[]
    ),
}


@pytest.mark.parametrize("search", list(SEARCHES))
def test_nobody_only_a_mail_names_is_searched_for(
    search: str, client: httpx.Client, asked: list[str]
) -> None:
    SEARCHES[search](client)
    sent = " ".join(asked).casefold()
    assert "roe" in sent and "example" in sent  # those another source names are
    for word in (*WORDS.casefold().split()[2:], "offered", "interview", "bee", "cee"):
        assert not re.search(rf"\b{word}\b", sent), word


def test_every_search_by_a_name_is_here() -> None:
    """The functions whose request holds words to look for. A new one belongs in ``SEARCHES`` when they
    are a person's name, and in docs/security.md."""
    src = Path(__file__).parents[1] / "src" / "atelier"
    found = set()
    for path in sorted(src.rglob("*.py")):
        module = ".".join(path.relative_to(src).with_suffix("").parts)
        for top in ast.parse(path.read_text(encoding="utf-8")).body:
            for node in ast.walk(top):
                text = node.value if isinstance(node, ast.Constant) else None
                if isinstance(text, str) and re.search(
                    r"^search$|^keyword$|\.search:|/html/\?q=", text
                ):
                    found.add(f"{module}:{getattr(top, 'name', '')}")
    assert found == {
        "enrich.contacts:",  # the address of the search ``_search`` sends
        "collectors.openalex:_author_search",
        "collectors.openalex:authors_named",
        "collectors.openalex:published_here_as",
        "collectors.openalex:_fetch_page",  # your topics
        "catalogue:",  # where an application's address was found: no request
        "pipeline:_curated_pages",
    }
    users = {
        at
        for at, call in _functions()
        if ast.unparse(call.func).split(".")[-1]
        in ("authors_named", "published_here_as", "author_overview", "recent_work_counts")
    }
    assert users == {
        "enrich.facts:look_up_works",
        "enrich.facts:_authors",
        "enrich.thin:enrich_thin",
        "researchers:lookup_works",
    }


def test_a_whole_run_sends_no_word_of_a_mail(tmp_path: Path) -> None:
    """Every request of a full run and a light one, with a mail's sentence as the title of a lab."""
    title = "Privateword offered to Pat Student: interview Tuesday 3 pm, bring transcript"

    class Mails(MailRunner):
        found = _item(type="lab", title=title, contact_url=None, fields=["quantum"])

    paths = setup_root(tmp_path / "root")
    paths.sources.write_text(SOURCES_TOML, encoding="utf-8")
    web: Any = make_web()
    for run in (run_full, run_light):
        env = make_env(web, runner=Mails())
        env.fresh_client = None
        run(paths, env)
    assert title in json.dumps(json.loads(paths.state.read_text(encoding="utf-8")))
    sent = " ".join(unquote_plus(r) for r in web.requests)
    assert "duckduckgo.com" in sent and "Privateword" not in sent and "Pat Student" not in sent
