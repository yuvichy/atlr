"""Hand-researched lab sites and undergraduate stances (``atelier.enrich.lab_research``).

Every person, lab and host here is invented (``*.example.edu`` / ``*.example.org``)."""

import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from atelier.enrich import lab_research as lr
from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_RESEARCH,
    LAB_FROM_SEARCH,
    LAB_NAMED_ON_PAGE,
    Contacts,
    OppType,
    make_opportunity,
)

TODAY = date(2026, 12, 21)
AZRA = make_opportunity(
    type=OppType.LAB,
    title="Azra Example",
    today=TODAY,
    id="azra1",
    contact_name="Azra Example",
    contact_url="https://dept.example.edu/people/azra-example",
)
BECKY = replace(
    AZRA,
    id="bob1",
    title="Becky Sample",
    contact_name="Becky Sample",
    contact_url=None,
    former_ids=("bobold",),
)
CAROL = replace(
    AZRA, id="carol1", title="Carol Fake", contact_name="Carol Fake", merged_ids=("c2",)
)
EVENT = make_opportunity(type=OppType.EVENT, title="Talk", today=TODAY, id="ev1")
ITEMS = [AZRA, BECKY, CAROL, EVENT]


def block(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "azra1",
        "name": "Azra Example",
        "lab_url": "https://example-lab.example.edu/",
        "undergrads": "welcomes",
        "undergrad_quote": "  Undergraduates   are welcome to apply. ",
        "email": "azra.example@example.edu",
    }
    base.update(over)
    return base


# ---- reading the file ------------------------------------------------------------------------


def test_read_blocks_plain_fenced_and_after_prose() -> None:
    plain = '[[person]]\nid = "a"\n'
    assert lr.read_blocks(plain) == [{"id": "a"}]
    fenced = f"```toml\n{plain}```\n"
    assert lr.read_blocks(fenced) == [{"id": "a"}]
    prose = f"I started some agents.\n\n```\nnot = toml = here\n```\nNow:\n```toml\n{plain}```"
    assert lr.read_blocks(prose) == [{"id": "a"}]
    crlf = '```toml\r\n[[person]]\r\nid = "a"\r\n```\r\n'
    assert lr.read_blocks(crlf) == [{"id": "a"}]


def test_read_blocks_takes_the_last_fence_that_has_people() -> None:
    text = (
        '```toml\n[[person]]\nid = "a"\n```\n'
        "and an example of a setting:\n```toml\nverbose = true\n```\n"
    )
    assert lr.read_blocks(text) == [{"id": "a"}]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("not toml at all", "not valid TOML"),
        ("```toml\nbad bad\n```", "not valid TOML"),
        ('person = "x"', "expected [[person]] blocks"),
        ("x = 1", "expected [[person]] blocks"),
        ("x = " + "[" * 100_000, "not valid TOML"),
    ],
)
def test_read_blocks_refuses(text: str, why: str) -> None:
    with pytest.raises(ValueError, match=re.escape(why)):
        lr.read_blocks(text)


def test_read_blocks_survives_a_parser_recursion_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def deep(_text: str) -> dict[str, object]:
        raise RecursionError

    monkeypatch.setattr(lr.tomllib, "loads", deep)
    with pytest.raises(ValueError, match="not valid TOML"):
        lr.read_blocks('```toml\n[[person]]\nid = "a"\n```')


def test_read_file_limits(tmp_path: Path) -> None:
    big = tmp_path / "big.toml"
    big.write_text("#" * (lr.MAX_IMPORT_BYTES + 1))
    with pytest.raises(ValueError, match="too large"):
        lr.read_file(big)
    with pytest.raises(ValueError, match="not a file"):
        lr.read_file(tmp_path)
    with pytest.raises(ValueError, match="not a file"):
        lr.read_file(tmp_path / "missing.toml")
    binary = tmp_path / "bin.toml"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="not UTF-8"):
        lr.read_file(binary)
    ok = tmp_path / "ok.toml"
    ok.write_text('[[person]]\nid = "a"\n')
    assert lr.read_file(ok) == [{"id": "a"}]


# ---- checks ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "kept", "why"),
    [
        ("https://example-lab.example.edu/", "https://example-lab.example.edu/", ""),
        ("https://people.example.edu/~aexample/", "https://people.example.edu/~aexample/", ""),
        ("https://people.example.edu/~nick/", "https://people.example.edu/~nick/", ""),
        ("https://sites.google.com/view/q-lab", "https://sites.google.com/view/q-lab", ""),
        ("https://www.qlab.example.org/People.php", "https://www.qlab.example.org/People.php", ""),
        (
            "https://dept.example.edu/~aexample/people/azra/",
            "https://dept.example.edu/~aexample/people/azra/",
            "",
        ),
        (
            "http://example-lab.example.edu/x",
            "https://example-lab.example.edu/x",
            "upgraded to https",
        ),
        (
            "https://chem.example.edu/quill-group/people/x-y",
            "https://chem.example.edu/quill-group/",
            "trimmed to the lab site",
        ),
        (
            "https://quill-lab.example.edu/People/x.php",
            "https://quill-lab.example.edu/",
            "trimmed to the lab site",
        ),
        ("https://127.0.0.1/", None, "not a public https link"),
        ("https://example-lab.example.edu:8443/", None, "not a public https link"),
        ("ftp://example-lab.example.edu/", None, "not a public https link"),
        ("https://example-lab.example.edu/a b", None, "spaces or control characters in the link"),
        ("https://example-lab.example.edu/\x07", None, "spaces or control characters in the link"),
        ("https://www.linkedin.com/in/azra", None, "a social site, database or directory"),
        ("https://sites.google.com/", None, "a bare shared host"),
        ("https://sites.google.com/view/", None, "a bare shared host"),
        ("https://dept.example.edu/people/azra-x/", None, "a directory or department profile page"),
        ("https://chem.example.edu/faculty/azra-x", None, "a directory or department profile page"),
        (
            "https://anat.med.example.edu/faculty/a-x",
            None,
            "a directory or department profile page",
        ),
        ("https://faculty.biz.example.edu/azra-x", None, "a directory or department profile page"),
        # "group" inside a longer word is not a lab word
        ("https://subgroups.example.edu/people/x", None, "a directory or department profile page"),
    ],
)
def test_checked_url(url: str, kept: str | None, why: str) -> None:
    assert lr.checked_url(url, AZRA) == (kept, why)


def test_checked_url_names_through_the_files_spelling() -> None:
    lab = replace(AZRA, title="Example Lab (Ailsa Example)", contact_name=None)
    url = "https://example.chem.edu/people/x/"
    assert lr.checked_url(url, lab)[0] is None
    assert lr.checked_url(url, lab, "Ailsa Example") == (url, "")
    assert lr.checked_url(url, lab, "Zed Other")[0] is None
    assert lr.checked_url(url, lab, 5)[0] is None


@pytest.mark.parametrize(
    ("email", "why"),
    [
        ("azra.example@example.edu", None),
        ("aexample@lab.example.edu", None),
        ("AZRA.EXAMPLE@EXAMPLE.EDU", None),
        ("azra@example.edu", None),  # given name
        ("aeex@example.edu", None),  # initial, then the family name's start (belongs_to)
        ("example@uchicago.edu", None),  # the institution
        ("example@example-lab.org", None),  # the lab site's domain
        ("eax@example.edu", "not their address"),
        ("exam@example.edu", "not their address"),  # a 4-letter piece is not enough
        ("zq@example.edu", "not their address"),
        ("becky.sample@example.edu", "not their address"),
        ("example@gmail.com", "not at their institution or lab"),
        ("example@other.example.net", "not at their institution or lab"),
        ("not-an-address", "not an email address"),
    ],
)
def test_email_problem(email: str, why: str | None) -> None:
    person = replace(AZRA, contact_url=None, source_urls=("https://dept.example.edu/x",))
    assert lr.email_problem(email, person, "https://www.example-lab.org/") == why


def test_email_domains() -> None:
    person = replace(
        AZRA,
        contacts=Contacts(
            lab_url="https://ae.lab.example.ac.uk/", page_url="https://x.example.com"
        ),
    )
    assert lr.email_domains(person, None) == {
        "uchicago.edu",
        "uchospitals.edu",
        "example.edu",
        "example.ac.uk",
        "example.com",
    }


# ---- validating a batch ----------------------------------------------------------------------


def test_validate_accepts_cleans_and_resolves_old_ids() -> None:
    blocks: list[object] = [
        block(),
        block(
            id="bobold",
            name="Becky Sample",
            lab_url="",
            undergrads="none found",
            undergrad_quote="",
            email="",
        ),
        block(
            id="c2",
            name="Carol Fake",
            lab_url="https://carol-group.example.org",
            undergrads="had",
            undergrad_quote="Former undergrads: X.",
            email="carol.fake@gmail.com",
        ),
    ]
    got, report = lr.validate(blocks, ITEMS, TODAY)
    assert got["azra1"] == lr.Researched(
        lab_url="https://example-lab.example.edu/",
        signal="welcomes",
        quote="Undergraduates are welcome to apply.",
        email="azra.example@example.edu",
        imported=TODAY,
    )
    assert got["bob1"] == lr.Researched(None, "none found", None, None, TODAY)
    assert got["carol1"].signal == "past undergrads" and got["carol1"].email is None
    assert report.accepted == 3 and report.urls == 2 and report.no_url == 1
    assert report.stances == {"welcomes": 1, "none found": 1, "past undergrads": 1}
    assert report.email_rejected == [("c2", "not at their institution or lab")]
    assert report.rejected == [] and report.url_rejected == []


def test_validate_rejects_and_drops_bad_parts() -> None:
    blocks: list[object] = [
        "not a table",
        block(id="nobody"),
        block(id="ev1"),
        block(id=7),
        block(undergrads="maybe"),
        block(name=""),
        block(name=None),
        block(name="Azra Otherperson"),
        block(
            id="bob1",
            name="Becky Sample",
            lab_url="https://linkedin.com/in/bob",
            undergrads="has",
            undergrad_quote=None,
            email=None,
        ),
        block(
            id="carol1",
            name="Carol Fake",
            lab_url=42,
            undergrads="no",
            undergrad_quote="x" * 500,
            email="carol.fake@example.edu",
        ),
    ]
    got, report = lr.validate(blocks, ITEMS, TODAY)
    assert sorted(got) == ["bob1", "carol1"]
    assert got["bob1"].lab_url is None and got["bob1"].signal == "has undergrads"
    assert got["carol1"].lab_url is None and got["carol1"].signal == "not taking"
    assert got["carol1"].quote is not None and len(got["carol1"].quote) == lr.MAX_QUOTE
    assert report.rejected == [
        ("?", "not a [[person]] table"),
        ("nobody", "unknown person id"),
        ("ev1", "unknown person id"),
        ("?", "unknown person id"),
        ("azra1", "unknown undergrads value 'maybe'"),
        ("azra1", "name missing"),
        ("azra1", "name missing"),
        ("azra1", "name does not match id"),
    ]
    assert report.url_rejected == [
        ("bob1", "a social site, database or directory"),
        ("carol1", "lab_url is not text"),
    ]
    assert report.urls == 0 and report.no_url == 0 and report.accepted == 2


def test_the_name_check_uses_every_part_of_atelier_s_name() -> None:
    lab = replace(AZRA, contact_name=None, title="Quill Lab (Ailsa Quill-Moss, PhD)")
    got, report = lr.validate([block(name="Ailsa Moss")], [lab], TODAY)
    assert "azra1" in got and report.rejected == []


def test_an_old_id_shared_by_two_people_is_refused() -> None:
    dan = replace(BECKY, id="dan1", title="Doug Sample", contact_name="Doug Sample")
    got, report = lr.validate(
        [block(id="bobold", name="Becky Sample", email="")], [BECKY, dan, AZRA], TODAY
    )
    assert got == {}
    assert report.rejected == [("bobold", "old id names more than one person")]
    # and a stored entry under that id is applied to neither
    entry = lr.Researched("https://becky-lab.example.org/", "welcomes", None, None, TODAY)
    out = lr.apply_research([BECKY, dan], {"bobold": entry})
    assert [i.contacts for i in out] == [None, None]


def test_two_blocks_for_one_person_take_link_and_quote_from_one_block() -> None:
    blocks: list[object] = [
        block(lab_url="", undergrads="has", undergrad_quote="Ailsa is an undergraduate.", email=""),
        block(id="azra1", undergrads="welcomes", undergrad_quote="Undergrads welcome."),
        block(
            id="bob1",
            name="Becky Sample",
            lab_url="https://becky-lab.example.org/",
            undergrads="none found",
            undergrad_quote="",
            email="",
        ),
        block(
            id="bobold",
            name="Becky Sample",
            lab_url="https://other.example.org/",
            undergrads="had",
            undergrad_quote="Former undergrad X.",
            email="becky.sample@example.org",
        ),
    ]
    got, report = lr.validate(blocks, ITEMS, TODAY)
    # Azra: only the second block has a link, so its stance and quote come with it
    assert got["azra1"] == lr.Researched(
        "https://example-lab.example.edu/",
        "welcomes",
        "Undergrads welcome.",
        "azra.example@example.edu",
        TODAY,
    )
    # Becky: both have links, the first block wins whole; the email fills in from the second
    assert got["bob1"] == lr.Researched(
        "https://becky-lab.example.org/", "none found", None, "becky.sample@example.org", TODAY
    )
    assert report.accepted == 2 and report.urls == 2
    assert report.duplicates == [("azra1", "azra1"), ("bobold", "bob1")]
    assert "same person as 'bob1', combined: 'bobold'" in report.summary()


def test_validate_strips_control_characters_from_quotes() -> None:
    got, _ = lr.validate([block(undergrad_quote="Undergrads\x00 welcome\u202e.")], ITEMS, TODAY)
    assert got["azra1"].quote == "Undergrads welcome."


def test_report_summary_lines() -> None:
    blocks: list[object] = [
        block(),
        block(id="nobody"),
        block(id="bob1", name="Becky Sample", lab_url="https://linkedin.com/in/bob"),
        block(id="carol1", name="Carol Fake", lab_url="http://carol-lab.example.org/", email=""),
    ]
    _, report = lr.validate(blocks, ITEMS, TODAY)
    lines = report.summary()
    assert lines[0] == "lab research: 3 people imported (2 with a lab link, 1 without)"
    assert "undergrads: welcomes 3" in lines
    assert "rejected 'nobody': unknown person id" in lines
    assert "lab link dropped 'bob1': a social site, database or directory" in lines
    assert "lab link upgraded to https: 'carol1'" in lines
    assert "email dropped 'bob1': not their address" in lines


def test_untrusted_ids_are_printed_escaped_and_cut() -> None:
    evil = "\x1b[2J\x1b]0;owned\x07" + "x" * 200
    _, report = lr.validate(
        [block(id=evil), block(undergrads="\x1b[31m" + "y" * 200)], ITEMS, TODAY
    )
    lines = report.summary()
    assert all("\x1b" not in line and "\x07" not in line for line in lines)
    assert all(len(line) < 200 for line in lines)
    assert any(line.startswith("rejected '\\x1b[2J") for line in lines)


# ---- the file --------------------------------------------------------------------------------


def test_save_load_round_trip_and_merge(tmp_path: Path) -> None:
    path = tmp_path / "local" / "lab_research.json"
    assert lr.load_research(path, today=TODAY, warnings=[]) == {}
    first = {"azra1": lr.Researched("https://a.example.org/", "welcomes", "Q", "a@x.edu", TODAY)}
    lr.save_research(path, first)
    assert lr.load_research(path, today=TODAY, warnings=[]) == first
    newer = {"azra1": lr.Researched(None, "none found", None, None, TODAY)}
    lr.save_research(path, lr.merge(first, newer))
    assert lr.load_research(path, today=TODAY, warnings=[]) == newer
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def _stored(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "lab_url": None,
        "signal": "welcomes",
        "quote": None,
        "email": None,
        "imported": "2026-12-21",
    }
    base.update(over)
    return base


@pytest.mark.parametrize(
    "people",
    [
        {"azra1": []},
        {"azra1": _stored(signal="maybe")},
        {"azra1": _stored(lab_url=3)},
        {"azra1": _stored(lab_url="ftp://x")},
        {"azra1": _stored(lab_url="https://a.example.org/a b")},
        {"azra1": _stored(quote="two\nlines")},
        {"azra1": _stored(quote="q" * (lr.MAX_QUOTE + 1))},
        {"azra1": _stored(email="not an address")},
        {"azra1": {"signal": "welcomes", "imported": "never"}},
    ],
)
def test_corrupt_file_is_backed_up(tmp_path: Path, people: object) -> None:
    path = tmp_path / "lab_research.json"
    path.write_text(json.dumps({"version": 1, "people": people}))
    warnings: list[str] = []
    assert lr.load_research(path, today=TODAY, warnings=warnings) == {}
    assert warnings and not path.exists()


# ---- applying to people ----------------------------------------------------------------------

PAGE = Contacts(
    email="azra@example.edu",
    lab_url="https://old.example.org/",
    lab_status=LAB_FROM_PAGE,
    lab_name="Old Lab",
    page_read=True,
)


def test_a_page_confirmed_link_is_kept_and_the_research_offered_as_an_alternative() -> None:
    entry = lr.Researched("https://new.example.org/", "welcomes", "Q.", None, TODAY)
    [a] = lr.apply_research([replace(AZRA, contacts=PAGE)], {"azra1": entry})
    assert a.contacts is not None
    assert (a.contacts.lab_url, a.contacts.lab_status, a.contacts.lab_name) == (
        "https://old.example.org/",
        LAB_FROM_PAGE,
        "Old Lab",
    )
    assert a.contacts.research_lab_url == "https://new.example.org/"
    assert (a.contacts.undergrads, a.contacts.undergrad_quote) == ("welcomes", "Q.")


@pytest.mark.parametrize("status", [LAB_FROM_SEARCH, LAB_NAMED_ON_PAGE, LAB_FROM_RESEARCH])
def test_a_search_or_earlier_research_link_is_replaced(status: str) -> None:
    old = replace(PAGE, lab_status=status)
    entry = lr.Researched("https://new.example.org/", "welcomes", None, None, TODAY)
    [a] = lr.apply_research([replace(AZRA, contacts=old)], {"azra1": entry})
    assert a.contacts is not None
    assert (a.contacts.lab_url, a.contacts.lab_status, a.contacts.lab_name) == (
        "https://new.example.org/",
        LAB_FROM_RESEARCH,
        None,
    )
    same = lr.Researched("https://old.example.org", "welcomes", None, None, TODAY)
    [b] = lr.apply_research([replace(AZRA, contacts=old)], {"azra1": same})
    assert b.contacts is not None and b.contacts.lab_name == "Old Lab"  # same link: name kept


def test_an_earlier_research_link_goes_when_the_research_has_none() -> None:
    old = replace(PAGE, lab_status=LAB_FROM_RESEARCH, research_lab_url="https://old.example.org/")
    entry = lr.Researched(None, "none found", None, None, TODAY)
    [a] = lr.apply_research([replace(AZRA, contacts=old)], {"azra1": entry})
    assert a.contacts is not None
    assert (a.contacts.lab_url, a.contacts.lab_status, a.contacts.research_lab_url) == (
        None,
        None,
        None,
    )


def test_apply_fills_an_empty_link_and_keeps_the_email_apart() -> None:
    bob = replace(BECKY, id="bobnew", former_ids=("bob1",), contact_email="becky@example.edu")
    carol = replace(CAROL, contact_email=None)
    research = {
        "azra1": lr.Researched(
            "https://azra-lab.example.org/", "welcomes", "Q.", "azra.example@example.edu", TODAY
        ),
        "bob1": lr.Researched(None, "none found", None, "becky.sample@uchicago.edu", TODAY),
        "c2": lr.Researched(None, "has undergrads", None, "carol@gmail.com", TODAY),
    }
    out = lr.apply_research([AZRA, bob, carol, EVENT, replace(AZRA, id="zed")], research)
    got = {i.id: i for i in out}
    a = got["azra1"]
    assert a.contacts is not None
    assert (a.contacts.lab_url, a.contacts.lab_status) == (
        "https://azra-lab.example.org/",
        LAB_FROM_RESEARCH,
    )
    assert a.contacts.research_email == "azra.example@example.edu"
    assert a.contact_email is None  # never written into the page / profile address
    b = got["bobnew"]
    assert b.contacts == Contacts(
        undergrads="none found", research_email="becky.sample@uchicago.edu"
    )
    assert b.contact_email == "becky@example.edu"
    c = got["carol1"]
    assert c.contacts is not None and c.contacts.research_email is None  # re-checked: dropped
    assert got["ev1"] is EVENT and got["zed"].contacts is None


def test_apply_rechecks_a_stored_link() -> None:
    entry = lr.Researched("https://dept.example.edu/people/x/", "welcomes", None, None, TODAY)
    [a] = lr.apply_research([AZRA], {"azra1": entry})
    assert a.contacts is not None
    assert a.contacts.lab_url is None and a.contacts.research_lab_url is None
    assert a.contacts.undergrads == "welcomes"


def test_apply_with_nothing_researched_is_identity() -> None:
    assert lr.apply_research(ITEMS, {}) == ITEMS
