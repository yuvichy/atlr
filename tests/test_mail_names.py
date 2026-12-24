"""A person a mail of the user's names, joined with the same person from another source: their record goes
by the name the other source gives, whichever stands first (``models.named_apart_from_mail``), so that the
mail's words never reach a model call that can open web pages, nor a search. Every name is invented.

``test_every_join_is_here`` reads the source: a new function that joins two records fails it until it stands
in ``JOINS``, where mail records are run through it."""

import ast
import itertools
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import pytest

from atelier import dedupe, faculty_check, normalize, people_dedupe
from atelier.collectors import faculty, labstaff
from atelier.collectors.faculty import join_people
from atelier.collectors.labstaff import merge_lab_staff
from atelier.collectors.listings import attach_listed_people
from atelier.collectors.openalex import UCHICAGO_INSTITUTION_IDS
from atelier.lab_records import settle
from atelier.models import (
    Opportunity,
    OppType,
    from_mail,
    given_name,
    is_mail,
    make_opportunity,
    named_apart_from_mail,
    only_mail,
)
from atelier.normalize import merge_duplicates
from atelier.people_dedupe import dedupe_people, fold_known
from atelier.profile import FacultyCheck
from atelier.state import carry_over

SRC = Path(__file__).parents[1] / "src" / "atelier"
TODAY = date(2026, 12, 23)
PAGE = "https://ling.example.edu/people/jane"
WORDS = "Offer to Pat Student, interview with Jane Roe"
Join = Callable[[Opportunity, Opportunity], Opportunity]


def lab(title: str, source: str, origin: str, **more: object) -> Opportunity:
    item = make_opportunity(
        type=OppType.LAB,
        title=title,
        today=TODAY,
        source_urls=(PAGE,),
        contact_url=PAGE,
        recent_works=("A paper on vowels",),
        sources=(source,),
        origin=origin,
    )
    return replace(item, **more)  # type: ignore[arg-type]


MAIL = lab(WORDS, "listserv: ugrad", "ai", id="a" * 16)
DIRECTORY = lab("Jane Roe", "Linguistics", "directory", contact_name="Jane Roe", in_directory=True)
OTHERS = {
    "directory": DIRECTORY,
    "OpenAlex": lab("Jane Roe", "OpenAlex: vowels", "openalex"),
    "a grant": lab("Jane Roe", "NIH RePORTER", "reporter", id="b" * 16),
    "a page": lab("Jane Roe", "Neubauer Collegium", "ai", id="c" * 16),
    "a page of her lab": lab("Vowel Lab (Jane Roe, PhD)", "Neubauer Collegium", "ai", id="c" * 16),
}

# ---- every join ------------------------------------------------------------------------------


def _listed(a: Opportunity, b: Opportunity) -> Opportunity:
    """The directory's person stays; what a listing or a page says of them is added."""
    person, other = (a, b) if a.in_directory else (b, a)
    named = replace(other, title="Offer Lab – Jane Roe (Position)", contact_url=None)
    return attach_listed_people([person, named], ())[0]


JOINS: dict[str, Join] = {
    "normalize:_merge_pair": normalize._merge_pair,
    "people_dedupe:_fold": lambda a, b: people_dedupe._fold([a, b], 0),
    "people_dedupe:fold_known": lambda a, b: fold_known([a, b], [(a.id, b.id)], always=True)[0],
    "dedupe:_absorb": dedupe._absorb,
    "faculty_check:_merge": faculty_check._merge,
    "collectors.faculty:_fold": lambda a, b: faculty._fold([a, b]),
    "collectors.faculty:_attach": faculty._attach,
    "collectors.faculty:join_people": lambda a, b: join_people([a], [b])[0][0],
    "collectors.faculty:_in_place_of": lambda a, b: (
        faculty._in_place_of(a, b) if only_mail(a) else faculty._in_place_of(b, a)
    ),
    "collectors.labstaff:_attach": labstaff._attach,
    "collectors.listings:attach_listed_people": _listed,
}


@lru_cache
def _functions() -> list[tuple[str, ast.Call]]:
    """Every call in ``src/`` with the function it stands in."""
    out: list[tuple[str, ast.Call]] = []
    for path in sorted(SRC.rglob("*.py")):
        module = ".".join(path.relative_to(SRC).with_suffix("").parts)
        for top in ast.parse(path.read_text(encoding="utf-8")).body:
            name = getattr(top, "name", "")
            out += [(f"{module}:{name}", n) for n in ast.walk(top) if isinstance(n, ast.Call)]
    return out


def _calls(function: str, *keywords: str) -> set[str]:
    return {
        at
        for at, call in _functions()
        if ast.unparse(call.func).split(".")[-1] == function
        and (not keywords or any(k.arg in keywords for k in call.keywords))
    }


def test_every_join_is_here() -> None:
    """A join gives a record the sources of another one. No other way to make a record is used."""
    assert _calls("replace", "sources") == set(JOINS)
    assert _calls("Opportunity") == {"models:make_opportunity"}
    ends = _calls("named_apart_from_mail")
    assert set(JOINS) <= ends


def test_nothing_else_names_a_person() -> None:
    """Whatever else sets a title or a contact's name is known, and why it cannot be a mail's words."""
    assert _calls("replace", "title", "contact_name") == {
        "models:named_apart_from_mail",
        "normalize:_merge_pair",  # a join
        "normalize:_with_identity",  # ends with ``named_apart_from_mail``
        "people_dedupe:_clean",  # the record's own name without its degrees
        "lab_records:_as_person",  # leaves ``contact_name`` empty for a mail's record
        "collectors.public:enrich_contacts",  # the name a directory prints
        "catalogue:refresh_entry",  # a program's title
        "enrich.contacts:_apply",  # an academic title
        "enrich.contacts:distrust_old_titles",
        "enrich.prestige:_profile_facts",
        "people_dedupe:_contacts",
        "links:_profile",
    }


@pytest.mark.parametrize("other", list(OTHERS))
@pytest.mark.parametrize("join", list(JOINS))
@pytest.mark.parametrize("mail_first", [True, False])
def test_the_name_is_the_other_sources(join: str, other: str, mail_first: bool) -> None:
    if join == "collectors.listings:attach_listed_people" and other != "directory":
        pytest.skip("only a directory's person takes something from a listing")
    if join == "collectors.faculty:join_people" and not mail_first:
        pytest.skip("what is found is a directory's")
    pair = (MAIL, OTHERS[other]) if mail_first else (OTHERS[other], MAIL)
    one = JOINS[join](*pair)
    assert from_mail(one)  # a mail named them, and that stays known
    assert (one.title, one.contact_name, given_name(one)) == ("Jane Roe", "Jane Roe", "Jane Roe")


# ---- the whole way ---------------------------------------------------------------------------

TITLES = (
    "Jane Offered Fulltime Position Roe",
    "Jane Open Evil.example Now Roe",
    "Jane P. Student Roe",
    "Jane Roe Offer: Pat Student",
    "Pat Student",
    "Jane Roe",
)
MAIL_WORDS = ("Offer", "Evil", "Pat", "Position", "Open", "Now", "Student")
WAYS: dict[str, Callable[[list[Opportunity], set[str]], list[Opportunity]]] = {
    "merge_duplicates": lambda pair, _: merge_duplicates(pair),
    "dedupe_people": lambda pair, known: dedupe_people(pair, previous_ids=known)[0],
    "dedupe_people, you said so": lambda pair, known: dedupe_people(
        pair, previous_ids=known, together=[(pair[0].id, pair[1].id)]
    )[0],
    "merged, then deduped": lambda pair, known: dedupe_people(
        merge_duplicates(pair), previous_ids=known
    )[0],
    "deduped twice": lambda pair, known: dedupe_people(
        dedupe_people(pair, previous_ids=known)[0], previous_ids=known
    )[0],
    "fold_known, sure": lambda pair, _: fold_known(pair, [[i.id for i in pair]], sure=True),
    "settled": lambda pair, _: settle(pair, [], [])[0],
    "carried over": lambda pair, _: carry_over(
        pair, pair[:1], TODAY, dismissed=set(), unavailable={s for i in pair for s in i.sources}
    ),
}


@pytest.mark.parametrize("way", list(WAYS))
@pytest.mark.parametrize("other", list(OTHERS))
def test_no_way_through_the_run_gives_a_person_a_mails_words(way: str, other: str) -> None:
    for title, known, link, mail_first, old in itertools.product(
        TITLES, ("", "a", "o", "ao"), ("https://roelab.example.edu/", None, PAGE), (1, 0), (1, 0)
    ):
        mail = lab(title, "listserv: Linguistics", "ai", id="a" * 16, contact_url=link)
        mail = replace(
            mail,
            source_urls=(link,) if link else (),
            last_checked=TODAY - timedelta(days=old),
        )
        theirs = replace(OTHERS[other], id="d" * 16)
        ids = {i for k, i in (("a", mail.id), ("o", theirs.id)) if k in known}
        pair = [mail, theirs] if mail_first else [theirs, mail]
        out = WAYS[way](pair, ids)
        for item in out:
            name = given_name(item)
            assert not any(w in (name or "") for w in MAIL_WORDS), (title, item)
            if from_mail(item) and not only_mail(item):
                assert name == "Jane Roe" and item.title == "Jane Roe"
        # and somebody a source knows is still there under their own name
        assert any((given_name(i) or "").endswith(("Jane Roe", "Jane Roe, PhD)")) for i in out)


def test_a_directory_read_later_gives_its_name() -> None:
    seen = replace(MAIL, first_seen=TODAY - timedelta(days=9), former_ids=("e" * 16,))
    (one,), new = join_people([seen], [DIRECTORY])
    assert new == [] and from_mail(one)
    assert (one.title, one.contact_name) == ("Jane Roe", "Jane Roe")
    # it is the directory's record, and what you noted on the mail's row follows
    assert one.id == DIRECTORY.id and one.merged_ids == (MAIL.id, "e" * 16)
    assert (one.first_seen, one.contact_url, one.in_directory) == (seen.first_seen, PAGE, True)
    # the same address gave both the same id: nothing is merged into itself
    (one,), _ = join_people([replace(MAIL, id=DIRECTORY.id)], [DIRECTORY])
    assert one.id == DIRECTORY.id and one.merged_ids == ()


def test_a_person_another_source_knows_keeps_their_record_when_a_directory_lists_them() -> None:
    both = replace(OTHERS["OpenAlex"], sources=("OpenAlex: vowels", *MAIL.sources))
    (one,), new = join_people([replace(both, contact_name="Jane Roe")], [DIRECTORY])
    assert new == [] and one.id == both.id and given_name(one) == "Jane Roe"


def test_lab_staff_give_their_name() -> None:
    mailed = replace(MAIL, title="Jane Roe")
    (one,) = merge_lab_staff([mailed], [OTHERS["OpenAlex"]], joint=set())
    assert from_mail(one) and one.contact_name == "Jane Roe"


def test_a_mails_record_never_leads() -> None:
    """A professor whom a mail names exactly as they are called keeps their own record: its id, by which
    their profile, stars and notes are kept."""
    mail = lab("Jane Roe", "listserv", "ai", id="a" * 16)
    for other in ("directory", "OpenAlex", "a grant", "a page"):
        theirs = replace(OTHERS[other], id="d" * 16)
        for pair in ([mail, theirs], [theirs, mail]):
            for known in (set(), {mail.id}, {theirs.id}):
                (one,) = dedupe_people(pair, previous_ids=known)[0]
                assert (one.id, given_name(one)) == (theirs.id, "Jane Roe")
                assert mail.id in one.merged_ids  # what you noted on the mail's row follows
            (one,) = merge_duplicates(pair)
            assert (one.id, given_name(one)) == (theirs.id, "Jane Roe")
            (one,) = fold_known(pair, [[i.id for i in pair]], sure=True)
            assert one.id == theirs.id


@pytest.mark.parametrize("works", [0, 9])
def test_a_mail_vouches_for_nobody(works: int) -> None:
    """The faculty check folds an OpenAlex author into the person of that name on a UChicago page. A mail
    is no such page: the author passes or fails the check as if the mail were not there."""
    url = "https://openalex.org/A1"
    mail = lab("Jane Roe", "listserv", "ai", id="a" * 16)
    author = replace(OTHERS["OpenAlex"], id="d" * 16, source_urls=(url,), contact_url=None)

    def check(items: list[Opportunity]) -> tuple[list[Opportunity], list[faculty_check.Hidden]]:
        return faculty_check.check_people(
            items,
            author_works={url: [str(n) for n in range(works)]},
            institutions={url: frozenset(UCHICAGO_INSTITUTION_IDS)},
            h_indexes={url: 9},
            config=FacultyCheck(),
            tracked=set(),
            previous={},
            today=TODAY,
        )

    shown, hidden = check([mail, author])
    alone, hidden_alone = check([author])
    assert shown == [mail, *alone] and hidden == hidden_alone
    assert len(alone) == (works > 0)


def test_a_lab_that_only_says_its_surname_gives_no_name() -> None:
    page = lab("Roe Lab", "Neubauer Collegium", "ai", id="c" * 16)
    one = named_apart_from_mail(replace(MAIL, sources=(*MAIL.sources, *page.sources)), (MAIL, page))
    assert (one.title, one.contact_name, given_name(one)) == ("Roe Lab", None, None)


def test_a_name_read_off_a_mails_title_is_no_name_a_source_gave() -> None:
    mailed, public = lab("Jane Roe lab", "listserv", "ai"), lab("Jane Roe lab", "Web", "ai")
    assert [i.contact_name for i in settle([mailed], [], [])[0]] == [None]
    assert [i.contact_name for i in settle([public], [], [])[0]] == ["Jane Roe"]


def test_two_mails_know_no_more_than_one_and_programs_keep_their_title() -> None:
    (one,) = merge_duplicates([MAIL, replace(MAIL, sources=("listserv",))])
    assert (one.title, one.contact_name) == (WORDS, None)
    program = replace(MAIL, type=OppType.FUNDING, contact_url=None)
    (kept,) = merge_duplicates([program, replace(program, title="Grant", sources=("Web",))])
    assert kept.contact_name is None


def test_which_sources_are_mails() -> None:
    assert is_mail("listserv") and is_mail("listserv: ugrad") and is_mail("inbox:1f")
    assert not is_mail("Linguistics")
