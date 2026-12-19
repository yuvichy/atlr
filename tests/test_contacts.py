"""Contacts from public profile pages (atelier.enrich.contacts). No network: every server is an
httpx.MockTransport; fixtures are invented pages in the shape of university profile pages."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from linear_timing import assert_linear, repeat_to

from atelier.collectors.fetch import USER_AGENT, Fetcher
from atelier.enrich import contacts as c
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_SEARCH,
    LAB_NAMED_ON_PAGE,
    Contacts,
    Opportunity,
    OppType,
    make_opportunity,
)
from atelier.profile import Researchers

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 19)


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# ---- email rule ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "email,name,ok",
    [
        ("yallowby@example.edu", "Corvin Yallowby", True),
        ("ipellamore@example.edu", "Ingrith V Pellamore, MD PhD", True),
        ("orrin.kythom@cs.uchicago.edu", "Orrin Kythom", True),
        ("tkru@example.edu", "Tiberius Ruvoll", True),  # initials + start of the surname
        ("office@econ.example.edu", "Thessaly Vorne", False),  # the office address on the page
        ("info@example.edu", "Thessaly Vorne", False),
        ("oy@uchicago.edu", "Wenxi Oy", False),  # too short to tell apart
        ("ru@uchicago.edu", "Tiberius Ruvoll", False),
        ("", "Tiberius Ruvoll", False),
        ("x@uchicago.edu", "", False),
    ],
)
def test_belongs_to(email: str, name: str, ok: bool) -> None:
    assert c.belongs_to(email, name) is ok


def _cf(email: str, key: int = 0x42) -> str:
    return f"{key:02x}" + "".join(f"{ord(ch) ^ key:02x}" for ch in email)


def test_find_emails_all_forms() -> None:
    html = (
        '<a href="mailto:brumalt@UChicago.edu?subject=hi">mail</a>'
        "<p>or brumalt.l@uchicago.edu.</p>"
        "<p>tembrook [at] uchicago [dot] edu</p>"
        "<p>al (at) cs (dot) uchicago (dot) edu</p>"
        f'<span class="__cf_email__" data-cfemail="{_cf("brumalt2@uchicago.edu")}">[email]</span>'
        f'<a href="/cdn-cgi/l/email-protection#{_cf("brumalt3@uchicago.edu")}">x</a>'
        '<a href="mailto:">empty</a><span data-cfemail="zz">bad</span>'
        '<a href="/cdn-cgi/l/email-protection#11">short</a>'
    )
    assert c.find_emails(html) == [
        "brumalt@uchicago.edu",
        "brumalt3@uchicago.edu",
        "brumalt2@uchicago.edu",
        "brumalt.l@uchicago.edu",
        "tembrook@uchicago.edu",
        "al@cs.uchicago.edu",
    ]


def test_person_email_real_pages() -> None:
    assert c.person_email(fixture("contacts_cam_profile.html"), "Corvin Yallowby") == (
        "yallowby@example.edu"
    )
    assert c.person_email(fixture("contacts_medicine_profile.html"), "Ingrith V Pellamore") == (
        "ipellamore@example.edu"
    )
    assert c.person_email(fixture("contacts_kicp_profile.html"), "Tiberius Ruvoll") == (
        "tkru@example.edu"
    )
    # Only the department office's address is printed: never guessed.
    assert c.person_email(fixture("contacts_econ_profile.html"), "Thessaly Vorne") is None
    assert c.person_email(fixture("contacts_rns_profile.html"), "Ysolde Marrowick") is None


def test_person_email_ambiguous_and_preference() -> None:
    # Only surname-matching addresses count (a first name alone attributes other people).
    two = '<a href="mailto:brumalt.tembrook@uchicago.edu"></a><a href="mailto:atembrook@uchicago.edu"></a>'
    assert c.person_email(two, "Azra Tembrook") is None
    pref = '<a href="mailto:brumalt.tembrook@gmail.com"></a><a href="mailto:atembrook@uchicago.edu"></a>'
    assert c.person_email(pref, "Azra Tembrook") == "atembrook@uchicago.edu"
    both = (
        '<a href="mailto:brumalt.tembrook@gmail.com"></a><a href="mailto:tembrook@yahoo.com"></a>'
    )
    assert c.person_email(both, "Azra Tembrook") is None


def test_belongs_to_refuses_first_name_and_bare_prefix_matches() -> None:
    assert c.belongs_to("markjones@uchicago.edu", "Meriel Bennett") is False
    assert c.belongs_to("tlibrary@uchicago.edu", "Taliesin Tse") is False
    assert c.belongs_to("annamarie.jones@uchicago.edu", "Ailsa Bennett") is False
    assert c.belongs_to("brumalt.tembrook@uchicago.edu", "Azra Tembrook") is True
    assert c.belongs_to("ttruvoll@uchicago.edu", "Tiberius T. Ruvoll") is True


# ---- lab link rule ---------------------------------------------------------------------------


def test_find_lab_real_pages() -> None:
    assert (
        c.find_lab(
            fixture("contacts_medicine_profile.html"),
            "https://medicine.uchicago.edu/faculty/ingrith-v-pellamore-md-phd",
            "Ingrith V Pellamore, MD PhD",
        )
        == "https://voices.uchicago.edu/pellamorelab/"
    )
    assert (
        c.find_lab(
            fixture("contacts_cam_profile.html"),
            "https://cam.uchicago.edu/people/profile/corvin-yallowby/",
            "Corvin Yallowby",
        )
        == "https://yallowby-group.example.edu"
    )
    assert (
        c.find_lab(
            fixture("contacts_econ_profile.html"),
            "https://econ.example.edu/people/thessaly-vorne",
            "Thessaly Vorne",
        )
        == "https://people.example.edu/~tvorne/"
    )
    rns = "https://profiles.uchicago.edu/profiles/display/90000001"
    assert c.find_lab(fixture("contacts_rns_profile.html"), rns, "Ysolde Marrowick") is None
    kicp = "https://sky.example.edu/people/tiberius-ruvoll/"
    assert c.find_lab(fixture("contacts_kicp_profile.html"), kicp, "Tiberius Ruvoll") is None


PAGE = "https://dept.uchicago.edu/people/azra-tembrook"


@pytest.mark.parametrize(
    "anchor,want",
    [
        ('<a href="https://lab.example.org/">Website</a>', "https://lab.example.org/"),
        ('<a href="https://x.example.org/">Visit Professional Website</a>', None),
        ('<a href="https://tembrooklab.org">Lab</a>', "https://tembrooklab.org"),
        ('<a href="https://twitter.com/tembrook">Tembrook Lab on X</a>', None),
        ('<a href="https://www.linkedin.com/in/tembrook">Tembrook group</a>', None),
        ('<a href="https://dept.uchicago.edu/people/">Tembrook Lab</a>', None),  # same site
        ('<a href="/tembrook-lab">Tembrook Lab</a>', None),
        ('<a href="mailto:brumalt@uchicago.edu">Tembrook Lab</a>', None),
        ('<a href="https://news.uchicago.edu/story/tembrook">Tembrook Lab news</a>', None),
        ('<a href="https://example.org/about/tembrook">About</a>', None),  # name in path only
        (
            '<a href="https://people.example.edu/~tembrook/">Home</a>',
            "https://people.example.edu/~tembrook/",
        ),
        ('<a href="http://[::1">Tembrook Lab</a>', None),
    ],
)
def test_find_lab_rules(anchor: str, want: str | None) -> None:
    assert c.find_lab(f"<body>{anchor}</body>", PAGE, "Azra Tembrook") == want


def test_find_lab_medicine_and_profiles_style_pages() -> None:
    med = "https://medicine.uchicago.edu/faculty/ottilie-brannagh-md-phd"
    assert c.find_lab(fixture("contacts_medicine_style_profile.html"), med, "Ottilie Brannagh") == (
        "https://sites.google.com/view/example-tissue-lab"
    )
    rns = "https://profiles.uchicago.edu/profiles/display/90000501"
    assert c.find_lab(fixture("contacts_profiles_style_profile.html"), rns, "Liesl Varnhollow") == (
        "https://voices.uchicago.edu/lvarnhollow/"
    )
    # Without the lab links, nothing else on either page counts (directories, social sites,
    # publications, news, the department home, a centre).
    for name, page, person, lab in (
        ("contacts_medicine_style_profile.html", med, "Ottilie Brannagh", "sites.google.com"),
        ("contacts_profiles_style_profile.html", rns, "Liesl Varnhollow", "voices.uchicago.edu"),
    ):
        html = fixture(name).replace(lab, "lab.invalid.example")
        html = html.replace(">Research Group<", ">Tissue signals<")
        assert c.find_lab(html, page, person) is None


@pytest.mark.parametrize(
    "anchor,want",
    [
        # "Personal Webpage" (philosophy.uchicago.edu/faculty/dastagraelk links voices.example.edu/aquill)
        (
            '<a href="https://x.example.org/">Personal Webpage</a>',
            "https://x.example.org/",
        ),
        ('<a href="https://x.example.org/">Web page</a>', "https://x.example.org/"),
        ('<a href="https://x.example.org/">Research Group</a>', "https://x.example.org/"),
        ('<a href="https://x.example.org/">Laboratory</a>', "https://x.example.org/"),
        ('<a href="https://x.example.org/">Lab Groups</a>', None),
        ('<a href="https://x.example.org/">Labs</a>', None),
        # A personal site on a shared host, named in its first path part.
        (
            '<a href="https://voices.uchicago.edu/atembrook/">Logic</a>',
            "https://voices.uchicago.edu/atembrook/",
        ),
        (
            '<a href="https://sites.google.com/view/tembrook-lab/home">Logic</a>',
            "https://sites.google.com/view/tembrook-lab/home",
        ),
        (
            '<a href="https://home.uchicago.edu/tembrook/">Logic</a>',
            "https://home.uchicago.edu/tembrook/",
        ),
        ('<a href="https://voices.uchicago.edu/corlewlab/tembrook">Logic</a>', None),
        ('<a href="https://sites.google.com/view/">Logic</a>', None),
        ('<a href="https://voices.uchicago.edu/">Logic</a>', None),
        ('<a href="https://example.org/tembrook/">Logic</a>', None),  # not a personal-site host
        ('<a href="https://tembrook.github.io/">Logic</a>', "https://tembrook.github.io/"),
        ('<a href="https://github.com/tembrook">Tembrook Lab code</a>', None),
        ('<a href="https://orcid.org/0000-0002-1825-0097">Tembrook homepage</a>', None),
        ('<a href="https://pubmed.ncbi.nlm.nih.gov/?term=tembrook">Tembrook lab</a>', None),
    ],
)
def test_find_lab_personal_sites(anchor: str, want: str | None) -> None:
    assert c.find_lab(f"<body>{anchor}</body>", PAGE, "Azra Tembrook") == want


@pytest.mark.parametrize("section", ["directory", "people", "faculty"])
def test_find_lab_refuses_a_generic_label_to_another_directory_page(section: str) -> None:
    link = f'<a href="https://other.example.org/{section}/a-tembrook">Homepage</a>'
    assert c.find_lab(link, PAGE, "Azra Tembrook") is None
    # it does not count as a second candidate either
    site = '<a href="https://lab.example.org/">Website</a>'
    assert c.find_lab(link + site, PAGE, "Azra Tembrook") == "https://lab.example.org/"
    # a member page inside a lab's own site leads to the lab
    inside = f'<a href="https://lantern-lab.example.org/{section}/al.html">Homepage</a>'
    assert c.find_lab(inside, PAGE, "Azra Tembrook") == "https://lantern-lab.example.org/"


def test_find_lab_generic_label_only_once() -> None:
    two = '<a href="https://a.example.org/">Website</a><a href="https://b.example.org/">Website</a>'
    assert c.find_lab(two, PAGE, "Azra Tembrook") is None
    ranked = '<a href="https://a.example.org/">Website</a><a href="https://tembrook.org">Lab</a>'
    assert c.find_lab(ranked, PAGE, "Azra Tembrook") == "https://tembrook.org"


# ---- a link whose text is itself a named lab ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Lantern Lab", "Lantern Lab"),
        ("The Lantern Lab website", "Lantern Lab"),
        ("LUMEN lab site", "LUMEN lab"),
        ("Laboratory for Careful Lanterns.", "Laboratory for Careful Lanterns"),
        ("Light, Shade, and Glow Laboratory (LSGL)", "Light, Shade, and Glow Laboratory (LSGL)"),
        ("Lab", None),
        ("Our Research Lab", None),  # no name of its own
        ("our lab webpage", None),
        ("Neural lantern lab", None),  # not written as a name
        ("Example National Laboratory", None),  # an employer
        ("Example Lab Profile", None),
        ("Lantern Group", None),  # groups and centres are mostly affiliations: measured, left out
        ("Center for Lantern Studies", None),
        ("Lantern Lab: ten years on", None),  # a headline
        ("Lantern Lab 2024", None),
        (
            "Many Lights of the Old Harbor " * 4 + "Lab",
            None,
        ),
        ("", None),
    ],
)
def test_lab_named_in_a_link_text(text: str, want: str | None) -> None:
    assert c.named_lab(text) == want


LANTERN = '<a href="https://lantern.example.org/">Lantern Lab</a>'


@pytest.mark.parametrize(
    ("html", "want"),
    [
        (LANTERN, ("https://lantern.example.org/", "Lantern Lab")),
        (
            LANTERN + LANTERN.replace("https", "http"),
            ("https://lantern.example.org/", "Lantern Lab"),
        ),
        # two named labs: one is a collaborator's, and the page does not say which
        (LANTERN + '<a href="https://harbor.example.org/">Harbor Lab</a>', None),
        (f"<nav>{LANTERN}</nav>", None),  # the department's menu
        (f"<footer><p>{LANTERN}</p></footer>", None),
        (f'<div role="navigation">{LANTERN}</div>', None),
        (f"<header>{LANTERN}</header>", None),
        (
            f"<header><h1>Azra Tembrook</h1>{LANTERN}</header>",
            ("https://lantern.example.org/", "Lantern Lab"),
        ),
        ('<a href="https://dept.uchicago.edu/x">Lantern Lab</a>', None),  # the profile's own site
        ('<a href="https://news.uchicago.edu/x">Lantern Lab</a>', None),
        ('<a href="https://physics.uchicago.edu/">Lantern Lab</a>', None),  # a department's home
        ('<a href="https://x.example.org/people/a">Lantern Lab</a>', None),
        ('<a href="mailto:a@example.org">Lantern Lab</a>', None),
        ('<a href="http://[::1">Lantern Lab</a>', None),
        ("<a href>Lantern Lab</a>", None),
    ],
)
def test_find_named_lab(html: str, want: tuple[str, str] | None) -> None:
    assert c.find_named_lab(f"<body>{html}</body>", PAGE) == want


def test_a_named_lab_is_kept_as_unconfirmed_and_only_when_nothing_better_is_there() -> None:
    page = f"<html><body><p>Professor of Physics</p>{LANTERN}</body></html>"
    azra = person("Azra Tembrook", url=PAGE)
    [got] = run(Web({PAGE: (200, page)}), [azra])[0]
    assert (ct(got).lab_url, ct(got).lab_status, ct(got).lab_name) == (
        "https://lantern.example.org/",
        LAB_NAMED_ON_PAGE,
        "Lantern Lab",
    )
    site = '<a href="https://tembrook.example.org/">Website</a>'
    [got] = run(Web({PAGE: (200, page.replace("</body>", site + "</body>"))}), [azra])[0]
    assert (ct(got).lab_status, ct(got).lab_name) == (LAB_FROM_PAGE, None)


def test_email_in_a_link_does_not_run_into_the_next_word() -> None:
    html = '<a href="https://x.org">azra@example.edu</a><a href="https://y.org">Example Lab</a>'
    assert c.find_emails(html) == ["azra@example.edu"]


def test_host_rule_ignores_the_institution_domain() -> None:
    assert c.find_lab("<p></p>", "https://cs.example.edu/people/azra", "Azra Example") is None
    assert c.find_lab("<p></p>", "https://www.example.com/", "Azra Example") == (
        "https://www.example.com/"
    )


def test_find_lab_page_is_the_lab() -> None:
    assert c.find_lab("<p>hi</p>", "https://tembrooklab.uchicago.edu/", "Azra Tembrook") == (
        "https://tembrooklab.uchicago.edu/"
    )


# ---- title and research text -----------------------------------------------------------------


def test_find_title() -> None:
    text = c.page_text(fixture("contacts_medicine_profile.html"))
    assert c.find_title(text) == "Assistant Professor of Medicine"
    assert c.find_title("Corvin Yallowby Professor, Example Division") == "Professor"
    assert c.find_title("Tiberius Ruvoll Ida Q. Vell Distinguished Service Professor, Dept") == (
        "Distinguished Service Professor"
    )
    assert c.find_title("Azra Tembrook Clinical Assistant Professor of Molecular Engineering") == (
        "Clinical Assistant Professor of Molecular Engineering"
    )
    assert c.find_title("Senior Lecturer in Physics") == "Senior Lecturer in Physics"
    assert c.find_title("no title here") is None


def test_research_text() -> None:
    assert c.research_text(c.page_text(fixture("contacts_kicp_profile.html")))
    assert c.research_text(c.page_text(fixture("contacts_econ_profile.html")))
    assert c.research_text("Research and Scholarly Interests: genomics")
    assert c.research_text("The Tembrook Lab studies lattices")
    assert not c.research_text("People Research Events About Us News")  # navigation only
    assert not c.research_text("Clinical Interests: asthma")


# ---- search result parsing --------------------------------------------------------------------


def ddg(results: list[tuple[str, str]]) -> str:
    rows = "".join(
        f'<a class="result__a" href="//duckduckgo.com/l/?uddg={href}&rut=x">{title}</a>'
        for href, title in results
    )
    return f"<html><body>{rows}</body></html>"


def test_parse_search() -> None:
    page = ddg(
        [
            ("https%3A%2F%2Fwww.linkedin.com%2Fin%2Ftembrook", "Azra Tembrook Lab - LinkedIn"),
            ("https%3A%2F%2Fprofiles.uchicago.edu%2Ftembrook", "Tembrook lab profile"),
            ("https%3A%2F%2Fexample.org%2Flattices", "Lattices lab"),
            ("https%3A%2F%2Ftembrooklab.uchicago.edu%2F", "Tembrook Lab | UChicago"),
        ]
    )
    assert c.parse_search(page, "Azra Tembrook") == "https://tembrooklab.uchicago.edu/"
    assert (
        c.parse_search(ddg([("ftp%3A%2F%2Ftembrook.org", "Tembrook lab")]), "Azra Tembrook") is None
    )
    direct = '<a class="result__a" href="https://tembrook-group.org/">Tembrook group</a>'
    assert c.parse_search(direct, "Azra Tembrook") == "https://tembrook-group.org/"
    assert c.parse_search(ddg([]), "Azra Tembrook") is None


def test_blocked_pages() -> None:
    assert c.is_blocked(fixture("contacts_search_blocked.html"))
    assert c.is_blocked("<title>Just a moment...</title>")
    assert not c.is_blocked(fixture("contacts_cam_profile.html"))


# ---- cache -----------------------------------------------------------------------------------


def test_cache_round_trip_and_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "data" / "contacts.json"
    warnings: list[str] = []
    assert c.load_contacts(path, today=TODAY, warnings=warnings) == {}
    cache = {
        "https://a.uchicago.edu/x": c.Entry(
            Contacts(email="x@uchicago.edu", page_read=True, checked=TODAY),
            searched=TODAY,
            blocked=False,
            works=3,
            works_checked=TODAY,
        ),
        "name:azra tembrook": c.Entry(Contacts()),
    }
    c.save_contacts(path, cache)
    assert c.load_contacts(path, today=TODAY, warnings=warnings) == cache
    assert not warnings
    path.write_text(json.dumps({"version": 1, "people": {"k": {"contacts": {"email": 3}}}}))
    assert c.load_contacts(path, today=TODAY, warnings=warnings) == {}
    assert warnings and "corrupt" in warnings[0]
    path.write_text(json.dumps({"version": 1, "people": {"k": {"blocked": "no"}}}))
    assert c.load_contacts(path, today=TODAY, warnings=warnings) == {}
    path.write_text(json.dumps({"version": 1, "people": {"k": []}}))
    assert c.load_contacts(path, today=TODAY, warnings=warnings) == {}


def test_cache_key() -> None:
    p = person("Azra Tembrook", url="https://Dept.uchicago.edu/azra/")
    assert c.cache_key(p) == "https://dept.uchicago.edu/azra"
    assert c.cache_key(person("Dr. Azra Tembrook, PhD", url=None)) == "name:azra tembrook"
    assert c.cache_key(person("Dr.", url=None)) is None


# ---- the step --------------------------------------------------------------------------------


Reply = tuple[int, str] | Exception


@dataclass
class Web:
    replies: dict[str, Reply] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert request.headers["user-agent"] == USER_AGENT
        if url.endswith("/robots.txt"):
            return httpx.Response(404)
        self.requests.append(url)
        if urlsplit(url).hostname == "html.duckduckgo.com":
            query = parse_qs(urlsplit(url).query)["q"][0]
            reply = self.replies.get(f"search:{query}", (200, ddg([])))
        else:
            reply = self.replies.get(url, (404, ""))
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply[0], text=reply[1])

    def fetcher(self) -> Fetcher:
        client = httpx.Client(transport=httpx.MockTransport(self))
        return Fetcher(client, 0)


def person(name: str, *, url: str | None, email: str | None = None) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB, title=name, today=TODAY, contact_url=url, contact_name=name
    )
    return replace(item, contact_email=email)


def ct(item: Opportunity) -> Contacts:
    assert item.contacts is not None
    return item.contacts


def run(
    web: Web,
    items: list[Opportunity],
    cache: c.ContactCache | None = None,
    config: Researchers | None = None,
) -> tuple[list[Opportunity], c.ContactCache, list[str], list[str]]:
    warnings: list[str] = []
    got, new_cache, blocked = c.read_contacts(
        web.fetcher(),
        items,
        {} if cache is None else cache,
        TODAY,
        config=config or Researchers(),
        warnings=warnings,
    )
    return list(got), new_cache, blocked, warnings


CAM = "https://cam.uchicago.edu/people/profile/corvin-yallowby/"
MED = "https://medicine.uchicago.edu/faculty/ingrith-v-pellamore-md-phd"
ECON = "https://econ.example.edu/people/thessaly-vorne"
RNS = "https://profiles.uchicago.edu/profiles/display/90000001"
SEARCH_RNS = '"Ysolde Marrowick" lab "University of Chicago"'


def test_reads_profile_pages_and_hops_to_the_lab() -> None:
    web = Web(
        {
            CAM: (200, fixture("contacts_cam_profile.html")),
            MED: (200, fixture("contacts_medicine_profile.html")),
            ECON: (200, fixture("contacts_econ_profile.html")),
            "https://people.example.edu/~tvorne/": (
                200,
                '<a href="mailto:tvorne@example.edu">email</a>',
            ),
        }
    )
    items = [
        person("Corvin Yallowby", url=CAM),
        person("Ingrith V Pellamore, MD PhD", url=MED, email="kept@uchicago.edu"),
        person("Thessaly Vorne", url=ECON),
    ]
    got, cache, blocked, warnings = run(web, items)
    first, pellamore, third = got
    assert first.contacts == Contacts(
        email="yallowby@example.edu",
        email_url=CAM,
        lab_url="https://yallowby-group.example.edu",
        lab_status=LAB_FROM_PAGE,
        page_url=CAM,
        title="Professor",
        page_read=True,
        research_text=True,  # "Our group builds ..."
        checked=TODAY,
    )
    assert first.contact_email == "yallowby@example.edu"
    assert pellamore.contact_email == "kept@uchicago.edu"
    assert ct(pellamore).lab_url == "https://voices.uchicago.edu/pellamorelab/"
    # No email on the profile: one hop to the lab page found it there.
    assert ct(third).email == "tvorne@example.edu"
    assert ct(third).email_url == "https://people.example.edu/~tvorne/"
    assert blocked == [] and warnings == []
    assert set(cache) == {c.cache_key(i) for i in items}
    assert not any("duckduckgo" in u for u in web.requests)  # labs were on the pages


def test_search_fallback_is_marked_unverified_and_never_gives_an_email() -> None:
    web = Web(
        {
            RNS: (200, fixture("contacts_rns_profile.html")),
            f"search:{SEARCH_RNS}": (
                200,
                ddg([("https%3A%2F%2Fmarrowicklab.org%2F", "Marrowick Lab")]),
            ),
            "https://marrowicklab.org/": (
                200,
                '<a href="mailto:ysolde@marrowicklab.org">',
            ),
        }
    )
    (got,), cache, _, _ = run(web, [person("Ysolde Marrowick", url=RNS)])
    assert ct(got).lab_url == "https://marrowicklab.org/"
    assert ct(got).lab_status == LAB_FROM_SEARCH
    assert ct(got).email is None
    assert "https://marrowicklab.org/" not in web.requests  # no hop from a search hit
    assert cache[RNS].searched == TODAY


def test_search_for_people_without_a_page() -> None:
    query = '"Azra Tembrook" lab "University of Chicago"'
    web = Web({f"search:{query}": (200, ddg([("https%3A%2F%2Ftembrook.org%2F", "Tembrook Lab")]))})
    (got,), cache, _, _ = run(web, [person("Azra Tembrook, PhD", url=None)])
    assert got.contacts == Contacts(
        lab_url="https://tembrook.org/", lab_status=LAB_FROM_SEARCH, checked=TODAY
    )
    assert cache["name:azra tembrook"].searched == TODAY


def test_search_blocked_stops_further_searches() -> None:
    blocked_page = fixture("contacts_search_blocked.html")
    web = Web(
        {
            'search:"Azra Tembrook" lab "University of Chicago"': (202, blocked_page),
        }
    )
    items = [person("Azra Tembrook", url=None), person("Grisel Danforthe", url=None)]
    got, cache, blocked, warnings = run(web, items)
    assert sum("duckduckgo" in u for u in web.requests) == 1
    assert all(i.contacts is None for i in got)
    assert cache == {}
    assert blocked == []  # a search page is not a page a human can usefully unblock
    assert any("web search" in w and "bot check" in w for w in warnings)


def test_search_off_and_search_failure() -> None:
    web = Web()
    (got,), cache, _, _ = run(
        web, [person("Azra Tembrook", url=None)], config=Researchers(search=False)
    )
    assert web.requests == [] and got.contacts is None
    web = Web({'search:"Azra Tembrook" lab "University of Chicago"': (500, "")})
    (got,), cache, _, warnings = run(web, [person("Azra Tembrook", url=None)])
    assert got.contacts is None and cache == {}
    assert any("web search failed" in w for w in warnings)


def test_bot_walled_profile_is_reported_for_unblock() -> None:
    walled = "https://medicine.uchicago.edu/faculty/walled"
    forbidden = "https://medicine.uchicago.edu/faculty/forbidden"
    web = Web(
        {
            walled: (200, "<title>Just a moment...</title>"),
            forbidden: (403, "denied"),
        }
    )
    items = [person("Azra Tembrook", url=walled), person("Grisel Danforthe", url=forbidden)]
    got, cache, blocked, warnings = run(web, items, config=Researchers(search=False))
    assert blocked == [walled, forbidden]
    assert cache[walled].blocked and not cache[walled].contacts.page_read
    assert all(i.contacts is None for i in got)
    assert any("2 profile pages" in w and "atelier unblock" in w for w in warnings)


def test_failed_page_is_not_cached_and_counts_as_unread() -> None:
    url = "https://dept.uchicago.edu/gone"
    web = Web({url: httpx.ConnectError("down")})
    (got,), cache, blocked, warnings = run(web, [person("Azra Tembrook", url=url)])
    assert got.contacts is None and cache == {} and blocked == []
    assert any("1 profile page could not be read" in w for w in warnings)


def test_cache_is_reused_until_stale_and_budget_caps_reads() -> None:
    fresh = c.Entry(Contacts(email="brumalt@uchicago.edu", page_read=True, checked=TODAY))
    old = c.Entry(Contacts(page_read=True, checked=TODAY - timedelta(days=61)))
    walled = c.Entry(Contacts(checked=TODAY), blocked=True)
    a, b, d = (
        "https://dept.uchicago.edu/azra",
        "https://dept.uchicago.edu/grisel",
        "https://dept.uchicago.edu/kat",
    )
    cache = {a: fresh, b: old, d: walled}
    web = Web({b: (200, "<p>Professor</p>"), d: (200, "<p>ok</p>")})
    items = [
        person("Azra Tembrook", url=a),
        person("Grisel Danforthe", url=b),
        person("Kenelm Thompson", url=d),
    ]
    got, new_cache, _, warnings = run(web, items, cache, config=Researchers(search=False, budget=1))
    assert web.requests == [b]  # Azra cached; the budget stopped before Kenelm
    assert got[0].contacts == fresh.contacts
    assert ct(got[1]).title == "Professor"
    assert ct(got[1]).research_text is False
    assert ct(got[0]).research_text is False
    assert got[2].contacts is None
    assert new_cache[d] == walled
    assert any("budget" in w and "1 people" in w for w in warnings)


def test_non_people_and_nameless_are_skipped() -> None:
    program = make_opportunity(type=OppType.FUNDING, title="Fellowship", today=TODAY)
    nameless = person("Dr.", url=None)
    web = Web()
    got, cache, _, _ = run(web, [program, nameless])
    assert got == [program, nameless] and web.requests == [] and cache == {}


def test_nameless_rules_and_bad_cache_values(tmp_path: Path) -> None:
    assert c.find_lab('<a href="https://x.org">Lab</a>', PAGE, "Quenby") is None
    assert c.parse_search(ddg([("https%3A%2F%2Fquenby.org", "Quenby lab")]), "Quenby") is None
    path = tmp_path / "contacts.json"
    warnings: list[str] = []
    for bad in ({"searched": 3}, {"works": "3"}, {"works": True}):
        path.write_text(json.dumps({"version": 1, "people": {"k": bad}}))
        assert c.load_contacts(path, today=TODAY, warnings=warnings) == {}


def test_lab_hop_failure_or_wall_gives_no_email() -> None:
    lab = "https://tembrooklab.org/"
    page = f'<a href="{lab}">Tembrook Lab</a>'
    for reply in ((500, ""), (200, "<title>Just a moment...</title>")):
        web = Web({PAGE: (200, page), lab: reply})
        (got,), _, _, _ = run(web, [person("Azra Tembrook", url=PAGE)])
        assert ct(got).lab_url == lab and ct(got).email is None


def test_walled_page_read_by_a_human_is_used() -> None:
    walled = "https://medicine.uchicago.edu/faculty/walled"
    web = Web({walled: (403, "denied")})
    warnings: list[str] = []
    (got,), cache, blocked = c.read_contacts(
        web.fetcher(),
        [person("Azra Tembrook", url=walled)],
        {},
        TODAY,
        config=Researchers(search=False),
        warnings=warnings,
        stored={walled: '<a href="mailto:tembrook@uchicago.edu">mail</a>'},
    )
    assert blocked == [] and ct(got).email == "tembrook@uchicago.edu"
    assert ct(got).page_read and not cache[walled].blocked


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://lab.example.org/", True),
        ("http://lab.example.org/", True),
        ("https://8.8.8.8/", True),
        ("ftp://lab.example.org/", False),
        ("https://user@lab.example.org/", False),
        ("https://lab.example.org:8443/", False),
        ("http://localhost/", False),
        ("http://printer.local/", False),
        ("http://127.0.0.1:8000/", False),
        ("http://127.0.0.1/", False),
        ("http://169.254.169.254/latest", False),
        ("http://192.168.1.1/", False),
        ("http://[::1]/", False),
        ("http://intranet/", False),
        ("http://[::1/", False),
        ("http://localhost./", False),
        ("http://foo.localhost./", False),
        ("http://127.0.0.1./", False),
        ("http://127.1/", False),
        ("http://0x7f.1/", False),
        ("http://192.168.257/", False),
        ("https://lab.example.org./", True),
    ],
)
def test_public_url(url: str, ok: bool) -> None:
    assert c.public_url(url) is ok


def test_public_url_https_only() -> None:
    assert c.public_url("https://lab.example.org/", https_only=True)
    assert not c.public_url("http://lab.example.org/", https_only=True)


def test_no_hop_to_plain_http_or_private_labs() -> None:
    for lab in ("http://tembrooklab.org/", "https://127.0.0.1/tembrook-lab"):
        page = f'<a href="{lab}">Tembrook Lab</a>'
        web = Web({PAGE: (200, page)})
        (got,), _, _, _ = run(web, [person("Azra Tembrook", url=PAGE)])
        assert web.requests == [PAGE]
        assert ct(got).email is None


def test_profile_redirect_to_a_private_host_is_not_followed() -> None:
    url = "https://dept.uchicago.edu/azra"
    web = Web({url: (302, "")})

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/robots.txt"):
            return httpx.Response(404)
        web.requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/admin"})

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), 0)
    warnings: list[str] = []
    (got,), cache, _ = c.read_contacts(
        fetcher,
        [person("Azra Tembrook", url=url)],
        {},
        TODAY,
        config=Researchers(search=False),
        warnings=warnings,
    )
    assert web.requests == [url] and got.contacts is None and cache == {}


def test_long_tokens_are_linear() -> None:
    def make(size: int) -> Callable[[], object]:
        html = "<p>" + "a" * size + "</p><p>" + "b." * (size // 6) + "</p>"
        return lambda: c.find_emails(html)

    assert_linear(make, 150_000)  # 200,000 characters of text: all of it is read (_MAX_TEXT)


def test_checkpoint_saves_the_cache_while_the_run_goes() -> None:
    a, b, d = (
        "https://dept.uchicago.edu/azra",
        "https://dept.uchicago.edu/grisel",
        "https://dept.uchicago.edu/kat",
    )
    web = Web({a: (200, "<p>Professor</p>"), b: (200, "<p>ok</p>"), d: (200, "<p>ok</p>")})
    items = [
        person("Azra Tembrook", url=a),
        person("Grisel Danforthe", url=b),
        person("Kenelm Thompson", url=d),
    ]
    saved: list[set[str]] = []
    _, final, _ = c.read_contacts(
        web.fetcher(),
        items,
        {},
        TODAY,
        config=Researchers(search=False),
        warnings=[],
        checkpoint=lambda cache: saved.append(set(cache)),
        checkpoint_every=2,
    )
    assert saved == [{a, b}]  # after the second visit; the caller saves the final cache
    assert set(final) == {a, b, d}


def test_a_long_link_text_is_no_lab_name() -> None:
    assert c.named_lab("Lantern " * 20_000 + "Lab") is None  # refused before any pattern runs


def test_title_search_is_linear_on_long_qualifier_runs() -> None:
    assert_linear(lambda size: partial(c.find_title, repeat_to("Senior ", size)), 7 * 20_000)
    assert c.find_title("Senior " * 20_000) is None
    assert c.find_title("Senior Research Associate Professor of Medicine") == (
        "Senior Research Associate Professor of Medicine"
    )


def test_long_profile_pages_are_cut_before_the_title_search() -> None:
    url = "https://dept.uchicago.edu/azra"
    page = "<p>" + "word " * 50_000 + "Professor of Physics</p>"
    web = Web({url: (200, page)})
    (got,), _, _, _ = run(web, [person("Azra Tembrook", url=url)], config=Researchers(search=False))
    assert ct(got).page_read and ct(got).title is None


def test_a_profile_host_resolving_to_a_private_address_is_not_fetched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from atelier import netguard

    def private(host: str, port: object, *a: object, **k: object) -> list[object]:
        return [(2, 1, 6, "", ("10.0.0.7", 443))]

    monkeypatch.setattr(netguard, "_getaddrinfo", private)
    url = "https://dept.uchicago.edu/azra"
    web = Web({url: (200, "<p>brumalt@uchicago.edu</p>")})
    (got,), _, _, _ = run(web, [person("Azra Tembrook", url=url)])
    assert web.requests == [] and got.contacts is None


def test_find_title_reads_the_persons_own_trainee_title() -> None:
    page = "Prof. Ailsa Leung, Professor of Physics. Jurek Bennett, Postdoctoral Scholar. Bo Cheung"
    assert c.find_title(page, "Jurek Bennett") == "Postdoctoral Scholar"
    assert c.find_title("Jurek Bennett | PhD Student", "Jurek Bennett") == "PhD Student"
    assert (
        c.find_title("Jurek Bennett - Graduate student, Physics", "Jurek Bennett")
        == "Graduate student"
    )
    assert (
        c.find_title("Jurek Bennett: Research Associate", "Jurek Bennett") == "Research Associate"
    )
    # a title that merely contains a trainee word, or belongs to someone else, is not used
    assert c.find_title("Jurek Bennett, Research Associate Professor", "Jurek Bennett") == (
        "Research Associate Professor"
    )
    assert c.find_title("Ailsa Leung, Postdoctoral Scholar", "Jurek Bennett") is None
    assert c.find_title("Jurek Bennett, Graduate Student Affairs Director", "Jurek Bennett") is None
    assert c.find_title("Jurek Bennett, Postdoctoral Scholar", None) is None
    assert c.find_title("Ysmay, Postdoctoral Scholar", "Ysmay") is None


# ---- title: page chrome, plural menu items and page labels (people audit P2) ---------------


@pytest.mark.parametrize(
    ("page", "name", "title"),
    [
        (
            "contacts_title_nav_lecturers.html",
            "Jurek Bennett",
            "Distinguished Service Professor in Example Studies",
        ),
        ("contacts_title_nav_instructors.html", "Joran Doe", "Distinguished Service Professor"),
        (
            "contacts_title_label_address.html",
            "Mirelle Ostrand",
            "Assistant Professor of Example Engineering",
        ),
    ],
)
def test_find_page_title_skips_menus_and_labels(page: str, name: str, title: str) -> None:
    assert c.find_page_title(fixture(page), name) == title


def test_find_title_needs_a_whole_role_word() -> None:
    assert c.find_title("People Faculty and Lecturers Staff") is None
    assert c.find_title("Instructors and Academic Appointees") is None
    assert c.find_title("Professors Emeriti") is None


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("Professor of Chemistry Address: GCIS 101", "Professor of Chemistry"),
        (
            "Assistant Professor of Medicine Clinical Interests heart",
            "Assistant Professor of Medicine",
        ),
        ("Professor of Computer Science Contact", "Professor of Computer Science"),
        ("Instructor of Pediatrics Websites", "Instructor of Pediatrics"),
        ("Professor of Clinical Pharmacology", "Professor of Clinical Pharmacology"),
    ],
)
def test_find_title_stops_at_page_labels(text: str, title: str) -> None:
    assert c.find_title(text) == title


def test_find_title_prefers_the_title_after_the_name() -> None:
    text = "Staff Lecturer in Physics news ... Jurek Bennett Professor of Physics bio"
    assert c.find_title(text, "Jurek Bennett") == "Professor of Physics"
    assert c.find_title(text) == "Lecturer in Physics"
    assert c.find_title("Lecturer in Physics here", "Jurek Bennett") == "Lecturer in Physics"


def test_find_page_title_keeps_a_title_inside_an_article_header() -> None:
    html = (
        "<nav><a>Lecturers</a></nav><header><a>Instructors</a></header>"
        "<article><header><h1>Jurek Bennett</h1><p>Professor of Statistics</p></header></article>"
        "<footer>Lecturer in Footer</footer>"
    )
    assert c.find_page_title(html, "Jurek Bennett") == "Professor of Statistics"


def test_find_page_title_falls_back_to_the_whole_page() -> None:
    html = "<header><h2>Jurek Bennett</h2><span>Professor of Physics</span></header><p>bio</p>"
    assert c.find_page_title(html, "Jurek Bennett") == "Professor of Physics"
    assert c.find_page_title("<p>nothing</p>", "Jurek Bennett") is None


# ---- lab links: division sites and links shared by many people (people audit P2) ------------


@pytest.mark.parametrize(
    "anchor,want",
    [
        ('<a href="https://artshumanities.uchicago.edu">Website</a>', None),
        ('<a href="https://artshumanities.uchicago.edu/">Tembrook Lab</a>', None),
        ('<a href="https://physicalsciences.uchicago.edu/">Website</a>', None),
        ('<a href="https://linguistics.uchicago.edu/">Website</a>', None),  # a department root
        ('<a href="https://linguistics.uchicago.edu">Website</a>', None),
        (
            '<a href="https://linguistics.uchicago.edu/research/syntax-lab">Website</a>',
            "https://linguistics.uchicago.edu/research/syntax-lab",
        ),
        (
            '<a href="https://quillneuro-lab.example.edu/">Lab</a>',
            "https://quillneuro-lab.example.edu/",
        ),
        ('<a href="https://lab.example.org/">Website</a>', "https://lab.example.org/"),
    ],
)
def test_find_lab_never_takes_a_division_or_department_root(anchor: str, want: str | None) -> None:
    assert c.find_lab(f"<body>{anchor}</body>", PAGE, "Azra Tembrook") == want


def _with_lab(name: str, lab: str | None) -> Opportunity:
    return replace(
        person(name, url=None),
        contacts=Contacts(lab_url=lab, lab_status=LAB_FROM_PAGE if lab else None, email="e@x.org"),
    )


def test_drop_shared_labs_blanks_a_link_shared_by_three_surnames() -> None:
    shared = "https://humanities.example.edu/"
    named = "https://voices.example.edu/roelab"
    items = [
        _with_lab("Azra Tembrook", shared),
        _with_lab("Grisel Danforthe", shared + "#x"),  # same page
        _with_lab("Kat Johnson", shared),
        _with_lab("Ailsa Leung", named),
        _with_lab("Bo Kim", named),
        _with_lab("Cy Phan", named),
        _with_lab("Azra Tembrook", "https://two.example.org/"),
        _with_lab("Azra Tembrook", None),
        make_opportunity(type=OppType.FUNDING, title="Grant", today=TODAY),
        person("No Contacts", url=None),
    ]
    got = c.drop_shared_labs(items)
    assert [ct(i).lab_url for i in got[:3]] == [None, None, None]
    assert [ct(i).lab_status for i in got[:3]] == [None, None, None]
    assert ct(got[0]).email == "e@x.org"  # only the link goes
    assert [ct(i).lab_url for i in got[3:6]] == [named] * 3  # a named lab page stays
    assert ct(got[6]).lab_url == "https://two.example.org/"
    assert got[7:] == items[7:]


def test_drop_shared_labs_keeps_one_person_on_several_records() -> None:
    shared = "https://shared.example.org/"
    items = [_with_lab("Azra Tembrook", shared), _with_lab("A. Tembrook", shared)]
    items.append(_with_lab("Grisel Danforthe", shared))
    assert c.drop_shared_labs(items) == items  # two surnames only


def test_read_contacts_drops_shared_labs() -> None:
    shared = "https://humanities.example.edu/"
    names = ("Azra Tembrook", "Grisel Danforthe", "Kat Johnson")
    urls = [f"https://dept.uchicago.edu/{n.split()[0].lower()}" for n in names]
    cache = {
        u: c.Entry(Contacts(lab_url=shared, lab_status=LAB_FROM_PAGE, checked=TODAY)) for u in urls
    }
    items = [person(n, url=u) for n, u in zip(names, urls, strict=True)]
    got, _, _, _ = run(Web(), items, cache, config=Researchers(search=False))
    assert [ct(i).lab_url for i in got] == [None, None, None]


# ---- cache entries read by an older title parser (people audit P2) --------------------------


def test_old_parser_entries_are_reread_and_their_titles_distrusted(tmp_path: Path) -> None:
    path = tmp_path / "contacts.json"
    old = {"contacts": {"title": "Lecturer", "page_read": True, "checked": TODAY.isoformat()}}
    emeritus = {"contacts": {"title": "Professor Emeritus", "checked": TODAY.isoformat()}}
    path.write_text(json.dumps({"version": 1, "people": {"a": old, "b": emeritus}}))
    cache = c.load_contacts(path, today=TODAY, warnings=[])
    assert cache["a"].parser == 1
    assert c.Entry(Contacts()).parser == c.TITLE_PARSER
    # an emeritus title survives (no menu item reads "Professor Emeritus"); others wait
    assert c._apply(person("Azra Tembrook", url=None), cache["a"]).contacts == Contacts(
        page_read=True, checked=TODAY
    )
    assert ct(c._apply(person("Azra Tembrook", url=None), cache["b"])).title == (
        "Professor Emeritus"
    )
    assert not c._fresh(cache["a"], TODAY, 60)
    assert c._fresh(replace(cache["a"], parser=c.TITLE_PARSER), TODAY, 60)
    c.save_contacts(path, cache)
    assert c.load_contacts(path, today=TODAY, warnings=[]) == cache
    path.write_text(json.dumps({"version": 1, "people": {"a": {"parser": "2"}}}))
    w: list[str] = []
    assert c.load_contacts(path, today=TODAY, warnings=w) == {} and w


def test_a_failed_reread_keeps_what_the_cache_knew() -> None:
    url = "https://dept.uchicago.edu/gone"
    old = c.Entry(Contacts(email="azra@uchicago.edu", title="Lecturer", checked=TODAY), parser=1)
    web = Web({url: httpx.ConnectError("down")})
    (got,), cache, _, _ = run(web, [person("Azra Tembrook", url=url)], {url: old})
    assert ct(got).email == "azra@uchicago.edu" and ct(got).title is None
    assert cache[url] == old


# ---- emeritus and fellow titles as directory pages print them (people audit P2) -------------


@pytest.mark.parametrize(
    ("text", "title"),
    [
        (
            "People Home People Jurek BennettAssociate Professor, Emeritus Research Focus",
            "Associate Professor, Emeritus",
        ),
        (
            "Jurek Bennett Title Emeritus/Emerita, Professor Institution",
            "Emeritus/Emerita, Professor",
        ),
        (
            "Jurek BennettExample Chair Distinguished Service Professor, Emeritus Research",
            "Distinguished Service Professor, Emeritus",
        ),
    ],
)
def test_find_title_reads_emeritus_before_or_after_the_rank(text: str, title: str) -> None:
    assert c.find_title(text, "Jurek Bennett") == title


@pytest.mark.parametrize(
    ("text", "title"),
    [
        (
            "Home / People / Jurek Bennett Jurek Bennett Associate Fellow, KICP Address",
            "Associate Fellow",
        ),
        ("Jurek Bennett Visiting Scholar Email: js@example.edu", "Visiting Scholar"),
        ("Jurek Bennett Teaching Fellow in the Humanities", "Teaching Fellow"),
    ],
)
def test_find_title_reads_fellow_and_visitor_titles_after_the_name(text: str, title: str) -> None:
    assert c.find_title(text, "Jurek Bennett") == title


def test_find_title_drops_the_name_a_field_ran_into() -> None:
    text = "Example Chair Professor of Political Science Jurek Bennett is a professor"
    assert c.find_title(text, "Jurek Bennett") == "Professor of Political Science"
    assert c.find_title("Professor of Political Science Jurek", None) == (
        "Professor of Political Science Jurek"
    )


def test_find_title_keeps_the_instructional_track() -> None:
    text = "Jurek Bennett Associate Instructional Professor in the Department of Example"
    assert c.find_title(text, "Jurek Bennett") == "Associate Instructional Professor"


# ---- review fixes (people audit P2, round 2) ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "title"),
    [
        (
            (
                "Jurek Bennett wins award, congratulated by Professor Emeritus Becky Roe. "
                "Jurek Bennett Associate Professor of Physics"
            ),
            "Associate Professor of Physics",
        ),
        ("Jurek Bennett Ailsa L. and Leofric B. Example Professor of Law", "Professor of Law"),
        ("Jurek Bennett (she/her) Assistant Professor", "Assistant Professor"),
    ],
)
def test_find_title_takes_only_a_title_next_to_the_name(text: str, title: str) -> None:
    assert c.find_title(text, "Jurek Bennett") == title


def test_a_named_page_without_the_persons_title_gives_none() -> None:
    text = "Jurek Bennett (lab manager) works with Becky Roe, Professor of Physics."
    assert c.find_title(text, "Jurek Bennett") is None
    # a page that never names the person: the first title on it, as before
    assert c.find_title("Professor of Physics", "Jurek Bennett") == "Professor of Physics"


def test_distrust_old_titles_drops_titles_an_older_parser_read() -> None:
    urls = [f"https://dept.uchicago.edu/{n}" for n in ("a", "b", "c", "d")]
    old = c.Entry(Contacts(title="Lecturer", page_url=urls[0], checked=TODAY), parser=1)
    emeritus = replace(old, contacts=replace(old.contacts, title="Professor Emeritus"))
    new = c.Entry(Contacts(title="Lecturer", page_url=urls[2], checked=TODAY))
    cache = {urls[0]: old, urls[1]: emeritus, urls[2]: new}
    items = [
        replace(person(f"Azra Tembrook{n}", url=u), contacts=e.contacts)
        for n, (u, e) in enumerate(zip(urls, [old, emeritus, new, old], strict=True))
    ]
    grant = make_opportunity(type=OppType.FUNDING, title="Grant", today=TODAY)
    got = c.distrust_old_titles([*items, person("No Contacts", url=urls[0]), grant], cache)
    assert [ct(i).title for i in got[:4]] == [None, "Professor Emeritus", "Lecturer", "Lecturer"]
    assert ct(got[0]).page_url == urls[0]  # only the title goes
    assert got[1:] == [*items[1:], person("No Contacts", url=urls[0]), grant]


def test_an_unread_name_only_entry_is_not_applied() -> None:
    # two different people with one common name and no profile page share a ``name:`` key
    stale = TODAY - timedelta(days=400)
    old = c.Entry(
        Contacts(lab_url="https://wang.example.edu/", lab_status=LAB_FROM_SEARCH, checked=stale)
    )
    item = replace(person("Wenxi Tsai", url=None), departments=("Physics",))
    (got,), cache, _, _ = run(Web(), [item], {"name:wenxi tsai": old}, Researchers(search=False))
    assert got == item and cache["name:wenxi tsai"] == old


@pytest.mark.parametrize(
    "anchor,want",
    [
        (
            '<a href="https://quillai.uchicago.edu/">Website</a>',
            "https://quillai.uchicago.edu/",
        ),
        ('<a href="https://physics.uchicago.edu/">Website</a>', None),
        ('<a href="https://www.linguistics.uchicago.edu/">Website</a>', None),
    ],
)
def test_only_department_roots_count_as_units(anchor: str, want: str | None) -> None:
    assert c.find_lab(f"<body>{anchor}</body>", PAGE, "Azra Tembrook") == want


def test_no_unit_host_names_a_lab() -> None:
    # the real registry's hosts are checked against UNIT_HOSTS in the private data checks
    import re

    assert c.UNIT_HOSTS and not {h for h in c.UNIT_HOSTS if re.search(r"lab|group", h)}


@pytest.mark.parametrize(
    ("url", "named"),
    [
        ("https://quilllab.example.edu/members.php", True),
        ("https://roe-lab.example.edu/", True),
        ("https://voices.example.edu/roelab", True),
        ("https://harlow-group.example.edu/", True),
        ("https://example.uchicago.edu/labs/", True),
        ("https://example.uchicago.edu/collaborations", False),
        ("https://example.uchicago.edu/syllabus", False),
        ("https://example.uchicago.edu/groupthink/", False),
    ],
)
def test_a_named_lab_is_a_whole_lab_word(url: str, named: bool) -> None:
    assert c._named_lab(url) is named
