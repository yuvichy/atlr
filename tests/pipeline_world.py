"""A small fake world for pipeline and CLI tests: registry, profile, web (httpx.MockTransport),
OpenAlex and grant APIs, and a fake AI runner. Hosts are example.edu (plus the CCRF host, which
the code recognises by name); every name is obviously fake. Nothing touches the network or the
real ``claude`` CLI."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from atelier.collectors.discovery import RunnerError
from atelier.pipeline import Env, Paths

TODAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)

SOURCES_TOML = """
[[source]]
name = "Fellowships"
url = "https://fund.example.edu/fellowships/"
kind = "funding"
fields = ["quantum"]
selector_hint = "h3"

[[source]]
name = "Events"
url = "https://events.example.edu/"
kind = "event"

[[source]]
name = "CCRF summer research"
url = "https://ccrf.uchicago.edu/summer"
kind = "funding"
general = true
automation = "manual"

[[source]]
name = "Handshake"
url = "https://hs.example.edu/"
kind = "position"
gated = true
automation = "manual"

[[source]]
name = "CS"
url = "https://cs.example.edu/people/"
kind = "lab"
fields = ["computer science"]
selector_hint = "div.card :: .name :: a"

[[source]]
name = "Physics"
url = "https://phys.example.edu/people/"
kind = "lab"
fields = ["physics"]
selector_hint = "div.card :: .name :: a"

[[source]]
name = "Bot-checked directory"
url = "https://bots.example.edu/people/"
kind = "lab"
automation = "manual"
"""

PROFILE_TOML = """
class_year = 1
citizenship = "unspecified"
pay = "any"
include_fields = ["quantum", "machine learning", "computer science"]
exclude_fields = ["chemistry"]
openalex_topics = ["quantum computing"]

[faculty_check]
min_uchicago_works = 1
min_h_index = 0
"""

AZRA_URL = "https://cs.example.edu/people/azra"
AZRA_OPENALEX = "https://openalex.org/A1"
CAROL_OPENALEX = "https://openalex.org/A2"

CS_PAGE = (
    "<html><body>"
    f'<div class="card"><a href="{AZRA_URL}"><span class="name">Azra Example</span></a></div>'
    '<div class="card"><a href="/people/bob"><span class="name">Becky Sample</span></a></div>'
    "</body></html>"
)
FELLOWSHIPS_PAGE = (
    "<html><body><h3>Quantum Fellowship</h3><p>Deadline: March 1, 2027.</p>"
    "<h3>Undated Grant</h3><p>Rolling admissions.</p></body></html>"
)
EVENT_QUOTE = "Seminar: Quantum talk by Azra Example on January 15, 2027."
EVENTS_PAGE = f"<html><body><p>{EVENT_QUOTE}</p></body></html>"

WORKS = {
    "meta": {"count": 1, "next_cursor": None},
    "results": [
        {
            "id": "https://openalex.org/W1",
            "display_name": "Quantum computing with fake qubits",
            "publication_date": "2026-05-01",
            "authorships": [
                {
                    "author": {"id": AZRA_OPENALEX, "display_name": "Azra Example"},
                    "institutions": [{"id": "https://openalex.org/I40347166"}],
                },
                {
                    "author": {"id": CAROL_OPENALEX, "display_name": "Carol Author"},
                    "institutions": [{"id": "https://openalex.org/I40347166"}],
                },
            ],
        }
    ],
}
AUTHORS = {
    "results": [
        {"id": AZRA_OPENALEX, "cited_by_count": 1200, "summary_stats": {"h_index": 20}},
        {
            "id": CAROL_OPENALEX,
            "cited_by_count": 50,
            "summary_stats": {"h_index": 3},
            "last_known_institutions": [{"id": "https://openalex.org/I40347166"}],
        },
    ]
}


@dataclass
class Web:
    """URL (without query) -> (status, body). Unknown URLs are 404. Records every request."""

    pages: dict[str, tuple[int, str]] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url.copy_with(query=None))
        self.requests.append(str(request.url))
        assert request.headers["user-agent"] == "research-atelier/0.1"
        status, body = self.pages.get(url, (404, "not found"))
        return httpx.Response(status, text=body)


def make_web() -> Web:
    return Web(
        {
            "https://cs.example.edu/people/": (200, CS_PAGE),
            "https://phys.example.edu/people/": (500, "down"),
            "https://fund.example.edu/fellowships/": (200, FELLOWSHIPS_PAGE),
            "https://events.example.edu/": (200, EVENTS_PAGE),
            "https://api.openalex.org/works": (200, json.dumps(WORKS)),
            "https://api.openalex.org/authors": (200, json.dumps(AUTHORS)),
            "https://api.nsf.gov/services/v1/awards.json": (
                200,
                json.dumps({"response": {"metadata": {"totalCount": 0}, "award": []}}),
            ),
            "https://api.reporter.nih.gov/v2/projects/search": (
                200,
                json.dumps({"meta": {"total": 0}, "results": []}),
            ),
        }
    )


def _item(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "type": "position",
        "title": "",
        "source_url": None,
        "deadline": None,
        "evidence_quote": None,
        "fields": [],
        "restrictions": [],
        "paid": None,
        "term": None,
        "contact_url": None,
    }
    base.update(fields)
    return base


def _profile(person_id: str) -> dict[str, object]:
    return {
        "id": person_id,
        "lab_url": None,
        "email": None,
        "summary": "Builds fake quantum machines.",
        "own_words": None,
        "own_words_url": None,
        "tags": ["quantum computing"],
        "undergrad_quote": None,
        "undergrad_quote_url": None,
        "undergrad_policy": "not_mentioned",
        "strict_rule_quote": None,
        "strict_rule_url": None,
        "title_quote": None,
        "title_url": None,
        "awards": [],
    }


@dataclass
class FakeRunner:
    """Routes by prompt text. ``error`` makes every call raise RunnerError."""

    error: str | None = None
    prompts: list[str] = field(default_factory=list)
    on_call: Callable[[str], None] | None = None

    def kinds(self) -> list[str]:
        return [self.kind(p) for p in self.prompts]

    @staticmethod
    def kind(prompt: str, **_options: object) -> str:
        if prompt.startswith("You extract") and "mailing list" in prompt:
            return "inbox"
        if prompt.startswith("You extract"):
            return "extract"
        if prompt.startswith("Find current research opportunities"):
            return "discover"
        if prompt.startswith("You research University of Chicago professors"):
            return "profiles"
        if prompt.startswith("You write one-line research descriptions"):
            return "one-liners"
        return "digest"

    def __call__(self, prompt: str, **_options: object) -> str:
        self.prompts.append(prompt)
        if self.on_call is not None:
            self.on_call(prompt)
        if self.error is not None:
            raise RunnerError(self.error)
        kind = self.kind(prompt)
        if kind == "inbox":
            return json.dumps([_item(title="Summer Lab Assistant", fields=["quantum"])])
        if kind == "extract":
            return json.dumps(
                [
                    _item(
                        type="event",
                        title="Quantum talk by Azra Example",
                        deadline="2027-01-15",
                        evidence_quote=EVENT_QUOTE,
                        fields=["quantum"],
                    )
                ]
            )
        if kind == "discover":
            return json.dumps(
                [
                    _item(
                        title="Machine learning RA",
                        source_url="https://www.uchicago.edu/ml-ra",
                        fields=["machine learning"],
                    )
                ]
            )
        if kind == "profiles":
            ids = list(dict.fromkeys(re.findall(r'"id": "([0-9a-f]{16})"', prompt)))
            return json.dumps([_profile(i) for i in ids])
        if kind == "one-liners":
            ids = list(dict.fromkeys(re.findall(r'"id": "([0-9a-f]{16})"', prompt)))
            return json.dumps([{"id": i, "one_liner": "Fake quantum machines"} for i in ids])
        return "[]"


def setup_root(root: Path, *, inbox_message: bool = True) -> Paths:
    (root / "local" / "inbox").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "sources.toml").write_text(SOURCES_TOML, encoding="utf-8")
    (root / "local" / "profile.toml").write_text(PROFILE_TOML, encoding="utf-8")
    if inbox_message:
        (root / "local" / "inbox" / "msg.txt").write_text(
            "Subject: Summer lab\nList-Id: Physics Ugrad <ugrad.lists.example.edu>\n\n"
            "Apply to be a Summer Lab Assistant.",
            encoding="utf-8",
        )
    return Paths.under(root)


def make_env(
    web: Web | None = None,
    runner: FakeRunner | None = None,
    *,
    no_ai: bool = False,
    today: date = TODAY,
    log: list[str] | None = None,
) -> Env:
    web = web or make_web()
    steps = log if log is not None else []
    transport = httpx.MockTransport(web)
    headers = {"User-Agent": "research-atelier/0.1"}
    return Env(
        today=today,
        now=NOW,
        client=httpx.Client(transport=transport, headers=headers),
        openalex=httpx.Client(transport=transport, headers=headers),
        runner=None if no_ai else (runner or FakeRunner()),
        delay=0.0,
        sleep=lambda _s: None,
        log=steps.append,
    )


def site_data(paths: Paths) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((paths.site / "data.json").read_text(encoding="utf-8"))
    return data


def items_by_title(paths: Paths) -> dict[str, dict[str, Any]]:
    return {str(i["title"]): i for i in site_data(paths)["items"]}
